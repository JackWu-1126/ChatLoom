"""Broadcasts that are cut off mid-send: the row exists from the start, progress is committed step by step, a send that
stopped making progress becomes "interrupted", and nothing is ever retried or resumed.

The HTTP layer is the same fake as in test_broadcast_status.py. Every send scenario runs on both paths: an immediate
send (API) and a scheduled one (run_due_broadcasts). Real process kills are not simulated here (a scratch script does
that); here the "dead" process is a row in the state it would have left.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app import broadcasts, journeys
from app.channels import line
from app.db import SessionLocal
from app.models import Broadcast, Contact, Message, utcnow

from .test_broadcast_status import PATHS, message_count, net, send, setup  # noqa: F401  (net is a fixture)
from .test_broadcasts import future, get_bc, iso, post, race_before_update, run
from .test_flows import make_bot


def snapshot(bot_id):
    """What a second connection sees right now (only committed data)."""
    with SessionLocal() as other:
        row = other.execute(select(Broadcast.status, Broadcast.sent_count, Broadcast.progress_at).where(Broadcast.bot_id == bot_id)).one()
        msgs = other.scalar(select(func.count()).select_from(Message).where(Message.bot_id == bot_id, Message.sender == "broadcast"))
    return {"status": row.status, "count": row.sent_count, "progress": row.progress_at, "messages": msgs}


@pytest.fixture
def clock(monkeypatch):
    """broadcasts.utcnow() moves one second per call, so 'progress moved forward' does not depend on the OS clock."""
    base = datetime.now(timezone.utc)
    calls = []
    monkeypatch.setattr(broadcasts, "utcnow", lambda: base + timedelta(seconds=len(calls.append(1) or calls)))


def add_row(bot_id, status="sending", progress_ago=None, created_ago=timedelta(hours=1), name="r", sent_count=0, scheduled_at=None):
    with SessionLocal() as db:
        now = utcnow()
        bc = Broadcast(
            bot_id=bot_id, name=name, conditions=[], message={"outs": broadcasts.build_outs("x")}, status=status,
            sent_count=sent_count, created_at=now - created_ago, scheduled_at=scheduled_at,
            progress_at=None if progress_ago is None else now - progress_ago,
        )
        db.add(bc)
        db.commit()
        return bc.id


# ---- progress is committed step by step --------------------------------------------------------------------------


@PATHS
def test_each_line_batch_commits_messages_count_and_progress_together(client, net, clock, path):
    bot_id = setup(client, line_n=12)  # batches of 5, 5, 2
    seen = []
    net.line_rule = lambda n, p: seen.append(snapshot(bot_id)) or 200
    assert send(client, bot_id, path)[:2] == ("sent", 12)
    # what was visible to another connection when batch 1, 2, 3 left: everything accepted so far, nothing more
    assert [(s["status"], s["count"], s["messages"]) for s in seen] == [("sending", 0, 0), ("sending", 5, 5), ("sending", 10, 10)]
    assert seen[0]["progress"] < seen[1]["progress"] < seen[2]["progress"], "progress_at must move after every batch"
    assert get_bc(1).progress_at > seen[2]["progress"]


@PATHS
def test_each_messenger_person_commits_progress_even_when_refused(client, net, clock, path):
    bot_id = setup(client, meta_n=3)
    seen = []

    def rule(rid, message):
        seen.append(snapshot(bot_id))
        return 400 if rid == "M0" else 200

    net.meta_rule = rule
    assert send(client, bot_id, path)[:2] == ("partial", 2)
    assert [(s["count"], s["messages"]) for s in seen] == [(0, 0), (0, 0), (1, 1)]  # M0 refused: nothing recorded
    assert seen[0]["progress"] < seen[1]["progress"] < seen[2]["progress"], "a refused person is still a sign of life"


@PATHS
def test_nothing_holds_the_database_write_lock_during_an_outside_call(client, net, path):
    """Before, one transaction covered the whole send, so another connection's write waited for the lock (SQLite:
    'database is locked' after 5.5 s). Now a write from another connection goes through during every call."""
    bot_id = setup(client, line_n=7, meta_n=2)
    outcomes = []

    def write_elsewhere():
        try:
            with SessionLocal() as other:
                other.execute(update(Contact).where(Contact.bot_id == bot_id).values(note="touched"))
                other.commit()
            outcomes.append("ok")
        except Exception as exc:  # the fake HTTP layer would turn it into a delivery error: record it instead
            outcomes.append(type(exc).__name__)

    net.line_rule = lambda n, p: write_elsewhere() or 200
    net.meta_rule = lambda rid, m: write_elsewhere() or 200
    assert send(client, bot_id, path)[:2] == ("sent", 9)
    assert outcomes == ["ok"] * 4  # 2 LINE batches + 2 Messenger people


@PATHS
def test_unexpected_error_mid_send_keeps_the_record_and_who_was_reached(client, monkeypatch, path):
    """Rule g: whatever happens the row leaves "sending". The people reached before the error stay counted."""
    bot_id = setup(client, line_n=12)
    calls = []

    def multicast(self, ids, msgs):
        calls.append(list(ids))
        if len(calls) == 2:
            raise ValueError("bug")

    monkeypatch.setattr(line.LineClient, "multicast", multicast)
    monkeypatch.setattr(line, "MULTICAST_BATCH", 5)
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 5, 5)
    assert "ValueError" in error and len(calls) == 2


# ---- the threshold --------------------------------------------------------------------------------------------


def test_default_threshold_is_five_minutes_and_longer_than_the_worst_gap_between_progress_writes():
    assert broadcasts.INTERRUPT_AFTER == timedelta(minutes=5)
    # worst gap: one Messenger person = 2 requests, each httpx timeout=10 applies to connect, write and read, plus the lock wait
    worst = timedelta(seconds=2 * 3 * 10 + 6)
    assert broadcasts.INTERRUPT_AFTER >= 4 * worst, "keep a real margin over the longest legitimate silence"


def test_mark_interrupted_uses_the_real_default_threshold(client):
    bot_id = make_bot(client)["id"]
    fresh = add_row(bot_id, progress_ago=timedelta(minutes=4, seconds=50), name="fresh")
    stale = add_row(bot_id, progress_ago=timedelta(minutes=5, seconds=10), name="stale", sent_count=7)
    with SessionLocal() as db:
        assert broadcasts.mark_interrupted(db) == 1
    assert get_bc(fresh).status == "sending"
    row = get_bc(stale)
    assert row.status == "interrupted" and row.sent_count == 7  # the count stays: it is a lower bound, never zeroed
    assert row.error == broadcasts.INTERRUPTED_NOTE and row.sent_at is None
    assert "不要直接重送" in row.error and "人數不明" in row.error


def test_rows_without_progress_time_count_from_created_at(client):
    bot_id = make_bot(client)["id"]
    old = add_row(bot_id, progress_ago=None, created_ago=timedelta(hours=2), name="old")
    young = add_row(bot_id, progress_ago=None, created_ago=timedelta(seconds=30), name="young")
    with SessionLocal() as db:
        assert broadcasts.mark_interrupted(db) == 1
    assert (get_bc(old).status, get_bc(young).status) == ("interrupted", "sending")


def test_only_sending_rows_are_ever_marked(client):
    bot_id = make_bot(client)["id"]
    ids = {s: add_row(bot_id, status=s, progress_ago=timedelta(days=1), name=s) for s in
           ("scheduled", "sent", "partial", "failed", "cancelled", "draft", "interrupted")}
    with SessionLocal() as db:
        assert broadcasts.mark_interrupted(db) == 0
    assert {s: get_bc(i).status for s, i in ids.items()} == {s: s for s in ids}
    assert all(get_bc(i).error == "" for i in ids.values())  # not even the explanation is written into other rows


def test_marking_twice_changes_nothing_the_second_time(client):
    bot_id = make_bot(client)["id"]
    bid = add_row(bot_id, progress_ago=timedelta(hours=1))
    with SessionLocal() as a, SessionLocal() as b:  # two workers' scheduler ticks
        assert broadcasts.mark_interrupted(a) == 1
        assert broadcasts.mark_interrupted(b) == 0
    assert get_bc(bid).status == "interrupted"


def test_marking_is_conditional_a_row_that_finished_meanwhile_stays_finished(client):
    bot_id = make_bot(client)["id"]
    bid = add_row(bot_id, progress_ago=timedelta(hours=1))
    with race_before_update(f"UPDATE broadcasts SET status='sent', sent_count=9 WHERE id={bid}"):  # the send ends first
        with SessionLocal() as db:
            assert broadcasts.mark_interrupted(db) == 0
    row = get_bc(bid)
    assert (row.status, row.sent_count, row.error) == ("sent", 9, "")


def test_marking_is_conditional_a_row_that_made_progress_meanwhile_stays_sending(client):
    bot_id = make_bot(client)["id"]
    bid = add_row(bot_id, progress_ago=timedelta(hours=1))
    stamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S.%f")
    with race_before_update(f"UPDATE broadcasts SET progress_at='{stamp}' WHERE id={bid}"):  # a live batch finishes first
        with SessionLocal() as db:
            assert broadcasts.mark_interrupted(db) == 0
    assert get_bc(bid).status == "sending"


# ---- the scheduler is the only thing that marks ----------------------------------------------------------------


def test_scheduler_tick_marks_a_dead_send_never_resends_it_and_still_sends_the_next_one(client, monkeypatch):
    """A1: 1200 people, the process died during batch 2, and another broadcast is queued behind it."""
    bot = make_bot(client)
    for i in range(3):
        with SessionLocal() as db:
            db.add(Contact(bot_id=bot["id"], channel="line", external_id=f"U{i}"))
            db.commit()
    dead = add_row(bot["id"], progress_ago=timedelta(minutes=6), name="dead", sent_count=500)
    when = future()
    nxt = post(client, bot["id"], scheduled_at=iso(when), name="next").json()
    with SessionLocal() as db:
        db.get(Broadcast, nxt["id"]).scheduled_at = utcnow() - timedelta(seconds=5)
        db.commit()
    calls = []
    monkeypatch.setattr(line.LineClient, "multicast", lambda self, ids, msgs: calls.append(list(ids)))

    journeys.scheduler_tick(SessionLocal)
    assert get_bc(dead).status == "interrupted" and get_bc(dead).sent_count == 500
    assert get_bc(nxt["id"]).status == "sent"
    assert calls == [["U0", "U1", "U2"]]  # only the queued one went out; the dead one was not sent again
    journeys.scheduler_tick(SessionLocal)
    journeys.scheduler_tick(SessionLocal)
    assert len(calls) == 1 and get_bc(dead).status == "interrupted"


def test_an_interrupted_scheduled_broadcast_is_never_picked_up_again_by_the_scheduler(client, monkeypatch):
    """A1 for a scheduled send: its scheduled_at is long past, batch 1 of 3 went out, the process died. Whatever the
    scheduler does afterwards (now moving forward), the row must not be claimed or sent again."""
    bot = make_bot(client)
    for i in range(3):
        with SessionLocal() as db:
            db.add(Contact(bot_id=bot["id"], channel="line", external_id=f"U{i}"))
            db.commit()
    dead = add_row(bot["id"], progress_ago=timedelta(minutes=6), name="dead", sent_count=500,
                   scheduled_at=utcnow() - timedelta(minutes=30))
    calls = []
    monkeypatch.setattr(line.LineClient, "multicast", lambda self, ids, msgs: calls.append(list(ids)))

    journeys.scheduler_tick(SessionLocal)
    assert get_bc(dead).status == "interrupted"
    for hours in (1, 24, 24 * 30):
        assert run(utcnow() + timedelta(hours=hours)) == 0
        journeys.scheduler_tick(SessionLocal)
    row = get_bc(dead)
    assert calls == [] and (row.status, row.sent_count) == ("interrupted", 500)
    assert row.sent_at is None and row.error == broadcasts.INTERRUPTED_NOTE


def test_scheduler_tick_leaves_a_live_send_alone(client):
    bot_id = make_bot(client)["id"]
    live = add_row(bot_id, progress_ago=timedelta(seconds=40))
    journeys.scheduler_tick(SessionLocal)
    assert get_bc(live).status == "sending"


def test_failure_to_mark_does_not_stop_due_broadcasts(client, monkeypatch):
    bot = make_bot(client)
    with SessionLocal() as db:
        db.add(Contact(bot_id=bot["id"], channel="line", external_id="U1"))
        db.commit()
    nxt = post(client, bot["id"], scheduled_at=iso(future())).json()
    with SessionLocal() as db:
        db.get(Broadcast, nxt["id"]).scheduled_at = utcnow() - timedelta(seconds=5)
        db.commit()
    calls = []
    monkeypatch.setattr(line.LineClient, "multicast", lambda self, ids, msgs: calls.append(1))

    def boom(db, *a, **k):
        raise RuntimeError("marker bug")

    monkeypatch.setattr(broadcasts, "mark_interrupted", boom)
    journeys.scheduler_tick(SessionLocal)
    assert get_bc(nxt["id"]).status == "sent" and calls == [1]


def test_without_a_scheduler_tick_a_dead_send_stays_sending(client):
    """CHATLOOM_SCHEDULER_INTERVAL=0 (as in the tests): run_due_broadcasts alone never marks anything."""
    bot_id = make_bot(client)["id"]
    dead = add_row(bot_id, progress_ago=timedelta(days=3))
    assert run(utcnow() + timedelta(days=30)) == 0
    assert get_bc(dead).status == "sending"


# ---- a slow worker that was declared dead while it is still sending ----------------------------------------------


def declare_dead():
    """What another worker's scheduler does once the threshold has passed."""
    with SessionLocal() as other:
        assert broadcasts.mark_interrupted(other, now=utcnow() + timedelta(minutes=10)) == 1


