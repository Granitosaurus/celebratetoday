"""Printed emoji images and their text fallback."""

from celebratetoday import emoji


def _printed(tmp_path, monkeypatch, *names):
    (tmp_path / "press").mkdir()
    for name in names:
        (tmp_path / "press" / f"{name}.webp").write_bytes(b"")
    monkeypatch.setattr(emoji, "PRINTED_DIR", tmp_path)
    emoji._printed.cache_clear()


def test_printed_emoji_is_an_image(tmp_path, monkeypatch):
    _printed(tmp_path, monkeypatch, "1F514")
    html = str(emoji.img("🔔", alt="Bell"))
    assert 'src="/static/emoji/press/1F514.webp"' in html
    assert 'alt="Bell"' in html
    emoji._printed.cache_clear()


def test_variation_selector_is_dropped(tmp_path, monkeypatch):
    _printed(tmp_path, monkeypatch, "2747")
    assert emoji.image_url("❇️") == "/static/emoji/press/2747.webp"
    emoji._printed.cache_clear()


def test_unprinted_emoji_falls_back_to_text(tmp_path, monkeypatch):
    _printed(tmp_path, monkeypatch)
    html = str(emoji.img("🔔"))
    assert "<img" not in html and "🔔" in html and 'aria-hidden="true"' in html
    assert "<script>" not in str(emoji.img("<script>"))
    emoji._printed.cache_clear()
