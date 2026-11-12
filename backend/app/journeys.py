"""Journeys: event-triggered sequences that run over hours or days, advanced by a background scheduler.

Graph nodes (canvas shape, like flows) and their data:
    trigger    event: follow | tag_added | campaign | link_join | manual; tag, campaign_id, link_id   → next
    condition  rules: audience conditions (all must match)                                        → yes / no
    wait       mode: duration (amount, unit: minutes|hours|days) | time_of_day (time "HH:MM") | until (iso)
    send       text, image_url, buttons [{label, url}] or flow_id (run a script instead)             → next
    split      branches [{label, weight}]; a branch with no edge is a control group                  → branch-i
    tag        add, remove                                                                           → next

Events only create runs (wake_at = now); run_due() — called by the scheduler — does the actual work, so
sends never happen inside a webhook and a tag node can safely trigger other journeys.
"""

import hashlib
import hmac
import logging
import random
import threading
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from . import campaigns
from .audience import matches
from .channels.base import ChannelError
from .config import PUBLIC_BASE_URL, SCHEDULER_INTERVAL, SECRET_KEY
from .models import Bot, Contact, Journey, JourneyEvent, JourneyRun, utcnow
from .tags import add_tags, remove_tags

log = logging.getLogger("chatloom.journeys")
MAX_STEPS = 50
# A run is owned by whoever holds its current wake_at "stamp" (a lease end that is different every time it is written).
# run_due() claims a run by replacing the stamp, which makes the previous owner's stamp stale; every write to the run is a
# conditional UPDATE on (id, status = active, wake_at = my stamp), so a slow worker whose lease ran out gets rowcount 0 and
# stops. deliver() commits, which drops the row lock, so the stamp is also the lease between two sends: for LEASE after the last
# write nobody else claims the run. If the process dies the run continues from the next node after that; nothing already sent
# is sent again. A step that takes longer than LEASE while the process is paused can still be repeated by the new owner.
LEASE = timedelta(minutes=5)


class TakenOver(Exception):
    """Another worker claimed the run after our lease ran out; stop without touching it."""


def _stamp(prev: datetime | None) -> datetime:
    new = utcnow() + LEASE
    return prev + timedelta(microseconds=1) if prev is not None and new <= prev else new


