"""Antigravity 額度：向這台電腦上正在執行的 Antigravity 查詢（只連 127.0.0.1，不連外網）。

- Antigravity 執行時會在 ~/.gemini/antigravity*/daemon/hub_<埠>.json 寫下連接埠與本機連線權杖。
  這裡只「讀」這個檔，權杖只用在對 127.0.0.1 的查詢，不存、不寫進記錄檔。
- 回應裡的姓名、email 不會取用。
- 沒開 Antigravity 就讀不到（not_running）：圖示隱藏，總覽顯示上次的數字並標成舊資料。
- 介面是非公開的，做法參考 antigravity-panel（Apache-2.0）與 AntigravityQuota；看不懂就回報 parse_error。
"""
from __future__ import annotations

import http.client
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..model import ProviderStatus, UsageWindow

PROVIDER = "antigravity"
SERVICE = "/exa.language_server_pb.LanguageServerService/"
TIMEOUT_SECONDS = 12
BODY = json.dumps({"metadata": {"ideName": "antigravity", "extensionName": "antigravity", "locale": "en"}}).encode()
NOT_RUNNING = "Antigravity 沒有開，或版本太舊"

GROUP_NAMES = {"gemini": "Gemini", "3p": "Claude／GPT"}       # bucketId 的開頭 → 顯示名稱
WINDOWS = {"5h": ("session", "5 小時", 5 * 3600), "weekly": ("weekly", "每週", 7 * 86400)}


# ── 找正在執行的 Antigravity ─────────────────────────────────
def _is_antigravity(pid: int) -> bool:
    """連線檔可能是上次留下的：確認那個程式還在，而且真的是 Antigravity，才把權杖送過去。"""
    if sys.platform != "win32":
        return True
    from ..instances import _image_path
    path = (_image_path(pid) or "").lower()
    return "antigravity" in path or os.path.basename(path).startswith(("agy", "language_server"))


def find_hubs(home: Optional[Path] = None) -> list[dict]:
    """回傳 [{token, urls}]，最新的在前面。"""
    found = []
    for name in ("antigravity", "antigravity-ide"):
        for f in ((home or Path.home()) / ".gemini" / name / "daemon").glob("hub_*.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                pid, token = d["pid"], d["csrfToken"]
                urls = [f"{scheme}://127.0.0.1:{int(d[key])}" for scheme, key in
                        (("http", "httpPort"), ("https", "httpsPort")) if d.get(key)]
                if token and urls and _is_antigravity(int(pid)):
                    found.append((f.stat().st_mtime, {"token": str(token), "urls": urls}))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return [h for _t, h in sorted(found, key=lambda x: x[0], reverse=True)]


# ── 查詢 ─────────────────────────────────────────────────────
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()        # 本機服務用自簽憑證，只連 127.0.0.1 所以不驗證
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                       urllib.request.HTTPSHandler(context=ctx))


def _ask(base: str, token: str, method: str) -> Any:
    req = urllib.request.Request(base + SERVICE + method, data=BODY, headers={
        "Content-Type": "application/json", "Connect-Protocol-Version": "1", "X-Codeium-Csrf-Token": token})
    with _opener().open(req, timeout=TIMEOUT_SECONDS) as r:
        return json.loads(r.read().decode("utf-8"))


def _plan(base: str, token: str) -> str:
    """方案名稱；讀不到不影響額度。"""
    try:
        info = _ask(base, token, "GetUserStatus")["userStatus"]["planStatus"]["planInfo"]
        return str(info.get("planName") or "")
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
        return ""


# ── 解析 ─────────────────────────────────────────────────────
def _parse_time(v: Any) -> Optional[datetime]:
    try:
        # 秒數的小數可能超過 6 位，舊版 Python 看不懂，直接去掉
        t = datetime.fromisoformat(re.sub(r"\.\d+", "", str(v)).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone() if t.tzinfo else None


def parse_quota(data: Any, now: datetime, plan: str = "") -> ProviderStatus:
    """每組模型（Gemini、Claude／GPT）是一個 part；最上層放用得比較多的那組，給圖示用。"""
    try:
        buckets = [b for g in data["response"]["groups"] for b in g.get("buckets") or []]
    except (KeyError, TypeError, AttributeError):
        return ProviderStatus(PROVIDER, "parse_error", "回應格式不對", plan, fetched_at=now)
    groups: dict[str, list[UsageWindow]] = {}
    for b in buckets:
        if not isinstance(b, dict) or b.get("window") not in WINDOWS or b.get("disabled"):
            continue
        # 剩餘比例是 0 時伺服器會省略這個欄位；改用數量表示的（remainingAmount）算不出百分比
        frac = b.get("remainingFraction", None if "remainingAmount" in b else 0)
        if isinstance(frac, bool) or not isinstance(frac, (int, float)):
            continue
        gid = str(b.get("bucketId") or "").rsplit("-", 1)[0]
        key, label, seconds = WINDOWS[b["window"]]
        used = round(100 * (1 - max(0.0, min(1.0, frac))), 1)
        groups.setdefault(GROUP_NAMES.get(gid, gid), []).append(
            UsageWindow(key, label, used, _parse_time(b.get("resetTime")), "", seconds))
    if not groups:
        return ProviderStatus(PROVIDER, "parse_error", "回應沒有可用的額度", plan, fetched_at=now)
    for ws in groups.values():
        ws.sort(key=lambda w: w.key != "session")
    parts = [(name, ProviderStatus(PROVIDER, "ok", "", plan, ws, now)) for name, ws in groups.items()]
    _name, tightest = max(parts, key=lambda p: max(w.used_percent for w in p[1].windows))
    return ProviderStatus(PROVIDER, "ok", "", plan, list(tightest.windows), now, parts=parts)


def fetch() -> ProviderStatus:
    """永不丟例外。"""
    now = datetime.now().astimezone()
    try:
        hubs = find_hubs()
        if not hubs:
            return ProviderStatus(PROVIDER, "not_running", NOT_RUNNING, fetched_at=now)
        problem = "連不上 Antigravity"
        for hub in hubs:
            for base in hub["urls"]:
                try:
                    data = _ask(base, hub["token"], "RetrieveUserQuotaSummary")
                except urllib.error.HTTPError as e:
                    problem = f"Antigravity 回應 HTTP {e.code}"
                    continue
                except (OSError, http.client.HTTPException, ValueError):     # 不是這個埠：換下一個
                    continue
                return parse_quota(data, now, _plan(base, hub["token"]))
        return ProviderStatus(PROVIDER, "error", problem, fetched_at=now)
    except Exception as e:  # noqa: BLE001
        return ProviderStatus(PROVIDER, "error", type(e).__name__, fetched_at=now)
