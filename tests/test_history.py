import json
from datetime import date, datetime, timedelta, timezone

import pytest

from aiusage import history, settings as cfg, status_store
from aiusage.model import ProviderStatus, UsageWindow
from aiusage.tray.logic import ForecastTracker

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=TZ)
WEEK = 604800


@pytest.fixture(autouse=True)
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "BASE_DIR", tmp_path)
    monkeypatch.setattr(status_store, "BASE_DIR", tmp_path)
    return tmp_path


def week(used, reset=NOW + timedelta(days=3), period=WEEK):
    return UsageWindow("weekly", "每週", used, reset, "", period)


def feed(*readings):
    s = {}
    for used, at, *reset in readings:
        s = history.add_reading(s, week(used, *reset), at)
    return s


def test_daily_increase_and_first_reading_is_only_a_baseline():
    s = feed((40, NOW), (43, NOW + timedelta(hours=1)), (50.5, NOW + timedelta(days=1)))
    assert s["days"] == {"2026-12-22": 3, "2026-12-23": 7.5}


def test_closed_days_count_on_next_run_and_small_drop_ignored():
    s = feed((10, NOW), (30, NOW + timedelta(days=2)), (29, NOW + timedelta(days=2, hours=1)))
    assert s["days"] == {"2026-12-22": 0, "2026-12-24": 20} and s["closed"] == []


def test_reset_closes_period():
    r1, r2 = NOW + timedelta(days=1), NOW + timedelta(days=8)
    s = feed((41, NOW, r1), (5, NOW + timedelta(days=2), r2))
    assert s["closed"] == [[r1.isoformat(), 41.0]] and s["days"]["2026-12-24"] == 5
    s = feed((41, NOW, r1), (60, NOW + timedelta(days=2), r2))           # 重設後用得比上一期還多
    assert s["closed"][0][1] == 41 and s["days"]["2026-12-24"] == 60


def test_server_late_or_early_reset():
    r1 = NOW + timedelta(days=1)
    s = feed((41, NOW, r1), (41, r1 + timedelta(seconds=5), r1))          # 時間到了但伺服器還沒重設：不能重複算
    assert s["closed"] == [] and s["days"]["2026-12-23"] == 0
    s = feed((41, NOW, r1), (2, NOW + timedelta(hours=1), NOW + timedelta(days=7)))      # 對方提早重設
    assert s["closed"][0][1] == 41 and s["days"]["2026-12-22"] == 2
    s = feed((41, NOW, r1), (0, r1 + timedelta(hours=1), None))           # 重設後還沒開始用，沒有重設時間
    assert s["closed"][0][1] == 41


def test_sliding_reset_time_while_unused():
    s = feed(*[(0, NOW + timedelta(days=i), NOW + timedelta(days=i + 30), 30 * 86400) for i in range(5)])
    assert s["closed"] == [] and set(s["days"].values()) == {0}


def test_plan_change_restarts_and_old_days_dropped():
    s = feed((40, NOW), (90, NOW + timedelta(hours=1), NOW + timedelta(days=20), 30 * 86400))
    assert s["days"] == {"2026-12-22": 0}
    s["days"]["2020-01-01"] = 5
    s = history.add_reading(s, week(95, NOW + timedelta(days=20), 30 * 86400), NOW + timedelta(hours=2))
    assert s["days"] == {"2026-12-22": 5}


def test_record_file_and_block():
    def st(used, at, reset):
        return ProviderStatus("claude", "ok", windows=[UsageWindow("session", "5 小時", 9, None, "", 18000),
                                                       week(used, reset)], fetched_at=at)
    history.record("claude", st(41, NOW - timedelta(days=3), NOW - timedelta(days=1)))
    history.record("claude", ProviderStatus("claude", "error", "x", fetched_at=NOW))      # 失敗不記
    history.record("claude", st(12, NOW, NOW + timedelta(days=6)))
    b = history.build(cfg.normalize({}), NOW)[0]
    assert b.title == "Claude" and b.headline == "這週 12%・上週用到 41%" and b.unit == "每週"
    assert len(b.days) == 30 and b.days[-1] == (date(2026, 12, 22), 12) and b.days[-2][1] is None
    b = history.build(cfg.normalize({}), NOW + timedelta(days=7))[0]                       # 過了重設時間還沒讀到新的
    assert b.headline == "上週用到 12%"
    assert history.build(cfg.normalize({}), NOW + timedelta(days=30))[0].headline == ""


def test_gemini_accounts_kept_apart_in_combined_mode():
    s = cfg.normalize({"gemini_accounts": [{"id": "default", "name": "主"}, {"id": "a2", "name": "副"}],
                       "gemini_display": "combined"})
    p = [ProviderStatus("gemini", "ok", windows=[week(u)], fetched_at=NOW) for u in (10, 20)]
    history.record("gemini", ProviderStatus("gemini", "ok", windows=p[1].windows, fetched_at=NOW,
                                            parts=[("主", p[0]), ("副", p[1])]), s["gemini_accounts"])
    assert history.load("gemini")[""]["last"]["used"] == 10 and history.load("gemini-a2")[""]["last"]["used"] == 20
    assert [b.title for b in history.build(s, NOW)] == ["Claude", "Gemini（主）", "Gemini（副）", "Codex"]
    history.record("gemini", ProviderStatus("gemini", "login_required", fetched_at=NOW))
    assert history.load("gemini")[""]["last"] is None              # 登出：下次登入可能是別的帳號


