"""設定頁（tkinter）：帳號登入、圖示顯示、通知、一般設定。舊的設定精靈已併進「帳號」分頁。

改動會馬上存進 settings.json，各圖示 2 秒內套用；勾選顯示某個圖示會立刻把它開起來。
第一次使用時自動打開，停在「帳號」分頁。
"""
from __future__ import annotations

import base64
import io
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from . import __version__
from . import settings as cfg
from . import setup_checks as sc
from . import accounts as acc
from . import status_store, updater
from .paths import BASE_DIR
from .tray import winutil
from .tray.render import STYLES, render_icon

WINDOW_TITLE = "AI 用量 設定"
PAD = {"padx": 12, "pady": 6}
WRAP = 480


class SettingsWindow(tk.Tk):
    def __init__(self, first_run: bool = False) -> None:
        super().__init__()
        self.title(WINDOW_TITLE)
        self.resizable(False, False)
        self.first_run = first_run
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self._login_proc = None
        self._removing: set[str] = set()             # 正在背景刪除登入資料的帳號 id
        self._gemini_status: dict[str, str] = {}     # 帳號 id → 最近一次檢查結果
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
        self.after(150, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(300, self.check_codex)
        self.after(300, self.check_antigravity)
        self.after(300, self.check_claude)
        self._show_gemini_status()

    # ── 畫面 ───────────────────────────────────────────────
    def _build(self) -> None:
        if self.first_run:
            ttk.Label(self, text="第一次使用：請先在「帳號」分頁登入 Claude、Gemini、Codex（Antigravity 不用），登入成功的平台會自動出現圖示。",
                      foreground="#0b57d0", wraplength=WRAP).pack(anchor="w", **PAD)
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        for title, build in (("帳號", self._tab_accounts), ("顯示", self._tab_display),
                             ("通知", self._tab_notify), ("一般", self._tab_general)):
            f = ttk.Frame(nb)
            build(f)
            nb.add(f, text=f"  {title}  ")
        if not self.first_run and updater.available_version():
            nb.select(3)                     # 有新版本：直接停在「一般」分頁的更新區
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", **PAD)
        ttk.Label(bottom, text="設定會自動儲存", foreground="#666").pack(side="left")
        ttk.Button(bottom, text="關閉", command=self._on_close).pack(side="right")

    def _tab_accounts(self, f: ttk.Frame) -> None:
        nb = ttk.Notebook(f)                 # 每個平台一個小分頁，視窗才不會高過筆電螢幕
        nb.pack(fill="both", expand=True, **PAD)
        k, g, c, a = (ttk.Frame(nb) for _ in range(4))
        for frame, name in ((k, "Claude"), (g, "Gemini"), (c, "Codex"), (a, "Antigravity")):
            nb.add(frame, text=f"  {name}  ")

        ttk.Label(k, justify="left", wraplength=WRAP, text=(
            "使用這台電腦上 Claude Code 的登入資料，用量是整個帳號的（包含網頁版和 App）。\n"
            "還沒登入：安裝 Claude Code 後在 PowerShell 執行登入指令，再按「檢查 Claude」。")
        ).pack(anchor="w", padx=10, pady=4)
        row = ttk.Frame(k); row.pack(fill="x", padx=10, pady=4)
        self.btn_ccheck = ttk.Button(row, text="檢查 Claude", command=self.check_claude)
        self.btn_ccheck.pack(side="left")
        ttk.Button(row, text="複製安裝指令",
                   command=lambda: self._copy(sc.CLAUDE_INSTALL_CMD, self.claude_var)).pack(side="left", padx=8)
        ttk.Button(row, text="複製登入指令",
                   command=lambda: self._copy(sc.CLAUDE_LOGIN_CMD, self.claude_var)).pack(side="left")
        self.var_crefresh = tk.BooleanVar(value=self.s["claude_auto_refresh"])
        self.var_crefresh.trace_add("write", lambda *_a: self._save(claude_auto_refresh=self.var_crefresh.get()))
        ttk.Checkbutton(k, variable=self.var_crefresh, text=(
            "登入過期時自動更新（執行 claude update，會順便把 Claude Code 更新到新版）")).pack(anchor="w", padx=10)
        self.claude_var = tk.StringVar(value="● 尚未檢查")
        ttk.Label(k, textvariable=self.claude_var, wraplength=WRAP, justify="left").pack(anchor="w", padx=10, pady=(0, 8))
        self.old_tool_var = tk.StringVar()
        self.old_tool_label = ttk.Label(k, textvariable=self.old_tool_var, foreground="#b45309",
                                        wraplength=WRAP, justify="left")

        ttk.Label(g, foreground="#b45309", wraplength=WRAP, justify="left", text=(
            "⚠ 學校、公司（Google Workspace）帳號沒有 Gemini 用量頁，無法顯示。"
            "請登入有 Gemini 方案（例如 Plus）的個人 Google 帳號。")).pack(anchor="w", padx=10, pady=(6, 2))
        row = ttk.Frame(g); row.pack(fill="x", padx=10, pady=4)
        ttk.Label(row, text="帳號：").pack(side="left")
        self.var_gacc = tk.StringVar()
        self.cb_gacc = ttk.Combobox(row, width=18, state="readonly", textvariable=self.var_gacc)
        self.cb_gacc.pack(side="left")
        self.cb_gacc.bind("<<ComboboxSelected>>", lambda _e: self._show_gemini_status())
        ttk.Button(row, text="新增帳號", command=self.gemini_add).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="改名", command=self.gemini_rename).pack(side="left", padx=4)
        self.btn_gremove = ttk.Button(row, text="移除", command=self.gemini_remove)
        self.btn_gremove.pack(side="left")
        ttk.Label(g, justify="left", wraplength=WRAP, text=(
            "1. 選好帳號，按「開啟登入視窗」，在跳出的 Chrome 登入 Google（問要不要登入 Chrome 時選不要）。\n"
            "2. 看到「用量限制」頁面後關閉那個視窗，回來按「檢查登入」。")).pack(anchor="w", padx=10, pady=4)
        row = ttk.Frame(g); row.pack(fill="x", padx=10, pady=4)
        ttk.Button(row, text="開啟登入視窗", command=self.open_gemini_login).pack(side="left")
        self.btn_gcheck = ttk.Button(row, text="檢查登入", command=self.check_gemini)
        self.btn_gcheck.pack(side="left", padx=8)
        self.btn_glogout = ttk.Button(row, text="登出", command=self.gemini_logout)
        self.btn_glogout.pack(side="left")
        self.gemini_var = tk.StringVar(value="● 尚未檢查")
        ttk.Label(g, textvariable=self.gemini_var, wraplength=WRAP, justify="left").pack(anchor="w", padx=10, pady=(0, 8))
        self._refresh_gemini_accounts()

        ttk.Label(a, justify="left", wraplength=WRAP, text=(
            "不用另外登入：直接問這台電腦上正在執行的 Antigravity，不會連到別的地方。\n"
            "Antigravity 要開著才讀得到。沒開的時候圖示會隱藏，總覽顯示上次的數字並標上紅色 ✕。")
        ).pack(anchor="w", padx=10, pady=4)
        row = ttk.Frame(a); row.pack(fill="x", padx=10, pady=4)
        ttk.Button(row, text="檢查 Antigravity", command=self.check_antigravity).pack(side="left")
        self.agy_var = tk.StringVar(value="● 尚未檢查")
        ttk.Label(a, textvariable=self.agy_var, wraplength=WRAP, justify="left").pack(anchor="w", padx=10, pady=(0, 8))

        ttk.Label(c, justify="left", wraplength=WRAP, text=(
            "使用 Codex 的登入資料（CLI、VS Code 擴充或桌面版登入過即可）。\n"
            "還沒登入：安裝 Codex CLI 後在終端機執行登入指令，再按「檢查 Codex」。")).pack(anchor="w", padx=10, pady=4)
        row = ttk.Frame(c); row.pack(fill="x", padx=10, pady=4)
        ttk.Button(row, text="檢查 Codex", command=self.check_codex).pack(side="left")
        ttk.Button(row, text="複製安裝指令", command=lambda: self._copy(sc.CODEX_INSTALL_CMD)).pack(side="left", padx=8)
        ttk.Button(row, text="複製登入指令", command=lambda: self._copy(sc.CODEX_LOGIN_CMD)).pack(side="left")
        self.codex_var = tk.StringVar(value="● 尚未檢查")
        ttk.Label(c, textvariable=self.codex_var, wraplength=WRAP, justify="left").pack(anchor="w", padx=10, pady=(0, 8))

    def _tab_display(self, f: ttk.Frame) -> None:
        box = ttk.LabelFrame(f, text=" 要顯示哪些圖示 ")
        box.pack(fill="x", **PAD)
        self.var_show = {}
        row = ttk.Frame(box); row.pack(anchor="w", padx=10, pady=3)
        for key in cfg.PROVIDER_KEYS:
            v = tk.BooleanVar(value=cfg.enabled(self.s, key))
            v.trace_add("write", lambda *_a, k=key: self._on_toggle_icon(k))
            ttk.Checkbutton(row, text=cfg.PROVIDER_NAMES[key], variable=v).pack(side="left", padx=(0, 16))
            self.var_show[key] = v
        ttk.Label(box, foreground="#666", wraplength=WRAP, justify="left", text=(
            "沒登入的平台會自動隱藏，登入後才出現。\n"
            "每個圖示可以各自拖到工作列或收進 ^ 裡。")).pack(anchor="w", padx=10, pady=(2, 8))

        box = ttk.LabelFrame(f, text=" Gemini 有多個帳號時 ")
        box.pack(fill="x", **PAD)
        self.var_gdisp = tk.StringVar(value=self.s["gemini_display"])
        self.var_gdisp.trace_add("write", lambda *_a: self._on_gemini_display())
        ttk.Radiobutton(box, text="每個帳號一個圖示（滑鼠移上去會顯示帳號名稱）", value="separate",
                        variable=self.var_gdisp).pack(anchor="w", padx=10, pady=3)
        ttk.Radiobutton(box, text="合併成一個圖示（數字顯示最緊的帳號，滑鼠移上去列出全部）", value="combined",
                        variable=self.var_gdisp).pack(anchor="w", padx=10, pady=(3, 8))

        box = ttk.LabelFrame(f, text=" 圖示上的數字 ")
        box.pack(fill="x", **PAD)
        self.var_used = tk.BooleanVar(value=self.s["show_used"])
        self.var_used.trace_add("write", lambda *_a: (self._save(show_used=self.var_used.get()), self._draw_previews()))
        row = ttk.Frame(box); row.pack(anchor="w", padx=10, pady=(3, 8))
        for text, value in (("已使用 %", True), ("剩餘 %", False)):
            ttk.Radiobutton(row, text=text, value=value, variable=self.var_used).pack(side="left", padx=(0, 16))

        box = ttk.LabelFrame(f, text=" 圖示樣式 ")
        box.pack(fill="x", **PAD)
        self.var_style = tk.StringVar(value=self.s["icon_style"])
        self.var_style.trace_add("write", lambda *_a: self._save(icon_style=self.var_style.get()))
        grid = ttk.Frame(box); grid.pack(fill="x", padx=10, pady=3)
        self.style_previews: dict[str, tk.Label] = {}
        for i, (style, name) in enumerate(STYLES.items()):
            cell = ttk.Frame(grid)
            cell.grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 14), pady=3)
            pic = tk.Label(cell, cursor="hand2")
            pic.pack(anchor="w")
            pic.bind("<Button-1>", lambda _e, v=style: self.var_style.set(v))
            self.style_previews[style] = pic
            ttk.Radiobutton(cell, text=name, value=style, variable=self.var_style).pack(anchor="w")
        ttk.Label(box, foreground="#666", wraplength=WRAP, justify="left", text=(
            "預覽由左到右：Claude、Gemini、Codex、快用完時。\n"
            "純數字、色塊、圓環、電池只顯示目前用量；每週快用完時一樣會變色。")).pack(anchor="w", padx=10, pady=(2, 8))
        self._draw_previews()

    def _draw_previews(self) -> None:
        """每種樣式畫四個範例，左半亮底、右半暗底，看得出在不同桌布上的樣子。"""
        from PIL import Image
        px = max(24, round(24 * self.winfo_fpixels("1i") / 96))       # 工作列圖示的實際大小
        samples = [("claude", 72, 95), ("gemini", 88, 60), ("codex", 76, None), ("claude", 8, 59)]
        for style, label in self.style_previews.items():
            strip = Image.new("RGB", ((px + 8) * 4, px + 12), "#e3dcf2")
            strip.paste("#1f2029", ((px + 8) * 2, 0, strip.width, strip.height))
            for i, (provider, s, w) in enumerate(samples):
                icon = render_icon(s, w, provider=provider, style=style,
                                   show_used=self.var_used.get()).resize((px, px), Image.LANCZOS)
                strip.paste(icon, (i * (px + 8) + 4, 6), icon)
            buf = io.BytesIO()
            strip.save(buf, "PNG")
            img = tk.PhotoImage(master=self, data=base64.b64encode(buf.getvalue()))
            label.configure(image=img)
            label.image = img                 # 不留參考的話圖會被回收

    def _tab_notify(self, f: ttk.Frame) -> None:
        box = ttk.LabelFrame(f, text=" 額度快用完時通知 ")
        box.pack(fill="x", **PAD)
        self.var_notify = tk.BooleanVar(value=self.s["notify"])
        self.var_notify.trace_add("write", lambda *_a: self._save(notify=self.var_notify.get()))
        ttk.Checkbutton(box, text="開啟通知", variable=self.var_notify).pack(anchor="w", padx=10, pady=3)
        self.var_warn = tk.IntVar(value=self.s["alert_warn"])
        self.var_crit = tk.IntVar(value=self.s["alert_crit"])
        for label, var in (("剩餘低於（%）時第一次提醒：", self.var_warn),
                           ("剩餘低於（%）時再提醒一次：", self.var_crit)):
            row = ttk.Frame(box); row.pack(fill="x", padx=10, pady=3)
            ttk.Label(row, text=label, width=26).pack(side="left")
            sp = ttk.Spinbox(row, from_=0, to=99, width=5, textvariable=var, command=self._save_thresholds)
            sp.pack(side="left")
            sp.bind("<FocusOut>", lambda _e: self._save_thresholds())
            sp.bind("<Return>", lambda _e: self._save_thresholds())
        ttk.Label(box, foreground="#666", wraplength=WRAP, text="每個門檻在每次額度重設前只通知一次。").pack(anchor="w", padx=10, pady=(2, 8))

    def _tab_general(self, f: ttk.Frame) -> None:
        box = ttk.LabelFrame(f, text=" 更新 ")
        box.pack(fill="x", **PAD)
        row = ttk.Frame(box); row.pack(fill="x", padx=10, pady=6)
        ttk.Label(row, text="每隔").pack(side="left")
        self.var_interval = tk.StringVar(value=str(self.s["interval_minutes"]))
        cb = ttk.Combobox(row, width=4, state="readonly", textvariable=self.var_interval,
                          values=[str(m) for m in cfg.INTERVAL_CHOICES])
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._save(interval_minutes=int(self.var_interval.get())))
        ttk.Label(row, text="分鐘自動更新（所有平台共用）").pack(side="left")
        ttk.Button(box, text="立即更新全部", command=lambda: cfg.request("refresh")).pack(anchor="w", padx=10, pady=(0, 8))

        box = ttk.LabelFrame(f, text=" 啟動 ")
        box.pack(fill="x", **PAD)
        self.var_autostart = tk.BooleanVar(value=winutil.autostart_enabled("all"))
        self.var_autostart.trace_add("write", lambda *_a: self._on_autostart())
        ttk.Checkbutton(box, text="開機自動啟動", variable=self.var_autostart,
                        state="normal" if winutil.is_windows() else "disabled").pack(anchor="w", padx=10, pady=3)
        row = ttk.Frame(box); row.pack(fill="x", padx=10, pady=(3, 8))
        ttk.Button(row, text="建立桌面捷徑", command=self._make_shortcut).pack(side="left")
        ttk.Button(row, text="開啟記錄資料夾", command=self._open_logs).pack(side="left", padx=8)

        box = ttk.LabelFrame(f, text=f" 版本（目前 v{__version__}） ")
        box.pack(fill="x", **PAD)
        self.var_autoupd = tk.BooleanVar(value=self.s["auto_update_check"])
        self.var_autoupd.trace_add("write", lambda *_a: self._save(auto_update_check=self.var_autoupd.get()))
        ttk.Checkbutton(box, text="每天自動檢查有沒有新版本（有的話通知一次）",
                        variable=self.var_autoupd).pack(anchor="w", padx=10, pady=3)
        row = ttk.Frame(box); row.pack(fill="x", padx=10, pady=3)
        self.btn_check_upd = ttk.Button(row, text="檢查更新", command=self.check_update)
        self.btn_check_upd.pack(side="left")
        self.btn_install = ttk.Button(row, text="下載並安裝", command=self.install_update)
        self.btn_release = ttk.Button(row, text="看更新內容", command=self._open_release)
        self.update_var = tk.StringVar(value="")
        ttk.Label(box, textvariable=self.update_var, wraplength=WRAP, justify="left").pack(anchor="w", padx=10, pady=(0, 8))
        self._release = None
        newer = updater.available_version()
        if newer:
            self.update_var.set(f"★ 有新版本 v{newer}，按「檢查更新」取得下載資訊。")
        ttk.Label(f, foreground="#666", text="github.com/mac430/ai-usage-tray").pack(anchor="w", **PAD)

    # ── 存設定 ─────────────────────────────────────────────
    def _save(self, **changes) -> None:
        if self._loading:
            return
        try:
            self.s = cfg.update(**changes)
        except OSError as e:
            messagebox.showerror(WINDOW_TITLE, f"設定沒有存成功（{type(e).__name__}），請再試一次。")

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
        except (tk.TclError, ValueError):
            warn, crit = self.s["alert_warn"], self.s["alert_crit"]
        self._save(alert_warn=warn, alert_crit=crit)
        self.var_warn.set(self.s["alert_warn"])     # 顯示修正後的值（例如第二門檻不能高於第一）
        self.var_crit.set(self.s["alert_crit"])

    def _on_autostart(self) -> None:
        try:
            winutil.set_autostart("all", self.var_autostart.get())
        except OSError as e:
            messagebox.showerror(WINDOW_TITLE, f"開機啟動沒有設定成功（{type(e).__name__}）。")

    def _make_shortcut(self) -> None:
        if winutil.is_windows():
            if winutil.create_desktop_shortcut():
                messagebox.showinfo(WINDOW_TITLE, "已在桌面建立「AI 用量」捷徑（點了會打開這個設定頁）。")
            else:
                messagebox.showerror(WINDOW_TITLE, "捷徑沒有建立成功。")

    def _open_logs(self) -> None:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        if winutil.is_windows():
            os.startfile(str(BASE_DIR))  # type: ignore[attr-defined]

    # ── 更新 ───────────────────────────────────────────────
    def check_update(self) -> None:
        self.btn_check_upd.state(["disabled"])
        self.update_var.set("● 檢查中…")

        def done(res) -> None:
            def ui():
                self.btn_check_upd.state(["!disabled"])
                if isinstance(res, Exception):
                    self.update_var.set(f"✖ 檢查失敗（{type(res).__name__}），可能沒有網路，稍後再試。")
                    return
                self._release = res
                if updater.is_newer(res.version):
                    how = "按「下載並安裝」自動更新。" if updater.can_self_update() else "請到 GitHub 下載。"
                    self.update_var.set(f"★ 有新版本 v{res.version}（目前 v{__version__}）。{how}")
                    if updater.can_self_update():
                        self.btn_install.pack(side="left", padx=8)
                    self.btn_release.pack(side="left")
                else:
                    self.update_var.set(f"✔ 已經是最新版（v{__version__}）。")
            self._ui(ui)

        sc.run_in_thread(updater.check_now, done)

    def install_update(self) -> None:
        rel = self._release
        if rel is None or not updater.is_newer(rel.version):
            return
        if not messagebox.askyesno(WINDOW_TITLE, f"要更新到 v{rel.version} 嗎？\n"
                                   "圖示會暫時消失，幾秒後自動重新開啟；設定和登入資料都會保留。"):
            return
        self.btn_install.state(["disabled"])
        self.btn_check_upd.state(["disabled"])

        def work():
            updater.prepare_and_install(rel, lambda m: self._ui(lambda: self.update_var.set("● " + m)))
            return True

        def done(res) -> None:
            def ui():
                if isinstance(res, Exception):
                    self.update_var.set(f"✖ 更新失敗：{res}")
                    self.btn_install.state(["!disabled"])
                    self.btn_check_upd.state(["!disabled"])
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

    def _copy(self, text: str, var: "tk.StringVar | None" = None) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        (var or self.codex_var).set(f"● 已複製：{text}")

    # ── Gemini ─────────────────────────────────────────────
    def _accounts(self) -> list[dict]:
        return self.s["gemini_accounts"]

    def _refresh_gemini_accounts(self, select_id: str | None = None) -> None:
        accs = self._accounts()
        self.cb_gacc["values"] = [a["name"] for a in accs]
        cur = select_id or self._sel_id()
        idx = next((i for i, a in enumerate(accs) if a["id"] == cur), 0)
        self.cb_gacc.current(idx)
        self._show_gemini_status()

    def _sel(self) -> dict:
        accs = self._accounts()
        i = self.cb_gacc.current() if hasattr(self, "cb_gacc") else 0
        return accs[i] if 0 <= i < len(accs) else accs[0]

    def _sel_id(self) -> str:
        return self._sel()["id"] if hasattr(self, "cb_gacc") and self.cb_gacc.current() >= 0 else acc.DEFAULT_ID

    def _show_gemini_status(self) -> None:
        a = self._sel()
        self.btn_gremove.state(["disabled"] if a["id"] == acc.DEFAULT_ID else ["!disabled"])
        if a["id"] in self._gemini_status:
            self.gemini_var.set(self._gemini_status[a["id"]])
        elif acc.profile_dir(a["id"]).is_dir():
            self.gemini_var.set("● 已有登入資料，按「檢查登入」確認目前狀態。")
        else:
            self.gemini_var.set("● 尚未登入：按「開啟登入視窗」開始。")

    def _set_gstatus(self, aid: str, text: str) -> None:
        self._gemini_status[aid] = text
        if self._sel_id() == aid:
            self.gemini_var.set(text)

    def _name_taken(self, name: str, own_id: str = "") -> bool:
        name = name.strip()[:acc.MAX_NAME]
        taken = any(a["name"] == name and a["id"] != own_id for a in self._accounts())
        if taken:
            messagebox.showinfo(WINDOW_TITLE, f"已經有叫「{name}」的帳號，請換一個名稱。")
        return taken

    def gemini_add(self) -> None:
        accs = self._accounts()
        if len(accs) >= acc.MAX_ACCOUNTS:
            messagebox.showinfo(WINDOW_TITLE, f"最多 {acc.MAX_ACCOUNTS} 個帳號。")
            return
        name = simpledialog.askstring(WINDOW_TITLE, "新帳號的名稱（例如：工作、副帳號）：", parent=self)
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
        name = simpledialog.askstring(WINDOW_TITLE, "新的名稱：", initialvalue=a["name"], parent=self)
        if not name or not name.strip() or self._name_taken(name, a["id"]):
            return
        accs = [dict(x, name=name.strip()[:acc.MAX_NAME]) if x["id"] == a["id"] else x for x in self._accounts()]
        self._save(gemini_accounts=accs)
        self._refresh_gemini_accounts(a["id"])

    def gemini_remove(self) -> None:
        a = self._sel()
        if a["id"] == acc.DEFAULT_ID or self._login_open(a["id"]):
            return
        if not messagebox.askyesno(WINDOW_TITLE, f"要移除「{a['name']}」嗎？\n會刪除這個帳號的專用 Chrome 設定檔（登入資料）。"):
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
        self.btn_gcheck.state(["disabled"])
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
                              self.btn_gcheck.state(["!disabled"])))

        sc.run_in_thread(work, done)

    def gemini_logout(self) -> None:
        a = self._sel()
        aid, key, profile = a["id"], acc.icon_key(a["id"]), acc.profile_dir(a["id"])
        if not profile.is_dir():
            self._set_gstatus(aid, "● 目前沒有登入。")
            return
        if self._login_open(aid):
            return
        if not messagebox.askyesno(WINDOW_TITLE, f"要登出「{a['name']}」嗎？\n會刪除這個帳號的專用 Chrome 設定檔（不影響你平常用的 Chrome）。"):
            return
        sc.set_pause(key, True)
        self.btn_glogout.state(["disabled"])
        self._set_gstatus(aid, "● 登出中…")

        def work():
            from .providers.gemini import delete_profile
            return delete_profile(profile)

        def done(res) -> None:
            sc.set_pause(key, False)
            cfg.request("refresh", "gemini")
            text = ("✔ 已登出。這個帳號的圖示會自動隱藏。" if res is True else
                    "✖ 有檔案正在使用中，沒刪乾淨。請關閉相關的 Chrome 視窗後再按一次「登出」。")
            self._ui(lambda: (self._set_gstatus(aid, text), self.btn_glogout.state(["!disabled"])))

        sc.run_in_thread(work, done)

    # ── Codex / Claude ─────────────────────────────────────
    def check_codex(self) -> None:
        from .providers.codex import fetch
        self._check(self.codex_var, fetch, "codex")

    def check_antigravity(self) -> None:
        from .providers.antigravity import fetch
        self._check(self.agy_var, fetch, "antigravity")

    def _check(self, var: tk.StringVar, work, provider: str) -> None:
        var.set("● 檢查中…")

        def done(res) -> None:
            ok, text = sc.describe(res) if not isinstance(res, Exception) else (False, f"檢查失敗：{res}")
            if ok:                      # 只請那一家更新：不然每次打開設定頁，Gemini 都會多開好幾次 Chrome
                cfg.request("refresh", provider)
            self._ui(lambda: var.set(("✔ " if ok else "✖ ") + text))

        sc.run_in_thread(work, done)

    def check_claude(self) -> None:
        self.claude_var.set("● 檢查中…")
        self.btn_ccheck.state(["disabled"])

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
                self.btn_ccheck.state(["!disabled"])
                if old:
                    self.old_tool_var.set("⚠ 舊的 Usage Monitor for Claude 還在執行。兩個程式一起查用量，容易被暫時限制，"
                                          "請關掉它，並取消它的開機自動啟動。")
                    self.old_tool_label.pack(anchor="w", padx=10, pady=(0, 8))
                else:
                    self.old_tool_label.pack_forget()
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
