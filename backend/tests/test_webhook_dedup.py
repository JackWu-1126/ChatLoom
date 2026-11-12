"""A redelivered LINE / Messenger / Instagram webhook event is handled once (app/dedup.py)."""

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event as sa_event
from sqlalchemy import func, select

from app import config, dedup, journeys
from app.channels import line as line_mod
from app.channels import meta
from app.channels.line import LineError
from app.db import SessionLocal, engine
from app.main import app
from app.models import ContactTag, InboundEvent, Message, Tag

from .conftest import ADMIN
from .test_flows import edge, make_bot, put_flow
from .test_meta import event as meta_event
from .test_meta import signed

SECRET = "s3cret"


# ---- helpers -----------------------------------------------------------------------------------------------------------


def make_line_bot(client, name="線上"):
    bot = make_bot(client, name)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_channel_secret": SECRET, "line_access_token": "tok"}, headers=ADMIN)
    put_flow(client, bot["welcome_flow_id"], [
        {"id": "s", "type": "start", "data": {}},
        {"id": "m", "type": "message", "data": {"text": "歡迎"}},
        {"id": "t", "type": "tag", "data": {"add": ["來過"]}},
    ], [edge("s", "m"), edge("m", "t")])
    client.post(f"/api/admin/bots/{bot['id']}/triggers", json={"keywords": ["你好"], "match": "contains", "flow_id": bot["welcome_flow_id"]}, headers=ADMIN)
    return bot


@pytest.fixture
def line_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(line_mod.LineClient, "_post", lambda self, path, payload: sent.append((path, payload)))
    monkeypatch.setattr(line_mod.LineClient, "display_name", lambda self, uid: "小美")
    return sent


def line_event(text="你好", event_id="01EVENT000000000000000001", user="U1", reply_token="rt", redelivery=False):
    ev = {
        "type": "message", "replyToken": reply_token, "source": {"type": "user", "userId": user},
        "message": {"type": "text", "id": "m1", "text": text},
        "deliveryContext": {"isRedelivery": redelivery},
    }
    if event_id is not None:
        ev["webhookEventId"] = event_id
    return ev


def post_line(client, bot_id, *events):
    body = json.dumps({"events": list(events)}).encode()
    sig = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()
    return client.post(f"/webhook/line/{bot_id}", content=body, headers={"X-Line-Signature": sig})


def count(model, **where):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model).where(*[getattr(model, k) == v for k, v in where.items()]))


def events_rows():
    with SessionLocal() as db:
        return [(e.bot_id, e.channel, e.event_key, e.status) for e in db.scalars(select(InboundEvent).order_by(InboundEvent.id))]


def replies(sent):
    return [p for path, p in sent if path.endswith("/reply")]


NOW = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)


def add_events(rows):
    with SessionLocal() as db:
        db.add_all(rows)
        db.commit()


# ---- LINE --------------------------------------------------------------------------------------------------------------


def test_line_redelivery_is_handled_once(client, line_sent):
    bot = make_line_bot(client)
    assert post_line(client, bot["id"], line_event()).status_code == 200
    first_messages = count(Message)
    assert len(replies(line_sent)) == 1 and first_messages >= 2  # the user's text and the bot's reply

    assert post_line(client, bot["id"], line_event(redelivery=True)).status_code == 200
    assert len(replies(line_sent)) == 1  # not answered again
    assert count(Message) == first_messages  # one set of messages
    assert count(Tag) == 1 and count(ContactTag) == 1
    assert events_rows() == [(bot["id"], "line", "01EVENT000000000000000001", "done")]


def test_line_events_in_one_batch_are_both_handled(client, line_sent):
    bot = make_line_bot(client)
    post_line(client, bot["id"], line_event(event_id="E1"), line_event(event_id="E2"))  # same replyToken, different events
    assert len(replies(line_sent)) == 2
    assert [r[2] for r in events_rows()] == ["E1", "E2"]


def test_the_same_key_on_two_bots_is_handled_by_each(client, line_sent):
    a, b = make_line_bot(client, "A"), make_line_bot(client, "B")
    post_line(client, a["id"], line_event())
    post_line(client, b["id"], line_event())
    assert len(replies(line_sent)) == 2
    assert sorted(r[0] for r in events_rows()) == sorted([a["id"], b["id"]])


def test_event_without_a_key_is_not_deduplicated(client, line_sent):
    bot = make_line_bot(client)
    post_line(client, bot["id"], line_event(event_id=None))
    post_line(client, bot["id"], line_event(event_id=None))
    assert len(replies(line_sent)) == 2  # handled as before
    assert events_rows() == []


