# syntax=docker/dockerfile:1

# ---- CSS build: Tailwind v4 standalone CLI ----
# Base images are pinned by digest and every download is checked against a
# sha256, so a re-pushed tag or a tampered release asset fails the build
# instead of running. Renovate bumps the versions/digests; after a
# Tailwind or Noto emoji bump run `uv run invoke update-asset-hashes` (see NOTES.md).
FROM debian:bookworm-slim@sha256:7ff6ba31527b9e336162fa061746c366c4b2032f4d2cff2078bea43f78efe3f8 AS css
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*
ARG TARGETARCH
# renovate: datasource=github-releases depName=tailwindlabs/tailwindcss
ARG TAILWIND_VERSION=v4.3.5
ARG TAILWIND_SHA256_AMD64=e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc
ARG TAILWIND_SHA256_ARM64=ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad
WORKDIR /build
COPY assets ./assets
# Tailwind scans these for class names (assets/app.css @source's the
# templates and app.js); without them every utility is purged.
COPY celebratetoday/templates ./celebratetoday/templates
COPY celebratetoday/static/app.js ./celebratetoday/static/app.js
RUN set -eux; \
    case "$TARGETARCH" in \
        amd64) tw_arch=linux-x64; tw_sha="$TAILWIND_SHA256_AMD64" ;; \
        arm64) tw_arch=linux-arm64; tw_sha="$TAILWIND_SHA256_ARM64" ;; \
        *) echo "unsupported arch: $TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl -fsSL -o /usr/local/bin/tailwindcss \
        "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-${tw_arch}"; \
    echo "${tw_sha}  /usr/local/bin/tailwindcss" | sha256sum -c -; \
    chmod +x /usr/local/bin/tailwindcss; \
    mkdir -p out; \
    tailwindcss -i assets/app.css -o out/app.css --minify

# ---- Emoji press photos: every Pebble emoji printed as a newsprint halftone ----
# scripts/press_emoji.py with the `press` dependency group. The step reruns on every release (the
# lock holds the version), so finished prints are kept in a cache mount, which outlives the layers
# and `podman image prune`: only new or changed ones are printed. The font is the same file
# flake.nix pins, checked by sha256.
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90 AS emoji
COPY --from=ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b /uv /usr/local/bin/uv
# renovate: datasource=github-tags depName=googlefonts/noto-emoji
ARG NOTO_EMOJI_VERSION=v2.051
ARG NOTO_EMOJI_SHA256=72a635cb3d2f3524c51620cdde406b217204e8a6a06c6a096ff8ed4b5fd6e27b
ENV UV_PYTHON_DOWNLOADS=never
RUN python -c "import hashlib, sys, urllib.request as u; d = u.urlopen(sys.argv[1]).read(); \
assert hashlib.sha256(d).hexdigest() == sys.argv[2], 'NotoColorEmoji.ttf checksum mismatch'; \
open('/NotoColorEmoji.ttf', 'wb').write(d)" \
    "https://github.com/googlefonts/noto-emoji/raw/${NOTO_EMOJI_VERSION}/fonts/NotoColorEmoji.ttf" \
    "$NOTO_EMOJI_SHA256"
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --only-group press --no-install-project
COPY celebratetoday/emoji_allowlist.json ./celebratetoday/
COPY scripts/press_emoji.py ./scripts/
RUN --mount=type=cache,id=celebratetoday-emoji,target=/cache \
    .venv/bin/python scripts/press_emoji.py --font /NotoColorEmoji.ttf --out out --cache /cache

# ---- Event drawings: printed the same way, from the SVGs in seed/art ----
FROM emoji AS art
RUN apt-get update && apt-get install -y --no-install-recommends librsvg2-bin \
    && rm -rf /var/lib/apt/lists/*
COPY scripts/press_art.py ./scripts/
COPY seed/art ./seed/art
RUN --mount=type=cache,id=celebratetoday-art,target=/cache \
    .venv/bin/python scripts/press_art.py --out art --cache /cache

# ---- Python runtime ----
FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90 AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b /uv /usr/local/bin/uv
# Debian security fixes land days before the official image is rebuilt on
# them (Trivy flags the gap), so apply them here rather than wait.
# uv does all installing, so drop the base image's pip (and ensurepip's spare
# wheel): its vendored certifi/urllib3/msgpack lag behind and are what Trivy
# kept flagging, while nothing at runtime uses them.
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.13/ensurepip/_bundled \
    && useradd --system --create-home --uid 10001 celebrate
WORKDIR /app

# Dependencies first so they cache independently of app code changes.
# --locked: fail if uv.lock is out of date rather than silently re-resolving
# to versions nobody reviewed.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY celebratetoday ./celebratetoday
COPY README.md ./
# The interface catalogs (read at runtime) and the translation memory/holiday names that
# `ct translate load` and `ct translations import` read.
COPY seed/translations ./seed/translations
# The curated calendar specs (`ct calendar import`) and the Wikidata observances
# (`ct wikidata import`), and the days that move (`ct moving import`), so deploy steps can run inside the container.
COPY seed/calendars ./seed/calendars
COPY seed/moving.json seed/sources.json ./seed/
COPY seed/wikidata/observances.json ./seed/wikidata/observances.json
COPY --from=css /build/out/app.css ./celebratetoday/static/app.css
COPY --from=emoji /build/out ./celebratetoday/static/emoji
COPY --from=art /build/art ./celebratetoday/static/art
RUN uv sync --locked --no-dev

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    CT_DATA_DIR=/data

RUN mkdir -p /data && chown celebrate:celebrate /data
USER celebrate

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/robots.txt', timeout=3)" || exit 1

CMD ["ct", "serve", "--host", "0.0.0.0", "--port", "8000"]
