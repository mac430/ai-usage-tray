import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from aiusage import setup_checks
from aiusage.providers import antigravity as agy
from aiusage.tray import logic

NOW = datetime(2026, 12, 23, 14, 46, tzinfo=timezone.utc)
BUCKETS = [      # 實際機器上讀到的格式
    {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.99702454, "resetTime": "2026-12-29T05:17:08Z"},
    {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.9911306, "resetTime": "2026-12-23T15:53:36.123456789Z"},
    {"bucketId": "3p-weekly", "window": "weekly", "remainingFraction": 1},
    {"bucketId": "3p-5h", "window": "5h", "remainingFraction": 1},
]


def wrap(buckets):
    return {"response": {"groups": [{"buckets": buckets}]}}


def test_parse():
    st = agy.parse_quota(wrap(BUCKETS), NOW, "Pro")
    assert st.status == "ok" and [n for n, _p in st.parts] == ["Gemini", "Claude／GPT"]
    assert [(w.key, w.used_percent) for w in st.windows] == [("session", 0.9), ("weekly", 0.3)]     # 圖示用較多的那組
    assert st.windows[0].resets_at == datetime(2026, 12, 23, 15, 53, 36, tzinfo=timezone.utc)
    assert st.parts[1][1].windows[0].resets_at is None
    tip = logic.tooltip("Antigravity", st)
    assert "Gemini 0.9%／0.3%" in tip and "Claude／GPT 0%／0%" in tip
    assert "Claude／GPT 每週 已用 0%" in setup_checks.describe(st)[1]


def test_zero_fraction_is_omitted_and_odd_buckets_skipped():
    st = agy.parse_quota(wrap([
        {"bucketId": "gemini-weekly", "window": "weekly"},                               # 省略＝剩 0
        {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 1, "disabled": True},
        {"bucketId": "3p-weekly", "window": "weekly", "remainingAmount": "120"},         # 沒有百分比
        {"bucketId": "3p-day", "window": "daily", "remainingFraction": 0.5}]), NOW)
    assert [(w.key, w.used_percent) for w in st.windows] == [("weekly", 100)] and len(st.parts) == 1


@pytest.mark.parametrize("bad", [None, {}, {"response": None}, {"response": {"groups": 3}}, wrap([]), wrap(["x"]),
                                 wrap([{"window": "5h", "remainingFraction": "a"}])])
def test_unknown_shape(bad):
    assert agy.parse_quota(bad, NOW).status == "parse_error"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """假的 Antigravity：檢查權杖與要求格式。"""
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            ok = self.headers["X-Codeium-Csrf-Token"] == "tok" and body["metadata"]["ideName"] == "antigravity"
            data = wrap(BUCKETS) if "QuotaSummary" in self.path else {
                "userStatus": {"email": "me@example.com", "planStatus": {"planInfo": {"planName": "Pro"}}}}
            out = json.dumps(data).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(agy.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(agy, "_is_antigravity", lambda pid: pid == 1)
    d = tmp_path / ".gemini" / "antigravity" / "daemon"
    d.mkdir(parents=True)

    def write(name="hub_1.json", **kw):
        (d / name).write_text(json.dumps({"pid": 1, "httpPort": s.server_port, "csrfToken": "tok", **kw}))
    yield write
    s.shutdown()


def test_fetch(hub):
    hub()
    st = agy.fetch()
    assert st.status == "ok" and st.plan == "Pro"
    assert "example.com" not in st.to_json() and "tok" not in st.to_json()


def test_wrong_token_is_error(hub):
    hub(csrfToken="old")
    assert agy.fetch().status == "error" and "401" in agy.fetch().message


def test_not_running(hub):
    assert agy.fetch().status == "not_running"
    hub(pid=2)                                    # 上次留下的連線檔，程式已經不在
    (agy.Path.home() / ".gemini/antigravity/daemon/hub_9.json").write_text("{bad")
    st = agy.fetch()
    assert st.status == "not_running" and logic.should_hide(st)
    assert logic.next_interval("not_running", 600, 600) == 60
