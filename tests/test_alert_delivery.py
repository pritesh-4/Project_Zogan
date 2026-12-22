"""
Alerting v2: offline-safe retries, per-channel deliveries, incident threads, message text, ntfy / Exotel request
shapes, the delivery worker and heartbeat, and device-health messages. No network: urlopen and senders are faked.
"""

import json
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from zogan import config
import zogan.alerts.channels as channels
import zogan.alerts.dispatcher as dispatcher
from zogan.alerts.incidents import IncidentNotifier
from zogan.alerts.messages import render_long, render_sms
from zogan.alerts.models import DELIVERY_FAILED, DELIVERY_RETRYING, DELIVERY_SENT, AlertEvent, delivery_key
from zogan.alerts.queue import PersistentAlertQueue

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=timezone.utc).timestamp()  # 14:30 IST


def _event(level="HIGH", event_id="zogan-abc", ts=T0, **kw):
    return AlertEvent(
        event_id=event_id,
        timestamp=datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        alert_level=level,
        confidence=0.9,
        camera_id="cam-test",
        **kw,
    )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ALERT_LOG_FILE", str(tmp_path / "alerts.jsonl"))
    monkeypatch.setattr(config, "ALERT_QUEUE_FILE", str(tmp_path / "queue.jsonl"))
    monkeypatch.setattr(config, "OFFLINE_QUEUE_ENABLED", True)
    monkeypatch.setattr(config, "ALERT_RETRY_LIMIT", 0)
    monkeypatch.setattr(
        config,
        "ALERT_ROUTES",
        {"CRITICAL": ["telegram"], "HIGH": ["telegram"], "ALL_CLEAR": ["telegram"], "SYSTEM": ["telegram"]},
    )
    monkeypatch.setattr(config, "HEARTBEAT_URL", "")
    monkeypatch.setattr(config, "SITE_NAME", "")
    monkeypatch.setattr(config, "SITE_MAP_URL", "")
    q = PersistentAlertQueue(queue_file=tmp_path / "queue.jsonl")
    return q


class FlakyTelegram:
    """Fails while `down` is True, then succeeds; records every send."""

    def __init__(self, monkeypatch, down=True, result=None):
        self.down, self.sent, self.result = down, [], result
        monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: True)
        monkeypatch.setattr(dispatcher, "send_telegram_alert", self)

    def __call__(self, event, timeout=None):
        if self.down:
            return self.result or {"success": False, "status": "network_error", "error": "no route"}
        self.sent.append(event)
        return {"success": True, "status": "sent"}


# ----------------------------------------------------------------------------- queue / retry policy


def test_hour_long_outage_keeps_retrying_and_delivers_after_reconnect(env, monkeypatch):
    tg = FlakyTelegram(monkeypatch)
    dispatcher.dispatch_alert(_event(), queue=env, verbose=False)
    key = delivery_key(_event())

    now = T0
    for _ in range(40):  # ~an hour of failed retries
        now = env.get(key).next_retry_time
        dispatcher.process_delivery_queue(queue=env, now=now)
    item = env.get(key)
    assert item.status == DELIVERY_RETRYING
    assert item.next_retry_time - now <= config.ALERT_RETRY_MAX_DELAY_SECONDS  # backoff is capped

    tg.down = False
    dispatcher.process_delivery_queue(queue=env, now=item.next_retry_time)
    assert env.get(key).status == DELIVERY_SENT and len(tg.sent) == 1


def test_delivery_gives_up_after_max_age(env, monkeypatch):
    FlakyTelegram(monkeypatch)
    item = env.enqueue(_event(), error="down", now=T0)
    env.mark_attempt_failed(item.key, "down", now=T0 + config.ALERT_MAX_DELIVERY_AGE_SECONDS + 1)
    assert env.get(item.key).status == DELIVERY_FAILED


