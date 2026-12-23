"""Google「我不是機器人」頁：認出來、暫停、通知，使用者處理完就恢復。"""
import subprocess
import time
from datetime import datetime, timezone

import pytest

from aiusage import overview, setup_checks
from aiusage.model import ProviderStatus, UsageWindow
from aiusage.providers import cdp, gemini
from aiusage.providers.gemini_parse import is_verify_url, parse_usage_text
from aiusage.tray import logic

NOW = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)
SORRY = "https://www.google.com/sorry/index?continue=https://gemini.google.com/usage&q=EgQ7"
USAGE = "https://gemini.google.com/usage"
PAGE = "PLUS\n目前用量\n已使用 5%\n重設時間：下午7:14\n每週上限\n已使用 2%\n重設時間：12月29日下午2:17"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(gemini, "BASE_DIR", tmp_path)
    monkeypatch.setattr(gemini, "find_chrome", lambda: tmp_path / "chrome.exe")
    profile = tmp_path / "gemini-profile"
    profile.mkdir()
    calls = []

    def page(text, url):
        monkeypatch.setattr(cdp, "read_page_text", lambda *a, **k: calls.append(1) or (text, url))
    return profile, page, calls


def test_url():
    assert is_verify_url(SORRY) and is_verify_url("https://google.com/sorry/index")
    for u in (USAGE, "", "https://google.com.evil.tw/sorry/", "https://www.google.com/search?q=/sorry"):
        assert not is_verify_url(u)
    # 網址參數裡有 gemini.google.com/usage，不能誤判成用量頁
    assert parse_usage_text("我不是機器人", NOW, SORRY).status == "verify_required"


def test_pauses_then_recovers(env):
    profile, page, calls = env
    page("", SORRY)
    st = gemini.fetch(profile)
    assert st.status == "verify_required" and "開啟登入視窗" in st.message
    assert gemini.fetch(profile).status == "verify_required" and len(calls) == 1      # 暫停中不再送出
    page(PAGE, USAGE)
    assert gemini.fetch(profile, force=True).status == "ok"                           # 按「檢查登入」
    assert gemini.fetch(profile).status == "ok" and len(calls) == 3                   # 已恢復


def test_other_account_not_paused_and_pause_expires(env, monkeypatch):
    profile, page, calls = env
    other = profile.parent / "gemini-profile-a2"
    other.mkdir()
    page("", SORRY)
    gemini.fetch(profile)
    page(PAGE, USAGE)
    assert gemini.fetch(other).status == "ok"
    real = time.time
    monkeypatch.setattr(gemini.time, "time", lambda: real() + 3601)
    assert gemini.fetch(profile).status == "ok"


def test_opening_login_window_ends_pause(env, monkeypatch):
    profile, page, _ = env
    page("", SORRY)
    gemini.fetch(profile)
    monkeypatch.setattr(cdp, "kill_orphan_headless", lambda _p: 0)      # Windows 上會真的啟動 PowerShell
    monkeypatch.setattr(gemini.subprocess, "Popen", lambda *a, **k: None)
    gemini.launch_login_window(profile)
    assert not gemini._verify_until(profile)


def test_stops_waiting_when_redirected(monkeypatch, tmp_path):
    """一被導到驗證頁就結束，不會等滿 20 秒。"""
    class Page:
        def __init__(self, _u): pass
        def eval_str(self, e): return SORRY if e == "location.href" else "我不是機器人"
        def call(self, *a): pass
        def close(self): pass

    class Proc:
        def wait(self, timeout=None): pass
        def poll(self): return 0
    monkeypatch.setattr(cdp, "_Page", Page)
    monkeypatch.setattr(cdp, "_wait_port", lambda *a: 1)
    monkeypatch.setattr(cdp, "_http_json", lambda *a, **k: [{"type": "page", "webSocketDebuggerUrl": "x"}])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: Proc())
    t = time.monotonic()
    _text, url = cdp.read_page_text(tmp_path / "c", tmp_path / "p", USAGE, ready=lambda _t: False,
                                    wait_seconds=20, stop_url=is_verify_url)
    assert url == SORRY and time.monotonic() - t < 2


def test_display():
    st = ProviderStatus("gemini", "verify_required", "到「設定」…", fetched_at=NOW)
    ok = ProviderStatus("gemini", "ok", "", "plus", [UsageWindow("session", "目前用量", 5)], NOW)
    assert not logic.should_hide(st)
    assert logic.pick_display(st, None, NOW)[2] == "!"
    assert logic.next_interval("verify_required", 600, 600) > gemini.VERIFY_PAUSE_SECONDS
    assert "需要驗證" in logic.tooltip("Gemini", st)
    assert "需要驗證" in overview.make_section("Gemini", st, None, NOW).problem
    assert "我不是機器人" in setup_checks.describe(st)[1]
    both = gemini.combine([("主", ok), ("副", st)])
    assert both.status == "ok" and logic.verify_names("Gemini", both) == {"副"}
    assert "副 需要驗證" in logic.tooltip("Gemini", both)
    assert gemini.combine([("主", st), ("副", st)]).status == "verify_required"
    assert logic.verify_names("Gemini", st) == {"Gemini"} and logic.verify_names("Gemini", ok) == set()
