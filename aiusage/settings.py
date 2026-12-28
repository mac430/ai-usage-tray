"""全域設定（settings.json）與「請所有圖示做某件事」的請求檔。

設定頁寫檔，各圖示每 2 秒看一次檔案修改時間，有變就重新讀取，所以改了馬上生效。
這個模組不含畫面，可在任何系統測試。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from .paths import BASE_DIR, read_text, write_text

PROVIDER_KEYS = ("claude", "gemini", "codex", "antigravity")    # 「顯示」分頁的開關；Gemini 多帳號見 accounts.py
PROVIDER_NAMES = {"claude": "Claude", "gemini": "Gemini", "codex": "Codex", "antigravity": "Antigravity"}
INTERVAL_CHOICES = (5, 10, 15, 30)   # 分鐘
ICON_STYLES = ("bars", "number", "plate", "ring", "battery", "double")   # 畫法見 tray/render.py

DEFAULTS: dict = {
    "show_claude": True,
    "claude_auto_refresh": True,  # Claude 登入過期時，自動執行 claude update 讓 Claude Code 更新登入
    "show_gemini": True,
    "show_codex": True,
    "show_antigravity": True,
    "show_used": True,        # True＝圖示顯示已使用 %，False＝剩餘 %
    "icon_style": "bars",
    "notify": True,
    "notify_forecast": True,   # 照目前速度會提早用完時通知（notify 關掉時也不通知）
    "alert_warn": 20,         # 剩餘 ≤ 這個 % 時通知
    "alert_crit": 5,          # 剩餘 ≤ 這個 % 時再通知一次
    "interval_minutes": 10,
    "auto_update_check": True,   # 每天檢查一次有沒有新版本
    "gemini_accounts": [{"id": "default", "name": "Gemini"}],
    "gemini_display": "separate",  # separate：每個帳號一個圖示；combined：合併成一個
}


def settings_path() -> Path:
    return BASE_DIR / "settings.json"


def _request_path(kind: str, provider: str = "") -> Path:
    return BASE_DIR / (f"request-{kind}-{provider}" if provider else f"request-{kind}")


def _clamp_int(v, lo: int, hi: int, default: int) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, v))


def normalize(raw: dict) -> dict:
    """補上預設值並修正不合法的值（手動改壞檔案也不會讓程式掛掉）。"""
    s = dict(DEFAULTS)
    for k in ("show_claude", "claude_auto_refresh", "show_gemini", "show_codex", "show_antigravity", "show_used", "notify",
              "notify_forecast", "auto_update_check"):
        if isinstance(raw.get(k), bool):
            s[k] = raw[k]
    s["alert_warn"] = _clamp_int(raw.get("alert_warn"), 1, 99, DEFAULTS["alert_warn"])
    s["alert_crit"] = _clamp_int(raw.get("alert_crit"), 0, 98, DEFAULTS["alert_crit"])
    if s["alert_crit"] >= s["alert_warn"]:
        s["alert_crit"] = max(0, s["alert_warn"] - 1)
    from .accounts import DISPLAY_MODES, normalize_accounts
    s["gemini_accounts"] = normalize_accounts(raw.get("gemini_accounts"))
    if raw.get("gemini_display") in DISPLAY_MODES:
        s["gemini_display"] = raw["gemini_display"]
    if raw.get("icon_style") in ICON_STYLES:
        s["icon_style"] = raw["icon_style"]
    m = _clamp_int(raw.get("interval_minutes"), 1, 60, DEFAULTS["interval_minutes"])
    s["interval_minutes"] = m if m in INTERVAL_CHOICES else DEFAULTS["interval_minutes"]
    return s


def exists(path: Optional[Path] = None) -> bool:
    return (path or settings_path()).is_file()


def _read(p: Path) -> dict:
    """檔案存在但讀不到（被佔用、沒權限）就丟 OSError；沒有檔案或內容壞掉則用預設值。"""
    try:
        raw = json.loads(read_text(p))
        return normalize(raw if isinstance(raw, dict) else {})
    except (FileNotFoundError, ValueError):
        return normalize(_migrate_legacy(p.parent))


def load(path: Optional[Path] = None) -> dict:
    try:
        return _read(path or settings_path())
    except OSError:
        return normalize({})


def _migrate_legacy(base: Path) -> dict:
    """舊版每個圖示各自存 settings-<key>.json（只有 show_used），沿用 Gemini 那份。"""
    try:
        old = json.loads((base / "settings-gemini.json").read_text(encoding="utf-8"))
        if isinstance(old.get("show_used"), bool):
            return {"show_used": old["show_used"]}
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def save(data: dict, path: Optional[Path] = None) -> dict:
    """寫入並回傳實際存下的值。寫不進去丟 OSError。"""
    s = normalize(data)
    write_text(path or settings_path(), json.dumps(s, ensure_ascii=False, indent=2))
    return s


def update(path: Optional[Path] = None, **changes) -> dict:
    s = _read(path or settings_path())      # 讀不到就不寫：用預設值蓋過去會弄丟帳號清單
    s.update(changes)
    return save(s, path)


def enabled(s: dict, key: str) -> bool:
    """這個圖示現在該不該存在。gemini-<id> 只在「每個帳號一個圖示」且該帳號還在時存在。"""
    from .accounts import DEFAULT_ID, account_id_of, find
    aid = account_id_of(key)
    if aid is not None:
        if not s.get("show_gemini", True):
            return False
        if aid == DEFAULT_ID:
            return True
        return s.get("gemini_display") == "separate" and find(s["gemini_accounts"], aid) is not None
    return bool(s.get(f"show_{key}", True))


def icon_keys(s: dict) -> list[str]:
    """設定下應該存在的所有圖示代號。"""
    from .accounts import icon_key
    keys = ["claude"] + [icon_key(a["id"]) for a in s["gemini_accounts"]] + ["codex", "antigravity"]
    return [k for k in keys if enabled(s, k)]


def thresholds(s: dict) -> tuple[float, float]:
    return float(s["alert_warn"]), float(s["alert_crit"])


def mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


# ── 請求檔：設定頁或任一圖示「請所有圖示做某件事」 ─────────────
def request(kind: str, provider: str = "") -> None:
    """kind：refresh（立即更新）或 quit（全部結束）。provider 有給就只請那一家的圖示。"""
    p = _request_path(kind, provider)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def request_time(kind: str, provider: str = "") -> float:
    return mtime(_request_path(kind, provider))