def test_permanent_error_fails_at_once_and_rate_limit_waits(env, monkeypatch):
    FlakyTelegram(monkeypatch, result={"success": False, "status": "http_error", "error": "401", "permanent": True})
    dispatcher.dispatch_alert(_event(event_id="bad-token"), queue=env, verbose=False)
    assert env.get("bad-token").status == DELIVERY_FAILED

    FlakyTelegram(monkeypatch, result={"success": False, "status": "http_error", "error": "429", "retry_after": 120})
    item = env.enqueue(_event(event_id="busy"), error="x", now=T0)
    env.mark_attempt_failed(item.key, "429", now=T0, retry_after=120)
    assert env.get("busy").next_retry_time >= T0 + 120


def test_escalation_is_not_lost_while_first_alert_is_queued(env, monkeypatch):
    FlakyTelegram(monkeypatch)
    first = _event("HIGH", kind="ALERT", incident_id="zogan-abc", sequence=0)
    update = _event("CRITICAL", kind="UPDATE", incident_id="zogan-abc", sequence=1)
    dispatcher.dispatch_alert(first, queue=env, verbose=False)
    dispatcher.dispatch_alert(update, queue=env, verbose=False)
    levels = sorted(i.event.alert_level for i in env.get_pending())
    assert levels == ["CRITICAL", "HIGH"]
    # When the link returns, the most severe goes first.
    assert env.get_ready_for_retry(now=T0 + 10**6)[0].event.alert_level == "CRITICAL"


def test_full_queue_drops_finished_items_before_pending_alerts(tmp_path):
    q = PersistentAlertQueue(queue_file=tmp_path / "q.jsonl", max_size=3, retry_limit=0)
    done = q.enqueue(_event(event_id="done"), error="x", now=T0)
    q.mark_sent(done.key)
    q.enqueue(_event("CRITICAL", event_id="crit"), error="x", now=T0)
    q.enqueue(_event("HIGH", event_id="high"), error="x", now=T0)
    q.enqueue(_event("HIGH", event_id="new"), error="x", now=T0 + 1)
    assert set(q.items) == {"crit", "high", "new"}
    q.enqueue(_event("CRITICAL", event_id="crit2"), error="x", now=T0 + 2)
    assert "crit" in q.items and "crit2" in q.items and "high" not in q.items  # oldest lowest-level goes


def test_old_queue_file_without_channel_loads_as_telegram(tmp_path):
    path = tmp_path / "q.jsonl"
    legacy = {
        "event": {"event_id": "old-1", "alert_level": "HIGH"},
        "enqueued_at": T0,
        "attempts": 1,
        "last_attempt_time": T0,
        "next_retry_time": T0,
        "status": "PENDING",
    }
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    item = PersistentAlertQueue(queue_file=path).get("old-1")
    assert item.channel == "telegram" and item.recipient is None


# ----------------------------------------------------------------------------- routing / channels


def test_routes_send_each_channel_and_recipient_separately(env, monkeypatch):
    monkeypatch.setattr(config, "ALERT_ROUTES", {"CRITICAL": ["telegram", "ntfy", "sms"]})
    FlakyTelegram(monkeypatch, down=False)
    calls = []
    monkeypatch.setitem(
        channels.CHANNELS,
        "ntfy",
        channels.FunctionChannel(
            "ntfy",
            lambda: True,
            lambda e, recipient, timeout: calls.append(("ntfy", recipient)) or {"success": True, "status": "sent"},
        ),
    )

    def sms(e, recipient, timeout):
        calls.append(("sms", recipient))
        return {"success": recipient != "+91000", "status": "http_error", "error": "bad number"}

    monkeypatch.setitem(
        channels.CHANNELS, "sms", channels.FunctionChannel("sms", lambda: True, sms, lambda: ["+91111", "+91000"])
    )
    monkeypatch.setattr(dispatcher, "CHANNELS", channels.CHANNELS)
    res = dispatcher.dispatch_alert(_event("CRITICAL"), queue=env, verbose=False)
    assert calls == [("ntfy", None), ("sms", "+91111"), ("sms", "+91000")]
    assert res["channels"]["telegram"] == "sent" and res["channels"]["sms:+91111"] == "sent"
    assert [i.recipient for i in env.get_pending()] == ["+91000"]  # only the failed number is retried