def test_line_reply_failure_still_marks_the_event_done(client, monkeypatch):
    bot = make_line_bot(client)
    calls = []

    def fail(self, path, payload):
        calls.append(path)
        raise LineError("down")

    monkeypatch.setattr(line_mod.LineClient, "_post", fail)
    monkeypatch.setattr(line_mod.LineClient, "display_name", lambda self, uid: "小美")
    assert post_line(client, bot["id"], line_event()).status_code == 200
    assert events_rows()[0][3] == "done"
    messages = count(Message)
    assert post_line(client, bot["id"], line_event(redelivery=True)).status_code == 200
    assert len(calls) == 1 and count(Message) == messages  # the script did not run again


def test_unfollow_is_not_blocked_by_dedup(client, line_sent):
    bot = make_line_bot(client)
    unfollow = {"type": "unfollow", "webhookEventId": "U-1", "source": {"type": "user", "userId": "U9"}}
    assert post_line(client, bot["id"], unfollow).status_code == 200
    assert events_rows() == []


# ---- a failed first attempt ---------------------------------------------------------------------------------------------


def test_receive_raising_is_retried_only_after_the_lease(client, line_sent, monkeypatch):
    from app.routers import public

    bot = make_line_bot(client)
    soft = TestClient(app, raise_server_exceptions=False)
    real = public.receive

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(public, "receive", boom)
    assert post_line(soft, bot["id"], line_event()).status_code == 500
    assert events_rows()[0][3] == "processing"  # not marked done
    monkeypatch.setattr(public, "receive", real)

    assert post_line(soft, bot["id"], line_event(redelivery=True)).status_code == 200
    assert count(Message) == 0 and not replies(line_sent)  # inside the lease: skipped

    later = dedup.utcnow() + dedup.LEASE + timedelta(seconds=1)
    monkeypatch.setattr(dedup, "utcnow", lambda: later)
    assert post_line(soft, bot["id"], line_event(redelivery=True)).status_code == 200
    assert len(replies(line_sent)) == 1  # picked up after the lease
    assert events_rows()[0][3] == "done"
    messages = count(Message)
    assert post_line(soft, bot["id"], line_event(redelivery=True)).status_code == 200
    assert len(replies(line_sent)) == 1 and count(Message) == messages  # and only once


# ---- Messenger / Instagram ----------------------------------------------------------------------------------------------


def post_meta(client, bot, payload):
    body, headers = signed("appsecret", payload)
    return client.post(f"/webhook/meta/{bot['id']}", content=body, headers=headers)


def meta_bot(client, monkeypatch):
    from .test_meta import setup_bot

    bot, _, sent = setup_bot(client, monkeypatch)
    return bot, sent


@pytest.mark.parametrize("platform", ["messenger", "instagram"])
def test_meta_message_mid_is_handled_once(client, monkeypatch, platform):
    bot, sent = meta_bot(client, monkeypatch)
    payload = meta_event(platform, "PSID1", message={"mid": "m.abc", "text": "你好"})
    post_meta(client, bot, payload)
    messages = count(Message)
    assert len(sent) == 1
    post_meta(client, bot, payload)
    assert len(sent) == 1 and count(Message) == messages
    assert events_rows() == [(bot["id"], platform, "m.abc", "done")]


def test_meta_postback_mid_is_the_key(client, monkeypatch):
    bot, sent = meta_bot(client, monkeypatch)
    # Same mid but another timestamp: only the mid can tell that this is a redelivery.
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=1, postback={"mid": "m.pb", "payload": "x", "title": "t"}))
    n = len(sent)
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=2, postback={"mid": "m.pb", "payload": "x", "title": "t"}))
    assert len(sent) == n
    assert [r[2] for r in events_rows()] == ["m.pb"]


def test_meta_postback_without_mid_is_keyed_by_a_hash(client, monkeypatch):
    bot, _ = meta_bot(client, monkeypatch)
    pb = {"payload": "x", "title": "t"}
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=5, postback=pb))
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=5, postback=pb))  # redelivery
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=5, postback={"payload": "y", "title": "t"}))  # another button
    post_meta(client, bot, meta_event("messenger", "PSID1", timestamp=6, postback=pb))  # pressed again later
    keys = [r[2] for r in events_rows()]
    expected = "h:" + hashlib.sha256(b"PSID1|5|x").hexdigest()
    assert len(keys) == 3 and expected in keys and all(k.startswith("h:") for k in keys)


