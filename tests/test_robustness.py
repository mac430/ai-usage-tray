"""實際使用時會遇到、以前會出錯的情況。"""
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aiusage import accounts as acc
from aiusage import instances, overview, paths, setup_checks, status_store, updater
from aiusage import settings as cfg
from aiusage.model import ProviderStatus, UsageWindow
from aiusage.providers import antigravity, claude, codex, gemini
from aiusage.providers.gemini_parse import parse_reset_time, parse_usage_text
from aiusage.tray import app, logic, winutil

NOW = datetime(2026, 12, 23, 14, 0, tzinfo=timezone(timedelta(hours=8)))


def _st(used=10, status="ok", message="", provider="gemini"):
    ws = [UsageWindow("session", "目前用量", used)] if status == "ok" else []
    return ProviderStatus(provider, status, message, windows=ws, fetched_at=NOW)


# ── Gemini ───────────────────────────────────────────────────
def test_offline_is_not_logged_out():
    """斷網時 Chrome 停在 chrome-error://，以前會當成沒登入，圖示消失半小時。"""
    st = parse_usage_text("This site can’t be reached", NOW, "chrome-error://chromewebdata/")
    assert st.status == "error" and "網路" in st.message and not logic.should_hide(st)


def test_waits_for_both_limits():
    assert not gemini._ready("目前用量\n已使用 37%")
    assert gemini._ready("目前用量\n已使用 37.5%\n每週上限\n已使用 2%")


def test_reset_a_moment_ago_is_not_tomorrow():
    now = datetime(2026, 12, 23, 14, 14, 30, tzinfo=NOW.tzinfo)
    assert parse_reset_time("下午2:14", now) == now.replace(second=0)
    assert parse_reset_time("下午2:00", now).day == 24
    assert parse_reset_time("Nov 24 at 10:14 PM", now.replace(month=11)).day == 24


def test_combine_reports_the_real_error():
    st = gemini.combine([("主", _st(status="login_required", message="尚未登入")),
                         ("副", _st(status="error", message="網路連不上"))])
    assert st.status == "error" and st.message == "網路連不上"


# ── 多帳號 ───────────────────────────────────────────────────
def test_account_names_are_unique():
    out = acc.normalize_accounts([{"id": "default", "name": "我"}, {"id": "a2", "name": "我"},
                                  {"id": "a3", "name": "我"}, {"id": "a4\n", "name": "壞"}])
    assert [a["name"] for a in out] == ["我", "我 2", "我 3"]


def test_new_id_skips_leftover_login(tmp_path, monkeypatch):
    monkeypatch.setattr(acc, "BASE_DIR", tmp_path)
    (tmp_path / "gemini-profile-a2").mkdir()
    assert acc.new_id([{"id": "default"}]) == "a3"


def test_failed_account_keeps_its_own_last_numbers(tmp_path, monkeypatch):
    first = gemini.combine([("主", _st(10)), ("副", _st(40))])
    second = gemini.combine([("主", _st(20)), ("副", _st(status="error", message="x"))])
    last = logic.keep_last_ok(first, second)
    assert [p.windows[0].used_percent for _n, p in last.parts] == [20, 40]
    monkeypatch.setattr(status_store, "BASE_DIR", tmp_path)
    status_store.save("gemini", second, last)
    secs = [s for s in overview.build(cfg.normalize({}), NOW) if s.provider == "gemini"]
    assert secs[1].stale and secs[1].rows[0].used == 40
    gone = gemini.combine([("主", _st(20)), ("副", _st(status="login_required"))])      # 登出的不留
    assert logic.keep_last_ok(last, gone).parts[1][1].windows == []


def test_delete_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(gemini, "BASE_DIR", tmp_path)
    p = tmp_path / "gemini-profile-a2"
    (p / "Default").mkdir(parents=True)
    assert gemini.delete_profile(p) and not p.exists()


# ── Codex／Claude／Antigravity ────────────────────────────────
@pytest.fixture
def codex_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text(json.dumps({"tokens": {"access_token": "a"}}))
    return tmp_path


def test_codex_half_written_login_is_not_logout(codex_env):
    (codex_env / "auth.json").write_text('{"tok')
    assert codex.fetch().status == "error"
    (codex_env / "auth.json").write_bytes(b"\xff\xfe\x00")
    assert codex.fetch().status == "error"
    (codex_env / "auth.json").unlink()
    assert codex.fetch().status == "login_required"