@PATHS
def test_slow_worker_declared_dead_mid_send_stops_and_reports_exactly_what_it_sent(client, net, path):
    bot_id = setup(client, line_n=12)  # batches of 5, 5, 2
    net.line_rule = lambda n, p: (declare_dead() if n == 1 else None) or 200
    status, count, error = send(client, bot_id, path)
    assert len(net.line_calls) == 2, "after it learned it was declared dead it must not send the next batch"
    assert (status, count, message_count(bot_id)) == ("partial", 10, 10)  # the batch that was in flight is recorded
    assert "判定為中斷" in error and "其餘 2 人沒有送出" in error


@PATHS
def test_slow_worker_declared_dead_during_its_last_batch_ends_as_sent(client, net, path):
    """Nothing is left to send, so the real result replaces the guess: no stale 'interrupted' on a finished send."""
    bot_id = setup(client, line_n=12)
    net.line_rule = lambda n, p: (declare_dead() if n == 2 else None) or 200
    assert send(client, bot_id, path) == ("sent", 12, "")
    assert len(net.line_calls) == 3 and message_count(bot_id) == 12


@PATHS
def test_slow_worker_declared_dead_stops_messenger_too(client, net, path):
    bot_id = setup(client, meta_n=4)
    net.meta_rule = lambda rid, m: (declare_dead() if rid == "M1" else None) or 200
    status, count, error = send(client, bot_id, path)
    assert [rid for rid, _ in net.meta_calls] == ["M0", "M1"]
    assert (status, count, message_count(bot_id)) == ("partial", 2, 2)
    assert "其餘 2 人沒有送出" in error


