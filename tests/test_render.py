import pytest

from aiusage import settings as cfg
from aiusage.tray import render as R


def test_styles_match_settings():
    assert tuple(R.STYLES) == tuple(R._DRAW) == cfg.ICON_STYLES
    assert cfg.DEFAULTS["icon_style"] == R.DEFAULT_STYLE


@pytest.mark.parametrize("style", R.STYLES)
@pytest.mark.parametrize("s,w", [(100, 100), (0, 0), (72, None), (None, 41), (50.4, 3), (-5, 120)])
def test_every_style_draws(style, s, w):
    for used in (True, False):
        img = R.render_icon(s, w, provider="claude", style=style, show_used=used)
        assert img.size == (64, 64) and img.getbbox()


@pytest.mark.parametrize("style", R.STYLES)
def test_providers_and_alerts_look_different(style):
    def draw(p, s, w=90):
        return R.render_icon(s, w, provider=p, style=style).tobytes()
    assert len({draw(p, 80) for p in R.BRAND}) == len(R.BRAND) == 4
    # 目前用量一樣，但每週快用完：顏色要變
    assert draw("claude", 80, 90) != draw("claude", 80, 5)


def test_stale_is_faded():
    a = R.render_icon(50, 50, provider="codex").getchannel("A").getextrema()[1]
    b = R.render_icon(50, 50, provider="codex", stale=True).getchannel("A").getextrema()[1]
    assert b < a


def test_unknown_style_in_settings_falls_back():
    assert cfg.normalize({"icon_style": "nope"})["icon_style"] == "bars"
    assert cfg.normalize({"icon_style": "ring"})["icon_style"] == "ring"