def test_antigravity_groups():
    def part(u):
        return ProviderStatus("antigravity", "ok", windows=[week(u)], fetched_at=NOW)
    s = cfg.normalize({f"show_{k}": k == "antigravity" for k in cfg.PROVIDER_KEYS})
    assert history.build(s, NOW) == []
    st = part(3)
    st.parts = [("Gemini", part(3)), ("Claude／GPT", part(0))]
    history.record("antigravity", st)
    assert [b.title for b in history.build(s, NOW)] == ["Antigravity Gemini"]


@pytest.mark.parametrize("text", ["", "[]", '{"series": []}', '{"series": {"": 5}}',
                                  '{"series": {"": {"days": {"x": 1, "2026-12-01": "a"}, "closed": [1, ["x", 2], []], '
                                  '"last": {"used": "?"}, "period": "z"}}}'])
def test_damaged_file(text):
    history.history_path("claude").write_text(text, encoding="utf-8")
    history.build(cfg.normalize({}), NOW)
    history.record("claude", ProviderStatus("claude", "ok", windows=[week(5)], fetched_at=NOW))
    assert history.load("claude")[""]["last"]["used"] == 5


def test_day_tip():
    assert history.day_tip(date(2026, 12, 22), 3.0, "每週") == "12/22（週二） 用了每週額度的 3%"
    assert history.day_tip(date(2026, 12, 22), None, "每週") == "12/22（週二） 沒有紀錄"
    assert "2.5%" in history.day_tip(date(2026, 12, 22), 2.5, "每週") and "10%" in history.day_tip(NOW.date(), 10.0, "")


# ── 會提早用完的通知 ─────────────────────────────────────
def st5(used, minutes_in, start=NOW):
    w = UsageWindow("session", "5 小時", used, start + timedelta(hours=5), "", 18000)
    return ProviderStatus("claude", "ok", windows=[w], fetched_at=start + timedelta(minutes=minutes_in))


def test_forecast_notifies_once_per_period():
    t = ForecastTracker("Claude")
    assert t.update(st5(30, 20)) == [] and t.update(st5(35, 40)) == []        # 剛重設：不管用多快都不吵
    assert t.update(st5(40, 60)) == []                                        # 第一次超速：等下一次確認
    (title, msg), = t.update(st5(45, 70))
    assert title == "Claude 可能會提早用完" and "照目前速度，約 16:35 用完" in msg and "19:00 重設" in msg
    assert t.update(st5(60, 80)) == [] and t.update(st5(70, 90)) == []
    later = NOW + timedelta(hours=5)                                          # 下一期重新計算
    assert t.update(st5(45, 60, later)) == [] and len(t.update(st5(50, 70, later))) == 1


def test_forecast_same_reading_twice_does_not_count_as_two():
    t = ForecastTracker("Claude")
    assert t.update(st5(40, 60)) == [] and t.update(st5(40, 60)) == []


def test_forecast_quiet_cases():
    t = ForecastTracker("Claude")
    for used, m in ((85, 200), (86, 210)):                    # 剩不到 20%：由剩餘門檻的通知負責
        assert t.update(st5(used, m)) == []
    for used, m in ((41, 120), (43, 125)):                    # 預計 103%：差一點點不吵
        assert t.update(st5(used, m)) == []
    assert t.update(ProviderStatus("claude", "error")) == []


def test_forecast_remembered_after_restart():
    done = {}
    t = ForecastTracker("Claude", notified=done)
    t.update(st5(40, 60)), t.update(st5(45, 70))
    status_store.save_notified("claude", {"": done})
    again = ForecastTracker("Claude", notified=status_store.load_notified("claude")[""])
    assert again.update(st5(50, 80)) == [] and again.update(st5(55, 90)) == []
    status_store.remove("claude")
    assert status_store.load_notified("claude") == {}


def test_forecast_switch(monkeypatch):
    from aiusage.tray.app import TrayApp
    app = TrayApp("claude", "Claude", lambda: None)
    s = cfg.normalize({"notify_forecast": False})
    app._apply_settings(s)
    assert app._forecast_events(st5(40, 60)) == [] and app._forecast_events(st5(45, 70)) == []
    app._apply_settings(cfg.normalize({"notify": False}))
    assert not app.forecast_on
    app._apply_settings(cfg.normalize({}))
    assert app._forecast_events(st5(50, 80)) == [] and len(app._forecast_events(st5(55, 90))) == 1
    assert json.loads(status_store._notified_path("claude").read_text())[""]["session"]
