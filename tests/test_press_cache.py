"""The print cache of scripts/press_art.py and press_emoji.py (kept between image builds)."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import press_art  # noqa: E402
import press_emoji  # noqa: E402
from PIL import Image  # noqa: E402


def test_a_cached_drawing_is_not_printed_again(tmp_path, monkeypatch):
    drawn = []

    def art(svg):
        drawn.append(svg.stem)
        return Image.new("RGBA", (544, 544), (200, 30, 30, 255))

    monkeypatch.setattr(press_art, "art", art)
    svg, cache = tmp_path / "animals" / "cat.svg", tmp_path / "cache"
    svg.parent.mkdir()
    svg.write_text("<svg/>")
    cache.mkdir()
    one, two, three = (tmp_path / name for name in ("one", "two", "three"))  # fresh builds
    assert press_art.print_one(svg, one, cache, "aa") is True
    assert press_art.print_one(svg, two, cache, "aa") is False
    assert drawn == ["cat"]
    for kind in ("press", "flat"):
        name = f"{kind}/animals/cat.webp"
        assert (one / name).read_bytes() == (two / name).read_bytes()
    assert press_art.print_one(svg, three, cache, "bb") is True  # changed, so another key
    press_emoji.cache_prune(cache, {"bb"})
    assert sorted(p.name for p in cache.iterdir()) == ["bb.flat.webp", "bb.press.webp"]


def test_keys_follow_the_artwork_and_the_recipe():
    assert press_emoji.recipe("rsvg 1") == press_emoji.recipe("rsvg 1")
    assert press_emoji.recipe("rsvg 1") != press_emoji.recipe("rsvg 2")
    assert press_emoji.digest("ab", "c") != press_emoji.digest("a", "bc")
