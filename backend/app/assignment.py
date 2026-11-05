"""Who handles a chat that needs a human: auto-assignment on handoff, manual transfers, agent availability.

Auto-assignment only considers active users with the agent role who are assigned to the bot. With
only_on_duty, they must have their availability switch on and, if they set shift hours, be inside them.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .campaigns import local_time
from .models import AssignConfig, Contact, Handoff, User, UserBot, utcnow

MODES = ("manual", "round_robin", "least_busy")


def get_config(db: Session, bot_id: int) -> AssignConfig:
    cfg = db.get(AssignConfig, bot_id)
    if cfg is None:
        cfg = AssignConfig(bot_id=bot_id, mode="manual", max_open=0, only_on_duty=True)
        db.add(cfg)
        db.flush()
    return cfg


def on_duty(user: User, now: datetime | None = None) -> bool:
    if not user.available:
        return False
    schedule: dict[str, Any] | None = user.schedule
    if not schedule:
        return True
    local = local_time(now)
    if schedule.get("days") and local.weekday() not in schedule["days"]:
        return False
    hhmm = local.strftime("%H:%M")
    start, end = schedule.get("start") or "00:00", schedule.get("end") or "23:59"
    # An overnight shift (22:00–06:00) wraps past midnight.
    return start <= hhmm < end if start <= end else (hhmm >= start or hhmm < end)


def team(db: Session, bot_id: int) -> list[User]:
    """Everyone who can open this bot: admins plus users assigned to it."""
    assigned = select(UserBot.user_id).where(UserBot.bot_id == bot_id)
    return list(db.scalars(
        select(User).where(User.active.is_(True), (User.role == "admin") | User.id.in_(assigned)).order_by(User.id)
    ).all())


def open_counts(db: Session, bot_id: int) -> dict[int, int]:
    rows = db.execute(
        select(Contact.assignee_id, func.count())
        .where(Contact.bot_id == bot_id, Contact.assignee_id.is_not(None), Contact.inbox_status.in_(("pending", "open")))
        .group_by(Contact.assignee_id)
    ).all()
    return {uid: n for uid, n in rows}


def pick(db: Session, bot_id: int) -> User | None:
    cfg = get_config(db, bot_id)
    if cfg.mode == "manual":
        return None
    agents = [u for u in team(db, bot_id) if u.role == "agent" and (not cfg.only_on_duty or on_duty(u))]
    counts = open_counts(db, bot_id)
    if cfg.max_open:
        agents = [u for u in agents if counts.get(u.id, 0) < cfg.max_open]
    if not agents:
        return None
    if cfg.mode == "least_busy":
        return min(agents, key=lambda u: (counts.get(u.id, 0), u.id))
    # round robin: the next agent after the last one picked, by id
    after = [u for u in agents if cfg.last_user_id is None or u.id > cfg.last_user_id]
    chosen = (after or agents)[0]
    cfg.last_user_id = chosen.id
    return chosen


def _open_handoff(db: Session, contact: Contact) -> Handoff | None:
    return db.scalar(
        select(Handoff).where(Handoff.contact_id == contact.id, Handoff.closed_at.is_(None)).order_by(Handoff.id.desc()).limit(1)
    )


def assign(db: Session, contact: Contact, user_id: int | None) -> None:
    contact.assignee_id = user_id
    handoff = _open_handoff(db, contact)
    if handoff is not None:
        handoff.assignee_id = user_id


def auto_assign(db: Session, contact: Contact) -> User | None:
    """Called when a chat enters the human queue. Keeps an existing assignee."""
    if contact.assignee_id:
        assign(db, contact, contact.assignee_id)  # carry it onto the new handoff record
        return None
    db.flush()
    user = pick(db, contact.bot_id)
    if user is not None:
        assign(db, contact, user.id)
    return user


def note_reply(db: Session, contact: Contact, user: User | None) -> None:
    """An agent replied: they take unassigned chats, and the open handoff records the first reply."""
    if user is not None and not contact.assignee_id:
        assign(db, contact, user.id)
    handoff = _open_handoff(db, contact)
    if handoff is not None and handoff.first_reply_at is None:
        handoff.first_reply_at = utcnow()
        handoff.first_reply_by = user.id if user else None
