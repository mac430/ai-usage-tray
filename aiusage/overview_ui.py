"""總覽視窗：一次看到所有平台的用量、重設時間，以及照目前速度會不會太快用完。

- 點任一圖示打開。資料來自各圖示寫的 status-<key>.json，這個視窗自己不查用量。
- 點到別的視窗就自動關閉；按「釘選」則留在最上層。Esc 關閉。
"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont

from . import overview, status_store
from . import settings as cfg
from .tray import winutil
from .tray.render import BRAND

TITLE = "AI 用量總覽（已用 %）"
WIDTH = 360
MAX_HEIGHT = 0.7            # 整個視窗最多佔螢幕（扣掉工作列）的幾成，超過就用滾輪捲
STALE_TIP = "這次沒讀到，灰色的是上次的數字"
BG, FG, DIM, TRACK, LINE = "#1f1f1f", "#f2f2f2", "#a8a8a8", "#3d3d3d", "#3a3a3a"
# 進度條與標題前的色塊用各家的代表色；快用完的警告只用文字顏色表示，兩者不混用
LEVEL_TEXT = {"ok": FG, "warn": "#f2be40", "crit": "#ff7070"}
WARN_TEXT = LEVEL_TEXT["crit"]
STALE_BAR, STALE_X = "#6e6e6e", "#ff4d4d"          # 舊資料：進度條變灰、標題前畫紅色 ✕


class OverviewWindow(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.withdraw()
        self.title(TITLE)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.z = max(1.0, self.winfo_fpixels("1i") / 96)        # 螢幕縮放比例
        families = set(tkfont.families(self))
        fam = next((f for f in ("Microsoft JhengHei UI", "Noto Sans CJK TC") if f in families), "TkDefaultFont")
        self.f_head = (fam, 11, "bold")
        self.f_text = (fam, 10)
        self.f_small = (fam, 9)
        self.m_text = tkfont.Font(self, font=self.f_text)          # 量文字寬度用
        self.m_small = tkfont.Font(self, font=self.f_small)
        self.pinned = False
        self._had_focus = False
        self._opened = time.time()
        self._seen: tuple = ()
        self._mine: list = []
        self._tips: list[tuple[int, int, str]] = []      # 每一行的 (上緣, 下緣, 說明)
        self._tip_at = -1

        bar = tk.Frame(self, bg=BG)
        bar.pack(side="bottom", fill="x", padx=self.px(12), pady=self.px(10))
        self._button(bar, "立即更新", self.refresh).pack(side="left")
        self._button(bar, "設定", self.open_settings).pack(side="left", padx=self.px(6))
        self.btn_pin = self._button(bar, "釘選", self.toggle_pin)
        self.btn_pin.pack(side="right")
        self.lbl_scroll = tk.Label(bar, bg=BG, fg=DIM, font=self.f_small)
        self.lbl_scroll.pack(side="left", padx=self.px(4))
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, width=self.px(WIDTH))
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<Motion>", lambda e: self._show_tip(e.y))
        self.canvas.bind("<Leave>", lambda _e: self._show_tip(-1))
        self.bind_all("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        self.bind("<Escape>", lambda _e: self.destroy())
        self.render()
        self._style_titlebar()
        self.deiconify()
        self.lift()
        self.focus_force()
        winutil.bring_to_front(TITLE)
        self.after(1000, self._tick)
        self.after(200, self._watch_focus)

    def px(self, v: float) -> int:
        return round(v * self.z)

    def _button(self, parent, text: str, cmd) -> tk.Button:
        return tk.Button(parent, text=text, command=cmd, font=self.f_small, bg="#333333", fg=FG,
                         activebackground="#474747", activeforeground=FG, relief="flat", bd=0,
                         padx=self.px(10), pady=self.px(4), cursor="hand2")

    # ── 畫面 ───────────────────────────────────────────────
    def render(self) -> None:
        c = self.canvas
        top = c.canvasy(0)
        c.delete("all")
        self._tips, self._tip_at = [], -1
        pad, right, y = self.px(14), self.px(WIDTH - 14), self.px(12)

        def text(x, yy, s, f, color, anchor="nw", width=0) -> int:
            """畫字並回傳下緣的 y。"""
            i = c.create_text(x, yy, text=s, font=f, fill=color, anchor=anchor, width=width)
            return c.bbox(i)[3]

        sections = overview.build(cfg.load())
        if not sections:
            y = text(pad, y, "沒有開啟任何圖示，請到「設定」的「顯示」分頁勾選。", self.f_text, DIM, width=right - pad)
        for n, sec in enumerate(sections):
            if n:
                c.create_line(pad, y, right, y, fill=LINE)
                y += self.px(8)
            y_head = y
            brand = BRAND.get(sec.provider, DIM)
            head = c.create_text(pad + self.px(18 if sec.stale else 11), y, text=sec.title, font=self.f_head,
                                 fill=DIM if sec.stale else FG, anchor="nw")
            bottom = c.bbox(head)[3]
            if sec.stale:
                a, m = self.px(11), (y + bottom) // 2                  # ✕ 的邊長與垂直中心
                for y0, y1 in ((m - a // 2, m + a // 2), (m + a // 2, m - a // 2)):
                    c.create_line(pad, y0, pad + a, y1, fill=STALE_X, width=self.px(3), capstyle="round")
            else:
                c.create_rectangle(pad, y + self.px(2), pad + self.px(4), bottom - self.px(2), fill=brand, width=0)
            if sec.plan:
                text(c.bbox(head)[2] + self.px(6), bottom - self.px(1), sec.plan, self.f_small, DIM, "sw")
            if sec.right:
                text(right, bottom - self.px(1), sec.right, self.f_small, DIM, "se")
            y = bottom + self.px(4)
            if sec.stale and sec.rows:
                self._tips.append((y_head, y, STALE_TIP))
            label_w = max((self.m_text.measure(r.label) for r in sec.rows), default=0)
            for r in sec.rows:
                y = self._draw_row(text, r, STALE_BAR if sec.stale else brand, pad, right, y, sec.stale, label_w)
            for s in sec.notes + ([sec.problem] if sec.problem else []):
                y = text(pad, y, s, self.f_small, DIM, width=right - pad) + self.px(3)
            y += self.px(8)
        self._fit(y, top)

    def _draw_row(self, text, r: overview.Row, color: str, x0: int, x1: int, y: int,
                  stale: bool, label_w: int) -> int:
        """一行：名稱、進度條、已用 %、多久後重設。會提早用完時下面多一行紅字。"""
        c, top = self.canvas, y
        h = self.m_text.metrics("linespace")
        mid = y + h // 2
        bx0 = x0 + max(label_w, self.m_text.measure("5 小時")) + self.px(10)
        left_w = self.m_small.measure("30天23時")
        bx1 = x1 - left_w - self.m_text.measure("99.9%") - self.px(16)
        fg = DIM if stale else FG
        text(x0, mid, r.label, self.f_text, fg, "w")
        text(x1, mid, r.left, self.f_small, DIM, "e")
        text(x1 - left_w - self.px(8), mid, f"{r.used:g}%", self.f_text, DIM if stale else LEVEL_TEXT[r.level], "e")
        half, w = self.px(4), bx1 - bx0
        c.create_rectangle(bx0, mid - half, bx1, mid + half, fill=TRACK, width=0)
        if r.used > 0:
            c.create_rectangle(bx0, mid - half, bx0 + max(self.px(2), round(w * r.used / 100)), mid + half,
                               fill=color, width=0)
        if r.marker is not None:                      # 白線＝這段週期現在過了多少時間
            mx = bx0 + round(w * r.marker)
            c.create_rectangle(mx - self.px(1), mid - half - self.px(2), mx + self.px(1), mid + half + self.px(2),
                               fill="#ffffff", width=0)
        y += h + self.px(3)
        if r.pace_warn:
            y = text(bx0, y - self.px(2), "⚠ " + r.pace, self.f_small, WARN_TEXT, width=x1 - bx0) + self.px(3)
        self._tips.append((top, y, overview.row_tip(r)))
        return y

    def _show_tip(self, wy: int) -> None:
        """滑鼠所在那一行的說明，畫在畫布上（另開小視窗會讓總覽失去焦點而關閉）。"""
        c = self.canvas
        y = c.canvasy(wy) if wy >= 0 else -1
        i = next((n for n, (a, b, _t) in enumerate(self._tips) if a <= y < b), -1)
        if i == self._tip_at:
            return
        self._tip_at = i
        c.delete("tip")
        if i < 0:
            return
        a, b, tip = self._tips[i]
        pad = self.px(8)
        t = c.create_text(self.px(24), b + pad, text=tip, font=self.f_small, fill=FG, anchor="nw",
                          width=self.px(WIDTH - 48), tags="tip")
        x0, y0, x1, y1 = c.bbox(t)
        if y1 + pad > c.canvasy(0) + c.winfo_height():       # 下面放不下就放到那一行上面
            up = max(c.canvasy(0) + pad, a - pad - (y1 - y0))
            c.move(t, 0, up - y0)
            x0, y0, x1, y1 = c.bbox(t)
        box = c.create_rectangle(x0 - pad, y0 - pad // 2, x1 + pad, y1 + pad // 2, fill="#383838", outline="#5a5a5a",
                                 tags="tip")
        c.tag_lower(box, t)

    def _fit(self, height: int, top: float) -> None:
        """高度跟著內容，超過螢幕就用滾輪捲；位置貼著工作區右下角（拖動過就不再移動）。"""
        l, t, r, b = _work_area(self)
        self.update_idletasks()
        bar_h = self.winfo_reqheight() - self.canvas.winfo_reqheight()
        title_h = self.px(34)
        view = min(height, int((b - t) * MAX_HEIGHT) - bar_h - title_h)
        self.canvas.configure(height=view, scrollregion=(0, 0, self.px(WIDTH), height))
        self.canvas.yview_moveto(top / height if height > view else 0)
        self._scrollable = height > view
        self.lbl_scroll.configure(text="↕ 可用滾輪捲動" if self._scrollable else "")
        if self._mine and [self.winfo_x(), self.winfo_y()] != self._mine:
            return                                    # 使用者自己移動過
        self.update_idletasks()
        x = r - self.px(WIDTH) - self.px(16)
        y = b - self.winfo_reqheight() - title_h - self.px(8)
        self.geometry(f"+{x}+{max(t, y)}")
        self.update_idletasks()
        self._mine = [self.winfo_x(), self.winfo_y()] if self.winfo_viewable() else []

    def _scroll(self, step: int) -> None:
        if self._scrollable:
            self._show_tip(-1)
            self.canvas.yview_scroll(step, "units")

    def _style_titlebar(self) -> None:
        """深色、只有關閉鈕的細標題列（只在 Windows）。"""
        if not winutil.is_windows():
            return
        try:
            import ctypes
            self.attributes("-toolwindow", True)
            self.update_idletasks()
            on = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(self._hwnd(), 20, ctypes.byref(on), 4)
        except Exception:  # noqa: BLE001
            pass

    def _hwnd(self) -> int:
        import ctypes
        return ctypes.windll.user32.GetAncestor(self.winfo_id(), 2)       # GA_ROOT

    # ── 定時檢查 ───────────────────────────────────────────
    def _tick(self) -> None:
        """每秒看一次檔案有沒有變；另外每分鐘重畫一次，讓倒數時間跟著走。"""
        if cfg.request_time("quit") > self._opened:
            self.destroy()
            return
        self.after(1000, self._tick)             # 先排下一次：這次出錯也不會從此不再更新
        keys = cfg.icon_keys(cfg.load())
        seen = (tuple(cfg.mtime(status_store.status_path(k)) for k in keys),
                cfg.mtime(cfg.settings_path()), int(time.time() // 60))
        if seen != self._seen:
            self._seen = seen
            self.render()

    def _watch_focus(self) -> None:
        """點到別的地方就關掉；從沒拿到過焦點的話不關，免得一開就消失。"""
        if winutil.is_windows():
            import ctypes
            mine = ctypes.windll.user32.GetForegroundWindow() == self._hwnd()
            if mine:
                self._had_focus = True
            elif self._had_focus and not self.pinned:
                self.destroy()
                return
        self.after(200, self._watch_focus)

    # ── 按鈕 ───────────────────────────────────────────────
    def refresh(self) -> None:
        cfg.request("refresh")

    def open_settings(self) -> None:
        from .launcher import spawn
        winutil.allow_foreground()
        spawn("settings")

    def toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self.attributes("-topmost", self.pinned)
        self.btn_pin.configure(text="取消釘選" if self.pinned else "釘選")


def _work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    """主螢幕扣掉工作列之後的範圍。"""
    if winutil.is_windows():
        import ctypes
        from ctypes import wintypes
        rc = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):    # SPI_GETWORKAREA
            return rc.left, rc.top, rc.right, rc.bottom
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def main() -> int:
    if not winutil.single_instance("overview"):
        winutil.bring_to_front(TITLE)
        return 0
    winutil.set_dpi_aware()
    OverviewWindow().mainloop()
    return 0
