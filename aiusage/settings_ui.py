"""設定頁（tkinter）：帳號登入、圖示顯示、通知、一般設定。舊的設定精靈已併進「帳號」分頁。

左邊選分頁、右邊是內容。改動會馬上存進 settings.json，各圖示 2 秒內套用；打開某個圖示會立刻把它開起來。
第一次使用時自動打開，停在「帳號」分頁。
"""
from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk

from . import __version__
from . import settings as cfg
from . import setup_checks as sc
from . import accounts as acc
from . import history, status_store, updater
from . import theme as th
from . import widgets as wg
from .paths import BASE_DIR
from .theme import BG, DIM, EDGE, FAINT, FG, LINE, PANEL
from .tray import winutil
from .tray.render import BRAND, STYLES, render_icon

WINDOW_TITLE = "AI 用量 設定"
WIDTH, HEIGHT, SIDE = 680, 596, 148
GAP = 24                                  # 內容區左右留白
INNER = WIDTH - SIDE - 2 * GAP            # 內容寬度
PAGES = ("帳號", "顯示", "通知", "一般")


class SettingsWindow(tk.Tk):
    def __init__(self, first_run: bool = False) -> None:
        super().__init__()
        self.withdraw()
        self.title(WINDOW_TITLE)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.look = th.Look(self)
        th.set_icon(self)
        self.px = self.look.px
        self.first_run = first_run
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._login_proc = None
        self._removing: set[str] = set()             # 正在背景刪除登入資料的帳號 id
        self._gemini_status: dict[str, str] = {}     # 帳號 id → 最近一次檢查結果
        self._gemini_sel = acc.DEFAULT_ID            # 「帳號」分頁選到的 Gemini 帳號
        self._loading = True
        self.s = cfg.load()
        if first_run:
            self.s = cfg.save(self.s)          # 之後就不算第一次了
            if winutil.is_windows():
                try:
                    winutil.set_autostart("all", True)
                except OSError:                # 公司電腦可能鎖住；設定頁還是要打得開
                    pass
                winutil.create_desktop_shortcut()
        self._build()
        self._loading = False
        self._place()
        self.after(150, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda e: e.widget.winfo_toplevel() is self and self._on_close())
        self.after(300, self.check_codex)
        self.after(300, self.check_antigravity)
        self.after(300, self.check_claude)
        self._show_gemini_status()

    # ── 視窗與分頁 ─────────────────────────────────────────
    def _build(self) -> None:
        px, look = self.px, self.look
        side = tk.Frame(self, bg=PANEL, width=px(SIDE))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        mark = tk.Canvas(side, bg=PANEL, highlightthickness=0, width=px(SIDE), height=px(66))
        mark.pack()
        for i, (h, brand) in enumerate(zip((9, 15, 12, 18), BRAND.values())):     # 四家的代表色刻度
            x = px(18) + i * px(6)
            mark.create_rectangle(x, px(38) - px(h), x + px(3), px(38), fill=brand, width=0)
        mark.create_text(px(48), px(39), text="AI 用量", font=look.head, fill=FG, anchor="sw")
        self._nav: list[tuple[tk.Frame, tk.Label]] = []
        for i, name in enumerate(PAGES):
            row = tk.Frame(side, bg=PANEL)
            row.pack(fill="x")
            tick = tk.Frame(row, bg=PANEL, width=px(3))
            tick.pack(side="left", fill="y")
            b = tk.Button(row, text=name, font=look.text, bg=PANEL, fg=DIM, anchor="w", relief="flat", bd=0,
                          padx=px(15), pady=px(7), cursor="hand2", activebackground=th.RAISED, activeforeground=FG,
                          highlightthickness=0, command=lambda i=i: self.go(i))
            b.pack(side="left", fill="x", expand=True)
            self._nav.append((tick, b))
        tk.Label(side, text=f"v{__version__}", font=look.num_small, bg=PANEL, fg=FAINT).pack(
            side="bottom", anchor="w", padx=px(18), pady=(0, px(14)))
        tk.Label(side, text="改了就自動儲存", font=look.small, bg=PANEL, fg=DIM).pack(
            side="bottom", anchor="w", padx=px(18), pady=(0, px(2)))

        self.view = tk.Canvas(self, bg=BG, highlightthickness=0, width=px(WIDTH - SIDE), height=px(HEIGHT))
        self.view.pack(side="left", fill="both", expand=True)
        self.thumb = tk.Frame(self.view, bg=EDGE, width=px(3))         # 內容比視窗高時的捲動位置
        self.view.configure(yscrollcommand=self._on_scrolled)
        self.bind_all("<MouseWheel>", self._on_wheel)
        self._pages: list[tuple[int, tk.Frame]] = []
        for name, build in zip(PAGES, (self._tab_accounts, self._tab_display, self._tab_notify, self._tab_general)):
            f = tk.Frame(self.view, bg=BG)
            tk.Label(f, text=name, font=look.title, bg=BG, fg=FG).pack(anchor="w", pady=(px(18), px(2)))
            build(f)
            tk.Frame(f, bg=BG, height=px(16)).pack()
            item = self.view.create_window(px(GAP), 0, window=f, anchor="nw", width=px(INNER), state="hidden")
            f.bind("<Configure>", lambda _e: self._resize_page())
            self._pages.append((item, f))
        self._page = -1
        self.go(3 if not self.first_run and updater.available_version() else 0)     # 有新版本：直接到更新區

    def _place(self) -> None:
        """螢幕不夠高就縮短視窗，內容用滾輪捲。第一次出現時放在螢幕中間。"""
        l, t, r, b = th.work_area(self)
        h = min(self.px(HEIGHT), b - t - self.px(40))
        self.view.configure(height=h)
        self.update_idletasks()
        self.geometry(f"+{l + max(0, (r - l - self.px(WIDTH)) // 2)}+{t + max(0, (b - t - h - self.px(40)) // 2)}")
        th.dark_titlebar(self)
        self.deiconify()
        self.lift()
        self.focus_force()

    def go(self, page: int, provider: int = -1) -> None:
        """切換分頁；provider 有給就順便切到「帳號」裡的那一家。"""
        if page != self._page:
            for i, (item, _f) in enumerate(self._pages):
                self.view.itemconfigure(item, state="normal" if i == page else "hidden")
            for i, (tick, b) in enumerate(self._nav):
                on = i == page
                tick.configure(bg=FG if on else PANEL)
                b.configure(fg=FG if on else DIM, bg=th.RAISED if on else PANEL)
            self._page = page
            self.view.yview_moveto(0)
            self._resize_page()
        if provider >= 0:
            self._pick_provider(provider)

    def _resize_page(self) -> None:
        if self._page >= 0:
            h = self._pages[self._page][1].winfo_reqheight()
            self.view.configure(scrollregion=(0, 0, self.px(WIDTH - SIDE), max(h, int(self.view["height"]))))

    def _on_scrolled(self, a: str, b: str) -> None:
        a, b = float(a), float(b)
        if b - a >= 0.999:
            self.thumb.place_forget()
        else:
            self.thumb.place(relx=1.0, x=-self.px(5), rely=a, relheight=b - a)

    def _on_wheel(self, e) -> None:
        a, b = self.view.yview()
        if b - a < 0.999 and e.widget.winfo_toplevel() is self:
            self.view.yview_scroll(-2 if e.delta > 0 else 2, "units")

    # ── 排版小工具 ─────────────────────────────────────────
    def _section(self, f: tk.Frame, title: str) -> tk.Frame:
        """小標題＋分隔線，回傳放內容的框。"""
        px = self.px
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(px(12), px(4)))
        tk.Label(row, text=title, font=self.look.small, bg=BG, fg=DIM).pack(side="left")
        wg.hairline(row).pack(side="left", fill="x", expand=True, padx=(px(10), 0))
        box = tk.Frame(f, bg=BG)
        box.pack(fill="x")
        return box

    def _para(self, f: tk.Frame, text: str, color: str = DIM, font=None, pady: int = 4) -> tk.Label:
        lb = tk.Label(f, text=text, font=font or self.look.small, bg=f["bg"], fg=color, justify="left", anchor="w",
                      wraplength=self.px(INNER - 4))
        lb.pack(fill="x", pady=self.px(pady))
        return lb

    def _row(self, f: tk.Frame, pady: int = 5) -> tk.Frame:
        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=self.px(pady))
        return row

    def _btn(self, row: tk.Frame, text: str, cmd, main: bool = False) -> tk.Button:
        """main：這一區最主要的動作，用白底。"""
        b = th.button(row, self.look, text, cmd, **({"bg": FG, "fg": BG} if main else {}))
        b.pack(side="left", padx=(0, self.px(8)))
        return b

    def _switch(self, f: tk.Frame, text: str, value: bool, cmd) -> tk.BooleanVar:
        v = tk.BooleanVar(self, value=value)
        w = wg.Switch(f, self.look, text, v, self.px(INNER - 60))
        w.pack(fill="x")
        v.widget = w                                  # type: ignore[attr-defined]
        v.trace_add("write", lambda *_a: cmd(v.get()))
        return v

    # ── 帳號 ───────────────────────────────────────────────
    def _tab_accounts(self, f: tk.Frame) -> None:
        px, look = self.px, self.look
        if self.first_run:
            wg.StatusBox(f, look, "★ 第一次使用：在這裡登入 Claude、Gemini、Codex（Antigravity 不用登入），"
                                  "登入成功的平台會自動出現圖示。", px(INNER - 40)).pack(fill="x", pady=(px(8), 0))
        tabs = tk.Frame(f, bg=BG)
        tabs.pack(fill="x", pady=(px(10), px(6)))
        self._ptabs: list[tuple[tk.Frame, tk.Button, tk.Label]] = []
        self._ppages: list[tk.Frame] = []
        body = tk.Frame(f, bg=BG)
        body.pack(fill="x")
        for i, key in enumerate(cfg.PROVIDER_KEYS):
            tabs.columnconfigure(i, weight=1, uniform="p")
            cell = tk.Frame(tabs, bg=BG)
            cell.grid(row=0, column=i, sticky="ew", padx=(0, 0 if i == 3 else px(6)))
            line = tk.Frame(cell, bg=LINE, height=px(3))
            line.pack(fill="x")
            inner = tk.Frame(cell, bg=BG)
            inner.pack(fill="x")
            dot = tk.Label(inner, text="●", font=look.small, bg=BG, fg=EDGE, cursor="hand2")
            dot.pack(side="left", padx=(px(8), 0))
            b = tk.Button(inner, text=cfg.PROVIDER_NAMES[key], font=look.text, bg=BG, fg=DIM, relief="flat", bd=0,
                          anchor="w", padx=px(4), pady=px(6), cursor="hand2", activebackground=PANEL, activeforeground=FG,
                          highlightthickness=0, command=lambda i=i: self._pick_provider(i))
            b.pack(side="left", fill="x", expand=True)
            dot.bind("<Button-1>", lambda _e, i=i: self._pick_provider(i))
            self._ptabs.append((line, b, dot))
            self._ppages.append(tk.Frame(body, bg=BG))
        k, g, c, a = self._ppages

        self._para(k, "用這台電腦上 Claude Code 的登入資料，網頁版和 App 的用量也算在內。", FG, look.text)
        self._para(k, "還沒登入：裝好 Claude Code，在 PowerShell 執行登入指令，再回來檢查。")
        row = self._row(k)
        self.btn_ccheck = self._btn(row, "檢查 Claude", self.check_claude, True)
        self._btn(row, "複製安裝指令", lambda: self._copy(sc.CLAUDE_INSTALL_CMD, self.claude_var))
        self._btn(row, "複製登入指令", lambda: self._copy(sc.CLAUDE_LOGIN_CMD, self.claude_var))
        self.claude_var = self._status(k, 0)
        self.old_tool = wg.StatusBox(k, look, "⚠ 舊的 Usage Monitor for Claude 還在執行。兩個程式一起查用量，容易被暫時限制，"
                                              "請關掉它，並取消它的開機自動啟動。", px(INNER - 40))
        self.var_crefresh = self._switch(
            k, "登入過期時自動更新（執行 claude update，會順便把 Claude Code 更新到新版）",
            self.s["claude_auto_refresh"], lambda v: self._save(claude_auto_refresh=v))

        self.acc_box = tk.Frame(g, bg=BG)
        self.acc_box.pack(fill="x", pady=(px(2), 0))
        row = self._row(g)
        self._btn(row, "新增帳號", self.gemini_add)
        self._btn(row, "改名", self.gemini_rename)
        self.btn_gremove = self._btn(row, "移除", self.gemini_remove)
        self._para(g, "1. 選好帳號，按「開啟登入視窗」，在跳出的 Chrome 登入 Google（問要不要登入 Chrome 時選不要）。\n"
                      "2. 看到「用量限制」頁面後關閉那個視窗，回來按「檢查登入」。")
        row = self._row(g)
        self._btn(row, "開啟登入視窗", self.open_gemini_login, True)
        self.btn_gcheck = self._btn(row, "檢查登入", self.check_gemini)
        self.btn_glogout = self._btn(row, "登出", self.gemini_logout)
        self.gemini_var = self._status(g, 1)
        self._para(g, "學校、公司（Google Workspace）帳號沒有 Gemini 用量頁，無法顯示。"
                      "請登入有 Gemini 方案（例如 Plus）的個人 Google 帳號。", th.WARN)
        self._refresh_gemini_accounts()

        self._para(c, "用 Codex 的登入資料（CLI、VS Code 擴充或桌面版登入過即可）。", FG, look.text)
        self._para(c, "還沒登入：裝好 Codex CLI，在終端機執行登入指令，再回來檢查。")
        row = self._row(c)
        self._btn(row, "檢查 Codex", self.check_codex, True)
        self._btn(row, "複製安裝指令", lambda: self._copy(sc.CODEX_INSTALL_CMD))
        self._btn(row, "複製登入指令", lambda: self._copy(sc.CODEX_LOGIN_CMD))
        self.codex_var = self._status(c, 2)

        self._para(a, "不用另外登入：直接問這台電腦上正在執行的 Antigravity，不會連到別的地方。", FG, look.text)
        self._para(a, "Antigravity 要開著才讀得到。沒開的時候圖示會隱藏，總覽顯示上次的數字並標上紅色 ✕。")
        self._btn(self._row(a), "檢查 Antigravity", self.check_antigravity, True)
        self.agy_var = self._status(a, 3)
        self._pick_provider(0)

    def _status(self, f: tk.Frame, provider: int) -> wg.StatusBox:
        """檢查結果；顏色同步到上面那一家的小圓點。"""
        dot = self._ptabs[provider][2]
        box = wg.StatusBox(f, self.look, "● 尚未檢查", self.px(INNER - 40), lambda c: dot.configure(fg=c))
        box.pack(fill="x", pady=(self.px(6), self.px(8)))
        return box

    def _pick_provider(self, n: int) -> None:
        for i, (key, (line, b, dot), page) in enumerate(zip(cfg.PROVIDER_KEYS, self._ptabs, self._ppages)):
            on = i == n
            line.configure(bg=BRAND[key] if on else LINE)
            b.configure(fg=FG if on else DIM)
            page.pack(fill="x") if on else page.pack_forget()

    # ── 顯示 ───────────────────────────────────────────────
    def _tab_display(self, f: tk.Frame) -> None:
        px, look = self.px, self.look
        box = self._section(f, "要顯示哪些圖示")
        self.var_show = {}
        for i, key in enumerate(cfg.PROVIDER_KEYS):
            box.columnconfigure(i % 2, weight=1, uniform="s")
            cell = tk.Frame(box, bg=BG)
            cell.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, px(14)) if i % 2 == 0 else (px(14), 0))
            self.var_show[key] = self._switch(cell, cfg.PROVIDER_NAMES[key], cfg.enabled(self.s, key),
                                              lambda on, k=key: self._on_toggle_icon(k))
        self._para(f, "沒登入的平台會自動隱藏，登入後才出現。每個圖示可以各自拖到工作列或收進 ^ 裡。")

        box = self._section(f, "圖示樣式")
        self.var_style = tk.StringVar(self, value=self.s["icon_style"])
        self.var_style.trace_add("write", lambda *_a: (self._save(icon_style=self.var_style.get()), self._mark_style()))
        self.style_previews: dict[str, tk.Label] = {}
        self._style_cells: dict[str, tuple[tk.Frame, tk.Label]] = {}
        for i, (style, name) in enumerate(STYLES.items()):
            box.columnconfigure(i % 3, weight=1, uniform="t")
            edge = tk.Frame(box, bg=LINE, cursor="hand2", takefocus=True, highlightthickness=1, highlightbackground=BG,
                            highlightcolor=DIM)
            edge.grid(row=i // 3, column=i % 3, sticky="ew", padx=px(3), pady=px(3))
            cell = tk.Frame(edge, bg=PANEL)
            cell.pack(fill="both", expand=True, padx=1, pady=1)
            pic = tk.Label(cell, bg=PANEL, bd=0)
            pic.pack(pady=(px(8), px(3)))
            text = tk.Label(cell, text=name, font=look.small, bg=PANEL, fg=DIM)
            text.pack(pady=(0, px(5)))
            for w in (edge, cell, pic, text):
                w.bind("<Button-1>", lambda _e, v=style: self.var_style.set(v))
            for key in ("<space>", "<Return>"):
                edge.bind(key, lambda _e, v=style: self.var_style.set(v))
            self.style_previews[style] = pic
            self._style_cells[style] = (edge, text)
        self._mark_style()
        row = self._row(f, 6)
        tk.Label(row, text="圖示上的數字", font=look.text, bg=BG, fg=FG).pack(side="left")
        self.seg_used = wg.Segmented(row, look, [("已使用 %", True), ("剩餘 %", False)], self.s["show_used"],
                                     lambda v: (self._save(show_used=v), self._draw_previews()))
        self.seg_used.pack(side="right")
        self._para(f, "預覽由左到右：Claude、Gemini、Codex、快用完時。純數字、色塊、圓環、電池只顯示目前用量；"
                      "每週快用完時一樣會變色。", pady=2)
        self._draw_previews()

        box = self._section(f, "Gemini 有多個帳號時")
        self.var_gdisp = tk.StringVar(self, value=self.s["gemini_display"])
        self.var_gdisp.trace_add("write", lambda *_a: self._on_gemini_display())
        for text, v in (("每個帳號一個圖示", "separate"), ("合併成一個圖示（顯示用得最多的帳號，滑鼠移上去列出全部）", "combined")):
            wg.Radio(box, look, text, self.var_gdisp, v, px(INNER - 40)).pack(fill="x")

    def _mark_style(self) -> None:
        for style, (edge, text) in self._style_cells.items():
            on = style == self.var_style.get()
            edge.configure(bg=FG if on else LINE)
            text.configure(fg=FG if on else DIM)

    def _draw_previews(self) -> None:
        """每種樣式畫四個範例，左半亮底、右半暗底，看得出在不同桌布上的樣子。"""
        from PIL import Image
        px = max(24, self.px(24))                                    # 工作列圖示的實際大小
        samples = [("claude", 72, 95), ("gemini", 88, 60), ("codex", 76, None), ("claude", 8, 59)]
        for style, label in self.style_previews.items():
            strip = Image.new("RGB", ((px + 6) * 4, px + 10), "#d9dde3")
            strip.paste("#1f2029", ((px + 6) * 2, 0, strip.width, strip.height))
            for i, (provider, s, w) in enumerate(samples):
                icon = render_icon(s, w, provider=provider, style=style,
                                   show_used=self.seg_used.value).resize((px, px), Image.LANCZOS)
                strip.paste(icon, (i * (px + 6) + 3, 5), icon)
            label.image = wg.photo(self, strip)                      # 不留參考的話圖會被回收
            label.configure(image=label.image)

    # ── 通知 ───────────────────────────────────────────────
    def _tab_notify(self, f: tk.Frame) -> None:
        self._para(f, "Windows 通知，由各平台的圖示發出。")
        self.var_notify = self._switch(self._section(f, "總開關"), "開啟通知", self.s["notify"], self._on_notify)

        box = self._section(f, "剩餘額度低於門檻")
        self.var_warn = tk.StringVar(self, value=str(self.s["alert_warn"]))
        self.var_crit = tk.StringVar(self, value=str(self.s["alert_crit"]))
        for label, var in (("剩餘低於多少 % 時第一次提醒", self.var_warn), ("剩餘低於多少 % 時再提醒一次", self.var_crit)):
            row = self._row(box)
            tk.Label(row, text=label, font=self.look.text, bg=BG, fg=FG).pack(side="left")
            wg.Stepper(row, self.look, var, self._save_thresholds).pack(side="right", padx=self.px(4))
        self._para(box, "每個門檻在每次額度重設前只通知一次。")

        box = self._section(f, "用得太快")
        self.var_forecast = self._switch(box, "照目前速度會提早用完時通知", self.s["notify_forecast"],
                                         lambda v: self._save(notify_forecast=v))
        self._para(box, "每個上限在每次重設前最多通知一次。剛重設、資料還少的時候不會通知；"
                        "已經低於上面的門檻時也不再重複講。")
        self.var_forecast.widget.set_enabled(self.s["notify"])

    def _on_notify(self, on: bool) -> None:
        self._save(notify=on)
        self.var_forecast.widget.set_enabled(on)

    # ── 一般 ───────────────────────────────────────────────
    def _tab_general(self, f: tk.Frame) -> None:
        px, look = self.px, self.look
        row = self._row(self._section(f, "讀取頻率"))
        tk.Label(row, text="每隔幾分鐘讀一次用量", font=look.text, bg=BG, fg=FG).pack(side="left")
        wg.Segmented(row, look, [(str(m), m) for m in cfg.INTERVAL_CHOICES], self.s["interval_minutes"],
                     lambda m: self._save(interval_minutes=m)).pack(side="right", padx=px(4))
        row = self._row(f)
        self._btn(row, "立即更新全部", lambda: cfg.request("refresh"))
        self._btn(row, "打開總覽", self._open_overview)

        box = self._section(f, "啟動")
        self.var_autostart = self._switch(box, "開機自動啟動", winutil.autostart_enabled("all"), self._on_autostart)
        self.var_autostart.widget.set_enabled(winutil.is_windows())
        row = self._row(box)
        self._btn(row, "建立桌面捷徑", self._make_shortcut)
        self._btn(row, "開啟記錄資料夾", self._open_logs)

        box = self._section(f, f"版本　目前 v{__version__}")
        self.var_autoupd = self._switch(box, "每天自動檢查有沒有新版本（有的話通知一次）",
                                        self.s["auto_update_check"], lambda v: self._save(auto_update_check=v))
        row = self._row(box)
        self.btn_check_upd = self._btn(row, "檢查更新", self.check_update)
        self.btn_install = th.button(row, look, "下載並安裝", self.install_update, bg=FG, fg=BG)
        self.btn_release = th.button(row, look, "看更新內容", self._open_release)
        self.update_var = wg.StatusBox(box, look, "", px(INNER - 40))
        self._release = None
        newer = updater.available_version()
        if newer:
            self._set_update(f"★ 有新版本 v{newer}，按「檢查更新」取得下載資訊。")
        self._para(f, "github.com/mac430/ai-usage-tray", FAINT, look.small, 14)

    def _set_update(self, text: str) -> None:
        self.update_var.set(text)
        self.update_var.pack(fill="x", pady=self.px(6))

    # ── 存設定 ─────────────────────────────────────────────
    def _notice(self, text: str) -> None:
        wg.notice(self, self.look, WINDOW_TITLE, text)

    def _save(self, **changes) -> None:
        if self._loading:
            return
        try:
            self.s = cfg.update(**changes)
        except OSError as e:
            self._notice(f"設定沒有存成功（{type(e).__name__}），請再試一次。")

    def _on_toggle_icon(self, key: str) -> None:
        if self._loading:
            return
        on = self.var_show[key].get()
        self._save(**{f"show_{key}": on})
        if on:
            self._spawn_missing()
        # 關掉：圖示自己看到設定後會結束

    def _spawn_missing(self) -> None:
        """把設定下應該存在的圖示都開起來（已經在跑的會因單一實例鎖自動結束，不會重複）。"""
        from .launcher import spawn
        for k in cfg.icon_keys(self.s):
            spawn(k)

    def _on_gemini_display(self) -> None:
        if self._loading:
            return
        self._save(gemini_display=self.var_gdisp.get())
        self._spawn_missing()          # 切到「每個帳號一個」要把其他帳號的圖示開起來；切到合併的會自己結束

    def _save_thresholds(self) -> None:
        try:
            warn, crit = int(self.var_warn.get()), int(self.var_crit.get())
        except ValueError:
            warn, crit = self.s["alert_warn"], self.s["alert_crit"]
        self._save(alert_warn=warn, alert_crit=crit)
        self.var_warn.set(str(self.s["alert_warn"]))     # 顯示修正後的值（例如第二門檻不能高於第一）
        self.var_crit.set(str(self.s["alert_crit"]))

    def _on_autostart(self, on: bool) -> None:
        try:
            winutil.set_autostart("all", on)
        except OSError as e:
            self._notice(f"開機啟動沒有設定成功（{type(e).__name__}）。")

    def _open_overview(self) -> None:
        from .launcher import spawn
        winutil.allow_foreground()
        spawn("overview")

    def _make_shortcut(self) -> None:
        if winutil.is_windows():
            if winutil.create_desktop_shortcut():
                self._notice("已在桌面建立「AI 用量」捷徑（點了會打開這個設定頁）。")
            else:
                self._notice("捷徑沒有建立成功。")

    def _open_logs(self) -> None:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        if winutil.is_windows():
            os.startfile(str(BASE_DIR))  # type: ignore[attr-defined]

    # ── 更新 ───────────────────────────────────────────────
    def check_update(self) -> None:
        self.btn_check_upd["state"] = "disabled"
        self._set_update("● 檢查中…")

        def done(res) -> None:
            def ui():
                self.btn_check_upd["state"] = "normal"
                if isinstance(res, Exception):
                    self._set_update(f"✖ 檢查失敗（{type(res).__name__}），可能沒有網路，稍後再試。")
                    return
                self._release = res
                if updater.is_newer(res.version):
                    how = "按「下載並安裝」自動更新。" if updater.can_self_update() else "請到 GitHub 下載。"
                    self._set_update(f"★ 有新版本 v{res.version}（目前 v{__version__}）。{how}")
                    if updater.can_self_update():
                        self.btn_install.pack(side="left", padx=(0, self.px(8)))
                    self.btn_release.pack(side="left")
                else:
                    self._set_update(f"✔ 已經是最新版（v{__version__}）。")
            self._ui(ui)

        sc.run_in_thread(updater.check_now, done)

    def install_update(self) -> None:
        rel = self._release
        if rel is None or not updater.is_newer(rel.version):
            return
        if not wg.confirm(self, self.look, WINDOW_TITLE, f"要更新到 v{rel.version} 嗎？\n"
                          "圖示會暫時消失，幾秒後自動重新開啟；設定和登入資料都會保留。", "更新"):
            return
        self.btn_install["state"] = "disabled"
        self.btn_check_upd["state"] = "disabled"

        def work():
            updater.prepare_and_install(rel, lambda m: self._ui(lambda: self._set_update("● " + m)))
            return True

        def done(res) -> None:
            def ui():
                if isinstance(res, Exception):
                    self._set_update(f"✖ 更新失敗：{res}")
                    self.btn_install["state"] = "normal"
                    self.btn_check_upd["state"] = "normal"
                    return
                cfg.request("quit")             # 請所有圖示結束，外部小程式換好檔後會重新啟動
                self.after(800, self.destroy)
            self._ui(ui)

        sc.run_in_thread(work, done)

    def _open_release(self) -> None:
        updater.open_release_page(self._release.page_url if self._release else updater.RELEASES_PAGE)

    # ── 背景工作 → 主執行緒 ────────────────────────────────
    def _pump(self) -> None:
        self.after(150, self._pump)      # 先排下一次：某個工作出錯也不會讓後面的結果都出不來
        try:
            while True:
                fn = self._q.get_nowait()
                fn()
        except queue.Empty:
            pass

    def _ui(self, fn) -> None:
        self._q.put(fn)

    def _copy(self, text: str, var: "wg.StatusBox | None" = None) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        (var or self.codex_var).set(f"● 已複製：{text}")

    # ── Gemini ─────────────────────────────────────────────
    def _accounts(self) -> list[dict]:
        return self.s["gemini_accounts"]

    def _refresh_gemini_accounts(self, select_id: str | None = None) -> None:
        """重畫帳號清單，一個帳號一行。"""
        px, look = self.px, self.look
        if select_id:
            self._gemini_sel = select_id
        for w in self.acc_box.winfo_children():
            w.destroy()
        self._acc_rows: dict[str, tuple[tk.Frame, tk.Label, tk.Label]] = {}
        for a in self._accounts():
            row = tk.Frame(self.acc_box, bg=BG, cursor="hand2", takefocus=True, highlightthickness=1,
                           highlightbackground=BG, highlightcolor=EDGE)
            row.pack(fill="x")
            dot = tk.Label(row, text="●", font=look.small, bg=BG, fg=EDGE)
            dot.pack(side="left", padx=(px(8), px(6)))
            name = tk.Label(row, text=a["name"], font=look.text, bg=BG, fg=FG, anchor="w")
            name.pack(side="left", fill="x", expand=True, pady=px(2))
            for w in (row, dot, name):
                w.bind("<Button-1>", lambda _e, i=a["id"]: self._pick_account(i))
            for key in ("<space>", "<Return>"):
                row.bind(key, lambda _e, i=a["id"]: self._pick_account(i))
            self._acc_rows[a["id"]] = (row, dot, name)
        self._show_gemini_status()

    def _pick_account(self, aid: str) -> None:
        self._gemini_sel = aid
        self._show_gemini_status()

    def _sel(self) -> dict:
        accs = self._accounts()
        return acc.find(accs, self._gemini_sel) or accs[0]

    def _sel_id(self) -> str:
        return self._sel()["id"]

    def _gemini_text(self, aid: str) -> str:
        if aid in self._gemini_status:
            return self._gemini_status[aid]
        if acc.profile_dir(aid).is_dir():
            return "● 已有登入資料，按「檢查登入」確認目前狀態。"
        return "● 尚未登入：按「開啟登入視窗」開始。"

    def _show_gemini_status(self) -> None:
        sel = self._sel_id()
        for aid, (row, dot, name) in self._acc_rows.items():
            bg = th.RAISED if aid == sel else BG
            for w in (row, dot, name):
                w.configure(bg=bg)
            dot.configure(fg=wg.StatusBox.COLORS.get(self._gemini_text(aid)[0], th.DIM if acc.profile_dir(aid).is_dir() else EDGE))
        self.btn_gremove.configure(state="disabled" if sel == acc.DEFAULT_ID else "normal")
        self.gemini_var.set(self._gemini_text(sel))

    def _set_gstatus(self, aid: str, text: str) -> None:
        self._gemini_status[aid] = text
        self._show_gemini_status()

    def _name_taken(self, name: str, own_id: str = "") -> bool:
        name = name.strip()[:acc.MAX_NAME]
        taken = any(a["name"] == name and a["id"] != own_id for a in self._accounts())
        if taken:
            self._notice(f"已經有叫「{name}」的帳號，請換一個名稱。")
        return taken

    def gemini_add(self) -> None:
        accs = self._accounts()
        if len(accs) >= acc.MAX_ACCOUNTS:
            self._notice(f"最多 {acc.MAX_ACCOUNTS} 個帳號。")
            return
        name = wg.ask_text(self, self.look, WINDOW_TITLE, "新帳號的名稱（例如：工作、副帳號）：")
        if not name or not name.strip():
            return
        if self._name_taken(name):
            return
        aid = acc.new_id(accs + [{"id": i} for i in self._removing])
        self._save(gemini_accounts=accs + [{"id": aid, "name": name.strip()[:acc.MAX_NAME]}])
        self._refresh_gemini_accounts(aid)
        self._spawn_missing()
        self._set_gstatus(aid, "● 已新增。按「開啟登入視窗」登入這個帳號。")

    def gemini_rename(self) -> None:
        a = self._sel()
        name = wg.ask_text(self, self.look, WINDOW_TITLE, "新的名稱：", a["name"])
        if not name or not name.strip() or self._name_taken(name, a["id"]):
            return
        accs = [dict(x, name=name.strip()[:acc.MAX_NAME]) if x["id"] == a["id"] else x for x in self._accounts()]
        self._save(gemini_accounts=accs)
        self._refresh_gemini_accounts(a["id"])

    def gemini_remove(self) -> None:
        a = self._sel()
        if a["id"] == acc.DEFAULT_ID or self._login_open(a["id"]):
            return
        if not wg.confirm(self, self.look, WINDOW_TITLE, f"要移除「{a['name']}」嗎？\n"
                          "會刪除這個帳號的專用 Chrome 設定檔（登入資料）和用量紀錄。", "移除", danger=True):
            return
        self._save(gemini_accounts=[x for x in self._accounts() if x["id"] != a["id"]])
        self._refresh_gemini_accounts(acc.DEFAULT_ID)
        aid, key = a["id"], acc.icon_key(a["id"])
        self._gemini_status.pop(aid, None)
        self._removing.add(aid)
        sc.set_pause(key, True)

        def cleanup():
            from .providers.gemini import delete_profile
            time.sleep(4)                 # 等那個帳號的圖示自己結束後再刪檔
            try:
                delete_profile(acc.profile_dir(aid))
                status_store.remove(key)
                history.remove(key)
                winutil.remove_icon_exe(key)
            finally:
                sc.set_pause(key, False)
                self._removing.discard(aid)
        # 不是 daemon：馬上關掉設定頁的話，程式會等登入資料刪完才結束
        threading.Thread(target=cleanup).start()

    def _login_open(self, aid: str) -> bool:
        """登入視窗還開著就提醒先關掉（兩個 Chrome 不能同時用同一個設定檔）。"""
        if self._login_proc is None or self._login_proc.poll() is not None:
            return False
        self._set_gstatus(aid, "● 請先關閉剛才開啟的 Chrome 登入視窗，再試一次。")
        return True

    def open_gemini_login(self) -> None:
        from .providers.gemini import launch_login_window
        a = self._sel()
        if self._login_open(a["id"]):
            return
        key = acc.icon_key(a["id"])
        try:
            sc.set_pause(key, True)
            self._login_proc = launch_login_window(acc.profile_dir(a["id"]))
            self._set_gstatus(a["id"], f"● 「{a['name']}」的登入視窗已開啟。登入完成並關閉該視窗後，按「檢查登入」。")
        except Exception as e:  # noqa: BLE001
            sc.set_pause(key, False)
            self._set_gstatus(a["id"], f"✖ 無法開啟 Chrome：{e}")

    def check_gemini(self) -> None:
        a = self._sel()
        aid, key, profile = a["id"], acc.icon_key(a["id"]), acc.profile_dir(a["id"])
        if self._login_open(aid):
            return
        if not profile.is_dir():
            self._set_gstatus(aid, "● 尚未登入：按「開啟登入視窗」開始。")
            return
        self.btn_gcheck["state"] = "disabled"
        self._set_gstatus(aid, "● 檢查中…（約 10~20 秒）")
        sc.set_pause(key, True)              # 檢查時托盤先別讀，避免兩個 Chrome 搶同一個設定檔

        def work():
            from .providers.gemini import fetch
            return fetch(profile, force=True)

        def done(res) -> None:
            ok, text = sc.describe(res) if not isinstance(res, Exception) else (False, f"檢查失敗：{res}")
            sc.set_pause(key, False)
            if ok:
                cfg.request("refresh", "gemini")      # 讓隱藏中的圖示馬上更新、出現
            self._ui(lambda: (self._set_gstatus(aid, ("✔ " if ok else "✖ ") + text),
                              self.btn_gcheck.configure(state="normal")))

        sc.run_in_thread(work, done)

    def gemini_logout(self) -> None:
        a = self._sel()
        aid, key, profile = a["id"], acc.icon_key(a["id"]), acc.profile_dir(a["id"])
        if not profile.is_dir():
            self._set_gstatus(aid, "● 目前沒有登入。")
            return
        if self._login_open(aid):
            return
        if not wg.confirm(self, self.look, WINDOW_TITLE, f"要登出「{a['name']}」嗎？\n"
                          "會刪除這個帳號的專用 Chrome 設定檔（不影響你平常用的 Chrome）。", "登出", danger=True):
            return
        sc.set_pause(key, True)
        self.btn_glogout["state"] = "disabled"
        self._set_gstatus(aid, "● 登出中…")

        def work():
            from .providers.gemini import delete_profile
            return delete_profile(profile)

        def done(res) -> None:
            sc.set_pause(key, False)
            cfg.request("refresh", "gemini")
            text = ("✔ 已登出。這個帳號的圖示會自動隱藏。" if res is True else
                    "✖ 有檔案正在使用中，沒刪乾淨。請關閉相關的 Chrome 視窗後再按一次「登出」。")
            self._ui(lambda: (self._set_gstatus(aid, text), self.btn_glogout.configure(state="normal")))

        sc.run_in_thread(work, done)

    # ── Codex / Claude ─────────────────────────────────────
    def check_codex(self) -> None:
        from .providers.codex import fetch
        self._check(self.codex_var, fetch, "codex")

    def check_antigravity(self) -> None:
        from .providers.antigravity import fetch
        self._check(self.agy_var, fetch, "antigravity")

    def _check(self, var: wg.StatusBox, work, provider: str) -> None:
        var.set("● 檢查中…")

        def done(res) -> None:
            ok, text = sc.describe(res) if not isinstance(res, Exception) else (False, f"檢查失敗：{res}")
            if ok:                      # 只請那一家更新：不然每次打開設定頁，Gemini 都會多開好幾次 Chrome
                cfg.request("refresh", provider)
            self._ui(lambda: var.set(("✔ " if ok else "✖ ") + text))

        sc.run_in_thread(work, done)

    def check_claude(self) -> None:
        self.claude_var.set("● 檢查中…")
        self.btn_ccheck["state"] = "disabled"

        def work():
            from .providers.claude import fetch
            return fetch(), sc.old_claude_tool_running()

        def done(res) -> None:
            old = False
            if isinstance(res, Exception):
                ok, text = False, f"檢查失敗：{res}"
            else:
                (ok, text), old = sc.describe(res[0]), res[1]
            if ok:
                cfg.request("refresh", "claude")

            def ui():
                self.claude_var.set(("✔ " if ok else "✖ ") + text)
                self.btn_ccheck["state"] = "normal"
                if old:
                    self.old_tool.pack(fill="x", pady=(0, self.px(8)), before=self.var_crefresh.widget)
                else:
                    self.old_tool.pack_forget()
            self._ui(ui)

        sc.run_in_thread(work, done)

    # ── 結束 ───────────────────────────────────────────────
    def _on_close(self) -> None:
        self._save_thresholds()
        for a in self._accounts():
            sc.set_pause(acc.icon_key(a["id"]), False)
        self.destroy()


def main(first_run: bool = False) -> int:
    if not winutil.single_instance("settings"):
        winutil.bring_to_front(WINDOW_TITLE)
        return 0
    winutil.set_dpi_aware()
    SettingsWindow(first_run=first_run).mainloop()
    return 0
