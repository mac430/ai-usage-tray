"""設定精靈用的檢查邏輯（不含畫面，可單獨測試）。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from .model import ProviderStatus
from .paths import BASE_DIR, GEMINI_PROFILE_DIR, pause_file

PAUSE_MAX_AGE_SECONDS = 30 * 60
CODEX_INSTALL_CMD = "npm install -g @openai/codex"
CODEX_LOGIN_CMD = "codex login"
CLAUDE_INSTALL_CMD = "irm https://claude.ai/install.ps1 | iex"
CLAUDE_LOGIN_CMD = "claude auth login"
OLD_CLAUDE_TOOL = "usagemonitorforclaude"


def set_pause(key: str, on: bool) -> None:
    p = pause_file(key)
    try:
        if on:
            BASE_DIR.mkdir(parents=True, exist_ok=True)
            p.write_text(str(time.time()), encoding="utf-8")
        else:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def is_paused(key: str, now: float | None = None) -> bool:
    """暫停旗標存在且未過期（超過 30 分鐘視為殘留，忽略）。"""
    p = pause_file(key)
    try:
        age = (now or time.time()) - p.stat().st_mtime
    except OSError:
        return False
    return age < PAUSE_MAX_AGE_SECONDS


def gemini_profile_exists() -> bool:
    return GEMINI_PROFILE_DIR.is_dir()


def describe(st: ProviderStatus) -> tuple[bool, str]:
    """把讀取結果轉成（是否成功, 給使用者看的一句話）。"""
    if st.status == "ok":
        groups = st.parts if st.provider == "antigravity" else [("", st)]
        parts = [f"{n} {w.label} 已用 {w.used_percent:g}%".strip() for n, p in groups for w in p.windows]
        plan = f"（{st.plan.upper()}）" if st.plan else ""
        return True, f"已連線{plan}：" + "，".join(parts)
    if st.status == "login_required":
        if "過期" in st.message:
            return False, st.message
        return False, "尚未登入" + (f"：{st.message}" if st.message not in ("", "尚未登入") else "")
    if st.status == "not_running":
        return False, f"{st.message}。打開並登入 Antigravity 後再按一次「檢查」"
    if st.status == "verify_required":
        return False, "Google 要求驗證：按「開啟登入視窗」，勾選「我不是機器人」，看到用量頁後關掉視窗，再按「檢查登入」"
    return False, f"讀取失敗（{st.status}）" + (f"：{st.message}" if st.message else "")


def old_claude_tool_running() -> bool:
    """舊的 usage-monitor-for-claude 還在跑：兩邊一起查用量，容易被伺服器限制。"""
    import os
    import sys
    if sys.platform != "win32":
        return False
    from .instances import _list_processes
    try:
        return any(os.path.basename(p).lower().startswith(OLD_CLAUDE_TOOL) for _pid, p in _list_processes())
    except Exception:  # noqa: BLE001
        return False


def run_in_thread(fn: Callable[[], object], done: Callable[[object], None]) -> None:
    """背景執行 fn，完成後在同一個背景執行緒呼叫 done（畫面層自己負責切回主執行緒）。"""
    import threading

    def work() -> None:
        try:
            result = fn()
        except Exception as e:  # noqa: BLE001
            result = e
        done(result)

    threading.Thread(target=work, daemon=True).start()
