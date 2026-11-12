import contextlib
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, select, text

from app import broadcasts, journeys
from app.channels import line, meta
from app.db import SessionLocal, engine
from app.models import Broadcast, Contact

from .conftest import ADMIN
from .test_accounts import add_user, bearer, reset_login_limits, setup_admin  # noqa: F401  (fixture)
from .test_flows import make_bot


def future(hours=1):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def iso(dt):
    return dt.isoformat()


def add_contact(bot_id, channel="line", external_id="U1"):
    with SessionLocal() as db:
        db.add(Contact(bot_id=bot_id, channel=channel, external_id=external_id))
        db.commit()


def post(client, bot_id, **extra):
    body = {"name": "活動", "conditions": [], "text": "哈囉", **extra}
    return client.post(f"/api/admin/bots/{bot_id}/broadcasts", json=body, headers=ADMIN)


def get_bc(bc_id):
    with SessionLocal() as db:
        return db.execute(select(Broadcast).where(Broadcast.id == bc_id).execution_options(populate_existing=True)).scalar_one()


def run(now, **kw):
    with SessionLocal() as db:
        return broadcasts.run_due_broadcasts(db, now=now, **kw)


@pytest.fixture
def multicasts(monkeypatch):
    calls = []
    monkeypatch.setattr(line.LineClient, "multicast", lambda self, ids, msgs: calls.append(list(ids)))
    return calls


# ---- creating ---------------------------------------------------------------


def test_immediate_send_unchanged_and_has_no_scheduled_at_key(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    r = post(client, bot["id"])
    assert r.status_code == 200
    body = r.json()
    assert "scheduled_at" not in body  # rule a
    assert body["status"] == "sent" and body["sent_count"] == 1 and multicasts == [["U1"]]


def test_null_scheduled_at_means_immediate(client, multicasts):  # rule d
    bot = make_bot(client)
    add_contact(bot["id"])
    body = post(client, bot["id"], scheduled_at=None).json()
    assert body["status"] == "sent" and "scheduled_at" not in body


def test_scheduled_does_not_send_and_returns_utc_instant(client, multicasts):  # rule f
    bot = make_bot(client)
    add_contact(bot["id"])
    when = datetime(2099, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=8)))
    r = post(client, bot["id"], scheduled_at=iso(when))
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "scheduled" and body["sent_count"] == 0 and body["sent_at"] is None
    assert body["scheduled_at"] == "2099-01-01T04:00:00+00:00"
    assert multicasts == []
    listed = client.get(f"/api/admin/bots/{bot['id']}/broadcasts", headers=ADMIN).json()
    assert listed[0]["scheduled_at"] == "2099-01-01T04:00:00+00:00"


@pytest.mark.parametrize(
    "value",
    [
        "2099-01-01T12:00:00",  # no timezone
        "2000-01-01T00:00:00+00:00",  # past
        "9999-12-31T23:59:00-12:00",  # overflows when converted to UTC (rule e)
        "0001-01-01T00:00:00+14:00",
        "not a date",
    ],
)
def test_invalid_scheduled_at_is_422(client, multicasts, value):
    bot = make_bot(client)
    assert post(client, bot["id"], scheduled_at=value).status_code == 422
    assert client.get(f"/api/admin/bots/{bot['id']}/broadcasts", headers=ADMIN).json() == []


def test_just_past_time_is_422(client):  # rule d: not in the future
    bot = make_bot(client)
    assert post(client, bot["id"], scheduled_at=iso(datetime.now(timezone.utc) - timedelta(seconds=1))).status_code == 422


def test_far_future_is_allowed(client):  # rule d: no upper bound
    bot = make_bot(client)
    add_contact(bot["id"])  # an empty audience is refused (test_broadcast_schedule_guards.py)
    assert post(client, bot["id"], scheduled_at="9999-12-31T00:00:00+00:00").status_code == 200


# ---- running ----------------------------------------------------------------