def test_all_clear_skips_level_threshold_and_unknown_route_is_rejected(env, monkeypatch):
    tg = FlakyTelegram(monkeypatch, down=False)
    clear = _event("LOW", kind="ALL_CLEAR")
    dispatcher.dispatch_alert(clear, queue=env, verbose=False)
    assert tg.sent == [clear]
    monkeypatch.setattr(config, "ALERT_ROUTES", {"HIGH": ["telegram", "pager"]})
    with pytest.raises(ValueError, match="pager"):
        dispatcher.DeliveryWorker()


class FakeUrlopen:
    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)

        class R:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"{}"

        return R()


def test_ntfy_text_and_photo_requests(monkeypatch, tmp_path):
    fake = FakeUrlopen()
    monkeypatch.setattr(channels.urllib.request, "urlopen", fake)
    monkeypatch.setattr(config, "NTFY_SERVER", "https://ntfy.example")
    monkeypatch.setattr(config, "NTFY_TOPIC", "zogan-x7f3")
    monkeypatch.setenv("NTFY_TOKEN", "tk_secret")

    assert channels.send_ntfy(_event("CRITICAL"))["success"]
    req = fake.requests[-1]
    body = json.loads(req.data)
    assert req.full_url == "https://ntfy.example" and body["topic"] == "zogan-x7f3"
    assert body["priority"] == 5 and req.get_header("Authorization") == "Bearer tk_secret"

    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"\xff\xd8jpeg")
    monkeypatch.setattr(config, "TELEGRAM_SEND_THUMBNAIL", True)
    channels.send_ntfy(_event("HIGH", thumbnail_path=str(thumb)))
    req = fake.requests[-1]
    query = urllib.parse.parse_qs(urllib.parse.urlparse(req.full_url).query)
    assert req.get_method() == "PUT" and req.data == b"\xff\xd8jpeg"
    assert query["priority"] == ["4"] and "Camera: cam-test" in query["message"][0]


def test_exotel_sms_and_voice_requests(monkeypatch):
    fake = FakeUrlopen()
    monkeypatch.setattr(channels.urllib.request, "urlopen", fake)
    for k, v in {"EXOTEL_SID": "acme", "EXOTEL_API_KEY": "k", "EXOTEL_API_TOKEN": "t"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config, "EXOTEL_SMS_FROM", "ZOGANA")
    monkeypatch.setattr(config, "EXOTEL_DLT_ENTITY_ID", "E1")
    monkeypatch.setattr(config, "EXOTEL_DLT_TEMPLATE_ID", "T9")
    monkeypatch.setattr(config, "ALERT_SMS_RECIPIENTS", ["+919800000001"])
    monkeypatch.setattr(config, "EXOTEL_CALLER_ID", "08000000000")
    monkeypatch.setattr(config, "EXOTEL_VOICE_FLOW_URL", "http://my.exotel.com/acme/exoml/start_voice/1")
    monkeypatch.setattr(config, "ALERT_VOICE_RECIPIENTS", ["+919800000002"])

    assert channels.send_sms(_event(), recipient="+919800000001")["success"]
    req = fake.requests[-1]
    form = urllib.parse.parse_qs(req.data.decode())
    assert req.full_url == "https://api.in.exotel.com/v1/Accounts/acme/Sms/send.json"
    assert form["To"] == ["+919800000001"] and form["DltTemplateId"] == ["T9"] and form["DltEntityId"] == ["E1"]
    assert req.get_header("Authorization").startswith("Basic ")

    assert channels.send_voice(_event("CRITICAL"), recipient="+919800000002")["success"]
    form = urllib.parse.parse_qs(fake.requests[-1].data.decode())
    assert fake.requests[-1].full_url.endswith("/Calls/connect.json")
    assert form["From"] == ["+919800000002"] and form["CallerId"] == ["08000000000"]


