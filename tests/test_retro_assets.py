"""Retro TV mode ships a font under the OFL: the licence must travel with it, and the docs must show it."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "frontend" / "src" / "fonts"


def test_font_ships_with_its_licence():
    assert (FONTS / "vt323-latin-400-normal.woff2").stat().st_size > 1000
    licence = (FONTS / "VT323-OFL.txt").read_text()
    assert "SIL OPEN FONT LICENSE Version 1.1" in licence and "VT323 Project Authors" in licence


def test_readme_credits_font_and_shows_screenshot():
    readme = (ROOT / "README.md").read_text()
    assert "docs/images/retro.png" in readme and (ROOT / "docs/images/retro.png").is_file()
    assert "VT323" in readme
