{
  description = "celebratetoday.app - special days and the calendars built from them";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});


      # Noto Color Emoji exactly as the Dockerfile's `emoji` stage downloads it (nixpkgs builds its
      # own copy from source, which differs byte for byte), so local and production photos match.
      notoEmojiVersion = "2.051";
      notoEmoji =
        pkgs:
        pkgs.fetchurl {
          url = "https://github.com/googlefonts/noto-emoji/raw/v${notoEmojiVersion}/fonts/NotoColorEmoji.ttf";
          sha256 = "72a635cb3d2f3524c51620cdde406b217204e8a6a06c6a096ff8ed4b5fd6e27b";
        };
    in
    {
      devShells = forAll (
        pkgs:
        let
          python = pkgs.python313;

          # Tailwind v4 standalone CLI, so no node_modules.
          build-css = pkgs.writeShellScriptBin "build-css" ''
            set -euo pipefail
            cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
            mkdir -p celebratetoday/static
            exec ${pkgs.tailwindcss_4}/bin/tailwindcss -i assets/app.css -o celebratetoday/static/app.css "$@"
          '';

          # Prints every Pebble emoji as a halftone press photo into static/emoji (gitignored).
          press-emoji = pkgs.writeShellScriptBin "press-emoji" ''
            set -euo pipefail
            cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
            exec uv run --group press python scripts/press_emoji.py \
              --font ${notoEmoji pkgs} --out celebratetoday/static/emoji "$@"
          '';

          dev = pkgs.writeShellScriptBin "dev" ''
            set -euo pipefail
            [ -d celebratetoday/static/emoji/press ] || press-emoji
            build-css --minify
            exec uv run ct serve --reload --debug "$@"
          '';

          invoke = pkgs.writeShellScriptBin "invoke" ''
            set -euo pipefail
            exec uv run invoke "$@"
          '';
        in
        {
          default = pkgs.mkShell {
            packages = [
              python
              pkgs.uv
              pkgs.tailwindcss_4
              pkgs.sqlite
              pkgs.librsvg # rsvg-convert, for scripts/draw_events.py
              pkgs.ruff
              build-css
              press-emoji
              pkgs.ty
              pkgs.cf # Cloudflare CLI (cf), for dashboard changes via CLI
              dev
              invoke
            ];

            env = {
              # Always use the nix-provided interpreter; never let uv download its own.
              UV_PYTHON = "${python}/bin/python";
              UV_PYTHON_DOWNLOADS = "never";
              # manylinux wheels (cryptography) link these; hosts without
              # nix-ld (dev@stork) can't load them otherwise.
              LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib pkgs.zlib ];
            };

            shellHook = ''
              export CT_DATA_DIR="''${CT_DATA_DIR:-$PWD/data}"
              if [ -f .env ]; then set -a; . ./.env; set +a; fi
              uv sync --quiet
              echo "celebratetoday.app dev shell"
              echo "  dev                 build css + run server with reload"
              echo "  build-css --watch   rebuild tailwind on template changes"
              echo "  press-emoji         print the emoji press photos (about a minute)"
              echo "  uv run ct --help     admin CLI"
            '';
          };
        }
      );
    };
}