def test_meta_two_events_in_one_batch_are_both_handled(client, monkeypatch):
    bot, sent = meta_bot(client, monkeypatch)
    payload = meta_event("messenger", "PSID1", message={"mid": "m.1", "text": "你好"})
    payload["entry"][0]["messaging"].append({"sender": {"id": "PSID1"}, "recipient": {"id": "PAGE"}, "message": {"mid": "m.2", "text": "你好"}})
    post_meta(client, bot, payload)
    assert len(sent) == 2 and [r[2] for r in events_rows()] == ["m.1", "m.2"]


def test_meta_event_without_any_key_is_not_deduplicated(client, monkeypatch):
    bot, sent = meta_bot(client, monkeypatch)
    payload = meta_event("messenger", "PSID1", message={"text": "你好"})
    post_meta(client, bot, payload)
    post_meta(client, bot, payload)
    assert len(sent) == 2 and events_rows() == []


def test_meta_send_failure_still_marks_the_event_done(client, monkeypatch):
    bot, sent = meta_bot(client, monkeypatch)

    def fail(self, path, payload):
        raise meta.MetaError("down")

    monkeypatch.setattr(meta.MetaClient, "_post", fail)
    post_meta(client, bot, meta_event("messenger", "PSID1", message={"mid": "m.f", "text": "你好"}))
    assert events_rows()[0][3] == "done"


# ---- the keys ----------------------------------------------------------------------------------------------------------


def test_long_keys_are_hashed_not_truncated(client, line_sent):
    bot = make_line_bot(client)
    a, b = "x" * 300, "x" * 299 + "y"  # identical for the first 255 characters
    post_line(client, bot["id"], line_event(event_id=a), line_event(event_id=b))
    assert len(replies(line_sent)) == 2
    keys = [r[2] for r in events_rows()]
    assert keys == ["sha256:" + hashlib.sha256(a.encode()).hexdigest(), "sha256:" + hashlib.sha256(b.encode()).hexdigest()]
    assert all(len(k) <= 255 for k in keys)
    post_line(client, bot["id"], line_event(event_id=a))  # a long key is still recognized
    assert len(replies(line_sent)) == 2


def test_a_key_of_exactly_255_characters_is_stored_as_is():
    key = "k" * 255
    assert dedup.store_key(key) == key
    assert dedup.store_key(key + "k").startswith("sha256:")


# ---- claiming ----------------------------------------------------------------------------------------------------------


def test_two_sessions_claiming_the_same_key_only_one_wins(client):
    bot = make_bot(client)
    with SessionLocal() as one, SessionLocal() as two:
        first = dedup.claim(one, bot["id"], "line", "K", now=NOW)
        second = dedup.claim(two, bot["id"], "line", "K", now=NOW)
    assert first is not None and second is None
    assert count(InboundEvent) == 1


def test_takeover_of_an_expired_claim_is_conditional(client):
    bot = make_bot(client)
    late = NOW + dedup.LEASE + timedelta(seconds=1)
    with SessionLocal() as one:
        dedup.claim(one, bot["id"], "line", "K", now=NOW)
    state = {"armed": True}

    def rival(conn, cursor, statement, params, context, executemany):
        # Between the loser's SELECT and its UPDATE, another worker takes the expired claim over.
        if state["armed"] and statement.startswith("UPDATE inbound_events"):
            state["armed"] = False
            with SessionLocal() as other:
                state["other"] = dedup.claim(other, bot["id"], "line", "K", now=late)

    sa_event.listen(engine, "before_cursor_execute", rival)
    try:
        with SessionLocal() as loser:
            lost = dedup.claim(loser, bot["id"], "line", "K", now=late)
    finally:
        sa_event.remove(engine, "before_cursor_execute", rival)
    assert state["other"] is not None and lost is None


def test_lease_boundary(client):
    bot = make_bot(client)
    with SessionLocal() as db:
        assert dedup.claim(db, bot["id"], "line", "K", now=NOW) is not None
        assert dedup.claim(db, bot["id"], "line", "K", now=NOW + timedelta(minutes=5)) is None  # exactly at the lease: still held
        assert dedup.claim(db, bot["id"], "line", "K", now=NOW + timedelta(minutes=5, seconds=1)) is not None


def test_done_is_never_taken_over(client):
    bot = make_bot(client)
    with SessionLocal() as db:
        c = dedup.claim(db, bot["id"], "line", "K", now=NOW)
        dedup.done(db, c)
        assert dedup.claim(db, bot["id"], "line", "K", now=NOW + timedelta(days=1)) is None


