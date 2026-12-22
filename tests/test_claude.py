import json
import time
import urllib.error
from datetime import datetime, timezone

import pytest

from aiusage.providers import claude

NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
PAYLOAD = {
    "five_hour": {"utilization": 21.0, "resets_at": "2026-12-22T17:00:00.123+00:00"},
    "seven_day": {"utilization": 79.0, "resets_at": "2026-12-25T02:00:00+00:00"},
    "seven_day_opus": None,
    "nimbus_quill": {"utilization": 0, "resets_at": None},
    "extra_usage": {"is_enabled": True, "used_credits": 420, "monthly_limit": 1000, "currency": "USD"},
    "limits": [
        {"group": "weekly", "resets_at": "2026-12-25T02:00:00+00:00", "percent": 79},
        {"group": "weekly", "resets_at": None, "percent": 5, "scope": {"model": {"display_name": "Fable"}}},
    ],
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """假的登入檔與狀態資料夾；預設 token 沒過期。"""
    monkeypatch.setattr(claude, "BASE_DIR", tmp_path / "base")
    monkeypatch.setattr(claude.cfg, "BASE_DIR", tmp_path / "base")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(claude, "find_cli", lambda: "claude")

    def login(token="t1", expires=None):
        (tmp_path / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "accessToken": token, "subscriptionType": "pro",
            "expiresAt": (expires or time.time() + 3600) * 1000}}))
    login()
    return login


def _http(code, headers=None):
    return urllib.error.HTTPError("u", code, "", headers or {}, None)


def test_parse():
    st = claude.parse_usage(PAYLOAD, NOW, "pro")
    assert st.status == "ok"
    assert [(w.key, w.label, w.used_percent, w.period_seconds) for w in st.windows] == [
        ("session", "5 小時", 21.0, 18000), ("weekly", "每週", 79.0, 604800),
        ("p604800_fable", "每週 Fable", 5.0, 604800)]
    assert st.notes == ["額外用量：4.20 / 10.00 USD"]


@pytest.mark.parametrize("bad", [None, [], {}, {"five_hour": None}, {"five_hour": {"utilization": "x"}},
                                 {"limits": "x", "extra_usage": []}])
def test_parse_unknown_shape_never_guesses(bad):
    assert claude.parse_usage(bad, NOW).status == "parse_error"


def test_not_logged_in(env, tmp_path):
    (tmp_path / ".credentials.json").unlink()
    assert claude.fetch().status == "login_required"


def test_half_written_file_is_not_logout(env, tmp_path):
    (tmp_path / ".credentials.json").write_text('{"claudeAi')
    assert claude.fetch().status == "error"


def test_repeated_fetch_sends_one_request(env, monkeypatch):
    calls = []
    monkeypatch.setattr(claude, "_request", lambda t: calls.append(t) or PAYLOAD)
    assert claude.fetch().status == claude.fetch().status == "ok"
    assert calls == ["t1"]


def test_rate_limit_waits(env, monkeypatch):
    calls = []

    def req(t):
        calls.append(t)
        raise _http(429, {"Retry-After": "1800"})
    monkeypatch.setattr(claude, "_request", req)
    assert "太頻繁" in claude.fetch().message
    assert "太頻繁" in claude.fetch().message
    assert len(calls) == 1


def test_expired_token_refreshed_by_cli(env, monkeypatch):
    env("old", time.time() - 10)
    calls = []
    monkeypatch.setattr(claude, "_request", lambda t: calls.append(t) or PAYLOAD)
    monkeypatch.setattr(claude.subprocess, "run", lambda *a, **k: env("new"))
    assert claude.fetch().status == "ok"
    assert calls == ["new"]                      # 過期的 token 不會送出去


def test_refresh_at_most_once_per_hour_and_can_be_disabled(env, monkeypatch):
    env("old", time.time() - 10)
    runs = []
    monkeypatch.setattr(claude.subprocess, "run", lambda *a, **k: runs.append(a))
    claude.cfg.save({"claude_auto_refresh": False})
    assert claude.fetch().message == claude.EXPIRED_MESSAGE
    assert runs == []
    claude.cfg.save({"claude_auto_refresh": True})
    claude.fetch()
    claude.fetch()
    assert len(runs) == 1


def test_state_file_has_no_token(env, monkeypatch):
    env("secret-token")
    monkeypatch.setattr(claude, "_request", lambda t: PAYLOAD)
    claude.fetch()
    assert "secret-token" not in (claude.BASE_DIR / "claude-state.json").read_text()
