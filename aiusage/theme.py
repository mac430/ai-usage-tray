"""總覽和設定共用的外觀：顏色、字體、深色標題列、按鈕。

畫面上只有各家的代表色是彩色，其餘都是帶一點藍的灰階；數字用 Windows 內建的 Bahnschrift（DIN，儀表板字體）。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

from .tray import winutil

BG, PANEL, RAISED = "#12161b", "#191f26", "#242b34"        # 底、卡片與滑過的那一行、按鈕
LINE, EDGE = "#262d36", "#3a4450"                          # 分隔線、外框
FG, DIM, FAINT = "#e8ecf0", "#96a1ad", "#5c6875"           # 主要文字、次要文字、裝飾
WARN, CRIT = "#f2be40", "#ff7070"
GOOD = "#5cc79a"

_CJK = ("Microsoft JhengHei UI", "Noto Sans CJK TC", "Noto Sans CJK JP")
_NUM = ("Bahnschrift", "Segoe UI Semibold")


def mix(a: str, b: str, t: float) -> str:
    """a 和 b 之間的顏色；t=0 是 a，t=1 是 b。"""
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - t) + int(b[i:i + 2], 16) * t):02x}" for i in (1, 3, 5))


class Look:
    """這個視窗的縮放比例與字體。"""

    def __init__(self, root: tk.Misc) -> None:
        self.z = max(1.0, root.winfo_fpixels("1i") / 96)
        have = set(tkfont.families(root))
        ui = next((f for f in _CJK if f in have), "TkDefaultFont")
        num = next((f for f in _NUM if f in have), ui)
        self.title = (ui, 14, "bold")
        self.head = (ui, 11, "bold")
        self.text = (ui, 10)
        self.small = (ui, 9)
        self.num = (num, 11)
        self.num_small = (num, 9)

    def px(self, v: float) -> int:
        return round(v * self.z)


def button(parent: tk.Misc, look: Look, text: str, cmd, *, bg: str = RAISED, fg: str = FG, font=None) -> tk.Button:
    """扁平按鈕：滑過變亮，可以用 Tab 選到。"""
    over = mix(bg, "#ffffff", 0.10)
    b = tk.Button(parent, text=text, command=cmd, font=font or look.small, bg=bg, fg=fg, activebackground=over,
                  activeforeground=fg, disabledforeground=FAINT, relief="flat", bd=0, padx=look.px(11), pady=look.px(4),
                  cursor="hand2", highlightthickness=1, highlightbackground=parent["bg"], highlightcolor=DIM)
    b.bind("<Enter>", lambda _e: b["state"] != "disabled" and b.configure(bg=over))
    b.bind("<Leave>", lambda _e: b.configure(bg=bg))
    return b


def set_icon(root: tk.Tk) -> None:
    from .tray.render import app_icon
    from .widgets import photo
    root._icons = [photo(root, app_icon(s)) for s in (32, 16)]       # type: ignore[attr-defined]  # 不留參考會被回收
    root.iconphoto(True, *root._icons)                                # type: ignore[attr-defined]


def hwnd(win: tk.Misc) -> int:
    import ctypes
    return ctypes.windll.user32.GetAncestor(win.winfo_id(), 2)       # GA_ROOT


def dark_titlebar(win: tk.Misc) -> None:
    """標題列用跟內容一樣的底色（Windows 11）；Windows 10 只能換成系統的深色。"""
    if not winutil.is_windows():
        return
    try:
        import ctypes
        win.update_idletasks()
        h, dwm = hwnd(win), ctypes.windll.dwmapi
        r, g, b = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
        for attr, value in ((20, 1), (35, b << 16 | g << 8 | r)):    # 深色模式、標題列顏色（0x00BBGGRR）
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(h, attr, ctypes.byref(v), 4)
    except Exception:  # noqa: BLE001
        pass


def work_area(root: tk.Misc) -> tuple[int, int, int, int]:
    """主螢幕扣掉工作列之後的範圍（左、上、右、下）。"""
    if winutil.is_windows():
        import ctypes
        from ctypes import wintypes
        rc = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):    # SPI_GETWORKAREA
            return rc.left, rc.top, rc.right, rc.bottom
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