def test_codex_html_reply_is_not_logout(codex_env, monkeypatch):
    monkeypatch.setattr(codex, "fetch_raw", lambda: json.loads("<html>"))
    assert codex.fetch().status == "parse_error"


@pytest.mark.parametrize("code,headers,status", [
    (401, {}, "login_required"), (403, {}, "login_required"), (403, {"cf-mitigated": "challenge"}, "error"),
    (500, {}, "error")])
def test_codex_http_errors(codex_env, monkeypatch, code, headers, status):
    def raw():
        raise urllib.error.HTTPError("u", code, "", headers, None)
    monkeypatch.setattr(codex, "fetch_raw", raw)
    assert codex.fetch().status == status


def test_codex_absurd_reset_time_still_shows_usage():
    st = codex.parse_usage({"rate_limit": {"primary_window": {"used_percent": 5, "reset_at": 1e20}}}, NOW)
    assert st.status == "ok" and st.windows[0].resets_at is None


def test_claude_fetch_never_raises(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError
    monkeypatch.setattr(claude, "read_credentials", boom)
    assert claude.fetch().status == "error"


def test_antigravity_tries_next_port_after_garbage(monkeypatch):
    monkeypatch.setattr(antigravity, "find_hubs", lambda: [{"token": "t", "urls": ["http://a", "https://b"]}])

    def ask(base, _t, method):
        if base == "http://a":
            raise http.client.BadStatusLine("x")
        return {"response": {"groups": [{"buckets": [{"bucketId": "gemini-5h", "window": "5h"}]}]}}
    monkeypatch.setattr(antigravity, "_ask", ask)
    assert antigravity.fetch().status == "ok"


def test_expired_login_is_not_described_as_never_logged_in():
    assert setup_checks.describe(_st(status="login_required", message="登入已過期，開一下 Codex"))[1].startswith("登入已過期")


# ── 設定檔 ───────────────────────────────────────────────────
def test_settings_survive_odd_numbers(tmp_path):
    p = tmp_path / "s.json"
    p.write_text('{"alert_warn": 1e999, "interval_minutes": -Infinity, "alert_crit": NaN}')
    assert cfg.load(p) == cfg.DEFAULTS


def test_unreadable_settings_are_not_overwritten(tmp_path, monkeypatch):
    """讀不到就不能寫：以前會用預設值蓋過去，帳號清單就不見了。"""
    p = tmp_path / "s.json"
    cfg.save({"gemini_accounts": [{"id": "default", "name": "主"}, {"id": "a2", "name": "副"}]}, p)
    before = p.read_text(encoding="utf-8")

    def locked(_p):
        raise PermissionError
    monkeypatch.setattr(cfg, "read_text", locked)
    with pytest.raises(OSError):
        cfg.update(p, notify=False)
    assert p.read_text(encoding="utf-8") == before and cfg.load(p)["notify"] is True


def test_write_retries_while_file_is_open_elsewhere(tmp_path, monkeypatch):
    real, fails = os.replace, [1, 1, 1]

    def flaky(a, b):
        if fails:
            fails.pop()
            raise PermissionError
        real(a, b)
    monkeypatch.setattr(paths.os, "replace", flaky)
    paths.write_text(tmp_path / "x.json", "ok")
    assert [f.name for f in tmp_path.iterdir()] == ["x.json"] and paths.read_text(tmp_path / "x.json") == "ok"


# ── 更新檢查 ─────────────────────────────────────────────────
def test_failed_update_check_retries_in_an_hour(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "BASE_DIR", tmp_path)

    def offline():
        raise OSError
    monkeypatch.setattr(updater, "fetch_latest", offline)
    with pytest.raises(OSError):
        updater.check_now()
    assert not updater.due() and updater.due(time.time() + updater.RETRY_SECONDS + 5)


@pytest.mark.parametrize("last", ["x", None, True, [], 9e12])
def test_bad_update_state_means_check_again(tmp_path, monkeypatch, last):
    monkeypatch.setattr(updater, "BASE_DIR", tmp_path)
    updater.save_state(last_check=last)
    assert updater.due()


# ── 圖示 ─────────────────────────────────────────────────────
class FakeIcon:
    def __init__(self, visible=True):
        self.visible, self.sent, self.icon, self.title = visible, [], None, ""

    def notify(self, message, title):
        self.sent.append((title, message))

    def update_menu(self):
        pass


@pytest.fixture
def tray(tmp_path, monkeypatch):
    for m in (app, cfg, status_store, updater, setup_checks):
        monkeypatch.setattr(m, "BASE_DIR", tmp_path)

    def make(key="codex", fetch=lambda: _st(provider="codex"), **k):
        t = app.TrayApp(key, "Codex", fetch, **k)
        t._icon = FakeIcon()
        return t
    return make


def test_refresh_all_reads_only_once(tray):
    t = tray()
    t.on_refresh_all()
    assert t._refresh_request() == t._last_refresh       # 自己發的請求不會再觸發第二次
    cfg.request("refresh", "claude")
    assert t._refresh_request() == t._last_refresh       # 別家的請求不理會
    cfg.request("refresh", "codex")
    assert t._refresh_request() != t._last_refresh


def test_hidden_icon_leaves_update_notice_to_others(tray, monkeypatch):
    monkeypatch.setattr(updater, "fetch_latest", lambda: updater.Release("99.0.0", "p"))
    hidden, shown = tray(), tray("claude")
    hidden._icon.visible = False
    hidden._maybe_check_update()
    assert "notified" not in updater.load_state()
    shown._maybe_check_update()
    assert "99.0.0" in shown._icon.sent[0][1]


def test_alert_uses_account_name(tray):
    used = [50]
    t = tray("gemini-a2", lambda: _st(used[0]), name_fn=lambda s: "工作")
    t._poll_once()
    used[0] = 85
    t._poll_once()
    assert t._icon.sent[0][0].startswith("工作 額度剩")


def test_logout_forgets_old_numbers(tray):
    states = [_st(50), _st(status="login_required"), _st(status="error")]
    t = tray("gemini", lambda: states.pop(0))
    for _ in range(3):
        t._poll_once()
    assert t._last_ok is None


def test_tooltip_fits_windows_limit():
    """長度限制是 UTF-16，表情符號一個算兩個。"""
    st = gemini.combine([(f"{i}" + "😀" * 15, _st(10)) for i in range(6)])
    assert len(logic.tooltip("Gemini", st).encode("utf-16-le")) // 2 <= 127
    assert "還沒開始計時" in logic.tooltip("Claude", _st(0))


# ── 程序 ─────────────────────────────────────────────────────
def test_reused_pid_is_not_taken_for_old_version(tmp_path, monkeypatch):
    monkeypatch.setattr(instances, "BASE_DIR", tmp_path)
    (tmp_path / "running-codex.json").write_text(json.dumps({"pid": 7, "version": "0.1", "exe": "/a/AIUsageTray-Codex.exe"}))
    assert instances.registered_versions({7: "/a/AIUsageTray-Codex.exe"}) == {7: "0.1"}
    assert instances.registered_versions({7: "/a/AIUsageTray.exe"}) == {}


def test_windows_do_not_get_their_own_exe(tmp_path, monkeypatch):
    main = tmp_path / "AIUsageTray.exe"
    main.write_bytes(b"x")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(main))
    assert winutil.icon_command("settings", []) == [str(main)]
    assert winutil.icon_command("gemini-a2", []) == [str(tmp_path / "AIUsageTray-Gemini-a2.exe")]
    assert sorted(f.name for f in tmp_path.iterdir()) == ["AIUsageTray-Gemini-a2.exe", "AIUsageTray.exe"]


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows")
def test_single_instance_on_windows():
    assert winutil.single_instance("pytest-x") and not winutil.single_instance("pytest-x")


@pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows")
def test_only_that_profiles_background_chrome_is_killed(tmp_path):
    """清 gemini-profile 時，不能把 gemini-profile-a2（別的帳號）正在讀的 Chrome 也關掉。"""
    from aiusage.providers import cdp
    try:
        chrome = gemini.find_chrome()
    except FileNotFoundError:
        pytest.skip("沒有 Chrome")
    procs = []
    try:
        for name in ("gemini-profile", "gemini-profile-a2"):
            procs.append(subprocess.Popen([str(chrome), f"--user-data-dir={tmp_path / name}", "--headless=new",
                                           "--remote-debugging-port=0", "--no-first-run", "about:blank"]))
            cdp._wait_port(tmp_path / name, procs[-1], 60)
        assert cdp.kill_orphan_headless(tmp_path / "gemini-profile") >= 1
        procs[0].wait(timeout=20)
        assert procs[1].poll() is None
    finally:
        for p in procs:
            cdp._kill_tree(p)
