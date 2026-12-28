"""產生托盤圖示。先用 4 倍大小畫再縮成 64x64，邊緣才平滑（Windows 會再自動縮小）。

顏色是各家的代表色；快用完時數字（色塊樣式是底色）變黃、變紅。
每種樣式都有深色描邊或底板，透明工作列後面不管是亮是暗都看得清楚，所以不必分深淺主題。
"""
from __future__ import annotations

import os
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

from .logic import LEVEL_CRIT, LEVEL_OK, LEVEL_WARN, level

SIZE = 64
K = 4                       # 放大倍率
N = SIZE * K

BRAND = {"claude": "#d97757", "gemini": "#4c8df6", "codex": "#10a37f", "antigravity": "#a56ef5"}
STYLES = {                  # 設定值 → 設定頁上的名稱
    "bars": "數字＋進度條", "number": "純數字", "plate": "色塊",
    "ring": "圓環", "battery": "電池", "double": "雙數字",
}
DEFAULT_STYLE = "bars"

WHITE, GREY, INK = "#ffffff", "#bebec8", "#12131a"
ALERT = {LEVEL_WARN: "#f2be40", LEVEL_CRIT: "#ff6060"}
PLATE_ALERT = {LEVEL_WARN: "#a86f00", LEVEL_CRIT: "#c82828"}      # 白字的底色，要比 ALERT 深

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def _font(size: int) -> ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if os.path.isfile(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _dim(color: str) -> str:
    """代表色的暗色版，畫「還沒用到」的部分。"""
    return "#" + "".join(f"{int(color[i:i + 2], 16) // 3 + 12:02x}" for i in (1, 3, 5))


class _Canvas:
    """座標都用 64x64 計算，實際畫在放大的圖上。"""

    def __init__(self) -> None:
        self.img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def text(self, s: str, x: float, y: float, w: float, h: float, color: str, outline: int = 0) -> None:
        """在框內置中，用放得下的最大字體；outline 是深色描邊的寬度。"""
        for size in range(60 * K, 6 * K, -2):
            f = _font(size)
            l, t, r, b = self.d.textbbox((0, 0), s, font=f)
            if r - l <= (w - 2 * outline) * K and b - t <= (h - 2 * outline) * K:
                break
        self.d.text((x * K + (w * K - (r - l)) / 2 - l, y * K + (h * K - (b - t)) / 2 - t), s,
                    font=f, fill=color, stroke_width=outline * K, stroke_fill=INK)

    def box(self, x0: float, y0: float, x1: float, y1: float, radius: float, color: str) -> None:
        self.d.rounded_rectangle([x0 * K, y0 * K, x1 * K - 1, y1 * K - 1], radius * K, fill=color)

    def frame(self, x0: float, y0: float, x1: float, y1: float, radius: float, color: str, width: int) -> None:
        self.d.rounded_rectangle([x0 * K, y0 * K, x1 * K - 1, y1 * K - 1], radius * K, outline=color, width=width * K)

    def finish(self, faded: bool) -> Image.Image:
        img = self.img.resize((SIZE, SIZE), Image.LANCZOS)
        if faded:
            img.putalpha(img.getchannel("A").point(lambda a: a * 6 // 10))
        return img


def _bars(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    c.text(str(vals[0][0]), 0, 0, 64, 40, ALERT.get(alert, WHITE), 3)
    rows = [(41, 11), (53, 11)] if len(vals) > 1 else [(43, 19)]      # 只有一個上限就畫一條粗的
    for (y, h), (v, _lv) in zip(rows, vals):
        c.box(0, y, 64, y + h, 3, INK)
        c.box(2, y + 2, 62, y + h - 2, 1, _dim(brand))
        if v > 0:
            c.box(2, y + 2, 2 + max(3, 60 * v / 100), y + h - 2, 1, brand)


def _number(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    c.text(str(vals[0][0]), 0, 2, 64, 60, ALERT.get(alert, brand), 4)


def _plate(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    c.box(0, 0, 64, 64, 13, brand)
    if alert in PLATE_ALERT:                  # 底色變警告色，外框保留代表色
        c.box(5, 5, 59, 59, 9, PLATE_ALERT[alert])
    c.text(str(vals[0][0]), 6, 8, 52, 48, WHITE)


def _ring(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    v = vals[0][0]
    c.d.ellipse([0, 0, N - 1, N - 1], fill=INK)
    ring = [2 * K, 2 * K, 62 * K, 62 * K]
    c.d.arc(ring, 0, 360, fill=_dim(brand), width=9 * K)
    if v > 0:
        c.d.arc(ring, -90, -90 + 3.6 * v, fill=brand, width=9 * K)
    c.text(str(v), 12, 18, 40, 28, ALERT.get(alert, WHITE))


def _battery(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    v = vals[0][0]
    c.box(57, 23, 64, 41, 3, INK)
    c.box(0, 9, 60, 55, 9, INK)
    c.box(3, 12, 57, 52, 6, _dim(brand))
    if v > 0:
        mask = Image.new("L", (N, N), 0)
        m = ImageDraw.Draw(mask)
        m.rounded_rectangle([3 * K, 12 * K, 57 * K - 1, 52 * K - 1], 6 * K, fill=255)
        m.rectangle([round((3 + 54 * v / 100) * K), 0, N, N], fill=0)
        c.img.paste(Image.new("RGBA", (N, N), brand), (0, 0), mask)
    if alert in ALERT:
        c.frame(1, 10, 59, 54, 8, ALERT[alert], 3)
    c.text(str(v), 5, 15, 50, 34, WHITE, 2)


def _double(c: _Canvas, vals: list, brand: str, alert: str) -> None:
    c.box(0, 0, 64, 64, 10, "#181921")
    c.box(0, 0, 7, 64, 3, brand)
    rows = [(4, 27), (34, 27)] if len(vals) > 1 else [(8, 48)]
    for (y, h), (v, lv), normal in zip(rows, vals, (WHITE, GREY)):
        c.text(str(v), 9, y, 53, h, ALERT.get(lv, normal))


def app_icon(size: int) -> Image.Image:
    """程式自己的圖示：深色底上四根各家代表色的刻度（設定頁左上角同一個圖案）。"""
    c = _Canvas()
    c.box(0, 0, 64, 64, 14, "#12161b")
    for i, (h, color) in enumerate(zip((20, 33, 26, 40), BRAND.values())):
        c.box(10 + i * 12, 52 - h, 18 + i * 12, 52, 2, color)
    return c.img.resize((size, size), Image.LANCZOS)


_DRAW = {"bars": _bars, "number": _number, "plate": _plate, "ring": _ring, "battery": _battery, "double": _double}


def render_icon(
    session_remaining: Optional[float],
    weekly_remaining: Optional[float],
    *, provider: str = "", style: str = DEFAULT_STYLE, stale: bool = False, symbol: str = "", show_used: bool = True,
) -> Image.Image:
    """session_remaining / weekly_remaining 為 0~100 的「剩餘 %」；兩者皆為 None 時畫 symbol（例如 '!'、'?'）。
    只顯示一個數字的樣式顯示目前用量，但每週上限快用完時一樣會變色。"""
    c = _Canvas()
    brand = BRAND.get(provider, "#a0a0a0")
    remaining = [v for v in (session_remaining, weekly_remaining) if v is not None]
    if not remaining:
        c.text(symbol or "?", 4, 4, 56, 56, ALERT[LEVEL_CRIT] if symbol == "!" else brand, 4)
        return c.finish(False)
    vals = [(round(max(0.0, min(100.0, 100 - v if show_used else v))), level(v)) for v in remaining]
    worst = max((lv for _v, lv in vals), key=(LEVEL_OK, LEVEL_WARN, LEVEL_CRIT).index)
    _DRAW.get(style, _bars)(c, vals, brand, worst)
    return c.finish(stale)