def _checkpoint(db: Session, run: JourneyRun) -> None:
    """Write the run's state (node, status, data, wake_at as set on the object) only if we still own it; else TakenOver.
    The UPDATE also keeps the row locked until the next commit. The object is clean afterwards, so a later flush or deliver()'s
    commit does not write it again without the condition."""
    lease = getattr(run, "_lease", None)
    if lease is None:  # not running under run_due()
        return
    with db.no_autoflush:
        values = {"node_id": run.node_id, "status": run.status, "data": run.data, "wake_at": run.wake_at}
        res = db.execute(
            update(JourneyRun)
            .where(JourneyRun.id == run.id, JourneyRun.status == "active", JourneyRun.wake_at == lease)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
    if res.rowcount != 1:
        raise TakenOver
    for key, value in values.items():
        set_committed_value(run, key, value)
    run._finished = run.status != "active"  # type: ignore[attr-defined]
    run._lease = run.wake_at if not run._finished else None  # type: ignore[attr-defined]
TRIGGER_LABEL = {
    "follow": "加入好友／開啟 WebChat",
    "tag_added": "被貼上標籤",
    "campaign": "參加行銷活動",
    "link_join": "從導流連結加入",
    "manual": "手動加入",
}


# ---- graph helpers -----------------------------------------------------------


def _nodes(journey: Journey) -> list[dict[str, Any]]:
    return (journey.graph or {}).get("nodes", [])


def _node(journey: Journey, node_id: str) -> dict[str, Any] | None:
    return next((n for n in _nodes(journey) if n.get("id") == node_id), None)


def _next(journey: Journey, node_id: str, handle: str = "next") -> str | None:
    for e in (journey.graph or {}).get("edges", []):
        if e.get("source") == node_id and (e.get("sourceHandle") or "next") == handle:
            return e.get("target")
    return None


def trigger_node(journey: Journey) -> dict[str, Any] | None:
    return next((n for n in _nodes(journey) if n.get("type") == "trigger"), None)


# ---- entering ------------------------------------------------------------------


def _matches_trigger(data: dict[str, Any], event: str, attrs: dict[str, Any]) -> bool:
    if data.get("event") != event:
        return False
    if event == "tag_added":
        return not data.get("tag") or data["tag"] in attrs.get("tags", [])
    if event == "campaign":
        return not data.get("campaign_id") or int(data["campaign_id"]) == attrs.get("campaign_id")
    if event == "link_join":
        return not data.get("link_id") or int(data["link_id"]) == attrs.get("link_id")
    return True


def enroll(db: Session, journey: Journey, contact: Contact) -> JourneyRun | None:
    trigger = trigger_node(journey)
    if trigger is None or contact.bot_id != journey.bot_id:
        return None
    previous = db.scalars(select(JourneyRun.status).where(JourneyRun.journey_id == journey.id, JourneyRun.contact_id == contact.id)).all()
    if "active" in previous or (previous and not journey.allow_reentry):
        return None
    run = JourneyRun(journey_id=journey.id, contact_id=contact.id, node_id=trigger["id"], wake_at=utcnow(), data={})
    db.add(run)
    db.flush()
    return run


def fire(db: Session, bot_id: int, contact: Contact, event: str, **attrs: Any) -> int:
    """Enroll the contact in every active journey whose trigger matches. Returns how many runs started."""
    journeys = db.scalars(select(Journey).where(Journey.bot_id == bot_id, Journey.active.is_(True))).all()
    started = 0
    for journey in journeys:
        trigger = trigger_node(journey)
        if trigger and _matches_trigger(trigger.get("data", {}), event, attrs) and enroll(db, journey, contact):
            started += 1
    return started


def on_tags_added(db: Session, contact: Contact, names: list[str]) -> None:
    """Tag triggers, plus conversions for journeys whose goal is one of these tags."""
    if not names:
        return
    fire(db, contact.bot_id, contact, "tag_added", tags=names)
    runs = db.execute(
        select(JourneyRun, Journey)
        .join(Journey, Journey.id == JourneyRun.journey_id)
        .where(JourneyRun.contact_id == contact.id, JourneyRun.converted_at.is_(None), Journey.goal_tag.in_(names))
    ).all()
    for run, journey in runs:
        run.converted_at = utcnow()
        _event(db, run, run.data.get("last_send") or run.node_id, "convert")


# ---- running -------------------------------------------------------------------


def _event(db: Session, run: JourneyRun, node_id: str, kind: str, **data: Any) -> None:
    db.add(JourneyEvent(journey_id=run.journey_id, run_id=run.id, node_id=node_id, kind=kind, data=data))


def wake_time(data: dict[str, Any], now: datetime) -> datetime:
    mode = data.get("mode", "duration")
    if mode == "time_of_day":
        hh, _, mm = str(data.get("time") or "09:00").partition(":")
        local = campaigns.local_time(now)
        target = local.replace(hour=int(hh or 9) % 24, minute=int(mm or 0) % 60, second=0, microsecond=0)
        if target <= local:
            target += timedelta(days=1)
        return target.astimezone(now.tzinfo)
    if mode == "until":
        try:
            until = datetime.fromisoformat(str(data.get("until")))
        except ValueError:
            return now
        return until if until.tzinfo else until.replace(tzinfo=now.tzinfo)
    unit = {"minutes": 1, "hours": 60, "days": 1440}.get(data.get("unit", "hours"), 60)
    return now + timedelta(minutes=max(0, float(data.get("amount") or 0)) * unit)


def click_url(run: JourneyRun, node_id: str, index: int) -> str:
    sig = hmac.new(SECRET_KEY.encode(), f"click:{run.id}:{node_id}:{index}".encode(), hashlib.sha256).hexdigest()[:12]
    return f"{PUBLIC_BASE_URL}/j/{run.id}/{node_id}/{index}?s={sig}"


def check_click(run_id: int, node_id: str, index: int, sig: str) -> bool:
    expected = hmac.new(SECRET_KEY.encode(), f"click:{run_id}:{node_id}:{index}".encode(), hashlib.sha256).hexdigest()[:12]
    return hmac.compare_digest(expected, sig)


def _send(db: Session, bot: Bot, contact: Contact, journey: Journey, run: JourneyRun, node: dict[str, Any], next_id: str | None = None) -> None:
    from .conversation import deliver  # conversation → engine → … would be circular at import time
    from .engine import Engine, render

    data = node.get("data", {})
    if contact.unfollowed_at is not None:
        _event(db, run, node["id"], "fail", reason="blocked")
        return
    if data.get("flow_id"):
        engine = Engine(db, bot, contact)
        engine.start_flow(int(data["flow_id"]))
        outs = engine.out
    else:
        outs = []
        if data.get("image_url"):
            outs.append({"type": "image", "url": data["image_url"]})
        buttons = [
            {"label": b.get("label", ""), "url": click_url(run, node["id"], i)}
            for i, b in enumerate(data.get("buttons", []))
            if b.get("url")
        ]
        if data.get("text") or buttons:
            outs.append({"type": "text", "text": render(data.get("text", ""), contact), "buttons": buttons})
    if not outs:
        return
    # deliver() commits (and so releases the row lock). Park the run on the NEXT node with a lease before that commit: another
    # worker cannot claim it meanwhile, a later uncertain error cannot leave it active with no wake time, and a retry never
    # re-sends what has already gone out. The token tells us afterwards whether the lease was still ours.
    # Park the run on the NEXT node (or finished) under a fresh stamp before pushing, atomically with the ownership check. It is
    # committed together with the messages by deliver(), so a crash after the push continues after the lease, not by re-sending;
    # an uncertain error rolls it back (first send of the pass: next tick; later ones: after the lease).
    if next_id is None:
        run.status, run.wake_at = "done", None
    else:
        run.node_id, run.wake_at = next_id, _stamp(getattr(run, "_lease", None))
    _checkpoint(db, run)
    try:
        deliver(db, bot, contact, outs, sender="journey")
    except ChannelError as exc:  # the push happens before deliver() writes anything, so nothing to undo
        if exc.uncertain:  # no HTTP answer (timeout, reset...): keep the behavior from before ChannelError covered it, the run is retried
            raise
        _event(db, run, node["id"], "fail", reason=str(exc)[:200])
        return
    _event(db, run, node["id"], "send")  # kept even if we lost the run meanwhile: the message did go out
    run.data = {**run.data, "last_send": node["id"]}
    try:
        if not getattr(run, "_finished", False):  # a finished run (last send) can no longer be claimed by anyone
            _checkpoint(db, run)
    except TakenOver:
        db.expire(run)  # drop our unconditional changes, keep the event
        db.commit()
        raise
    db.commit()


def advance(db: Session, run: JourneyRun) -> None:
    journey = db.get(Journey, run.journey_id)
    contact = db.get(Contact, run.contact_id)
    if journey is None or contact is None or not journey.active:
        run.status, run.wake_at = "exited", None
        return
    bot = db.get(Bot, journey.bot_id)
    node_id: str | None = run.node_id
    resumed = run.data.get("waited") == node_id

    for _ in range(MAX_STEPS):
        node = _node(journey, node_id) if node_id else None
        if node is None:
            run.status, run.wake_at = "done", None
            _event(db, run, run.node_id, "done")
            return
        run.node_id = node_id
        kind, data = node.get("type"), node.get("data", {})
        if not resumed:
            _event(db, run, node_id, "enter")

        if kind == "trigger":
            node_id = _next(journey, node_id)
        elif kind == "condition":
            ok = all(matches(contact, rule) for rule in data.get("rules", []))
            node_id = _next(journey, node_id, "yes" if ok else "no")
            if node_id is None:
                run.status, run.wake_at = "exited", None
                _event(db, run, run.node_id, "exit")
                return
        elif kind == "wait":
            if not resumed:
                run.wake_at = wake_time(data, utcnow())
                run.data = {**run.data, "waited": node_id}
                _event(db, run, node_id, "wait")
                return
            run.data = {k: v for k, v in run.data.items() if k != "waited"}
            node_id = _next(journey, node_id)
        elif kind == "send":
            nxt = _next(journey, node_id)
            _send(db, bot, contact, journey, run, node, nxt)
            node_id = nxt
        elif kind == "split":
            branches = data.get("branches", [])
            weights = [max(float(b.get("weight", 1)), 0) for b in branches]
            if not branches or sum(weights) == 0:
                node_id = None
                continue
            i = random.choices(range(len(branches)), weights=weights)[0]
            run.data = {**run.data, "variants": {**run.data.get("variants", {}), node_id: i}}
            target = _next(journey, node_id, f"branch-{i}")
            if target is None:  # control group: leaves the journey here
                run.status, run.wake_at = "exited", None
                _event(db, run, node_id, "exit", branch=i)
                return
            node_id = target
        elif kind == "tag":
            remove_tags(contact, data.get("remove", []))
            add_tags(db, contact, data.get("add", []))
            node_id = _next(journey, node_id)
        else:
            node_id = None
        resumed = False

    run.status, run.wake_at = "exited", None  # step limit: a loop in the graph


def run_due(db: Session, now: datetime | None = None, limit: int = 200) -> int:
    """Advance runs whose wake time has passed, one per transaction. Returns how many were processed.

    Each run is claimed with FOR UPDATE SKIP LOCKED (PostgreSQL; SQLite ignores it), so several app
    processes can run the scheduler without sending anything twice.
    """
    now = now or utcnow()
    done = 0
    while done < limit:
        run = db.scalar(
            select(JourneyRun)
            .where(JourneyRun.status == "active", JourneyRun.wake_at <= now)
            .order_by(JourneyRun.wake_at, JourneyRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            break
        # Claim: a new stamp makes any earlier owner (a worker whose lease ran out) stale. Not committed yet, so an uncertain
        # error on the first send rolls back to the old wake_at and the next tick retries.
        stamp = _stamp(run.wake_at)
        claimed = db.execute(
            update(JourneyRun)
            .where(JourneyRun.id == run.id, JourneyRun.status == "active", JourneyRun.wake_at == run.wake_at)
            .values(wake_at=stamp)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            db.rollback()
            continue
        set_committed_value(run, "wake_at", stamp)
        run._lease, run._finished = stamp, False  # type: ignore[attr-defined]
        try:
            advance(db, run)
            if not run._finished:  # type: ignore[attr-defined]
                _checkpoint(db, run)
            db.commit()
        except TakenOver:
            db.rollback()  # the other worker owns the run now
        done += 1
    return done


# ---- reporting -------------------------------------------------------------------


def stats(db: Session, journey: Journey) -> dict[str, Any]:
    runs = db.scalars(select(JourneyRun).where(JourneyRun.journey_id == journey.id)).all()
    events = db.scalars(select(JourneyEvent).where(JourneyEvent.journey_id == journey.id)).all()
    nodes: dict[str, dict[str, int]] = {}
    for e in events:
        counts = nodes.setdefault(e.node_id, {})
        counts[e.kind] = counts.get(e.kind, 0) + 1
    for r in runs:
        if r.status == "active" and r.data.get("waited"):
            counts = nodes.setdefault(r.node_id, {})
            counts["waiting"] = counts.get("waiting", 0) + 1

    clicked_runs = {e.run_id for e in events if e.kind == "click"}
    splits = []
    for node in _nodes(journey):
        if node.get("type") != "split":
            continue
        branches = node.get("data", {}).get("branches", [])
        rows = []
        for i, b in enumerate(branches):
            members = [r for r in runs if r.data.get("variants", {}).get(node["id"]) == i]
            rows.append({
                "label": b.get("label") or f"分支 {i + 1}",
                "control": _next(journey, node["id"], f"branch-{i}") is None,
                "entered": len(members),
                "clicked": sum(1 for r in members if r.id in clicked_runs),
                "converted": sum(1 for r in members if r.converted_at),
            })
        splits.append({"node_id": node["id"], "branches": rows})

    return {
        "runs": len(runs),
        "active": sum(1 for r in runs if r.status == "active"),
        "done": sum(1 for r in runs if r.status == "done"),
        "exited": sum(1 for r in runs if r.status == "exited"),
        "converted": sum(1 for r in runs if r.converted_at),
        "nodes": nodes,
        "splits": splits,
    }


# ---- scheduler -------------------------------------------------------------------

_stop = threading.Event()


def scheduler_tick(session_factory) -> None:
    """One scheduler round: journeys, marking interrupted broadcasts, scheduled broadcasts (all controlled by
    CHATLOOM_SCHEDULER_INTERVAL). They are isolated: an error in one never skips the others."""
    from .broadcasts import mark_interrupted, run_due_broadcasts  # function-level import avoids a circular import

    try:
        with session_factory() as db:
            while run_due(db) == 200:  # keep going while there's a backlog
                pass
    except Exception:  # never let one bad run kill the scheduler
        log.exception("journey scheduler tick failed")
    try:  # a send that stopped making progress (process died) becomes "interrupted"; never retried
        with session_factory() as db:
            mark_interrupted(db)
    except Exception:
        log.exception("broadcast interrupted-marking failed")
    try:
        with session_factory() as db:
            while run_due_broadcasts(db) == 50:  # every claimed row leaves "scheduled", so this ends
                pass
    except Exception:
        log.exception("broadcast scheduler tick failed")
    try:  # forget handled webhook events after CHATLOOM_WEBHOOK_DEDUP_DAYS
        from . import dedup

        with session_factory() as db:
            dedup.cleanup(db)
    except Exception:
        log.exception("webhook dedup cleanup failed")


def start_scheduler() -> threading.Thread | None:
    if SCHEDULER_INTERVAL <= 0:
        log.warning(
            "CHATLOOM_SCHEDULER_INTERVAL=%s: the background scheduler is OFF. Journeys, scheduled broadcasts and the "
            "marking of interrupted broadcasts will NOT run automatically (a scheduled broadcast stays scheduled and "
            "is marked 'missed', not sent, if it is picked up too late). Set it to a positive number of seconds (default 15) "
            "unless this is a test.",
            SCHEDULER_INTERVAL,
        )
        return None
    from .db import SessionLocal

    def loop() -> None:
        while not _stop.wait(SCHEDULER_INTERVAL):
            scheduler_tick(SessionLocal)

    thread = threading.Thread(target=loop, name="journey-scheduler", daemon=True)
    thread.start()
    return thread


def stop_scheduler() -> None:
    _stop.set()
