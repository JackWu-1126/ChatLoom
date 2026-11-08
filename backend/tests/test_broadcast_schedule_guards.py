"""Scheduled broadcasts that are too late ("missed"), an empty audience, and what the scheduler docs/warning say.

Nothing here sends anything for real: LINE is replaced by the `multicasts` recorder.
"""

import logging
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, func, select

from app import broadcasts, config, journeys
from app.db import SessionLocal
from app.models import Broadcast, Contact, Message

from .conftest import ADMIN
from .test_broadcasts import add_contact, future, get_bc, iso, multicasts, post, race_before_update, run  # noqa: F401
from .test_flows import make_bot

NOBODY = [{"kind": "tag", "op": "has", "tag": "no-such-tag"}]  # matches no one
LATE = broadcasts.MAX_LATE


def scheduled(client, **extra):
    """A scheduled broadcast with one LINE contact; returns (broadcast json, its scheduled time)."""
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    return post(client, bot["id"], scheduled_at=iso(when), **extra).json(), when


def broadcast_count(bot_id=None):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Broadcast))


# ---- too late: missed ------------------------------------------------------------------------------------------


def test_default_limit_is_24_hours_and_comes_from_the_setting(monkeypatch):
    assert config.BROADCAST_MAX_LATE_HOURS == 24 and broadcasts.MAX_LATE == timedelta(hours=24)
    # the environment variable really reaches the setting
    env = {**os.environ, "CHATLOOM_BROADCAST_MAX_LATE_HOURS": "2.5"}
    out = subprocess.run(
        [sys.executable, "-c", "from app import broadcasts; print(broadcasts.MAX_LATE.total_seconds())"],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=60,
    )
    assert out.stdout.strip() == "9000.0", out.stdout + out.stderr


def test_exactly_at_the_limit_is_still_sent(client, multicasts):
    bc, when = scheduled(client)
    assert run(when + LATE) == 1
    row = get_bc(bc["id"])
    assert row.status == "sent" and multicasts == [["U1"]]


def test_one_second_over_the_limit_is_missed_and_nothing_is_sent(client, multicasts):
    bc, when = scheduled(client)
    assert run(when + LATE + timedelta(seconds=1)) == 0
    row = get_bc(bc["id"])
    assert row.status == "missed" and row.sent_count == 0 and row.sent_at is None
    assert multicasts == []
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == 0


def test_missed_error_says_why_with_the_time_and_the_limit(client, multicasts):
    bc, when = scheduled(client)
    run(when + timedelta(days=3))
    error = get_bc(bc["id"]).error
    assert when.strftime("%Y-%m-%d %H:%M UTC") in error  # the scheduled time
    assert "24 小時" in error and "上限" in error  # the limit
    assert "沒有送出" in error and "重新建立" in error


def test_the_limit_can_be_changed(client, multicasts, monkeypatch):
    monkeypatch.setattr(broadcasts, "MAX_LATE", timedelta(hours=1))
    bc, when = scheduled(client)
    run(when + timedelta(hours=1, seconds=1))
    row = get_bc(bc["id"])
    assert row.status == "missed" and "1 小時" in row.error


def test_missed_is_never_sent_later_by_run_due_or_the_scheduler(client, multicasts):
    bc, when = scheduled(client)
    run(when + timedelta(days=2))
    assert get_bc(bc["id"]).status == "missed"
    assert run(when + timedelta(days=2, seconds=5)) == 0
    assert run(when) == 0  # even asked "as of" the on-time moment
    journeys.scheduler_tick(SessionLocal)  # real clock: it is long past by then
    row = get_bc(bc["id"])
    assert row.status == "missed" and multicasts == []


def test_scheduler_tick_marks_an_overdue_broadcast_missed(client, multicasts):
    bc, _ = scheduled(client)
    with SessionLocal() as db:  # the service was down for two days
        db.get(Broadcast, bc["id"]).scheduled_at = journeys.utcnow() - timedelta(days=2)
        db.commit()
    journeys.scheduler_tick(SessionLocal)
    assert get_bc(bc["id"]).status == "missed" and multicasts == []


def test_missed_cannot_be_cancelled(client, multicasts):
    bc, when = scheduled(client)
    run(when + timedelta(days=2))
    before = get_bc(bc["id"])
    r = client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN)
    assert r.status_code == 409
    after = get_bc(bc["id"])
    assert after.status == "missed" and after.error == before.error


