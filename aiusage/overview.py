"""總覽視窗要顯示什麼（純邏輯，不含畫面）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from . import settings as cfg
from . import status_store
from .accounts import icon_key
from .forecast import describe, forecast
from .model import ProviderStatus, UsageWindow
from .tray.logic import LEVEL_CRIT, level, status_text


@dataclass
class Row:
    label: str
    used: float
    level: str                     # ok / warn / crit（百分比文字的顏色）
    left: str                      # 多久後重設（短）
    reset: str                     # 重設時間（完整，滑鼠移上去才顯示）
    pace: str                      # 預測的一句話；要警告時才直接顯示
    pace_warn: bool
    marker: Optional[float]        # 時間標記的位置 0~1
    projected: Optional[float] = None   # 照目前速度，重設時會到幾 %（可能超過 100）；None＝不預測


@dataclass
class Section:
    title: str
    provider: str = ""             # claude / gemini / codex / antigravity（決定代表色）
    plan: str = ""
    right: str = ""                # 「14:02 更新」
    rows: list[Row] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problem: str = ""
    stale: bool = False            # 這次沒讀到：標題前畫紅色 ✕；有上次的數字就變灰顯示


_SHORT_LABEL = {"目前用量": "5 小時", "每週上限": "每週"}      # Gemini 用量頁的說法，統一成跟其他家一樣


def row_tip(r: Row) -> str:
    """滑鼠移到那一行時顯示的完整說明。"""
    lines = [f"{r.label}：已用 {r.used:g}%", r.reset]
    if r.pace:
        lines.append(r.pace)
    if r.marker is not None:
        lines.append(f"白線＝這段時間已過 {r.marker * 100:.0f}%")
    if r.projected is not None and r.projected > r.used:
        lines.append("淡色刻度＝照目前速度會再用到的部分")
    return "\n".join(lines)


def fmt_left(seconds: float) -> str:
    m = max(0, int(seconds // 60))
    d, h, m = m // 1440, m % 1440 // 60, m % 60
    if d:
        return f"{d} 天 {h} 小時"
    return f"{h} 小時 {m} 分" if h else f"{m} 分"


def short_left(seconds: float) -> str:
    return fmt_left(seconds).replace(" 小時", "時").replace(" ", "")


def make_row(w: UsageWindow, measured_at: Optional[datetime], now: datetime) -> Row:
    if w.resets_at and w.resets_at <= now:      # 讀到之後已經重設過，舊數字不能再拿來預測
        return Row(w.label, w.used_percent, level(w.remaining_percent), "已重設", "已到重設時間，等下次更新", "", False, None)
    f = forecast(w, measured_at)
    pace, warn = describe(w, f)
    if w.resets_at:
        fmt = "%H:%M" if w.resets_at.date() == now.date() else "%m/%d %H:%M"
        seconds = (w.resets_at - now).total_seconds()
        left = short_left(seconds)
        reset = f"{fmt_left(seconds)}後重設（{w.resets_at.strftime(fmt)}）"
    else:
        left = "—"
        reset = f"重設：{w.resets_raw}" if w.resets_raw else "還沒開始計時"
    at_now = forecast(w, now)
    return Row(w.label, w.used_percent, LEVEL_CRIT if warn else level(w.remaining_percent),
               left, reset, pace, warn, at_now.elapsed if at_now else None, f.projected if f else None)


def make_section(name: str, cur: ProviderStatus, last_ok: Optional[ProviderStatus], now: datetime) -> Section:
    sec = Section(name, cur.provider)
    sec.stale = cur.status != "ok"           # 不管什麼原因，讀不到就打叉
    if cur.status == "login_required" and "過期" not in cur.message:      # 沒登入或已登出：不顯示舊數字
        sec.right = "讀取失敗"
        sec.problem = f"{cur.message or '尚未登入'}（按下面的「設定」登入）"
        return sec
    shown = last_ok if sec.stale else cur
    if shown is None:
        sec.right = "讀取失敗"
        sec.problem = cur.message if "過期" in cur.message else status_text(cur)
        return sec
    if cur.status == "verify_required" or "過期" in cur.message:     # 只留使用者要動手處理的說明
        sec.problem = cur.message
    sec.plan = shown.plan.title()
    groups = shown.parts or [("", shown)]                           # Antigravity：每組模型各有兩個上限
    for gname, p in groups:
        for w in p.windows:
            r = make_row(w, shown.fetched_at, now)
            r.label = f"{gname} {_SHORT_LABEL.get(r.label, r.label)}".strip()
            if sec.stale:                                           # 舊數字不能拿來預測
                r.pace, r.pace_warn, r.marker, r.projected = "", False, None, None
            sec.rows.append(r)
    sec.notes = list(shown.notes)
    t = shown.fetched_at
    if t:
        at = f"{t:%H:%M}" if t.date() == now.date() else f"{t:%m/%d %H:%M}"
        sec.right = f"讀取失敗，{at} 的資料" if sec.stale else f"{at} 更新"
    return sec


def gemini_title(name: str) -> str:
    return name if name.lower().startswith("gemini") else f"Gemini（{name}）"


def build(s: dict, now: Optional[datetime] = None) -> list[Section]:
    """依設定裡開啟的圖示，組出每一區。"""
    now = now or datetime.now().astimezone()
    names = {icon_key(a["id"]): gemini_title(a["name"]) for a in s["gemini_accounts"]}
    out: list[Section] = []
    for key in cfg.icon_keys(s):
        name = names.get(key) or cfg.PROVIDER_NAMES.get(key, key)
        data = status_store.load(key)
        if data is None:
            out.append(Section(name, key.split("-")[0], problem="讀取中…"))
            continue
        cur, last_ok = data
        if cur.status == "not_running" and last_ok is None:
            continue                             # 沒裝或從沒讀到過 Antigravity：不佔位置
        if key == "antigravity" or not cur.parts:
            out.append(make_section(name, cur, last_ok, now))
            continue
        old = dict(last_ok.parts) if last_ok else {}
        for pname, p in cur.parts:               # 合併顯示的 Gemini：一個帳號一區
            prev = old.get(pname)
            out.append(make_section(gemini_title(pname), p,
                                    prev if prev and prev.status == "ok" else None, now))
    return out
