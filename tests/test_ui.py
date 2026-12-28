"""真的把兩個視窗開起來操作一遍（沒有螢幕的環境自動略過）。"""
import tkinter as tk
from datetime import datetime, timedelta

import pytest

from aiusage import history, launcher, settings as cfg, setup_checks as sc, status_store, updater
from aiusage.accounts import profile_dir
from aiusage.model import ProviderStatus, UsageWindow
from aiusage.providers import antigravity, claude, codex, gemini
from aiusage.tray import winutil


def _has_display():
    try:
        r = tk.Tk()
        r.destroy()
        return True
    except tk.TclError:
        return False


pytestmark = pytest.mark.skipif(not _has_display(), reason="沒有螢幕")


@pytest.fixture
def env(monkeypatch):
    for p in cfg.BASE_DIR.glob("*") if cfg.BASE_DIR.is_dir() else []:
        p.unlink() if p.is_file() else None
    calls = []
    monkeypatch.setattr(launcher, "spawn", lambda key: calls.append(key))
    monkeypatch.setattr(winutil, "set_autostart", lambda key, on: calls.append(("autostart", on)))
    monkeypatch.setattr(winutil, "create_desktop_shortcut", lambda: calls.append("shortcut") or True)
    monkeypatch.setattr(sc, "old_claude_tool_running", lambda: True)
    monkeypatch.setattr(updater, "available_version", lambda: "")
    ok = ProviderStatus("claude", "ok", "", "pro", [UsageWindow("weekly", "每週", 3)], datetime.now().astimezone())
    monkeypatch.setattr(claude, "fetch", lambda: ok)
    monkeypatch.setattr(codex, "fetch", lambda: ProviderStatus("codex", "login_required", "找不到"))
    monkeypatch.setattr(antigravity, "fetch", lambda: ProviderStatus("antigravity", "not_running", "沒有開"))
    monkeypatch.setattr(gemini, "fetch", lambda *a, **k: ok)
    return calls


def pump(w, ms=100):
    """讓視窗跑一段時間。畫面程式出錯時 tkinter 只會印出來，這裡改成直接讓測試失敗。"""
    errors = []
    w.report_callback_exception = lambda t, v, tb: errors.append(v)
    done = tk.BooleanVar(w, False)
    w.after(ms, lambda: done.set(True))
    w.wait_variable(done)
    assert not errors, errors


@pytest.fixture
def win(env):
    from aiusage.settings_ui import SettingsWindow
    w = SettingsWindow()
    yield w
    try:
        w.destroy()
    except tk.TclError:
        pass


def answer(w, value, press="ok"):
    """對話框跳出後自動回答。"""
    from aiusage.widgets import Dialog

    def go():
        d = [c for c in w.winfo_children() if isinstance(c, Dialog)][-1]
        if d.entry and value is not None:
            d.entry.delete(0, "end")
            d.entry.insert(0, value)
        d._ok() if press == "ok" else d.destroy()
    w.after(150, go)


def test_settings_every_page_and_control(win, env):
    pump(win, 700)
    assert "已連線" in win.claude_var.lbl["text"] and win.old_tool.winfo_manager() == "pack"
    assert "沒有開" in win.agy_var.lbl["text"]
    for page in range(4):
        win.go(page)
        pump(win, 30)
        assert win._pages[page][1].winfo_ismapped()
    for i in range(4):
        win.go(0, i)
        pump(win, 20)
        assert [p.winfo_ismapped() for p in win._ppages] == [n == i for n in range(4)]
    win.var_show["codex"].widget.pressed()
    assert cfg.load()["show_codex"] is False
    env.clear()
    win.var_show["codex"].widget.pressed()
    assert cfg.load()["show_codex"] is True and "codex" in env
    for style in ("ring", "plate"):
        win.var_style.set(style)
        assert cfg.load()["icon_style"] == style
    win.seg_used.pick(False)
    assert cfg.load()["show_used"] is False
    win.var_forecast.widget.pressed()
    assert cfg.load()["notify_forecast"] is False
    win.var_notify.widget.pressed()
    assert cfg.load()["notify"] is False and not win.var_forecast.widget.enabled
    win.var_forecast.widget._press()                      # 停用時按了沒反應
    assert cfg.load()["notify_forecast"] is False
    win.var_gdisp.set("combined")
    assert cfg.load()["gemini_display"] == "combined"
    win.var_autoupd.widget.pressed()
    win.var_crefresh.widget.pressed()
    win._open_overview()
    assert "overview" in env
    s = cfg.load()
    assert not s["auto_update_check"] and not s["claude_auto_refresh"]


def test_thresholds(win):
    win.var_warn.set("30"), win.var_crit.set("50"), win._save_thresholds()
    assert (win.var_warn.get(), win.var_crit.get()) == ("30", "29")            # 第二門檻不能高於第一
    win.var_warn.set("abc"), win._save_thresholds()
    assert win.var_warn.get() == "30" and cfg.load()["alert_warn"] == 30