def test_missed_rows_do_not_use_up_the_limit_and_the_on_time_one_still_goes(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    when = future()
    old = [post(client, bot["id"], scheduled_at=iso(when), name=f"old{i}").json() for i in range(3)]
    with SessionLocal() as db:
        for i, o in enumerate(old):
            db.get(Broadcast, o["id"]).scheduled_at = when - timedelta(days=5 - i)  # long gone
        db.commit()
    fresh = post(client, bot["id"], scheduled_at=iso(when + timedelta(seconds=1)), name="fresh").json()
    assert run(when + timedelta(seconds=1), limit=1) == 1
    assert [get_bc(o["id"]).status for o in old] == ["missed"] * 3
    assert get_bc(fresh["id"]).status == "sent" and multicasts == [["U1"]]


def test_the_claim_decides_late_or_not_itself_so_a_row_cannot_be_sent_and_missed(client, multicasts):
    """The row looks on time when picked, then (another process / an edit) its time is long past when the claim runs:
    the same UPDATE must turn it into missed. A decision made in Python from the earlier read would send it."""
    bc, when = scheduled(client)
    with race_before_update(f"UPDATE broadcasts SET scheduled_at='2000-01-01 00:00:00' WHERE id={bc['id']}"):
        assert run(when) == 0
    assert get_bc(bc["id"]).status == "missed" and multicasts == []


def test_a_late_worker_cannot_mark_missed_a_row_another_worker_already_claimed(client, multicasts):
    bc, when = scheduled(client)
    with race_before_update(f"UPDATE broadcasts SET status='sending' WHERE id={bc['id']}"):
        assert run(when + timedelta(days=2)) == 0
    row = get_bc(bc["id"])
    assert row.status == "sending" and row.error == "" and multicasts == []


def test_an_on_time_worker_cannot_send_a_row_another_worker_already_marked_missed(client, multicasts):
    bc, when = scheduled(client)
    with race_before_update(f"UPDATE broadcasts SET status='missed' WHERE id={bc['id']}"):
        assert run(when) == 0
    assert get_bc(bc["id"]).status == "missed" and multicasts == []


def test_a_cancelled_row_is_not_turned_into_missed(client, multicasts):
    bc, when = scheduled(client)
    assert client.post(f"/api/admin/broadcasts/{bc['id']}/cancel", headers=ADMIN).status_code == 200
    run(when + timedelta(days=2))
    assert get_bc(bc["id"]).status == "cancelled"


def test_interrupted_marking_leaves_missed_alone(client, multicasts):
    bc, when = scheduled(client)
    run(when + timedelta(days=2))
    with SessionLocal() as db:
        assert broadcasts.mark_interrupted(db, now=when + timedelta(days=30)) == 0
    assert get_bc(bc["id"]).status == "missed"


# ---- empty audience --------------------------------------------------------------------------------------------


def test_immediate_send_to_nobody_is_refused_with_no_record_and_no_channel_call(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])  # someone exists, the filter excludes them
    r = post(client, bot["id"], conditions=NOBODY)
    assert r.status_code == 422
    assert r.json()["detail"].startswith("受眾是 0 人")
    assert broadcast_count() == 0 and multicasts == []


def test_immediate_send_with_no_contacts_at_all_is_refused_too(client, multicasts):
    bot = make_bot(client)
    r = post(client, bot["id"])
    assert r.status_code == 422 and broadcast_count() == 0


def test_scheduling_for_nobody_is_refused(client, multicasts):
    bot = make_bot(client)
    add_contact(bot["id"])
    r = post(client, bot["id"], conditions=NOBODY, scheduled_at=iso(future()))
    assert r.status_code == 422 and r.json()["detail"].startswith("受眾是 0 人")
    assert broadcast_count() == 0


def test_audience_emptied_before_the_time_comes_is_failed_not_sent(client, multicasts):
    bc, when = scheduled(client)
    with SessionLocal() as db:  # everybody left between scheduling and sending
        db.execute(delete(Contact))
        db.commit()
    assert run(when) == 1
    row = get_bc(bc["id"])
    assert row.status == "failed" and row.sent_count == 0 and row.sent_at is not None
    assert "受眾是 0 人" in row.error and "沒有送出" in row.error
    assert multicasts == []
    assert run(when + timedelta(hours=1)) == 0 and multicasts == []  # never retried


def test_empty_audience_does_not_overwrite_a_row_that_is_no_longer_sending(client, multicasts):
    """Another worker declared the row interrupted just before the empty-audience write: that write is conditional."""
    bot = make_bot(client)
    with SessionLocal() as db:
        bc = Broadcast(bot_id=bot["id"], name="x", conditions=[], message={"outs": broadcasts.build_outs("x")}, status="sending")
        db.add(bc)
        db.commit()
        bid = bc.id
    with race_before_update(f"UPDATE broadcasts SET status='interrupted' WHERE id={bid}"):
        with SessionLocal() as db:
            broadcasts.deliver_claimed(db, bid)
    row = get_bc(bid)
    assert row.status == "interrupted" and row.error == "" and multicasts == []


def test_audience_emptied_by_a_changed_filter_does_not_call_any_channel(client, multicasts):
    bc, when = scheduled(client, conditions=[{"kind": "channel", "value": "line"}])
    with SessionLocal() as db:
        db.execute(delete(Contact))
        db.add(Contact(bot_id=get_bc(bc["id"]).bot_id, channel="webchat", external_id="w1"))  # exists, but not on LINE
        db.commit()
    run(when)
    assert get_bc(bc["id"]).status == "failed" and multicasts == []
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Message)) == 0


