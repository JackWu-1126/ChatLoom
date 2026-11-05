"""Broadcast delivery, immediate or scheduled.

Immediate sends run inside the caller's transaction (everything commits at the end). Scheduled sends are
claimed first: scheduled -> sending is committed *before* any outside call, with a conditional UPDATE that
works the same on SQLite and PostgreSQL. A process that dies mid-send leaves the row in "sending" and it is
never retried: better to under-deliver than to message people twice.
"""

import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .audience import select_audience
from .channels.base import ChannelError
from .channels.line import LineClient, LineError, to_line_messages
from .conversation import push, record
from .models import Bot, Broadcast, utcnow

log = logging.getLogger(__name__)


def build_outs(text: str, image_url: str = "") -> list[dict[str, Any]]:
    outs: list[dict[str, Any]] = []
    if image_url:
        outs.append({"type": "image", "url": image_url})
    outs.append({"type": "text", "text": text, "buttons": []})
    return outs


def deliver_broadcast(db: Session, bot: Bot, bc: Broadcast) -> None:
    """Compute the audience now, send, and set status/sent_count/sent_at. Does not commit."""
    outs = bc.message["outs"]
    contacts, _ = select_audience(db, bc.bot_id, bc.conditions)

    line_ids = [c.external_id for c in contacts if c.channel == "line"]
    try:
        if line_ids:
            LineClient(bot.line_access_token).multicast(line_ids, to_line_messages(outs))
        bc.status = "sent"
    except LineError as exc:
        bc.status, bc.error = "failed", str(exc)
        contacts = [c for c in contacts if c.channel != "line"]

    # Messenger / Instagram have no multicast: send one by one. Meta only allows promotional
    # messages within 24 hours of the customer's last message, so some of these may be refused.
    failed: list[str] = []
    for c in [c for c in contacts if c.channel in ("messenger", "instagram")]:
        try:
            push(bot, c, outs)
        except ChannelError as exc:
            failed.append(str(exc))
            contacts.remove(c)
    if failed:
        bc.error = (bc.error + "\n" if bc.error else "") + f"Messenger/Instagram {len(failed)} 人未送達：{failed[0][:200]}"

    for c in contacts:
        for out in outs:
            record(db, c, "out", "broadcast", out)
    bc.sent_count = len(contacts)
    bc.sent_at = utcnow()


def cancel_broadcast(db: Session, broadcast_id: int) -> bool:
    """Atomically scheduled -> cancelled. False if it was no longer scheduled."""
    res = db.execute(
        update(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status == "scheduled").values(status="cancelled")
    )
    db.commit()
    return res.rowcount == 1


def _mark_failed(db: Session, broadcast_id: int, error: str) -> None:
    db.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status == "sending")
        .values(status="failed", error=error[:1000], sent_at=utcnow())
    )
    db.commit()


def run_due_broadcasts(db: Session, now=None, limit: int = 50) -> int:
    """Send scheduled broadcasts whose time has come. Returns how many were claimed (sent or failed)."""
    now = now or utcnow()
    done = 0
    while done < limit:
        bid = db.scalar(
            select(Broadcast.id)
            .where(Broadcast.status == "scheduled", Broadcast.scheduled_at <= now)
            .order_by(Broadcast.scheduled_at, Broadcast.id)
            .limit(1)
        )
        if bid is None:
            break
        claim = db.execute(
            update(Broadcast).where(Broadcast.id == bid, Broadcast.status == "scheduled").values(status="sending")
        )
        db.commit()
        if claim.rowcount != 1:  # cancelled or taken by another process; it is no longer "scheduled"
            continue
        done += 1
        try:
            bc = db.execute(select(Broadcast).where(Broadcast.id == bid).execution_options(populate_existing=True)).scalar_one()
            bot = db.get(Bot, bc.bot_id)
            if bot is None:
                raise RuntimeError("bot not found")
            deliver_broadcast(db, bot, bc)
            db.commit()
        except Exception as exc:  # one bad broadcast must not stop the others
            log.exception("scheduled broadcast %s failed", bid)
            try:
                db.rollback()
                _mark_failed(db, bid, f"{type(exc).__name__}: {exc}")
            except Exception:
                log.exception("could not mark broadcast %s failed", bid)
                db.rollback()
    return done
