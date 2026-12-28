"""設定頁用的深色元件：開關、單選、分段選擇、數字加減、狀態列、對話框。

都是 tkinter 內建元件加上 Pillow 畫的小圖，沒有另外的套件；全部可以用 Tab 選到、空白鍵或 Enter 操作。
"""
from __future__ import annotations

import base64
import io
import tkinter as tk
from typing import Callable, Optional

from PIL import Image, ImageDraw

from . import theme as th
from .theme import BG, DIM, EDGE, FAINT, FG, LINE, PANEL, RAISED, Look

K = 4                                     # 先畫大再縮小，邊緣才平滑


def photo(master: tk.Misc, img: Image.Image) -> tk.PhotoImage:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return tk.PhotoImage(master=master, data=base64.b64encode(buf.getvalue()))


def _switch_image(look: Look, on: bool, bg: str) -> Image.Image:
    w, h = look.px(38), look.px(20)
    img = Image.new("RGB", (w * K, h * K), bg)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w * K - 1, h * K - 1], h * K // 2, fill=FG if on else RAISED,
                        outline=FG if on else EDGE, width=max(1, look.px(1)) * K)
    m, r = h * K // 2, look.px(6) * K
    x = w * K - m if on else m
    d.ellipse([x - r, m - r, x + r, m + r], fill=BG if on else DIM)
    return img.resize((w, h), Image.LANCZOS)


def _radio_image(look: Look, on: bool, bg: str) -> Image.Image:
    s = look.px(16)
    img = Image.new("RGB", (s * K, s * K), bg)
    d = ImageDraw.Draw(img)
    d.ellipse([K, K, s * K - K, s * K - K], outline=FG if on else EDGE, width=max(1, look.px(1.4)) * K)
    if on:
        m, r = s * K // 2, look.px(4) * K
        d.ellipse([m - r, m - r, m + r, m + r], fill=FG)
    return img.resize((s, s), Image.LANCZOS)


class _Pick(tk.Frame):
    """一行文字加一個小圖，整行都能按。"""

    def __init__(self, parent, look: Look, text: str, make, side: str, wrap: int) -> None:
        bg = parent["bg"]
        super().__init__(parent, bg=bg, cursor="hand2", takefocus=True, highlightthickness=1,
                         highlightbackground=bg, highlightcolor=EDGE)
        self._imgs = [photo(self, make(look, v, bg)) for v in (False, True)]
        self.pic = tk.Label(self, image=self._imgs[0], bg=bg, bd=0)
        self.pic.pack(side=side, padx=(0, look.px(6)) if side == "left" else look.px(4), pady=look.px(5), anchor="n" if side == "left" else "center")
        self.lbl = tk.Label(self, text=text, bg=bg, fg=FG, font=look.text, justify="left", anchor="w", wraplength=wrap)
        self.lbl.pack(side="left", fill="x", expand=True, padx=(0, look.px(6)), pady=look.px(3))
        self.enabled = True
        for w in (self, self.pic, self.lbl):
            w.bind("<Button-1>", lambda _e: self._press())
        for key in ("<space>", "<Return>"):
            self.bind(key, lambda _e: self._press())

    def _press(self) -> None:
        if self.enabled:
            self.focus_set()
            self.pressed()

    def pressed(self) -> None:
        raise NotImplementedError

    def show(self, on: bool) -> None:
        self.pic.configure(image=self._imgs[bool(on)])

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        self.lbl.configure(fg=FG if on else FAINT)
        self.configure(cursor="hand2" if on else "arrow", takefocus=on)


class Switch(_Pick):
    def __init__(self, parent, look: Look, text: str, var: tk.BooleanVar, wrap: int = 400) -> None:
        super().__init__(parent, look, text, _switch_image, "right", wrap)
        self.var = var
        var.trace_add("write", lambda *_a: self.show(var.get()))
        self.show(var.get())

    def pressed(self) -> None:
        self.var.set(not self.var.get())


class Radio(_Pick):
    def __init__(self, parent, look: Look, text: str, var: tk.StringVar, value: str, wrap: int = 420) -> None:
        super().__init__(parent, look, text, _radio_image, "left", wrap)
        self.var, self.value = var, value
        var.trace_add("write", lambda *_a: self.show(var.get() == value))
        self.show(var.get() == value)

    def pressed(self) -> None:
        if self.var.get() != self.value:
            self.var.set(self.value)


class Segmented(tk.Frame):
    """幾個選項並排，選到的那個反白。"""

    def __init__(self, parent, look: Look, options: list[tuple[str, object]], value, cmd: Callable) -> None:
        super().__init__(parent, bg=EDGE)
        self._cmd, self.value = cmd, value
        self._btns = {}
        for text, v in options:
            b = tk.Button(self, text=text, font=look.small, relief="flat", bd=0, padx=look.px(12), pady=look.px(4),
                          cursor="hand2", highlightthickness=0, command=lambda v=v: self.pick(v))
            b.pack(side="left", padx=1, pady=1)
            self._btns[v] = b
        self._paint()

    def pick(self, v) -> None:
        if v != self.value:
            self.value = v
            self._paint()
            self._cmd(v)

    def _paint(self) -> None:
        for v, b in self._btns.items():
            on = v == self.value
            b.configure(bg=FG if on else PANEL, fg=BG if on else FG,
                        activebackground=FG if on else RAISED, activeforeground=BG if on else FG)