# ---- what the docs and the startup say ---------------------------------------------------------------------------


def test_readme_says_the_interval_controls_journeys_scheduled_broadcasts_and_interrupted_marking():
    readme = Path(__file__).resolve().parents[2].joinpath("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith("| `CHATLOOM_SCHEDULER_INTERVAL`"))
    before, _, after = row.partition("run-due")
    for word in ("同時控制", "旅程", "排程推播", "中斷", "警告"):  # what the interval controls, before run-due is mentioned
        assert word in before, word
    assert "run-due" in row and "只處理旅程" in after
    assert "CHATLOOM_BROADCAST_MAX_LATE_HOURS" in readme


def test_run_due_route_description_says_it_is_journeys_only(client):
    spec = client.get("/openapi.json").json()
    text = spec["paths"]["/api/admin/journeys/run-due"]["post"]["description"]
    for word in ("Journeys ONLY", "scheduled broadcasts", "interrupted", "CHATLOOM_SCHEDULER_INTERVAL"):
        assert word in text, word


def test_interval_zero_warns_that_nothing_runs_automatically(monkeypatch, caplog):
    monkeypatch.setattr(journeys, "SCHEDULER_INTERVAL", 0)
    with caplog.at_level(logging.DEBUG):
        assert journeys.start_scheduler() is None
    records = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(records) == 1
    text = records[0].getMessage()
    for word in ("CHATLOOM_SCHEDULER_INTERVAL", "OFF", "Journeys", "scheduled broadcasts", "interrupted", "NOT run"):
        assert word in text, word


def test_a_positive_interval_does_not_warn(monkeypatch, caplog):
    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(journeys, "SCHEDULER_INTERVAL", 15)
    monkeypatch.setattr(journeys.threading, "Thread", NoThread)
    with caplog.at_level(logging.DEBUG):
        assert journeys.start_scheduler() is not None
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


# ---- the limit setting is validated when app.config is imported ------------------------------------------------

VAR = "CHATLOOM_BROADCAST_MAX_LATE_HOURS"


def import_config(value=None):
    """Import app.config in a fresh process (so this process's modules are untouched); returns the CompletedProcess."""
    env = {k: v for k, v in os.environ.items() if k != VAR}
    if value is not None:
        env[VAR] = value
    return subprocess.run(
        [sys.executable, "-c", "from app import config; print(repr(config.BROADCAST_MAX_LATE_HOURS))"],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=60,
    )


def test_unset_limit_is_24_hours():
    out = import_config()
    assert out.returncode == 0 and out.stdout.strip() == "24.0", out.stdout + out.stderr


def test_valid_limits_are_accepted_including_fractions_and_the_maximum():
    for value, shown in (("0.5", "0.5"), ("1", "1.0"), ("87600", "87600.0")):
        out = import_config(value)
        assert out.returncode == 0 and out.stdout.strip() == shown, (value, out.stdout + out.stderr)


def test_zero_is_refused_not_treated_as_off():
    out = import_config("0")
    assert out.returncode != 0 and "ValueError" in out.stderr and f"{VAR}='0'" in out.stderr, out.stderr


def test_negative_limit_is_refused():
    out = import_config("-1")
    assert out.returncode != 0 and "ValueError" in out.stderr and f"{VAR}='-1'" in out.stderr, out.stderr


def test_nan_and_infinity_are_refused_and_name_the_variable():
    for value in ("nan", "inf", "-inf"):
        out = import_config(value)
        assert out.returncode != 0 and "ValueError" in out.stderr and f"{VAR}={value!r}" in out.stderr, (value, out.stderr)


def test_limit_over_the_maximum_is_refused_so_the_claim_cannot_overflow():
    for value in ("87600.1", "3e7"):
        out = import_config(value)
        assert out.returncode != 0 and "ValueError" in out.stderr and f"{VAR}={value!r}" in out.stderr, (value, out.stderr)
    # the maximum itself is safe for the claim's arithmetic
    from datetime import datetime, timezone

    datetime.now(timezone.utc) - timedelta(hours=config.BROADCAST_MAX_LATE_HOURS_MAX)


def test_non_number_and_empty_limits_are_refused():
    for value in ("abc", "", "24h"):
        out = import_config(value)
        assert out.returncode != 0 and "ValueError" in out.stderr and f"{VAR}={value!r}" in out.stderr, (value, out.stderr)


def test_limit_error_message_gives_the_value_and_the_valid_range_and_does_not_fall_back():
    out = import_config("0")
    assert "87600" in out.stderr and "greater than 0" in out.stderr and "does not disable" in out.stderr, out.stderr
    assert out.stdout.strip() == ""  # no default was used to carry on


def test_readme_documents_the_limit_with_default_range_and_no_zero():
    readme = Path(__file__).resolve().parents[2].joinpath("README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith(f"| `{VAR}`"))
    assert "`24`" in row and "87600" in row and "大於 0" in row and "不能用 0 關閉" in row, row
