"""Regenerate the emoji allow-list and the picker's name table.

    uv run python scripts/gen_emoji.py [--emoji-test path/to/emoji-test.txt]

Inputs:
  seed/pebbleos-emoji_test.c   copy of PebbleOS src/fw/apps/demo/emoji_test/emoji_test.c,
                               whose `s_ranges[]` is the firmware's own list of
                               drawable codepoints (1,393 as of v4.33.0).
  emoji-test.txt               Unicode's names file (downloaded unless --emoji-test
                               is given), https://unicode.org/Public/emoji/latest/emoji-test.txt

Outputs (committed):
  celebratetoday/emoji_allowlist.json   [["2192","2192"], ...] hex ranges
  celebratetoday/static/emoji.json      [[char, name, group], ...] for the picker
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RANGES_SRC = ROOT / "seed" / "pebbleos-emoji_test.c"
ALLOWLIST_OUT = ROOT / "celebratetoday" / "emoji_allowlist.json"
NAMES_OUT = ROOT / "celebratetoday" / "static" / "emoji.json"
EMOJI_TEST_URL = "https://unicode.org/Public/emoji/latest/emoji-test.txt"


def read_ranges() -> list[tuple[int, int]]:
    text = RANGES_SRC.read_text()
    start = text.index("s_ranges[] = {")
    end = text.index("};", start)
    pairs = re.findall(r"\{0x([0-9A-Fa-f]+), 0x([0-9A-Fa-f]+)\}", text[start:end])
    return [(int(a, 16), int(b, 16)) for a, b in pairs]


def read_names(path: Path | None) -> list[tuple[str, str, str]]:
    if path:
        lines = path.read_text(encoding="utf-8").splitlines()
    else:
        with urllib.request.urlopen(EMOJI_TEST_URL, timeout=60) as resp:  # noqa: S310
            lines = resp.read().decode("utf-8").splitlines()
    out: list[tuple[str, str, str]] = []
    group = ""
    seen: set[int] = set()
    for line in lines:
        if line.startswith("# group:"):
            group = line.split(":", 1)[1].strip()
            continue
        if not line or line.startswith("#"):
            continue
        # "1F600 ; fully-qualified # 😀 E1.0 grinning face"
        seq, rest = line.split(";", 1)
        codes = [int(c, 16) for c in seq.split()]
        codes = [c for c in codes if c not in (0xFE0E, 0xFE0F)]
        if len(codes) != 1 or codes[0] in seen:
            continue
        name = rest.split("#", 1)[1].split(" ", 3)[3].strip() if "#" in rest else ""
        out.append((chr(codes[0]), name, group))
        seen.add(codes[0])
    return out


def main(argv: list[str]) -> None:
    emoji_test = Path(argv[argv.index("--emoji-test") + 1]) if "--emoji-test" in argv else None
    ranges = read_ranges()
    allowed = {cp for lo, hi in ranges for cp in range(lo, hi + 1)}
    ALLOWLIST_OUT.write_text(json.dumps([[f"{lo:04X}", f"{hi:04X}"] for lo, hi in ranges]) + "\n")
    names = [(c, n, g) for c, n, g in read_names(emoji_test) if ord(c) in allowed]
    # Regional indicators are allowed by the firmware but draw as one generic flag;
    # keep them out of the picker (emoji.normalize rejects them too).
    names = [t for t in names if not 0x1F1E6 <= ord(t[0]) <= 0x1F1FF]
    NAMES_OUT.write_text(json.dumps(names, ensure_ascii=False, separators=(",", ":")) + "\n")
    named = {ord(c) for c, _, _ in names}
    print(f"{len(ranges)} ranges, {len(allowed)} codepoints allowed, {len(names)} named")
    unnamed = sorted(allowed - named - set(range(0x1F1E6, 0x1F200)))
    print(f"{len(unnamed)} allowed codepoints without a Unicode emoji name (fine, text symbols)")


if __name__ == "__main__":
    main(sys.argv[1:])
