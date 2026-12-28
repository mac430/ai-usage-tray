"""各圖示把最新讀到的狀態寫成 status-<key>.json，總覽視窗直接讀檔，不必另外再查一次。
檔案只有用量與時間，沒有登入資料。"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .model import ProviderStatus, UsageWindow
from .paths import BASE_DIR, read_text, write_text


def status_path(key: str) -> Path:
    return BASE_DIR / f"status-{key}.json"


def _dt(v: Any) -> Optional[datetime]:
    return datetime.fromisoformat(v) if v else None


def _from_dict(d: Optional[dict]) -> Optional[ProviderStatus]:
    if not d:
        return None
    d = dict(d)
    d["windows"] = [UsageWindow(**{**w, "resets_at": _dt(w["resets_at"])}) for w in d["windows"]]
    d["fetched_at"] = _dt(d["fetched_at"])
    d["parts"] = [(name, _from_dict(p)) for name, p in d["parts"]]
    return ProviderStatus(**d)


def save(key: str, current: ProviderStatus, last_ok: Optional[ProviderStatus]) -> None:
    data = {"current": asdict(current), "last_ok": asdict(last_ok) if last_ok else None}
    try:
        write_text(status_path(key), json.dumps(data, ensure_ascii=False, default=datetime.isoformat))
    except OSError:                    # 寫不進去就等下次更新
        pass


def remove(key: str) -> None:
    for p in (status_path(key), _notified_path(key)):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def _notified_path(key: str) -> Path:
    return BASE_DIR / f"notified-{key}.json"


def load_notified(key: str) -> dict[str, dict[str, str]]:
    """這一期已經通知過「會提早用完」的：{帳號或模型組: {上限代號: 重設時間}}。"""
    try:
        d = json.loads(read_text(_notified_path(key)))
        return {str(n): {str(k): str(t) for k, t in v.items()} for n, v in d.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def save_notified(key: str, data: dict[str, dict[str, str]]) -> None:
    try:
        write_text(_notified_path(key), json.dumps(data, ensure_ascii=False))
    except OSError:
        pass


def load(key: str) -> Optional[tuple[ProviderStatus, Optional[ProviderStatus]]]:
    """回傳 (最近一次結果, 最近一次成功的結果)；沒有檔案或格式不對回傳 None。"""
    try:
        d = json.loads(read_text(status_path(key)))
        cur = _from_dict(d["current"])
        return (cur, _from_dict(d["last_ok"])) if cur else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