def test_gemini_accounts(win, env, monkeypatch):
    pump(win, 50)
    answer(win, "工作")
    win.gemini_add()
    assert [a["name"] for a in cfg.load()["gemini_accounts"]] == ["Gemini", "工作"] and win._sel()["name"] == "工作"
    answer(win, "取消的", "no")
    win.gemini_add()
    win.after(300, lambda: answer(win, None))              # 重複的名稱：先輸入，再關掉提醒
    answer(win, "工作")
    win.gemini_add()
    assert len(cfg.load()["gemini_accounts"]) == 2
    answer(win, "副帳號")
    win.gemini_rename()
    assert cfg.load()["gemini_accounts"][1]["name"] == "副帳號"
    profile_dir("a2").mkdir(parents=True, exist_ok=True)
    win._gemini_status.clear()
    win._show_gemini_status()
    assert "已有登入資料" in win.gemini_var.lbl["text"]
    win.check_gemini()
    pump(win, 500)
    assert "已連線" in win.gemini_var.lbl["text"] and win.btn_gcheck["state"] == "normal"
    win._pick_account("default")
    assert win.btn_gremove["state"] == "disabled"
    win._pick_account("a2")
    monkeypatch.setattr("aiusage.settings_ui.time.sleep", lambda _s: None)
    answer(win, None)
    win.gemini_remove()
    assert len(cfg.load()["gemini_accounts"]) == 1 and win._sel()["id"] == "default"


def test_update_section(win, monkeypatch):
    rel = updater.Release.__new__(updater.Release)
    rel.version, rel.page_url = "99.0.0", "https://example.invalid"
    monkeypatch.setattr(updater, "check_now", lambda: rel)
    monkeypatch.setattr(updater, "can_self_update", lambda: True)
    win.go(3)
    win.check_update()
    pump(win, 500)
    assert "v99.0.0" in win.update_var.lbl["text"] and win.btn_install.winfo_manager() == "pack"
    monkeypatch.setattr(updater, "prepare_and_install", lambda *_a: (_ for _ in ()).throw(RuntimeError("測試")))
    answer(win, None)
    win.install_update()
    pump(win, 500)
    assert "更新失敗：測試" in win.update_var.lbl["text"] and win.btn_install["state"] == "normal"


def test_first_run(env):
    from aiusage.settings_ui import SettingsWindow
    w = SettingsWindow(first_run=True)
    pump(w, 200)
    assert cfg.exists()
    if winutil.is_windows():
        assert ("autostart", True) in env and "shortcut" in env
    w._on_close()


def _data():
    now = datetime.now().astimezone()
    st = ProviderStatus("claude", "ok", "", "pro", [
        UsageWindow("session", "5 小時", 70, now + timedelta(hours=3), "", 18000),
        UsageWindow("weekly", "每週", 41, now + timedelta(days=3), "", 604800)], now)
    status_store.save("claude", st, st)
    status_store.save("codex", ProviderStatus("codex", "error", "網路連不上", fetched_at=now), st)
    history.record("claude", st)


@pytest.mark.parametrize("data", [False, True])
def test_overview(env, data):
    from aiusage.overview_ui import OverviewWindow
    if data:
        _data()
    w = OverviewWindow()
    try:
        w.pinned = True                                    # 別的視窗搶走焦點時不要關掉
        pump(w, 400)
        assert w._grow == 1 and (len(w._tips) == 5) == data        # 四條額度＋一個失敗提示
        for x0, y0, x1, y1, *_ in list(w._tips):
            w._show_tip((x0 + x1) // 2, (y0 + y1) // 2)
            assert w.canvas.find_withtag("tip")
        if data:
            x0, y0, x1, y1, *_ = w._tips[1]
            w._hover((x0 + x1) // 2, (y0 + y1) // 2)
            w.render()                                     # 定時重畫：說明要留著
            assert w._tip_at == 1 and w.canvas.find_withtag("tip")
            w._hover(-1, -1)
            assert not w.canvas.find_withtag("tip")
        w.toggle_view()
        pump(w, 400)
        assert w.view == "history" and w.btn_view["text"] == "返回" and len(w._tips) == 90
        for i in (0, 29, 45, 89):
            x0, y0, x1, y1, *_ = w._tips[i]
            w._show_tip((x0 + x1) // 2, y0 + 2)
            l, _t, r, _b = w.canvas.bbox("tip")
            assert l >= -1 and r <= w.px(384) + 1
        w.toggle_view()
        w.refresh()
        assert w.btn_refresh["state"] == "disabled" and cfg.request_time("refresh") > 0
        _data()
        status_store.save("gemini", ProviderStatus("gemini", "error", "x"), None)
        status_store.save("antigravity", ProviderStatus("antigravity", "not_running", "x"), None)
        pump(w, 1600)
        assert w.btn_refresh["state"] == "normal"
        w.open_settings()
        assert "settings" in env
    finally:
        w.destroy()


def test_overview_with_nothing_enabled(env):
    from aiusage.overview_ui import OverviewWindow
    cfg.save({f"show_{k}": False for k in cfg.PROVIDER_KEYS})
    w = OverviewWindow()
    w.pinned = True
    pump(w, 300)
    w.toggle_view()
    pump(w, 300)
    w.destroy()