class Stepper(tk.Frame):
    """− 數字 ＋：可以直接打字，也可以按住不放。"""

    def __init__(self, parent, look: Look, var: tk.StringVar, cmd: Callable[[], None]) -> None:
        super().__init__(parent, bg=EDGE)
        self.var, self._cmd = var, cmd

        def btn(text, step):
            return tk.Button(self, text=text, font=look.text, bg=RAISED, fg=FG, activebackground=EDGE,
                             activeforeground=FG, relief="flat", bd=0, width=2, cursor="hand2", highlightthickness=0,
                             repeatdelay=350, repeatinterval=60, command=lambda: self._step(step))
        btn("−", -1).pack(side="left", padx=1, pady=1, fill="y")
        e = tk.Entry(self, textvariable=var, width=4, justify="center", font=look.num, bg=PANEL, fg=FG,
                     insertbackground=FG, relief="flat", bd=0, highlightthickness=0)
        e.pack(side="left", ipady=look.px(4))
        btn("＋", 1).pack(side="left", padx=1, pady=1, fill="y")
        for ev in ("<FocusOut>", "<Return>"):
            e.bind(ev, lambda _e: cmd())

    def _step(self, d: int) -> None:
        try:
            v = int(self.var.get()) + d
        except ValueError:
            v = 0
        self.var.set(str(max(0, min(99, v))))
        self._cmd()


class StatusBox(tk.Frame):
    """一段狀態文字，左邊的色條表示好壞。文字開頭的記號（✔ ✖ ⚠ ★ ●）決定顏色。"""

    COLORS = {"✔": th.GOOD, "✖": th.CRIT, "⚠": th.WARN, "★": th.WARN}

    def __init__(self, parent, look: Look, text: str = "", wrap: int = 420,
                 on_color: Optional[Callable[[str], None]] = None) -> None:
        super().__init__(parent, bg=PANEL)
        self._on_color = on_color
        self.bar = tk.Frame(self, bg=EDGE, width=look.px(3))
        self.bar.pack(side="left", fill="y")
        self.lbl = tk.Label(self, bg=PANEL, fg=FG, font=look.text, justify="left", anchor="w", wraplength=wrap)
        self.lbl.pack(side="left", fill="x", expand=True, padx=look.px(12), pady=look.px(8))
        self.set(text)

    def set(self, text: str) -> None:
        color = self.COLORS.get(text[:1], EDGE)
        self.bar.configure(bg=color)
        self.lbl.configure(text=text[1:].strip() if text[:1] in "✔✖⚠★●" else text)
        if self._on_color:
            self._on_color(color)


class Dialog(tk.Toplevel):
    """深色對話框。ask_text 回傳輸入的文字（取消是 None）；confirm 回傳 True／False；notice 只有確定。"""

    def __init__(self, parent: tk.Tk, look: Look, title: str, text: str, ok: str, cancel: Optional[str],
                 initial: Optional[str] = None, danger: bool = False) -> None:
        super().__init__(parent, bg=BG, highlightthickness=1, highlightbackground=EDGE, highlightcolor=EDGE)
        self.withdraw()
        self.title(title)
        self.resizable(False, False)
        self.transient(parent)
        self.result: object = None
        box = tk.Frame(self, bg=BG)
        box.pack(padx=look.px(20), pady=look.px(16))
        tk.Label(box, text=text, bg=BG, fg=FG, font=look.text, justify="left", anchor="w",
                 wraplength=look.px(340)).pack(anchor="w", fill="x")
        self.entry = None
        if initial is not None:
            line = tk.Frame(box, bg=EDGE)
            line.pack(fill="x", pady=(look.px(12), 0))
            self.entry = tk.Entry(line, font=look.text, bg=PANEL, fg=FG, insertbackground=FG, relief="flat", bd=0,
                                  highlightthickness=0, width=34, selectbackground=FG, selectforeground=BG)
            self.entry.insert(0, initial)
            self.entry.select_range(0, "end")
            self.entry.pack(fill="x", padx=1, pady=1, ipady=look.px(6), ipadx=look.px(6))
        row = tk.Frame(box, bg=BG)
        row.pack(anchor="e", pady=(look.px(16), 0))
        if cancel:
            th.button(row, look, cancel, self.destroy).pack(side="left", padx=(0, look.px(8)))
        go = th.button(row, look, ok, self._ok, bg=th.CRIT if danger else FG, fg=BG)
        go.pack(side="left")
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        th.dark_titlebar(self)
        self.deiconify()
        (self.entry or go).focus_force()
        self._grab()

    def _grab(self) -> None:
        """對話框開著時不能按到後面的視窗。視窗還沒真的出現時會失敗，稍後再試。"""
        try:
            self.grab_set()
        except tk.TclError:
            self.after(30, self._grab)

    def _ok(self) -> None:
        self.result = self.entry.get() if self.entry else True
        self.destroy()


def ask_text(parent, look: Look, title: str, text: str, initial: str = "") -> Optional[str]:
    d = Dialog(parent, look, title, text, "確定", "取消", initial=initial)
    parent.wait_window(d)
    return d.result  # type: ignore[return-value]


def confirm(parent, look: Look, title: str, text: str, ok: str, danger: bool = False) -> bool:
    d = Dialog(parent, look, title, text, ok, "取消", danger=danger)
    parent.wait_window(d)
    return bool(d.result)


def notice(parent, look: Look, title: str, text: str) -> None:
    parent.wait_window(Dialog(parent, look, title, text, "知道了", None))


def hairline(parent) -> tk.Frame:
    return tk.Frame(parent, bg=LINE, height=1)
