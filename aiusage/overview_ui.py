"""總覽視窗：一次看到所有平台的用量、重設時間，以及照目前速度會不會太快用完；另有「紀錄」畫面看每天用多少。

- 點任一圖示打開。資料來自各圖示寫的 status-<key>.json 和 history-<key>.json，這個視窗自己不查用量。
- 點到別的視窗就自動關閉；按「釘選」則留在最上層。Esc 關閉（在紀錄畫面是返回）。
- 進度條是一把刻度尺：亮的是已用的部分，淡色是照目前速度到重設時會再用到的，白線是這段時間過了多少。
"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont

from . import history, overview, status_store
from . import settings as cfg
from . import theme as th
from .theme import BG, DIM, EDGE, FAINT, FG, LINE, PANEL, RAISED
from .tray import winutil
from .tray.render import BRAND

TITLE = "AI 用量總覽（已用 %）"
WIDTH = 384
PAD = 16
TICKS = 44                  # 進度條的刻度數
MAX_HEIGHT = 0.7            # 整個視窗最多佔螢幕（扣掉工作列）的幾成，超過就用滾輪捲
CHART_H = 38
STALE_TIP = "這次沒讀到，灰色的是上次的數字"
# 進度條用各家的代表色；快用完的警告只用文字顏色表示，兩者不混用
LEVEL_TEXT = {"ok": FG, "warn": th.WARN, "crit": th.CRIT}
TRACK = "#2b333d"                                   # 還沒用到的刻度
STALE_BAR, STALE_X = "#6b747e", "#ff4d4d"           # 舊資料：刻度變灰、標題前畫紅色 ✕
GROW_STEPS = 8                                      # 打開時刻度從左邊長出來的畫格數
REFRESH_WAIT = 25                                   # 按「立即更新」後最多顯示幾秒「更新中…」


class OverviewWindow(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.withdraw()
        self.title(TITLE)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.look = look = th.Look(self)
        th.set_icon(self)
        self.px = look.px
        self.m_text = tkfont.Font(self, font=look.text)            # 量文字寬度用
        self.m_small = tkfont.Font(self, font=look.small)
        self.m_num = tkfont.Font(self, font=look.num)
        self.pinned = False
        self.view = "now"                                # now：目前用量；history：紀錄
        self._had_focus = False
        self._opened = time.time()
        self._seen: tuple = ()
        self._mine: list = []
        self._scrollable = False
        self._tips: list[tuple[int, int, int, int, str, str]] = []   # 每一塊的 (左, 上, 右, 下, 說明, 代表色)
        self._tip_at = -1
        self._mouse = (-1, -1)
        self._grow = 0.0                                 # 刻度長到幾成（打開時的動畫）
        self._grow_job = None
        self._refresh_at = 0.0

        bar = tk.Frame(self, bg=BG)
        bar.pack(side="bottom", fill="x", padx=self.px(PAD - 2), pady=self.px(10))
        self.btn_refresh = th.button(bar, look, "立即更新", self.refresh)
        self.btn_refresh.pack(side="left")
        th.button(bar, look, "設定", self.open_settings).pack(side="left", padx=self.px(6))
        self.btn_view = th.button(bar, look, "紀錄", self.toggle_view)
        self.btn_view.pack(side="left")
        self.btn_pin = th.button(bar, look, "釘選", self.toggle_pin)
        self.btn_pin.pack(side="right")
        self.lbl_scroll = tk.Label(bar, bg=BG, fg=FAINT, font=look.small)
        self.lbl_scroll.pack(side="right", padx=self.px(6))
        tk.Frame(self, bg=LINE, height=1).pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, width=self.px(WIDTH))
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<Motion>", lambda e: self._hover(e.x, e.y))
        self.canvas.bind("<Leave>", lambda _e: self._hover(-1, -1))
        self.bind_all("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        self.bind("<Escape>", lambda _e: self.toggle_view() if self.view == "history" else self.destroy())
        self.render()
        self._style_titlebar()
        self.deiconify()
        self.lift()
        self.focus_force()
        winutil.bring_to_front(TITLE)
        self._animate()
        self.after(1000, self._tick)
        self.after(200, self._watch_focus)

    # ── 畫面 ───────────────────────────────────────────────
    def _text(self, x, y, s, f, color, anchor="nw", width=0) -> int:
        """畫字並回傳下緣的 y。"""
        i = self.canvas.create_text(x, y, text=s, font=f, fill=color, anchor=anchor, width=width)
        return self.canvas.bbox(i)[3]

    def _rect(self, x0, y0, x1, y1, color, **kw) -> int:
        return self.canvas.create_rectangle(x0, y0, x1, y1, fill=color, width=0, **kw)

    def render(self) -> None:
        c = self.canvas
        top = c.canvasy(0)
        c.delete("all")
        self._tips, self._tip_at = [], -1
        y = self._draw_history() if self.view == "history" else self._draw_now()
        self._fit(y, top)
        if self._grow >= 1:
            self._show_tip(*self._mouse)                     # 重畫後，滑鼠停著的那一行說明要留著

    def _hover(self, x: int, y: int) -> None:
        self._mouse = (x, y)
        self._show_tip(x, y)

    def _header(self, y: int, title: str, brand: str, stale: bool = False) -> tuple[int, int]:
        """分隔線＋代表色短標＋標題，回傳（標題右緣, 標題下緣）。"""
        c, x0, x1 = self.canvas, self.px(PAD), self.px(WIDTH - PAD)
        t = max(1, self.px(1))
        self._rect(x0, y, x1, y + t, LINE)
        self._rect(x0, y, x0 + self.px(26), y + self.px(3), STALE_BAR if stale else brand)
        y += self.px(9)
        head = c.create_text(x0 + self.px(18 if stale else 0), y, text=title, font=self.look.head,
                             fill=DIM if stale else FG, anchor="nw")
        _l, _t, right, bottom = c.bbox(head)
        if stale:
            a, m = self.px(10), (y + bottom) // 2                      # ✕ 的邊長與垂直中心
            for y0, y1 in ((m - a // 2, m + a // 2), (m + a // 2, m - a // 2)):
                c.create_line(x0 + 1, y0, x0 + 1 + a, y1, fill=STALE_X, width=self.px(2.6), capstyle="round")
        return right, bottom

    def _draw_now(self) -> int:
        x0, x1, y = self.px(PAD), self.px(WIDTH - PAD), self.px(12)
        sections = overview.build(cfg.load())
        if not sections:
            return self._text(x0, y, "沒有開啟任何圖示，請到「設定」的「顯示」分頁勾選。", self.look.text, DIM,
                              width=x1 - x0) + self.px(12)
        label_w = max([self.m_text.measure("5 小時")] +
                      [self.m_text.measure(r.label) for s in sections for r in s.rows if len(r.label) <= 9])
        for sec in sections:
            y_head = y
            brand = BRAND.get(sec.provider, DIM)
            right, bottom = self._header(y, sec.title, brand, sec.stale)
            base = bottom - self.px(1)
            if sec.plan:
                self._text(right + self.px(7), base, sec.plan, self.look.small, FAINT if sec.stale else DIM, "sw")
            if sec.right:
                self._text(x1, base, sec.right, self.look.small, DIM, "se")
            y = bottom + self.px(4)
            if sec.stale and sec.rows:
                self._tips.append((0, y_head, self.px(WIDTH), y, STALE_TIP, STALE_X))
            wide = max([label_w] + [self.m_text.measure(r.label) for r in sec.rows])
            for r in sec.rows:
                y = self._draw_row(r, STALE_BAR if sec.stale else brand, x0, x1, y, sec.stale, wide)
            for s in sec.notes + ([sec.problem] if sec.problem else []):
                y = self._text(x0, y, s, self.look.small, DIM, width=x1 - x0) + self.px(3)
            y += self.px(9)
        return y

    def _draw_row(self, r: overview.Row, color: str, x0: int, x1: int, y: int, stale: bool, label_w: int) -> int:
        """一行：名稱、刻度尺、已用 %、多久後重設。會提早用完時下面多一行紅字。"""
        top, h = y, self.m_text.metrics("linespace") + self.px(2)
        mid = y + h // 2
        bx0 = x0 + label_w + self.px(12)
        left_w = self.m_small.measure("30天23時")
        bx1 = x1 - left_w - self.m_num.measure("99.9%") - self.px(18)
        self._text(x0, mid, r.label, self.look.text, DIM if stale else FG, "w")
        self._text(x1, mid, r.left, self.look.small, DIM, "e")
        self._text(x1 - left_w - self.px(8), mid, f"{r.used:g}%", self.look.num, DIM if stale else LEVEL_TEXT[r.level], "e")
        self._draw_ticks(r, color, bx0, bx1, mid)
        y += h + self.px(1)
        if r.pace_warn:
            y = self._text(bx0, y - self.px(1), "▲ " + r.pace, self.look.small, th.CRIT, width=x1 - bx0) + self.px(4)
        self._tips.append((0, top, self.px(WIDTH), y, overview.row_tip(r), color))
        return y

    def _draw_ticks(self, r: overview.Row, color: str, x0: int, x1: int, mid: int) -> None:
        """刻度尺。刻度寬度固定是整數像素，每一格才會一樣粗。"""
        pitch = max(3, min(self.px(4), (x1 - x0) // 24))
        n = min(TICKS, (x1 - x0) // pitch)
        w, half = max(1, round(pitch * 0.55)), self.px(5)
        used = n * min(100.0, r.used) / 100 * self._grow
        ghost = n * min(100.0, r.projected or 0) / 100 * self._grow
        dim = th.mix(BG, color, 0.38)
        for i in range(n):
            x = x0 + i * pitch
            if used >= i + 1:
                fill = color
            elif used > i:                                     # 沒滿一格：亮度依比例，有用就至少看得到
                fill = th.mix(TRACK, color, 0.35 + 0.65 * (used - i))
            else:
                fill = dim if ghost >= i + 0.5 else TRACK
            self._rect(x, mid - half, x + w, mid + half, fill)
        if r.marker is not None:                               # 白線＝這段週期現在過了多少時間
            m, t = x0 + round((n * pitch - (pitch - w)) * r.marker), max(1, self.px(1))
            self._rect(m - t - 1, mid - half - self.px(3), m + t + 1, mid + half + self.px(3), BG)
            self._rect(m - t // 2, mid - half - self.px(3), m - t // 2 + max(2, self.px(1.6)), mid + half + self.px(3), "#ffffff")

    def _draw_history(self) -> int:
        x0, x1, y = self.px(PAD), self.px(WIDTH - PAD), self.px(12)
        blocks = history.build(cfg.load())
        for b in blocks:
            brand = BRAND.get(b.provider, DIM)
            _right, bottom = self._header(y, b.title, brand)
            self._text(x1, bottom - self.px(1), b.headline, self.look.small, FG, "se")
            y = self._draw_chart(b, brand, x0, x1, bottom + self.px(8)) + self.px(10)
        note = ("一根是一天，用掉每週（或每月）額度的百分比。紀錄只存在這台電腦，保留一年。" if blocks else
                "沒有開啟任何圖示，請到「設定」的「顯示」分頁勾選。")
        self._rect(x0, y, x1, y + max(1, self.px(1)), LINE)
        return self._text(x0, y + self.px(8), note, self.look.small, DIM, width=x1 - x0) + self.px(10)

    def _draw_chart(self, b: history.Block, brand: str, x0: int, x1: int, y: int) -> int:
        n = len(b.days)
        pitch = (x1 - x0) / n
        w, h, base = max(3, round(pitch * 0.58)), self.px(CHART_H), y + self.px(CHART_H)
        peak = max((v for _d, v in b.days if v), default=0.0)
        for i, (d, v) in enumerate(b.days):
            x = x0 + round(i * pitch + (pitch - w) / 2)
            if v:
                bar = max(self.px(2), round(h * v / peak * self._grow))
                self._rect(x, base - bar, x + w, base, brand if i == n - 1 else th.mix(BG, brand, 0.72))
            else:                                              # 沒用是一小段刻度，沒有紀錄是更暗的
                self._rect(x, base - self.px(2), x + w, base, TRACK if v is None else FAINT)
            self._tips.append((x0 + round(i * pitch), y - self.px(4), x0 + round((i + 1) * pitch), base + self.px(6),
                               history.day_tip(d, v, b.unit), brand))
        y = base + self.px(4)
        self._text(x0, y, f"{b.days[0][0]:%m/%d}", self.look.num_small, FAINT)
        old = any(v is not None for _d, v in b.days[:-1])
        mid = "單日最高 " + history.fmt_pct(peak) if peak else "最近沒有用量" if old else "從今天開始記錄"
        self._text((x0 + x1) // 2, y, mid, self.look.small, DIM, "n")
        return self._text(x1, y, "今天", self.look.small, DIM, "ne")

    def _show_tip(self, wx: int, wy: int) -> None:
        """滑鼠所在位置的說明，畫在畫布上（另開小視窗會讓總覽失去焦點而關閉）。"""
        c = self.canvas
        y = c.canvasy(wy) if wy >= 0 else -1
        i = next((n for n, (a0, a, b0, b, _t, _c) in enumerate(self._tips) if a0 <= wx < b0 and a <= y < b), -1)
        if i == self._tip_at:
            return
        self._tip_at = i
        c.delete("tip")
        if i < 0:
            return
        l, a, r, b, tip, color = self._tips[i]
        c.tag_lower(self._rect(l, a, r, b, PANEL, tags="tip"))              # 滑過的那一行底色變亮
        pad = self.px(9)
        t = c.create_text(self.px(28), b + pad, text=tip, font=self.look.small, fill=FG, anchor="nw",
                          width=self.px(WIDTH - 56), tags="tip")
        x0, y0, x1, y1 = c.bbox(t)
        if self.view == "history":                           # 紀錄畫面：說明跟著那一根
            want = max(self.px(PAD), min((l + r) // 2 - (x1 - x0) // 2, self.px(WIDTH - PAD) - (x1 - x0)))
            c.move(t, want - x0, 0)
        if y1 + pad > c.canvasy(0) + c.winfo_height():       # 下面放不下就放到上面
            c.move(t, 0, max(c.canvasy(0) + pad, a - pad - (y1 - y0)) - y0)
        x0, y0, x1, y1 = c.bbox(t)
        box = c.create_rectangle(x0 - pad, y0 - pad // 2, x1 + pad, y1 + pad // 2, fill=RAISED, outline=EDGE, tags="tip")
        mark = self._rect(x0 - pad, y0 - pad // 2, x0 - pad + self.px(3), y1 + pad // 2 + 1, color, tags="tip")
        c.tag_raise(t)
        c.tag_lower(mark, t)
        c.tag_lower(box, mark)

    def _animate(self) -> None:
        """打開或切換畫面時，刻度從 0 長到現在的位置（約 0.2 秒）。"""
        if self._grow_job:
            self.after_cancel(self._grow_job)
        self._grow_job = None
        step = round(self._grow * GROW_STEPS) + 1
        if step > GROW_STEPS:
            return
        self._grow = step / GROW_STEPS
        self.render()
        self._grow_job = self.after(24, self._animate)

    def _fit(self, height: int, top: float) -> None:
        """高度跟著內容，超過螢幕就用滾輪捲；位置貼著工作區右下角（拖動過就只確保不超出下緣）。"""
        l, t, r, b = th.work_area(self)
        self.update_idletasks()
        old_h = self.winfo_height()
        bar_h = self.winfo_reqheight() - self.canvas.winfo_reqheight()
        title_h = self.px(34)
        view = min(height, int((b - t) * MAX_HEIGHT) - bar_h - title_h)
        self.canvas.configure(height=view, scrollregion=(0, 0, self.px(WIDTH), height))
        self.canvas.yview_moveto(top / height if height > view else 0)
        self._scrollable = height > view
        self.lbl_scroll.configure(text="↕ 滾輪捲動" if self._scrollable else "")
        self.update_idletasks()
        low = b - self.winfo_reqheight() - title_h - self.px(8)
        x, y = r - self.px(WIDTH) - self.px(16), low
        if self._mine and [self.winfo_x(), self.winfo_y()] != self._mine:       # 使用者自己移動過
            x, y = self.winfo_x(), self.winfo_y()
            if y <= max(t, low) or y + old_h > b:      # 沒超出，或本來就放在工作列下面那個螢幕
                return
            self.geometry(f"+{x}+{max(t, low)}")
            return
        self.geometry(f"+{x}+{max(t, y)}")
        self.update_idletasks()
        self._mine = [self.winfo_x(), self.winfo_y()] if self.winfo_viewable() else []

    def _scroll(self, step: int) -> None:
        if self._scrollable:
            self._show_tip(-1, -1)
            self.canvas.yview_scroll(step, "units")

    def _style_titlebar(self) -> None:
        """跟內容同色、只有關閉鈕的細標題列（只在 Windows）。"""
        if winutil.is_windows():
            try:
                self.attributes("-toolwindow", True)
            except tk.TclError:
                pass
            th.dark_titlebar(self)

    # ── 定時檢查 ───────────────────────────────────────────
    def _tick(self) -> None:
        """每秒看一次檔案有沒有變；另外每分鐘重畫一次，讓倒數時間跟著走。"""
        if cfg.request_time("quit") > self._opened:
            self.destroy()
            return
        self.after(1000, self._tick)             # 先排下一次：這次出錯也不會從此不再更新
        s = cfg.load()
        times = tuple(cfg.mtime(status_store.status_path(k)) for k in cfg.icon_keys(s))
        if self._refresh_at and (time.time() - self._refresh_at > REFRESH_WAIT
                                 or all(t >= self._refresh_at for t in times)):
            self._refresh_at = 0.0
            self.btn_refresh.configure(text="立即更新", state="normal")
        seen = (times, cfg.mtime(cfg.settings_path()), int(time.time() // 60))
        if seen != self._seen:
            self._seen = seen
            self.render()

    def _watch_focus(self) -> None:
        """點到別的地方就關掉；從沒拿到過焦點的話不關，免得一開就消失。"""
        if winutil.is_windows():
            import ctypes
            mine = ctypes.windll.user32.GetForegroundWindow() == th.hwnd(self)
            if mine:
                self._had_focus = True
            elif self._had_focus and not self.pinned:
                self.destroy()
                return
        self.after(200, self._watch_focus)

    # ── 按鈕 ───────────────────────────────────────────────
    def refresh(self) -> None:
        cfg.request("refresh")
        self._refresh_at = time.time() - 1       # 檔案時間可能比時鐘粗，留一點餘裕
        self.btn_refresh.configure(text="更新中…", state="disabled")

    def open_settings(self) -> None:
        from .launcher import spawn
        winutil.allow_foreground()
        spawn("settings")

    def toggle_view(self) -> None:
        self.view = "now" if self.view == "history" else "history"
        self.btn_view.configure(text="返回" if self.view == "history" else "紀錄")
        self.canvas.yview_moveto(0)
        self._grow = 0.0
        self._tip_at = -1
        self._animate()

    def toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self.attributes("-topmost", self.pinned)
        self.btn_pin.configure(text="取消釘選" if self.pinned else "釘選")


def main() -> int:
    if not winutil.single_instance("overview"):
        winutil.bring_to_front(TITLE)
        return 0
    winutil.set_dpi_aware()
    OverviewWindow().mainloop()
    return 0