def test_unconfigured_channels_are_skipped(env, monkeypatch):
    monkeypatch.setattr(config, "ALERT_ROUTES", {"HIGH": ["telegram", "ntfy", "sms", "voice"]})
    monkeypatch.setattr(config, "NTFY_TOPIC", "")
    monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: False)
    for k in ("EXOTEL_SID", "EXOTEL_API_KEY", "EXOTEL_API_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    res = dispatcher.dispatch_alert(_event(), queue=env, verbose=False)
    assert set(res["channels"].values()) == {"not_configured"} and env.total_count == 0


# ----------------------------------------------------------------------------- message text


def test_message_has_identity_local_time_and_delay_note(monkeypatch):
    monkeypatch.setattr(config, "SITE_NAME", "Valparai east")
    msg = render_long(_event(), now=T0 + 30)
    assert "Site: Valparai east" in msg and "Camera: cam-test" in msg
    assert "Time: 2026-12-15 14:30 IST" in msg and "DELAYED" not in msg

    late = render_long(_event(), now=T0 + 47 * 60)
    assert late.startswith("⏳ DELAYED: seen 14:30 IST (47 min ago)")


def test_sms_fills_template_and_fits_one_sms(monkeypatch):
    monkeypatch.setattr(config, "SITE_NAME", "Valparai east")
    sms = render_sms(_event("CRITICAL"), now=T0)
    assert (
        sms == "ZOGAN ALERT: elephant CRITICAL near cam cam-test, Valparai east, 14:30 IST. Stay indoors and keep away."
    )
    assert len(sms) <= 160
    monkeypatch.setattr(config, "ALERT_SMS_TEMPLATE", "{unknown}Elephant at {site}")
    assert render_sms(_event()) == "Elephant at Valparai east"  # unknown placeholders never break an alert


# ----------------------------------------------------------------------------- incident threads


def test_incident_thread_alert_update_reminder_all_clear(monkeypatch):
    monkeypatch.setattr(config, "ALERT_REMINDER_SECONDS", 600.0)
    monkeypatch.setattr(config, "ALL_CLEAR_QUIET_SECONDS", 600.0)
    sent = []
    n = IncidentNotifier(send=sent.append)

    assert n.classify(_event("HIGH", event_id="e1"), now=T0) == "ALERT"
    assert n.classify(_event("HIGH", event_id="e1"), now=T0 + 30) is None  # no spam on the 30 s cooldown
    assert n.classify(_event("MEDIUM", event_id="e1"), now=T0 + 40) is None  # below HIGH never goes out
    upd = _event("CRITICAL", event_id="e1")
    assert n.classify(upd, now=T0 + 60) == "UPDATE" and upd.incident_id == "e1" and upd.sequence == 1

    # Occluded for 3 minutes; the risk engine opened a new event, but it is the same incident.
    n.tick(False, now=T0 + 240)
    again = _event("CRITICAL", event_id="e2")
    assert n.classify(again, now=T0 + 241) is None and n.incident_id == "e1"
    assert n.classify(_event("CRITICAL", event_id="e2"), now=T0 + 60 + 600) == "REMINDER"

    n.tick(True, now=T0 + 700)
    assert not [t for t in range(710, 1300, 10) if n.tick(False, now=T0 + t)]
    clear = n.tick(False, now=T0 + 1300)
    assert sent == [clear] and clear.kind == "ALL_CLEAR" and clear.incident_id == "e1"
    assert "No elephant seen for 10 min" in clear.message and "peak risk CRITICAL" in clear.message
    assert not n.active and n.classify(_event("HIGH", event_id="e3"), now=T0 + 2000) == "ALERT"


def test_system_messages_are_rate_limited_per_status(monkeypatch):
    monkeypatch.setattr(config, "SYSTEM_ALERT_MIN_INTERVAL_SECONDS", 900.0)
    sent = []
    n = IncidentNotifier(send=sent.append)
    assert n.system("device", "OFFLINE", "camera lost", now=T0)
    assert n.system("device", "OFFLINE", "camera lost", now=T0 + 60) is None
    assert n.system("device", "RECOVERED", "now HEALTHY", now=T0 + 90)
    assert [e.kind for e in sent] == ["SYSTEM", "SYSTEM"] and "DEVICE OFFLINE: camera lost" in sent[0].message


def test_pipeline_sends_one_remote_alert_but_logs_every_decision(monkeypatch, tmp_path):
    import zogan.ai.pipeline as pipeline_mod
    from tests.test_pipeline import VILLAGE, FakeModel, _box, make_pipeline

    monkeypatch.setattr(config, "EVENT_CLIP_DIR", str(tmp_path / "clips"))
    monkeypatch.setattr(config, "OFFLINE_QUEUE_ENABLED", False)
    monkeypatch.setattr(config, "ALERT_COOLDOWN_SECONDS", 0.0)  # every frame is an alert decision
    calls = []
    monkeypatch.setattr(pipeline_mod, "dispatch_alert", lambda event, **kw: calls.append((event, kw)))
    p = make_pipeline(
        FakeModel([_box(0, 0.95, (100, 100, 300, 300), track_id=7)]),
        max_frames=20,
        sim_lat=VILLAGE[0],
        sim_lon=VILLAGE[1],
    )
    assert p.run() is True
    remote = [e for e, kw in calls if kw.get("send_telegram", True)]
    assert len(calls) > 1 and [e.kind for e in remote] == ["ALERT"]


# ----------------------------------------------------------------------------- worker / heartbeat


def test_worker_drains_without_frames_and_pings_heartbeat(env, monkeypatch):
    tg = FlakyTelegram(monkeypatch, down=False)
    env.enqueue(_event(event_id="left-over"), error="offline at shutdown", now=T0)  # from a previous run
    pings = []
    monkeypatch.setattr(dispatcher, "http_request", lambda url, **kw: pings.append(url) or {"success": True})
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://hc.example/ping/abc")
    monkeypatch.setattr(config, "HEARTBEAT_INTERVAL_SECONDS", 300.0)
    healthy = {"ok": True}
    w = dispatcher.DeliveryWorker(queue=env, alive=lambda: healthy["ok"])

    w.run_once(now=T0 + 10)
    assert [e.event_id for e in tg.sent] == ["left-over"] and pings == ["https://hc.example/ping/abc"]
    w.run_once(now=T0 + 100)
    assert len(pings) == 1  # not due yet
    healthy["ok"] = False
    w.run_once(now=T0 + 400)
    assert len(pings) == 1  # unhealthy pipeline goes silent, so the external monitor alerts

    monkeypatch.setattr(dispatcher, "http_request", lambda url, **kw: 1 / 0)
    healthy["ok"] = True
    w.run_once(now=T0 + 800)  # a broken heartbeat never raises


def test_worker_thread_starts_and_stops_within_budget(env, monkeypatch):
    FlakyTelegram(monkeypatch, down=False)
    w = dispatcher.DeliveryWorker(queue=env, poll_seconds=0.05).start()
    env.enqueue(_event(event_id="late"), error="x", now=time.time() - 60)
    w.stop(flush_seconds=2.0)
    assert env.get("late").status == DELIVERY_SENT


# ----------------------------------------------------------------------------- channel plugins


class _Pager:
    name = "pager"

    def __init__(self):
        self.sent = []

    def is_configured(self):
        return True

    def recipients(self, event):
        return ["ranger-1"]

    def send(self, event, recipient, timeout):
        self.sent.append((event.alert_level, recipient))
        return {"success": True, "status": "sent"}


def test_a_registered_channel_receives_routed_alerts(env, monkeypatch):
    pager = _Pager()
    monkeypatch.setattr(channels, "CHANNELS", dict(channels.CHANNELS))
    monkeypatch.setattr(dispatcher, "CHANNELS", channels.CHANNELS)
    channels.register_channel(pager)
    monkeypatch.setattr(config, "ALERT_ROUTES", {"CRITICAL": ["pager"]})
    channels.validate_routes(config.ALERT_ROUTES)  # no longer an unknown channel
    res = dispatcher.dispatch_alert(_event("CRITICAL"), queue=env, verbose=False)
    assert pager.sent == [("CRITICAL", "ranger-1")]
    assert res["channels"]["pager:ranger-1"] == "sent"


def test_a_channel_whose_recipients_crash_does_not_stop_the_next_one(env, monkeypatch):
    def boom():
        raise RuntimeError("no address book")

    pager = _Pager()
    monkeypatch.setattr(channels, "CHANNELS", dict(channels.CHANNELS))
    monkeypatch.setattr(dispatcher, "CHANNELS", channels.CHANNELS)
    channels.register_channel(channels.FunctionChannel("broken", lambda: True, lambda *a, **k: {}, boom))
    channels.register_channel(pager)
    monkeypatch.setattr(config, "ALERT_ROUTES", {"CRITICAL": ["broken", "pager"]})
    res = dispatcher.dispatch_alert(_event("CRITICAL"), queue=env, verbose=False)
    assert res["channels"]["broken"] == "failed"
    assert pager.sent == [("CRITICAL", "ranger-1")]


def test_register_channel_rejects_duplicates_and_non_channels(monkeypatch):
    monkeypatch.setattr(channels, "CHANNELS", dict(channels.CHANNELS))
    with pytest.raises(ValueError):
        channels.register_channel(channels.FunctionChannel("sms", lambda: True, lambda *a, **k: {}))
    with pytest.raises(ValueError):
        channels.register_channel(channels.FunctionChannel("telegram", lambda: True, lambda *a, **k: {}))
    with pytest.raises(TypeError):
        channels.register_channel(object())


def test_broken_plugin_is_reported_not_fatal(monkeypatch, capsys):
    class EP:
        name = "broken"

        def load(self):
            raise ImportError("missing dependency")

    monkeypatch.setattr(channels, "CHANNELS", dict(channels.CHANNELS))
    monkeypatch.setattr(channels, "entry_points", lambda group: [EP()])
    assert channels.load_plugin_channels() == []
    assert "broken" in capsys.readouterr().out


def test_failed_heartbeat_is_retried_soon_not_after_a_full_interval(env, monkeypatch):
    FlakyTelegram(monkeypatch, down=False)
    up = {"ok": False}
    pings = []
    monkeypatch.setattr(dispatcher, "http_request", lambda url, **kw: pings.append(url) or {"success": up["ok"]})
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://hc.example/ping/abc")
    monkeypatch.setattr(config, "HEARTBEAT_INTERVAL_SECONDS", 300.0)
    monkeypatch.setattr(config, "HEARTBEAT_RETRY_SECONDS", 60.0)
    w = dispatcher.DeliveryWorker(queue=env)

    w.run_once(now=T0)  # monitor unreachable
    w.run_once(now=T0 + 30)
    assert len(pings) == 1 and w.heartbeats_sent == 0  # no hammering
    up["ok"] = True
    w.run_once(now=T0 + 61)  # retried after a minute, not five
    assert len(pings) == 2 and w.heartbeats_sent == 1
    w.run_once(now=T0 + 200)
    assert len(pings) == 2  # back on the normal interval


def test_heartbeat_does_not_stall_when_the_clock_steps_backwards(env, monkeypatch):
    FlakyTelegram(monkeypatch, down=False)
    pings = []
    monkeypatch.setattr(dispatcher, "http_request", lambda url, **kw: pings.append(url) or {"success": True})
    monkeypatch.setattr(config, "HEARTBEAT_URL", "https://hc.example/ping/abc")
    monkeypatch.setattr(config, "HEARTBEAT_INTERVAL_SECONDS", 300.0)
    w = dispatcher.DeliveryWorker(queue=env)
    w.run_once(now=T0 + 10_000)  # clock far ahead before NTP sync
    w.run_once(now=T0)  # clock corrected backwards
    assert len(pings) == 2


def test_telegram_sent_reports_the_operator_chat_not_the_last_subscriber(env, monkeypatch):
    def send(event, timeout=None, chat_id=None, buttons=True):
        if chat_id is None:
            return {"success": True, "status": "sent"}
        return {"success": False, "status": "http_error", "error": "chat not found"}

    monkeypatch.setattr(dispatcher, "is_telegram_configured", lambda: True)
    monkeypatch.setattr(dispatcher, "send_telegram_alert", send)
    monkeypatch.setattr(dispatcher, "_recipients", lambda channel, event: [None, "555"])
    event = _event("HIGH")
    res = dispatcher.dispatch_alert(event, queue=env, verbose=False)
    assert res["telegram_sent"] is True and res["telegram_status"] == "sent"
    assert "555" in (event.delivery_error or "")  # the subscriber's failure is still recorded on the alert
    assert not res.get("telegram_error")  # the subscriber's error isn't reported as the operator's
    assert res["channels"]["telegram:555"] != "sent"  # the subscriber's failure is still reported
