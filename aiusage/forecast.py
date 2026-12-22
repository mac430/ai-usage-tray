"""用量預測（純計算）：照這段週期到目前為止的平均速度，重設前會不會用完。

算法與 usage-monitor-for-claude（MIT）的預測相同概念：
    重設時會到的 % ＝ 已用 % ÷ 這段週期已經過的時間比例
用量通常是一陣一陣的，所以只當作概估；剛重設時資料太少，不預測。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from .model import UsageWindow

MIN_ELAPSED = 0.05
WEEKDAYS = "一二三四五六日"


@dataclass
class Forecast:
    elapsed: float                           # 這段週期已過的比例 0~1（畫時間標記用）
    projected: Optional[float] = None        # 重設時預計已用 %（可能超過 100）；None＝資料太少
    runs_out_at: Optional[datetime] = None   # 重設前就會用完的話，預計什麼時候


def forecast(w: UsageWindow, measured_at: Optional[datetime]) -> Optional[Forecast]:
    """measured_at 是讀到這筆用量的時間。缺重設時間或週期長度、或時間對不上，就回傳 None。"""
    if not w.resets_at or not w.period_seconds or measured_at is None:
        return None
    start = w.resets_at - timedelta(seconds=w.period_seconds)
    elapsed = (measured_at - start).total_seconds() / w.period_seconds
    if not 0 <= elapsed < 1:
        return None
    if elapsed < MIN_ELAPSED or w.used_percent >= 100:
        return Forecast(elapsed)
    rate = w.used_percent / elapsed
    end = start + timedelta(seconds=w.period_seconds * 100 / rate) if rate > 100 else None
    return Forecast(elapsed, rate, end)


def describe(w: UsageWindow, f: Optional[Forecast]) -> tuple[str, bool]:
    """回傳（一句話, 是否要警告）。沒有可說的就回傳空字串。"""
    if w.used_percent >= 100:
        return "已用完，等重設", True
    if f is None:
        return "", False
    if f.projected is None:
        return "剛重設，資料還太少", False
    if f.runs_out_at:
        return f"照目前速度，{_when(f.runs_out_at, w.period_seconds or 0)}用完", True
    return f"照目前速度夠用，重設時約 {f.projected:.0f}%", False


def _when(t: datetime, period: int) -> str:
    """長週期只講到哪一天的哪個時段，短週期講到 5 分鐘；再細就超過這個估計的準度了。"""
    if period >= 8 * 86400:
        return f"約 {t:%m/%d} "
    if period >= 86400:
        part = ("凌晨", "上午", "下午", "晚上")[t.hour // 6]
        return f"約週{WEEKDAYS[t.weekday()]}{part}"
    t = t.replace(minute=t.minute // 5 * 5, second=0, microsecond=0)
    return f"約 {t:%H:%M} "
