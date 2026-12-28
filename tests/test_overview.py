from datetime import datetime, timedelta, timezone

import pytest

from aiusage import overview, settings as cfg, status_store
from aiusage.forecast import describe, forecast
from aiusage.model import ProviderStatus, UsageWindow

NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone(timedelta(hours=8)))


def win(used, hours_left, period=18000, key="session"):
    return UsageWindow(key, "5 小時", used, NOW + timedelta(hours=hours_left), "", period)


def test_runs_out_before_reset():
    f = forecast(win(60, 3), NOW)                # 5 小時過了 2 小時（40%）用 60% → 重設時 150%
    assert f.projected == pytest.approx(150)
    assert f.runs_out_at == NOW - timedelta(hours=2) + timedelta(hours=5) * (2 / 3)
    assert describe(win(60, 3), f) == ("照目前速度，約 15:20 用完", True)


def test_enough():
    text, warn = describe(win(20, 3), forecast(win(20, 3), NOW))
    assert "約 50%" in text and not warn


def test_too_early_unknown_and_mismatch():
    assert forecast(win(3, 4.9), NOW).projected is None
    assert forecast(win(20, 6), NOW) is None      # 剩餘時間比週期還長：週期長度不對，不預測
    assert forecast(UsageWindow("session", "x", 20), NOW) is None


def test_weekly_wording():
    w = win(80, 24 * 4, 604800, "weekly")
    assert describe(w, forecast(w, NOW))[0] == "照目前速度，約週三上午用完"


def test_store_roundtrip_and_build(tmp_path, monkeypatch):
    monkeypatch.setattr(status_store, "BASE_DIR", tmp_path)
    ok = ProviderStatus("claude", "ok", "", "pro", [win(60, 3)], NOW, notes=["額外用量：1.00"])
    err = ProviderStatus("claude", "error", "網路連不上", fetched_at=NOW)
    status_store.save("claude", err, ok)
    assert status_store.load("claude") == (err, ok)
    part = ProviderStatus("gemini", "ok", "", "plus", [win(10, 3)], NOW)
    out = ProviderStatus("gemini", "login_required", fetched_at=NOW)
    both = ProviderStatus("gemini", "ok", windows=part.windows, fetched_at=NOW,
                          parts=[("Gemini", part), ("副帳號", out)])
    status_store.save("gemini", both, both)
    secs = overview.build(cfg.normalize({}), NOW)
    assert [s.title for s in secs] == ["Claude", "Gemini", "Gemini（副帳號）", "Codex", "Antigravity"]
    assert [s.provider for s in secs] == ["claude", "gemini", "gemini", "codex", "antigravity"]     # 代表色靠這個
    c = secs[0]
    assert c.stale and c.right == "讀取失敗，14:00 的資料" and c.problem == "" and c.notes
    assert c.rows[0].used == 60 and not c.rows[0].pace and c.rows[0].marker is None      # 舊數字不預測
    assert not secs[1].stale and secs[1].rows[0].pace
    assert secs[2].rows == [] and "尚未登入" in secs[2].problem
    assert secs[3].problem == "讀取中…"


def test_after_reset_no_forecast():
    r = overview.make_row(win(90, 1), NOW, NOW + timedelta(hours=2))
    assert r.pace == "" and "重設時間" in r.reset


def test_corrupt_status_file(tmp_path, monkeypatch):
    monkeypatch.setattr(status_store, "BASE_DIR", tmp_path)
    status_store.status_path("claude").write_text('{"current": {"x": 1}}')
    assert status_store.load("claude") is None


def test_expired_login_shows_what_to_do():
    st = ProviderStatus("codex", "login_required", "登入已過期，開一下 Codex 讓它自動更新", fetched_at=NOW)
    s = overview.make_section("Codex", st, None, NOW)
    assert s.stale and s.right == "讀取失敗" and s.problem == st.message
    ok = ProviderStatus("codex", "ok", "", "go", [win(24, 3)], NOW - timedelta(minutes=30))
    s = overview.make_section("Codex", st, ok, NOW)                  # 有上次的數字就一起顯示
    assert s.stale and s.right == "讀取失敗，13:30 的資料" and s.rows[0].used == 24 and s.problem == st.message
    st = ProviderStatus("codex", "login_required", "找不到 Codex 登入檔", fetched_at=NOW)
    s = overview.make_section("Codex", st, ok, NOW)
    assert s.stale and "設定" in s.problem and s.rows == []          # 沒登入：打叉，但不留舊數字


def test_failed_without_old_data_and_old_data_from_another_day():
    err = ProviderStatus("codex", "error", "網路連不上", fetched_at=NOW)
    s = overview.make_section("Codex", err, None, NOW)
    assert s.stale and s.right == "讀取失敗" and "網路" in s.problem
    ok = ProviderStatus("codex", "ok", "", "go", [win(5, 3)], NOW - timedelta(days=2))
    assert overview.make_section("Codex", err, ok, NOW).right == "讀取失敗，12/20 14:00 的資料"


def test_antigravity_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(status_store, "BASE_DIR", tmp_path)
    s = cfg.normalize({f"show_{k}": k == "antigravity" for k in cfg.PROVIDER_KEYS})
    off = ProviderStatus("antigravity", "not_running", "沒有開", fetched_at=NOW)
    status_store.save("antigravity", off, None)
    assert overview.build(s, NOW) == []                      # 沒裝的人不會看到這一區
    part = ProviderStatus("antigravity", "ok", "", "Pro", [win(10, 3)], NOW)
    ok = ProviderStatus("antigravity", "ok", "", "Pro", [win(10, 3)], NOW,
                        parts=[("Gemini", part), ("Claude／GPT", part)])
    status_store.save("antigravity", off, ok)
    sec, = overview.build(s, NOW)
    assert sec.stale and sec.right == "讀取失敗，14:00 的資料" and not sec.problem
    assert [r.label for r in sec.rows] == ["Gemini 5 小時", "Claude／GPT 5 小時"]


def test_compact_row_and_tip():
    r = overview.make_row(win(60, 3), NOW, NOW)
    assert r.left == "3時0分" and r.pace_warn
    assert overview.row_tip(r).splitlines() == [
        "5 小時：已用 60%", "3 小時 0 分後重設（17:00）", "照目前速度，約 15:20 用完", "白線＝這段時間已過 40%",
        "淡色刻度＝照目前速度會再用到的部分"]
    assert overview.make_row(win(5, 70, 604800), NOW, NOW).left == "2天22時"
    assert overview.make_row(UsageWindow("session", "5 小時", 0), NOW, NOW).left == "—"


def test_gemini_labels_match_other_providers():
    w = UsageWindow("session", "目前用量", 5), UsageWindow("weekly", "每週上限", 5)
    st = ProviderStatus("gemini", "ok", "", "pro", list(w), NOW)
    assert [r.label for r in overview.make_section("Gemini", st, None, NOW).rows] == ["5 小時", "每週"]
