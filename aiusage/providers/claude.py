"""Claude（Pro／Max 訂閱）用量：讀本機 Claude Code 的登入檔，查 api.anthropic.com 的用量介面。

- 登入檔：%USERPROFILE%\\.claude\\.credentials.json（或環境變數 CLAUDE_CONFIG_DIR 指定的資料夾）。
- 只「讀」access token，放在查詢用量的 Authorization 標頭裡；不存到別處、不寫進記錄檔，也不改寫登入檔。
- token 過期時不自己處理登入，而是請官方 Claude Code 執行 `claude update`，它會順便更新自己的登入檔
  （做法參考 usage-monitor-for-claude，MIT）。最多一小時一次，可在設定頁關閉。
- 查太密會被伺服器鎖約一小時，所以真正送出的查詢至少間隔 3 分鐘，被擋時照伺服器說的時間等。
  這些狀態記在 claude-state.json，圖示和設定頁（不同程序）共用。
- 介面是非公開的，格式可能改變；看不懂就回報 parse_error，不顯示猜的數字。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .. import __version__
from .. import settings as cfg
from ..model import ProviderStatus, UsageWindow
from ..paths import BASE_DIR

PROVIDER = "claude"
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
TIMEOUT_SECONDS = 20
MIN_FETCH_SECONDS = 180
REFRESH_EVERY_SECONDS = 3600
DEFAULT_BLOCK_SECONDS = 900
MAX_BLOCK_SECONDS = 3600
EXPIRED_MESSAGE = "登入已過期，開一下 Claude Code，或執行 claude auth login"

_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_FIELD_RE = re.compile(rf"^({'|'.join(_NUMBERS)})_(hour|day)s?(?:_(.+))?$")


class LoginExpired(Exception):
    pass


# ── 登入檔 ───────────────────────────────────────────────────
def credentials_path() -> Path:
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(d) if d else Path.home() / ".claude") / ".credentials.json"


def read_credentials(path: Optional[Path] = None) -> dict:
    """回傳 {token, plan, expires_at（秒，0＝未知）}。沒登入丟 ValueError（訊息可直接顯示）。"""
    try:
        data = json.loads((path or credentials_path()).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("找不到 Claude Code 登入檔") from None
    oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
    if not isinstance(oauth, dict) or not oauth.get("accessToken"):
        raise ValueError("Claude Code 尚未用訂閱帳號登入")
    exp = oauth.get("expiresAt")
    return {"token": str(oauth["accessToken"]), "plan": str(oauth.get("subscriptionType") or ""),
            "expires_at": exp / 1000 if _is_num(exp) else 0}


# ── 解析 ─────────────────────────────────────────────────────
def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _parse_time(v: Any) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone() if t.tzinfo else None


def _period(field: str) -> Optional[tuple[int, str]]:
    """欄位名稱 → (週期秒數, 模型)。five_hour → (18000, "")；seven_day_opus → (604800, "opus")。"""
    m = _FIELD_RE.match(field)
    if not m:
        return None
    return _NUMBERS[m.group(1)] * (3600 if m.group(2) == "hour" else 86400), m.group(3) or ""


def _label(seconds: int, model: str) -> str:
    if seconds == 604800:
        base = "每週"
    elif seconds % 86400 == 0:
        base = f"{seconds // 86400} 天"
    else:
        base = f"{seconds // 3600} 小時"
    return f"{base} {model}".strip()


def _window(seconds: int, model: str, used: Any, resets: Any) -> UsageWindow:
    slug = "_".join(re.findall(r"[a-z0-9]+", model.lower()))
    if not slug and seconds < 86400:
        key = "session"
    elif not slug and seconds == 604800:
        key = "weekly"
    else:
        key = f"p{seconds}_{slug}"
    return UsageWindow(key, _label(seconds, model), round(max(0.0, min(100.0, float(used))), 1),
                       _parse_time(resets), "", seconds)


def _scoped_windows(data: dict) -> list[UsageWindow]:
    """單一模型的上限放在 limits 陣列裡；週期由「同一組、不分模型的上限」的重設時間對回上層欄位得知。"""
    raw = data.get("limits")
    limits = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    by_reset = {}
    for field, v in data.items():
        p = _period(field)
        if p and not p[1] and isinstance(v, dict) and v.get("resets_at"):
            by_reset[str(v["resets_at"])] = p[0]
    groups = {str(x.get("group")): by_reset[str(x.get("resets_at"))] for x in limits
              if not x.get("scope") and str(x.get("resets_at")) in by_reset}
    out = []
    for x in limits:
        scope = x.get("scope")
        model = scope.get("model") if isinstance(scope, dict) else None
        name = model.get("display_name") if isinstance(model, dict) else None
        seconds = groups.get(str(x.get("group")))
        if name and seconds and _is_num(x.get("percent")):
            out.append(_window(seconds, str(name), x["percent"], x.get("resets_at")))
    return out


def _extra_note(raw: Any) -> list[str]:
    """額外用量（另外付費的加購額度）：有開啟才顯示。金額以最小單位（例如分）回傳。"""
    if not isinstance(raw, dict) or not raw.get("is_enabled") or not _is_num(raw.get("used_credits")):
        return []
    places = raw.get("decimal_places")
    div = 10 ** (places if isinstance(places, int) and 0 <= places <= 4 else 2)
    text = f"額外用量：{raw['used_credits'] / div:,.2f}"
    if _is_num(raw.get("monthly_limit")):
        text += f" / {raw['monthly_limit'] / div:,.2f}"
    cur = raw.get("currency")
    return [f"{text} {cur}" if isinstance(cur, str) else text]


def parse_usage(data: Any, now: datetime, plan: str = "") -> ProviderStatus:
    if not isinstance(data, dict):
        return ProviderStatus(PROVIDER, "parse_error", "回應格式不對", plan, fetched_at=now)
    windows: dict[str, UsageWindow] = {}
    for field, v in data.items():
        p = _period(field)
        if p and isinstance(v, dict) and _is_num(v.get("utilization")):
            w = _window(p[0], p[1].replace("_", " ").title(), v["utilization"], v.get("resets_at"))
            windows[w.key] = w
    for w in _scoped_windows(data):
        windows.setdefault(w.key, w)
    if not windows:
        return ProviderStatus(PROVIDER, "parse_error", "回應沒有可用的用量", plan, fetched_at=now)
    order = {"session": 0, "weekly": 1}
    ws = sorted(windows.values(), key=lambda w: (order.get(w.key, 2), w.label))
    return ProviderStatus(PROVIDER, "ok", "", plan, ws, now, notes=_extra_note(data.get("extra_usage")))


# ── 共用狀態（避免重複查詢）──────────────────────────────────
def _state_path() -> Path:
    return BASE_DIR / "claude-state.json"


def _load_state() -> dict:
    try:
        d = json.loads(_state_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(**changes) -> None:
    d = {**_load_state(), **changes}
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _state_path().with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, _state_path())
    except OSError:
        pass


def _num(state: dict, key: str) -> float:
    return float(state[key]) if _is_num(state.get(key)) else 0.0


# ── 請 Claude Code 更新登入 ──────────────────────────────────
def find_cli() -> Optional[str]:
    found = shutil.which("claude")
    if found and not found.lower().endswith(".ps1"):
        return found
    candidates = [Path.home() / ".local" / "bin" / "claude.exe"]
    if os.environ.get("APPDATA"):
        candidates += [Path(os.environ["APPDATA"]) / "npm" / n for n in ("claude.cmd", "claude.exe")]
    return next((str(p) for p in candidates if p.is_file()), None)


def _refresh_login(old_token: str, now: float) -> Optional[dict]:
    """token 有換新就回傳新的登入資料，否則 None。"""
    try:                                      # 可能剛好已經被 Claude Code 換新了
        c = read_credentials()
        if c["token"] != old_token:
            return c
        if not cfg.load()["claude_auto_refresh"]:
            return None
        if now - _num(_load_state(), "last_refresh") < REFRESH_EVERY_SECONDS:
            return None
        cli = find_cli()
        if not cli:
            return None
        _save_state(last_refresh=now)
        subprocess.run([cli, "update"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=90,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        c = read_credentials()
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return None
    return c if c["token"] != old_token else None


# ── 查詢 ─────────────────────────────────────────────────────
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟著轉址，token 才不會被送到別的網址。"""
    def redirect_request(self, *a, **k):
        return None