def test_run_due_waits_then_sends_once_with_audience_at_send_time(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"], external_id="U1")
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    add_contact(bot["id"], external_id="U2")  # joins after scheduling, before sending

    assert run(when - timedelta(seconds=1)) == 0 and multicasts == []
    assert run(when) == 1  # due means scheduled_at <= now (rule d)
    assert multicasts == [["U1", "U2"]]
    row = get_bc(bc["id"])
    assert row.status == "sent" and row.sent_count == 2 and row.sent_at is not None
    assert run(when + timedelta(hours=1)) == 0 and len(multicasts) == 1  # never twice


def test_claimed_as_sending_and_committed_before_external_call(client, monkeypatch):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    seen = []

    def fake(self, ids, msgs):
        with SessionLocal() as other:  # a second connection sees only committed data
            seen.append(other.scalar(select(Broadcast.status).where(Broadcast.id == bc["id"])))

    monkeypatch.setattr(line.LineClient, "multicast", fake)
    run(when)
    assert seen == ["sending"]


def test_immediate_send_is_committed_as_sending_before_the_external_call(client, monkeypatch):  # rule b (new definition)
    """An immediate send writes its row as "sending" (with progress_at) before anything leaves the process, so a crash
    mid-send cannot make the record vanish; it ends as sent. (It used to be committed only at the very end.)"""
    bot = make_bot(client)
    add_contact(bot["id"])
    seen = []

    def fake(self, ids, msgs):
        with SessionLocal() as other:  # a second connection sees only committed data
            row = other.execute(select(Broadcast.status, Broadcast.progress_at).where(Broadcast.name == "活動")).one_or_none()
            seen.append((row.status, row.progress_at is not None) if row else None)

    monkeypatch.setattr(line.LineClient, "multicast", fake)
    assert post(client, bot["id"]).json()["status"] == "sent"
    assert seen == [("sending", True)]


def test_stuck_sending_is_never_retried(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    with SessionLocal() as db:  # simulate a process that died mid-send
        db.get(Broadcast, bc["id"]).status = "sending"
        db.commit()
    assert run(when + timedelta(days=1)) == 0
    assert multicasts == [] and get_bc(bc["id"]).status == "sending"


def test_line_failure_marks_failed_and_other_broadcasts_still_go(client, monkeypatch):
    bot = make_bot(client)
    other = make_bot(client, "另一個")
    add_contact(bot["id"])
    add_contact(other["id"], external_id="U9")
    when = future()
    bad = post(client, bot["id"], scheduled_at=iso(when)).json()
    good = client.post(
        f"/api/admin/bots/{other['id']}/broadcasts", json={"name": "ok", "text": "x", "scheduled_at": iso(when)}, headers=ADMIN
    ).json()

    def fake(self, ids, msgs):
        if ids == ["U1"]:
            raise line.LineError("LINE 400: bad token")

    monkeypatch.setattr(line.LineClient, "multicast", fake)
    assert run(when) == 2  # failed ones count too (rule h)
    assert get_bc(bad["id"]).status == "failed" and "bad token" in get_bc(bad["id"]).error
    assert get_bc(bad["id"]).sent_count == 0
    assert get_bc(good["id"]).status == "sent"
    assert run(when + timedelta(hours=1)) == 0  # failed is never picked up again


def test_meta_partial_failure_is_partial_with_error_not_counted(client, monkeypatch):  # rule c (now: partial), both paths
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_page_token": "PT"}, headers=ADMIN)
    add_contact(bot["id"], "messenger", "M1")
    add_contact(bot["id"], "messenger", "M2")

    def refuse_m1(self, path, payload):
        if payload["recipient"]["id"] == "M1":
            raise meta.MetaError("outside window")

    monkeypatch.setattr(meta.MetaClient, "_post", refuse_m1)
    now_bc = post(client, bot["id"]).json()
    when = future()
    later = post(client, bot["id"], scheduled_at=iso(when)).json()
    run(when)
    for row in (now_bc, get_bc(later["id"])):
        status = row["status"] if isinstance(row, dict) else row.status
        count = row["sent_count"] if isinstance(row, dict) else row.sent_count
        error = row["error"] if isinstance(row, dict) else row.error
        assert status == "partial" and count == 1 and "Messenger/Instagram 1 人未送達" in error


def test_line_failure_immediate_path_is_failed(client, monkeypatch):  # rule c
    bot = make_bot(client)
    add_contact(bot["id"])

    def boom(self, ids, msgs):
        raise line.LineError("nope")

    monkeypatch.setattr(line.LineClient, "multicast", boom)
    body = post(client, bot["id"]).json()
    assert body["status"] == "failed" and body["error"] == "nope"


def test_unexpected_exception_marks_failed_and_continues(client, monkeypatch):  # rule g
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    first = post(client, bot["id"], scheduled_at=iso(when), name="first").json()
    second = post(client, bot["id"], scheduled_at=iso(when + timedelta(seconds=1)), name="second").json()
    calls = []

    def fake(self, ids, msgs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("bug")

    monkeypatch.setattr(line.LineClient, "multicast", fake)
    assert run(when + timedelta(minutes=1)) == 2
    assert get_bc(first["id"]).status == "failed" and "bug" in get_bc(first["id"]).error
    assert get_bc(second["id"]).status == "sent"


def test_bad_conditions_fail_only_that_broadcast(client, multicasts):  # rule g
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    bad = post(client, bot["id"], scheduled_at=iso(when), name="bad").json()
    with SessionLocal() as db:  # the API only accepts dicts, so corrupt the stored conditions directly
        db.get(Broadcast, bad["id"]).conditions = ["oops"]
        db.commit()
    good = post(client, bot["id"], scheduled_at=iso(when + timedelta(seconds=1)), name="good").json()
    run(when + timedelta(minutes=1))
    assert get_bc(bad["id"]).status == "failed"
    assert get_bc(good["id"]).status == "sent"


def test_failure_to_mark_failed_does_not_stop_others(client, monkeypatch):  # rule g
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    first = post(client, bot["id"], scheduled_at=iso(when), name="first").json()
    second = post(client, bot["id"], scheduled_at=iso(when + timedelta(seconds=1)), name="second").json()
    calls = []

    def fake(self, ids, msgs):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("bug")

    def cannot_mark(db, bid, error):
        raise RuntimeError("row vanished")

    monkeypatch.setattr(line.LineClient, "multicast", fake)
    monkeypatch.setattr(broadcasts, "_mark_failed", cannot_mark)
    assert run(when + timedelta(minutes=1)) == 2
    assert get_bc(first["id"]).status == "sending"  # stuck, not retried
    assert get_bc(second["id"]).status == "sent"
    assert run(when + timedelta(hours=1)) == 0


def test_limit_caps_one_call(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    for i in range(3):
        post(client, bot["id"], scheduled_at=iso(when), name=f"b{i}")
    assert run(when, limit=2) == 2
    assert run(when, limit=2) == 1


# ---- cancelling -------------------------------------------------------------


def test_cancel_scheduled(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    r = client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled" and r.json()["id"] == bc["id"]
    assert r.json()["scheduled_at"] == bc["scheduled_at"]
    assert run(when + timedelta(hours=1)) == 0 and multicasts == []
    assert client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN).status_code == 409


def test_cancel_due_but_unprocessed_still_works(client, multicasts):  # rule i
    bot = make_bot(client)
    add_contact(bot["id"])
    with SessionLocal() as db:  # due long ago, the scheduler has not run yet
        row = Broadcast(
            bot_id=bot["id"], name="old", conditions=[], message={"outs": []}, status="scheduled",
            scheduled_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        db.add(row)
        db.commit()
        bid = row.id
    assert client.post(f"/api/admin/broadcasts/{bid}/cancel", headers=ADMIN).status_code == 200
    assert run(datetime.now(timezone.utc)) == 0 and multicasts == []


def test_cancel_other_states_is_409_and_missing_is_404(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    sent = post(client, bot["id"]).json()
    assert client.post(f"/api/admin/broadcasts/{sent['id']}/cancel", headers=ADMIN).status_code == 409
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    with SessionLocal() as db:
        db.get(Broadcast, bc["id"]).status = "sending"
        db.commit()
    assert client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN).status_code == 409
    assert get_bc(bc["id"]).status == "sending"
    assert client.post("/api/admin/broadcasts/99999/cancel", headers=ADMIN).status_code == 404


def test_cancel_permissions(client, multicasts):
    token = setup_admin(client)
    mine = make_bot(client, "mine")
    theirs = make_bot(client, "theirs")
    add_contact(mine["id"], external_id="U1")
    add_contact(theirs["id"], external_id="U2")
    agent, agent_tok = add_user(client, token, "a@shop.tw", "agent", [mine["id"]])
    marketer, mk_tok = add_user(client, token, "m@shop.tw", "marketer", [mine["id"]])
    when = iso(future())
    mine_bc = post(client, mine["id"], scheduled_at=when).json()
    theirs_bc = post(client, theirs["id"], scheduled_at=when).json()

    assert client.post(f"/api/admin/broadcasts/{mine_bc['id']}/cancel", headers=bearer(agent_tok)).status_code == 403
    assert client.post(f"/api/admin/broadcasts/{theirs_bc['id']}/cancel", headers=bearer(mk_tok)).status_code in (403, 404)
    assert get_bc(mine_bc["id"]).status == "scheduled" and get_bc(theirs_bc["id"]).status == "scheduled"
    assert client.post(f"/api/admin/broadcasts/{mine_bc['id']}/cancel", headers=bearer(mk_tok)).status_code == 200


# ---- scheduler --------------------------------------------------------------


def test_scheduler_tick_sends_due_broadcasts(client, multicasts, monkeypatch):
    bot = make_bot(client)
    add_contact(bot["id"])
    bc = post(client, bot["id"], scheduled_at=iso(future())).json()
    with SessionLocal() as db:  # make it due
        db.get(Broadcast, bc["id"]).scheduled_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    journeys.scheduler_tick(SessionLocal)
    assert get_bc(bc["id"]).status == "sent" and multicasts == [["U1"]]


def test_journey_error_does_not_block_broadcasts(client, multicasts, monkeypatch):
    bot = make_bot(client)
    add_contact(bot["id"])
    bc = post(client, bot["id"], scheduled_at=iso(future())).json()
    with SessionLocal() as db:
        db.get(Broadcast, bc["id"]).scheduled_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()

    def boom(db, *a, **k):
        raise RuntimeError("journey bug")

    monkeypatch.setattr(journeys, "run_due", boom)
    journeys.scheduler_tick(SessionLocal)
    assert get_bc(bc["id"]).status == "sent"


def test_broadcast_error_does_not_block_journeys(client, monkeypatch):
    ran = []
    monkeypatch.setattr(journeys, "run_due", lambda db, *a, **k: ran.append(1) or 0)

    def boom(db, *a, **k):
        raise RuntimeError("broadcast bug")

    monkeypatch.setattr(broadcasts, "run_due_broadcasts", boom)
    journeys.scheduler_tick(SessionLocal)
    assert ran == [1]
    # and the other direction of order: journeys ran even though broadcasts raised afterwards


def test_scheduler_tick_ends_with_backlog_of_failures(client, monkeypatch):  # rule h
    bot = make_bot(client)
    add_contact(bot["id"])

    def boom(self, ids, msgs):
        raise line.LineError("down")

    monkeypatch.setattr(line.LineClient, "multicast", boom)
    # Building a real httpx.Client loads the CA bundle (~0.23s each, 28s for 120); multicast is stubbed, so skip it.
    monkeypatch.setattr(line.LineClient, "__init__", lambda self, *a, **k: None)
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    with SessionLocal() as db:
        for i in range(120):
            db.add(Broadcast(
                bot_id=bot["id"], name=f"b{i}", conditions=[], message={"outs": [{"type": "text", "text": "x", "buttons": []}]},
                status="scheduled", scheduled_at=past,
            ))
        db.commit()
    journeys.scheduler_tick(SessionLocal)  # must return
    with SessionLocal() as db:
        rows = db.scalars(select(Broadcast)).all()
        statuses = {b.status for b in rows}
        errors = {b.error for b in rows}
    assert statuses == {"failed"}
    assert errors == {"down"}  # every row reached multicast and took the LineError path, not a generic failure


# ---- atomic claim / cancel (races injected between the read and the UPDATE) -----------------


@contextlib.contextmanager
def race_before_update(sql):
    """Run `sql` on another connection (committed) right before the next UPDATE on broadcasts is executed."""
    state = {"armed": True}

    def hook(conn, cursor, statement, parameters, context, executemany):
        if state["armed"] and statement.lstrip().upper().startswith("UPDATE BROADCASTS"):
            state["armed"] = False  # the competing statement is itself an UPDATE
            with engine.begin() as other:
                other.execute(text(sql))

    event.listen(engine, "before_cursor_execute", hook)
    try:
        yield
    finally:
        event.remove(engine, "before_cursor_execute", hook)
    assert state["armed"] is False, "the race was never injected"


def scheduled_for_race(client):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    return bc, when


def test_cancel_between_select_and_claim_sends_nothing(client, multicasts):
    bc, when = scheduled_for_race(client)
    with race_before_update(f"UPDATE broadcasts SET status='cancelled' WHERE id={bc['id']}"):
        assert run(when) == 0
    assert multicasts == [] and get_bc(bc["id"]).status == "cancelled"


def test_other_worker_claims_between_select_and_claim_sends_nothing(client, multicasts):
    bc, when = scheduled_for_race(client)
    with race_before_update(f"UPDATE broadcasts SET status='sending' WHERE id={bc['id']}"):
        assert run(when) == 0
    assert multicasts == [] and get_bc(bc["id"]).status == "sending"


def test_claim_before_cancel_update_gives_409_and_status_stays(client, multicasts):
    bc, _ = scheduled_for_race(client)
    with race_before_update(f"UPDATE broadcasts SET status='sending' WHERE id={bc['id']}"):
        r = client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN)
    assert r.status_code == 409
    assert get_bc(bc["id"]).status == "sending"


# ---- rollback before marking failed (rule g) ----------------------------------------------


def test_failure_after_line_succeeded_still_ends_failed(client, monkeypatch):  # rule g: needs db.rollback()
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_page_token": "PT"}, headers=ADMIN)
    add_contact(bot["id"], "line", "U1")
    add_contact(bot["id"], "messenger", "M1")
    monkeypatch.setattr(line.LineClient, "multicast", lambda self, ids, msgs: None)

    def bug(self, path, payload):
        raise ValueError("meta bug")

    monkeypatch.setattr(meta.MetaClient, "_post", bug)
    when = future()
    bc = post(client, bot["id"], scheduled_at=iso(when)).json()
    assert run(when) == 1
    row = get_bc(bc["id"])
    assert row.status == "failed" and "meta bug" in row.error


# ---- migration on a pre-migration database ----------------------------------------------


def test_prepare_database_on_pre_migration_database(tmp_path):
    """Tables exist without alembic_version (made by create_all): startup must stamp 0001 and reach 0004."""
    db_file = tmp_path / "old.db"
    url = f"sqlite:///{db_file.as_posix()}"
    backend = Path(__file__).resolve().parent.parent
    script = (
        "import sys; sys.path.insert(0, " + repr(str(backend)) + ")" + chr(10)
        + "from app import models" + chr(10)
        + "from app.db import Base, engine, prepare_database" + chr(10)
        + "Base.metadata.create_all(engine)" + chr(10)
        + "prepare_database()" + chr(10)
    )
    env = {**os.environ, "CHATLOOM_DATABASE_URL": url, "CHATLOOM_SCHEDULER_INTERVAL": "0"}
    r = subprocess.run([sys.executable, "-c", script], cwd=backend, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    check = create_engine(url)
    insp = inspect(check)
    assert "scheduled_at" in {c["name"] for c in insp.get_columns("broadcasts")}
    assert "ix_broadcasts_scheduled_at" in {i["name"] for i in insp.get_indexes("broadcasts")}
    with check.connect() as c:
        assert c.execute(text("select version_num from alembic_version")).scalar() == "0005"
    check.dispose()


# ---- the real scheduler loop (spec 4: each round also handles due broadcasts) ----------------


def test_start_scheduler_loop_sends_due_broadcasts(client, multicasts, monkeypatch):
    bot = make_bot(client)
    add_contact(bot["id"])
    bc = post(client, bot["id"], scheduled_at=iso(future())).json()
    with SessionLocal() as db:  # make it due
        db.get(Broadcast, bc["id"]).scheduled_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()

    # conftest sets the interval to 0 (no thread); use a fresh stop event. monkeypatch restores both afterwards.
    monkeypatch.setattr(journeys, "SCHEDULER_INTERVAL", 0.05)
    monkeypatch.setattr(journeys, "_stop", threading.Event())
    thread = journeys.start_scheduler()
    assert thread is not None
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and get_bc(bc["id"]).status != "sent":
            time.sleep(0.05)
    finally:
        journeys.stop_scheduler()
        thread.join(timeout=10)
    assert not thread.is_alive()
    assert get_bc(bc["id"]).status == "sent" and multicasts == [["U1"]]
