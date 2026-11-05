"""Customer-service team: assignment settings, transfers, agent availability and the agent performance report."""

import re
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import mean
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import assignment
from ..auth import ROLE_LABEL
from ..db import get_db
from ..models import Contact, Handoff, Message, User, utcnow
from .admin import _bot, _get, caller, require_admin
from ..conversation import record

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class AssignConfigPatch(BaseModel):
    mode: str | None = Field(default=None, pattern="^(manual|round_robin|least_busy)$")
    max_open: int | None = Field(default=None, ge=0, le=500)
    only_on_duty: bool | None = None


class AssignIn(BaseModel):
    user_id: int | None


class AvailabilityIn(BaseModel):
    available: bool | None = None
    schedule: dict[str, Any] | None = None
    clear_schedule: bool = False


def config_out(cfg) -> dict[str, Any]:
    return {"mode": cfg.mode, "max_open": cfg.max_open, "only_on_duty": cfg.only_on_duty}


@router.get("/bots/{bot_id}/assign-config")
def get_assign_config(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    cfg = assignment.get_config(db, bot_id)
    db.commit()
    return config_out(cfg)


@router.patch("/bots/{bot_id}/assign-config")
def patch_assign_config(bot_id: int, body: AssignConfigPatch, request: Request, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    if caller(request).role == "agent":
        raise HTTPException(403, "客服帳號不能修改指派規則")
    cfg = assignment.get_config(db, bot_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(cfg, field, value)
    db.commit()
    return config_out(cfg)


@router.get("/bots/{bot_id}/team")
def bot_team(bot_id: int, db: Session = Depends(get_db)):
    """People who can take chats on this bot, with whether they're on duty and how many chats they hold."""
    _bot(db, bot_id)
    counts = assignment.open_counts(db, bot_id)
    return [
        {"id": u.id, "name": u.name, "role": u.role, "role_label": ROLE_LABEL[u.role], "on_duty": assignment.on_duty(u),
         "available": u.available, "open": counts.get(u.id, 0)}
        for u in assignment.team(db, bot_id)
    ]


@router.post("/contacts/{contact_id}/assign")
def assign_contact(contact_id: int, body: AssignIn, request: Request, db: Session = Depends(get_db)):
    contact = _get(db, Contact, contact_id)
    target = None
    if body.user_id is not None:
        target = db.get(User, body.user_id)
        if target is None or target.id not in {u.id for u in assignment.team(db, contact.bot_id)}:
            raise HTTPException(400, "這位成員不能處理這個機器人的對話")
    if contact.inbox_status not in ("pending", "open"):
        contact.inbox_status = "pending"
        db.add(Handoff(bot_id=contact.bot_id, contact_id=contact.id, source="manual"))
        db.flush()
    assignment.assign(db, contact, target.id if target else None)
    who = caller(request).user
    by = f"（由 {who.name}）" if who and (target is None or who.id != target.id) else ""
    record(db, contact, "out", "system", {"type": "event", "text": f"指派給 {target.name}{by}" if target else f"取消指派{by}"})
    db.commit()
    return {"assignee_id": contact.assignee_id}


@router.patch("/me/availability")
def set_availability(body: AvailabilityIn, request: Request, db: Session = Depends(get_db)):
    me = caller(request).user
    if me is None:
        raise HTTPException(400, "系統金鑰沒有上線狀態")
    user = db.get(User, me.id)
    if body.available is not None:
        user.available = body.available
    if body.clear_schedule:
        user.schedule = None
    elif body.schedule is not None:
        days = sorted({int(d) for d in body.schedule.get("days", []) if str(d).isdigit() and 0 <= int(d) <= 6})
        start, end = body.schedule.get("start", ""), body.schedule.get("end", "")
        if not (_HHMM.match(start) and _HHMM.match(end)):
            raise HTTPException(400, "時間格式需為 HH:MM")
        user.schedule = {"days": days, "start": start, "end": end}
    db.commit()
    return {"available": user.available, "schedule": user.schedule, "on_duty": assignment.on_duty(user)}


@router.get("/me/availability")
def get_availability(request: Request):
    me = caller(request).user
    if me is None:
        return {"available": True, "schedule": None, "on_duty": True}
    return {"available": me.available, "schedule": me.schedule, "on_duty": assignment.on_duty(me)}


@router.get("/bots/{bot_id}/analytics/agents")
def agent_report(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    """Per-agent performance for the period."""
    _bot(db, bot_id)
    since = utcnow() - timedelta(days=max(1, min(days, 365)))
    handoffs = db.scalars(select(Handoff).where(Handoff.bot_id == bot_id, Handoff.requested_at >= since)).all()
    messages = dict(db.execute(
        select(Message.agent_id, func.count())
        .where(Message.bot_id == bot_id, Message.sender == "agent", Message.agent_id.is_not(None), Message.created_at >= since)
        .group_by(Message.agent_id)
    ).all())
    chats = dict(db.execute(
        select(Message.agent_id, func.count(func.distinct(Message.contact_id)))
        .where(Message.bot_id == bot_id, Message.sender == "agent", Message.agent_id.is_not(None), Message.created_at >= since)
        .group_by(Message.agent_id)
    ).all())

    assigned: Counter[int] = Counter(h.assignee_id for h in handoffs if h.assignee_id)
    closed: Counter[int] = Counter(h.assignee_id for h in handoffs if h.assignee_id and h.closed_at)
    waits: dict[int, list[float]] = defaultdict(list)
    for h in handoffs:
        if h.first_reply_by and h.first_reply_at:
            waits[h.first_reply_by].append((h.first_reply_at - h.requested_at).total_seconds() / 60)

    counts = assignment.open_counts(db, bot_id)
    people = {u.id: u for u in assignment.team(db, bot_id)}
    ids = set(people) | set(messages) | set(assigned)
    extra = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids - set(people)))).all()} if ids - set(people) else {}
    rows = []
    for uid in sorted(ids):
        u = people.get(uid) or extra.get(uid)
        if u is None:
            continue
        rows.append({
            "user_id": uid, "name": u.name, "role_label": ROLE_LABEL[u.role], "on_duty": assignment.on_duty(u),
            "assigned": assigned.get(uid, 0), "closed": closed.get(uid, 0), "open_now": counts.get(uid, 0),
            "chats": chats.get(uid, 0), "messages": messages.get(uid, 0),
            "first_replies": len(waits[uid]),
            "avg_first_reply_min": round(mean(waits[uid]), 1) if waits[uid] else None,
        })
    rows.sort(key=lambda r: (-r["chats"], -r["assigned"], r["name"]))
    unassigned = db.scalar(
        select(func.count()).select_from(Contact).where(
            Contact.bot_id == bot_id, Contact.inbox_status.in_(("pending", "open")), Contact.assignee_id.is_(None)
        )
    )
    return {"agents": rows, "unassigned_now": unassigned}