def _request(token: str) -> Any:
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/json",
        "anthropic-beta": "oauth-2025-04-20", "User-Agent": f"ai-usage-tray/{__version__}"})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT_SECONDS) as r:
        return json.loads(r.read().decode("utf-8"))


def _get_usage(cred: dict, now: float) -> tuple[Any, dict]:
    """過期就請 Claude Code 換新再試一次；還是不行丟 LoginExpired。"""
    if not cred["expires_at"] or cred["expires_at"] > now:
        try:
            return _request(cred["token"]), cred
        except urllib.error.HTTPError as e:
            if e.code != 401:
                raise
    new = _refresh_login(cred["token"], now)
    if new is None:
        raise LoginExpired
    try:
        return _request(new["token"]), new
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise LoginExpired from None
        raise


def _retry_after(e: urllib.error.HTTPError) -> int:
    try:
        v = int(e.headers.get("Retry-After", ""))
    except (TypeError, ValueError, AttributeError):
        v = DEFAULT_BLOCK_SECONDS
    return max(60, min(MAX_BLOCK_SECONDS, v))


def _error(message: str, now: datetime) -> ProviderStatus:
    return ProviderStatus(PROVIDER, "error", message, fetched_at=now)


def _blocked(until: float, now: datetime) -> ProviderStatus:
    return _error(f"查詢太頻繁，{datetime.fromtimestamp(until):%H:%M} 後再試", now)


def fetch() -> ProviderStatus:
    """永不丟例外。"""
    now = datetime.now().astimezone()
    ts = time.time()
    try:
        cred = read_credentials()
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return _error("登入檔讀取失敗", now)      # 可能剛好寫到一半，不能當成沒登入
    except ValueError as e:
        return ProviderStatus(PROVIDER, "login_required", str(e), fetched_at=now)

    state = _load_state()
    until = _num(state, "blocked_until")
    if ts < until <= ts + MAX_BLOCK_SECONDS:
        return _blocked(until, now)
    fetched = _num(state, "fetched_at")
    if 0 <= ts - fetched < MIN_FETCH_SECONDS and state.get("payload"):
        return parse_usage(state["payload"], datetime.fromtimestamp(fetched).astimezone(), cred["plan"])

    try:
        payload, cred = _get_usage(cred, ts)
        _save_state(payload=payload, fetched_at=ts, blocked_until=0)
        return parse_usage(payload, now, cred["plan"])
    except LoginExpired:
        return _error(EXPIRED_MESSAGE, now)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            until = ts + _retry_after(e)
            _save_state(blocked_until=until)
            return _blocked(until, now)
        return _error(f"HTTP {e.code}", now)
    except OSError:                              # URLError、逾時都屬於 OSError
        return _error("網路連不上", now)
    except Exception as e:  # noqa: BLE001
        return _error(type(e).__name__, now)
