"""各圖示把最新讀到的狀態寫成 status-<key>.json，總覽視窗直接讀檔，不必另外再查一次。
檔案只有用量與時間，沒有登入資料。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .model import ProviderStatus, UsageWindow
from .paths import BASE_DIR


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
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = status_path(key).with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, default=datetime.isoformat), encoding="utf-8")
        os.replace(tmp, status_path(key))
    except OSError:                    # 總覽視窗剛好在讀；下次更新再寫
        pass


def load(key: str) -> Optional[tuple[ProviderStatus, Optional[ProviderStatus]]]:
    """回傳 (最近一次結果, 最近一次成功的結果)；沒有檔案或格式不對回傳 None。"""
    try:
        d = json.loads(status_path(key).read_text(encoding="utf-8"))
        cur = _from_dict(d["current"])
        return (cur, _from_dict(d["last_ok"])) if cur else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