@PATHS
def test_a_late_finish_never_overwrites_a_row_that_is_not_sending_or_interrupted(client, net, path):
    bot_id = setup(client, line_n=7)

    def take_over(n, p):
        if n == 0:
            with SessionLocal() as other:
                other.execute(update(Broadcast).where(Broadcast.bot_id == bot_id).values(status="cancelled", error="hand-edited"))
                other.commit()
        return 200

    net.line_rule = take_over
    status, count, error = send(client, bot_id, path)
    assert (status, error) == ("cancelled", "hand-edited")
    assert count == 5 and len(net.line_calls) == 1  # it noticed and stopped; the batch it sent is counted


def test_api_lists_interrupted_rows_with_progress_time_and_cancel_still_refuses(client):
    from .conftest import ADMIN

    bot_id = make_bot(client)["id"]
    bid = add_row(bot_id, status="interrupted", progress_ago=timedelta(hours=1), sent_count=4)
    rows = client.get(f"/api/admin/bots/{bot_id}/broadcasts", headers=ADMIN).json()
    assert rows[0]["status"] == "interrupted" and rows[0]["sent_count"] == 4
    assert rows[0]["progress_at"].endswith("+00:00")
    assert client.post(f"/api/admin/broadcasts/{bid}/cancel", headers=ADMIN).status_code == 409
