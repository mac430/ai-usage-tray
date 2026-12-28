"""用量紀錄：每家每天用了多少，只存在這台電腦（history-<key>.json），保留一年。

- 用最長的那個上限（通常是每週；Codex Go 是每月）計算，單位是「那個上限的 %」。
- 每次讀到新數字就跟上次比，多出來的算在讀到的那一天；程式沒開的那幾天會算在下次打開的那天。
- 過了重設時間就視為新的一期：上一期最後看到的數字記成「上週／上個月用到多少」。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from . import settings as cfg
from .accounts import icon_key
from .model import ProviderStatus, UsageWindow
from .paths import BASE_DIR, read_text, write_text

KEEP_DAYS = 366
SHOW_DAYS = 30
WEEKDAYS = "一二三四五六日"


def history_path(key: str) -> Path:
    return BASE_DIR / f"history-{key}.json"


def base_window(st: ProviderStatus) -> Optional[UsageWindow]:
    """要記錄哪一個上限：每週，沒有的話用週期最長的。"""
    return st.window("weekly") or max(st.windows, key=lambda w: w.period_seconds or 0, default=None)


def add_reading(series: dict, w: UsageWindow, at: datetime) -> dict:
    """把一次讀到的數字併進紀錄，回傳新的紀錄（純計算）。"""
    days, closed = dict(series.get("days") or {}), list(series.get("closed") or [])
    last = series.get("last")
    if last and (series.get("period") or 0) != (w.period_seconds or 0):
        last = None                                       # 換了方案，上限的意義不同：重新開始比
    used, today = w.used_percent, at.date().isoformat()
    delta = 0.0                                           # 第一次讀到只當起點，不算今天用的
    if last:
        old = float(last["used"])
        reset = datetime.fromisoformat(last["resets_at"]) if last.get("resets_at") else None
        half = timedelta(seconds=(w.period_seconds or 7200) / 2)
        moved = reset is not None and (w.resets_at is None or w.resets_at - reset > half)     # 重設時間換成下一期的
        if moved and (at >= reset or used < old):         # 後者：對方提早重設
            closed.append([min(reset, at).isoformat(), old])
            delta = used
        else:
            delta = max(0.0, used - old)                  # 小幅下降是對方修正數字，不倒扣
    days[today] = round(days.get(today, 0.0) + delta, 2)
    oldest = (at.date() - timedelta(days=KEEP_DAYS)).isoformat()
    return {
        "label": w.label, "period": w.period_seconds or 0,
        "last": {"used": used, "resets_at": w.resets_at.isoformat() if w.resets_at else None, "at": at.isoformat()},
        "days": {d: v for d, v in sorted(days.items()) if d >= oldest},
        "closed": [c for c in closed if c[0][:10] >= oldest],
    }


def _clean(s: object) -> dict:
    """檔案被改壞時，只留下看得懂的部分。"""
    if not isinstance(s, dict):
        return {}
    out: dict = {"label": str(s.get("label", "")), "period": s["period"] if isinstance(s.get("period"), int) else 0}
    days = s.get("days")
    out["days"] = {d: float(v) for d, v in days.items() if re.fullmatch(r"\d{4}-\d\d-\d\d", d)
                   and isinstance(v, (int, float)) and v >= 0} if isinstance(days, dict) else {}
    out["closed"] = []
    for c in s.get("closed") if isinstance(s.get("closed"), list) else []:
        try:
            datetime.fromisoformat(c[0]).astimezone()
            out["closed"].append([c[0], float(c[1])])
        except (TypeError, ValueError, IndexError, KeyError):
            pass
    try:
        last = s["last"]
        float(last["used"])
        if last.get("resets_at"):
            datetime.fromisoformat(last["resets_at"]).astimezone()
        out["last"] = last
    except (TypeError, ValueError, KeyError, AttributeError):
        out["last"] = None
    return out


def load(key: str) -> dict:
    """{系列名稱: 紀錄}。一般只有 ""；Antigravity 是每組模型一個。讀不到（被佔用）丟 OSError。"""
    try:
        d = json.loads(read_text(history_path(key)))
        return {str(k): _clean(v) for k, v in d["series"].items()}
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _save(key: str, series: dict) -> None:
    write_text(history_path(key), json.dumps({"series": series}, ensure_ascii=False))


def _groups(st: ProviderStatus) -> list[tuple[str, ProviderStatus]]:
    return st.parts if st.provider == "antigravity" and st.parts else [("", st)]


def record(key: str, st: ProviderStatus, accounts: Optional[list[dict]] = None) -> None:
    """圖示每次更新後呼叫。合併顯示的 Gemini 依帳號分開存，切換顯示方式不影響紀錄。寫不進去就等下次。"""
    try:
        if st.provider == "gemini" and st.parts:
            ids = {a["name"]: a["id"] for a in accounts or []}
            for name, p in st.parts:
                if name in ids:
                    record(icon_key(ids[name]), p)
            return
        if st.status == "login_required" and st.provider == "gemini":
            forget_last(key)                              # 登出了，之後可能換另一個帳號
        if st.status != "ok" or not st.fetched_at:
            return
        series = load(key)
        for name, p in _groups(st):
            w = base_window(p)
            if w:
                series[name] = add_reading(series.get(name, {}), w, st.fetched_at)
        _save(key, series)
    except OSError:
        pass


def forget_last(key: str) -> None:
    series = load(key)
    if any(s.get("last") for s in series.values()):
        _save(key, {n: {**s, "last": None} for n, s in series.items()})


def remove(key: str) -> None:
    try:
        history_path(key).unlink(missing_ok=True)
    except OSError:
        pass


# ── 給畫面用 ───────────────────────────────────────────────
@dataclass
class Block:
    title: str
    provider: str
    headline: str = ""                                    # 「這週 23%・上週用到 41%」
    days: list[tuple[date, Optional[float]]] = field(default_factory=list)     # 由舊到新；None＝那天沒有紀錄
    unit: str = ""                                        # 「每週」：這些 % 是哪個上限的


def _period_words(seconds: int) -> tuple[str, str]:
    if seconds >= 25 * 86400:
        return "這個月", "上個月"
    if seconds >= 6 * 86400:
        return "這週", "上週"
    return "這次", "上次"


def make_block(title: str, provider: str, s: dict, now: datetime) -> Block:
    period = int(s.get("period") or 0)
    this, prev = _period_words(period)
    parts = []
    last = s.get("last")
    reset = datetime.fromisoformat(last["resets_at"]) if last and last.get("resets_at") else None
    closed = [(datetime.fromisoformat(t), v) for t, v in s.get("closed") or []]
    if last and reset and now >= reset:                   # 已經過了重設時間，只是還沒讀到新的
        closed.append((reset, float(last["used"])))
    elif last:
        parts.append(f"{this} {float(last['used']):g}%")
    if closed and (now - closed[-1][0]).total_seconds() <= max(period, 86400):
        parts.append(f"{prev}用到 {closed[-1][1]:g}%")
    days = s.get("days") or {}
    today = now.date()
    span = [today - timedelta(days=i) for i in range(SHOW_DAYS - 1, -1, -1)]
    return Block(title, provider, "・".join(parts), [(d, days.get(d.isoformat())) for d in span],
                 {"這個月": "每月", "這週": "每週"}.get(this, s.get("label", "")))


def fmt_pct(v: float) -> str:
    return f"{round(v, 1):g}%"


def day_tip(d: date, v: Optional[float], unit: str) -> str:
    head = f"{d:%m/%d}（週{WEEKDAYS[d.weekday()]}）"
    return f"{head} 沒有紀錄" if v is None else f"{head} 用了{unit}額度的 {fmt_pct(v)}"


def build(s: dict, now: Optional[datetime] = None) -> list[Block]:
    """依設定裡開啟的平台，每家一塊（Antigravity 有用過的模型組各一塊）。"""
    from .overview import gemini_title
    now = now or datetime.now().astimezone()
    names = {icon_key(a["id"]): gemini_title(a["name"]) for a in s["gemini_accounts"]}
    keys = cfg.icon_keys(s)
    if "gemini" in keys:                                  # 合併顯示時設定裡只有一個圖示，紀錄還是每個帳號一塊
        i = keys.index("gemini")
        keys = keys[:i] + list(names) + [k for k in keys[i:] if k not in names]
    out: list[Block] = []
    for key in keys:
        provider = key.split("-")[0]
        name = names.get(key) or cfg.PROVIDER_NAMES.get(key, key)
        try:
            series = {n: v for n, v in load(key).items() if v.get("days")}
        except OSError:
            series = {}
        if provider == "antigravity":
            used = {n: v for n, v in series.items() if any(v["days"].values()) or (v.get("last") or {}).get("used")}
            series = used or dict(list(series.items())[:1])
            if not series:
                continue                                  # 沒裝或從沒讀到過：不佔位置
            multi = len(series) > 1 or used
            out += [make_block(f"{name} {n}" if multi and n else name, provider, v, now) for n, v in series.items()]
        else:
            out.append(make_block(name, provider, next(iter(series.values()), {}), now))
    return out