def test_a_superseded_worker_cannot_mark_the_event_done(client):
    bot = make_bot(client)
    with SessionLocal() as db:
        old = dedup.claim(db, bot["id"], "line", "K", now=NOW)
        new = dedup.claim(db, bot["id"], "line", "K", now=NOW + timedelta(minutes=6))
        assert new is not None
        dedup.done(db, old)  # the first worker finally finishes: it no longer owns the claim
        assert events_rows()[0][3] == "processing"
        dedup.done(db, new)
        assert events_rows()[0][3] == "done"


# ---- cleanup -----------------------------------------------------------------------------------------------------------


def _row(bot_id, key, claimed_at):
    return InboundEvent(bot_id=bot_id, channel="line", event_key=key, status="done", claimed_at=claimed_at)


def test_cleanup_deletes_only_what_is_older_than_the_retention(client, monkeypatch):
    bot = make_bot(client)
    monkeypatch.setattr(config, "WEBHOOK_DEDUP_DAYS", 7.0)
    boundary = datetime(2026, 1, 3, 12, 0, 0, tzinfo=timezone.utc)  # NOW - 7 days, written out
    add_events([_row(bot["id"], "old", boundary - timedelta(seconds=1)), _row(bot["id"], "new", boundary + timedelta(seconds=1))])
    with SessionLocal() as db:
        assert dedup.cleanup(db, now=NOW) == 1
    assert [r[2] for r in events_rows()] == ["new"]


def test_cleanup_deletes_in_batches_until_nothing_is_left(client):
    bot = make_bot(client)
    old = NOW - timedelta(days=30)
    with SessionLocal() as db:
        db.execute(InboundEvent.__table__.insert(), [
            {"bot_id": bot["id"], "channel": "line", "event_key": f"k{i}", "status": "done", "claimed_at": old} for i in range(2500)
        ])
        db.add(_row(bot["id"], "keep", NOW))
        db.commit()
    deletes = []

    def spy(conn, cursor, statement, params, context, executemany):
        if statement.startswith("DELETE FROM inbound_events"):
            deletes.append(statement)

    sa_event.listen(engine, "before_cursor_execute", spy)
    try:
        with SessionLocal() as db:
            assert dedup.cleanup(db, now=NOW) == 2500
    finally:
        sa_event.remove(engine, "before_cursor_execute", spy)
    assert len(deletes) == 3  # 1000 + 1000 + 500
    assert [r[2] for r in events_rows()] == ["keep"]


def test_the_scheduler_tick_cleans_up(client, monkeypatch):
    bot = make_bot(client)
    monkeypatch.setattr(config, "WEBHOOK_DEDUP_DAYS", 7.0)
    add_events([_row(bot["id"], "ancient", datetime(2020, 1, 1, tzinfo=timezone.utc)), _row(bot["id"], "fresh", dedup.utcnow())])
    journeys.scheduler_tick(SessionLocal)
    assert [r[2] for r in events_rows()] == ["fresh"]


def test_a_failing_cleanup_does_not_stop_the_scheduler_tick(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(dedup, "cleanup", boom)
    journeys.scheduler_tick(SessionLocal)  # logs, does not raise


def test_deleting_a_bot_deletes_its_records(client, line_sent):
    bot = make_line_bot(client)
    post_line(client, bot["id"], line_event())
    assert count(InboundEvent) == 1
    assert client.delete(f"/api/admin/bots/{bot['id']}", headers=ADMIN).status_code in (200, 204)
    assert count(InboundEvent) == 0


# ---- CHATLOOM_WEBHOOK_DEDUP_DAYS ---------------------------------------------------------------------------------------


def test_dedup_days_default_and_valid_values(monkeypatch):
    monkeypatch.delenv("CHATLOOM_WEBHOOK_DEDUP_DAYS", raising=False)
    assert config._webhook_dedup_days() == 7
    monkeypatch.setenv("CHATLOOM_WEBHOOK_DEDUP_DAYS", "0.5")
    assert config._webhook_dedup_days() == 0.5


@pytest.mark.parametrize("raw", ["0", "-1", "abc", "", "nan", "inf", "99999999"])
def test_invalid_dedup_days_stops_startup(monkeypatch, raw):
    monkeypatch.setenv("CHATLOOM_WEBHOOK_DEDUP_DAYS", raw)
    with pytest.raises(ValueError, match="CHATLOOM_WEBHOOK_DEDUP_DAYS"):
        config._webhook_dedup_days()


def test_cleanup_uses_the_configured_retention(client, monkeypatch):
    bot = make_bot(client)
    monkeypatch.setattr(config, "WEBHOOK_DEDUP_DAYS", 1.0)
    add_events([_row(bot["id"], "two-days", NOW - timedelta(days=2))])
    with SessionLocal() as db:
        assert dedup.cleanup(db, now=NOW) == 1
