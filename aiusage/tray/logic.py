"""托盤顯示用的純邏輯（不依賴 Windows / pystray，可在任何系統測試）。"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Optional

from ..forecast import describe, forecast
from ..model import ProviderStatus, UsageWindow

LEVEL_OK, LEVEL_WARN, LEVEL_CRIT = "ok", "warn", "crit"

# 以「剩餘 %」判斷顏色與警示
WARN_REMAINING = 40.0      # 低於此值：黃色
CRIT_REMAINING = 15.0      # 低於此值：紅色
ALERT_THRESHOLDS = (20.0, 5.0)   # 剩餘 ≤20%、≤5% 時各通知一次（即已用 80%、95%）

STALE_AFTER_SECONDS = 2 * 3600   # 連續失敗超過 2 小時，才改顯示「!」


def level(remaining: float) -> str:
    if remaining < CRIT_REMAINING:
        return LEVEL_CRIT
    if remaining < WARN_REMAINING:
        return LEVEL_WARN
    return LEVEL_OK


def fmt_reset(w: UsageWindow, now: Optional[datetime] = None) -> str:
    if not w.resets_at:
        return w.resets_raw or "?"
    t = w.resets_at
    now = now or datetime.now(t.tzinfo)
    if t.date() == now.date():
        return t.strftime("%H:%M")
    return t.strftime("%m/%d %H:%M")


def reset_note(w: UsageWindow, now: Optional[datetime] = None) -> str:
    if not w.resets_at and not w.resets_raw:       # 還沒開始用，伺服器就不給重設時間
        return "還沒開始計時"
    return f"{fmt_reset(w, now)} 重設"


def clip(text: str, limit: int) -> str:
    """Windows 的長度限制以 UTF-16 計算，表情符號一個算兩個；超過會直接出錯。"""
    return text.encode("utf-16-le")[: limit * 2].decode("utf-16-le", "ignore")


def fmt_remaining(w: UsageWindow) -> str:
    return f"{w.remaining_percent:g}%"


def fmt_pct(w: UsageWindow, show_used: bool) -> str:
    """回傳『已用 X%』或『剩 X%』。"""
    return f"已用 {w.used_percent:g}%" if show_used else f"剩 {w.remaining_percent:g}%"


def tooltip(name: str, st: ProviderStatus, stale: bool = False, show_used: bool = True) -> str:
    """Windows 托盤提示最多約 127 字元，這裡刻意精簡。"""
    if st.parts:
        return _combined_tooltip(name, st, stale, show_used)
    head = f"{name} {st.plan.title()}".strip()
    if st.status != "ok" and not st.windows:
        return clip(f"{head}：{status_text(st)}", 127)
    s, w = st.window("session"), st.window("weekly")
    parts = [head]
    if s:
        parts.append(f"{s.label} {fmt_pct(s, show_used)}（{reset_note(s)}）")
    if w:
        parts.append(f"{w.label} {fmt_pct(w, show_used)}（{reset_note(w)}）")
    if stale:
        parts.append("資料可能過期")
    return clip("\n".join(parts), 127)


def _short_pct(w: UsageWindow, show_used: bool) -> str:
    return f"{(w.used_percent if show_used else w.remaining_percent):g}%"


_SHORT_STATUS = {"login_required": "未登入", "verify_required": "需要驗證", "not_running": "沒有開"}


def _combined_tooltip(name: str, st: ProviderStatus, stale: bool, show_used: bool) -> str:
    """合併顯示：每個帳號一行「名稱 目前／每週」。提示最多 127 字，所以寫得很短。"""
    lines = [f"{name}（{'已使用' if show_used else '剩餘'}：目前／每週）"]
    for pname, p in st.parts:
        s, w = p.window("session"), p.window("weekly")
        if p.status == "ok" and (s or w):
            lines.append(f"{pname} {_short_pct(s, show_used) if s else '-'}／{_short_pct(w, show_used) if w else '-'}")
        else:
            lines.append(f"{pname} {_SHORT_STATUS.get(p.status, '讀取失敗')}")
    if stale:
        lines.append("資料可能過期")
    return clip("\n".join(lines), 127)


def status_text(st: ProviderStatus) -> str:
    return {
        "login_required": "需要重新登入",
        "verify_required": "需要驗證",
        "not_running": "沒有開",
        "parse_error": "讀不懂頁面",
        "error": "讀取失敗",
    }.get(st.status, st.status) + (f"（{st.message}）" if st.message else "")


def menu_lines(st: ProviderStatus, now: Optional[datetime] = None, show_used: bool = True) -> list[str]:
    """右鍵選單上方的（不可點）資訊列。"""
    lines: list[str] = []
    if st.parts:
        for pname, p in st.parts:
            if not p.windows:
                lines.append(f"{pname}：{status_text(p)}")
            for w in p.windows:
                lines.append(f"{pname}｜{w.label}：已用 {w.used_percent:g}%（剩 {fmt_remaining(w)}），"
                             f"{reset_note(w, now)}")
        if st.fetched_at:
            lines.append(f"更新於 {st.fetched_at.strftime('%H:%M:%S')}")
        return lines
    for w in st.windows:
        lines.append(f"{w.label}：已用 {w.used_percent:g}%（剩 {fmt_remaining(w)}），{reset_note(w, now)}")
    lines += st.notes
    if st.status != "ok":
        lines.append(status_text(st))
    if st.fetched_at:
        lines.append(f"更新於 {st.fetched_at.strftime('%H:%M:%S')}")
    return lines


@dataclass
class AlertTracker:
    """剩餘額度跌破門檻時各通知一次；額度重設（剩餘明顯回升）後重新武裝。"""
    name: str
    thresholds: tuple[float, ...] = ALERT_THRESHOLDS
    _fired: dict[str, set[float]] = field(default_factory=dict)
    _last_remaining: dict[str, float] = field(default_factory=dict)

    def update(self, st: ProviderStatus) -> list[tuple[str, str]]:
        events: list[tuple[str, str]] = []
        if st.status != "ok":
            return events
        for w in st.windows:
            rem = w.remaining_percent
            fired = self._fired.setdefault(w.key, set())
            last = self._last_remaining.get(w.key)
            if last is None:   # 第一次看到：已低於門檻的視為「已通知過」，避免啟動就跳通知
                fired.update(th for th in self.thresholds if rem <= th)
                self._last_remaining[w.key] = rem
                continue
            if last is not None and rem > last + 10:       # 視為額度已重設
                if last <= max(self.thresholds) and rem >= 50:
                    events.append((f"{self.name} 額度已重設", f"{w.label}剩餘 {rem:g}%"))
                fired.clear()
            newly = [th for th in self.thresholds if rem <= th and th not in fired]
            if newly:
                fired.update(newly)   # 同時跨過多個門檻，只發一則通知
                events.append((f"{self.name} 額度剩 {rem:g}%",
                               f"{w.label}已用 {w.used_percent:g}%，{reset_note(w)}"))
            self._last_remaining[w.key] = rem
        return events


FORECAST_MIN_ELAPSED = 0.15      # 週期過了這麼多才預測得準；比總覽上的提示嚴格，免得一開始用得多就跳通知
FORECAST_MIN_PROJECTED = 110.0   # 重設時預計超過這個 % 才通知；剛好用完的不吵


@dataclass
class ForecastTracker:
    """照目前速度會提早用完時通知，每個上限在每次重設前最多一次。
    連續兩次讀到都會提早用完才通知；已經低於剩餘門檻的不重複講（那邊會通知）。
    notified 記到檔案裡，重新開機後同一期不會再通知一次。"""
    name: str
    warn_remaining: float = ALERT_THRESHOLDS[0]
    notified: dict[str, str] = field(default_factory=dict)      # 上限代號 → 通知過的那一期的重設時間
    _pending: dict[str, datetime] = field(default_factory=dict)

    def _done(self, w: UsageWindow) -> bool:
        try:
            old = datetime.fromisoformat(self.notified[w.key])
            return abs((w.resets_at - old).total_seconds()) < (w.period_seconds or 0) / 2
        except (KeyError, ValueError, TypeError):
            return False

    def update(self, st: ProviderStatus) -> list[tuple[str, str]]:
        events: list[tuple[str, str]] = []
        if st.status != "ok":
            return events
        for w in st.windows:
            f = forecast(w, st.fetched_at)
            if (f is None or f.runs_out_at is None or f.elapsed < FORECAST_MIN_ELAPSED
                    or f.projected < FORECAST_MIN_PROJECTED or w.remaining_percent <= self.warn_remaining
                    or self._done(w)):
                self._pending.pop(w.key, None)
                continue
            first = self._pending.setdefault(w.key, st.fetched_at)
            if first == st.fetched_at:                 # 第一次看到，等下一次讀取確認
                continue
            self._pending.pop(w.key)
            self.notified[w.key] = w.resets_at.isoformat()
            events.append((f"{self.name} 可能會提早用完",
                           f"{w.label}已用 {w.used_percent:g}%。{describe(w, f)[0]}，{reset_note(w)}。"))
        return events


def keep_last_ok(prev: Optional[ProviderStatus], st: ProviderStatus) -> Optional[ProviderStatus]:
    """更新「最近一次成功的資料」。合併多個帳號時，這次沒讀到的帳號沿用它自己上次的數字。"""
    if st.status != "ok":
        return prev
    if not st.parts or prev is None or not prev.parts:
        return st
    old = {n: p for n, p in prev.parts if p.status == "ok"}
    return replace(st, parts=[
        (n, old[n] if n in old and p.status not in ("ok", "login_required") else p) for n, p in st.parts])


def should_hide(current: Optional[ProviderStatus]) -> bool:
    """沒登入（或登入失效）、或對應的程式沒開時，整個圖示隱藏；可以讀了會自動出現。"""
    return current is not None and current.status in ("login_required", "not_running")


def pick_display(current: ProviderStatus, last_ok: Optional[ProviderStatus],
                 now: datetime) -> tuple[Optional[ProviderStatus], bool, str]:
    """決定圖示要畫什麼。回傳 (要畫的資料, 是否過期, 失敗時的符號)。
    - 本次成功：畫本次資料。
    - 本次失敗但 2 小時內有成功過：畫上次資料並標為過期。
    - 其他：不畫數字，畫符號（要使用者處理的「!」，其他「?」）。"""
    if current.status == "ok":
        return current, False, ""
    symbol = "!" if current.status in ("login_required", "verify_required") else "?"
    if last_ok and last_ok.fetched_at and \
            (now - last_ok.fetched_at).total_seconds() <= STALE_AFTER_SECONDS and \
            current.status != "login_required":
        return last_ok, True, symbol
    return None, False, symbol


MAX_BACKOFF_SECONDS = 30 * 60
LOGIN_RECHECK_SECONDS = 30 * 60
VERIFY_RECHECK_SECONDS = 3600 + 30
NOT_RUNNING_RECHECK_SECONDS = 60


def verify_names(name: str, st: ProviderStatus) -> set[str]:
    """哪些帳號被要求驗證（發通知用）。"""
    return {n for n, p in (st.parts or [(name, st)]) if p.status == "verify_required"}


def next_interval(status: str, base: int, current: int) -> int:
    """下一次輪詢的間隔（秒）。成功：回到基本間隔；需要登入：拉長（等使用者處理）；
    其他失敗：每次加倍，最長 30 分鐘。"""
    if status == "ok":
        return base
    if status == "login_required":
        return LOGIN_RECHECK_SECONDS
    if status == "not_running":            # 只是看本機有沒有開，很輕，開了之後要快點出現
        return NOT_RUNNING_RECHECK_SECONDS
    if status == "verify_required":        # 暫停期滿再試（真正的暫停在 providers/gemini.py）
        return VERIFY_RECHECK_SECONDS
    return min(max(current, base) * 2, MAX_BACKOFF_SECONDS)
