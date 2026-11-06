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
from .models import Bot, Broadcast, Contact, utcnow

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

    # Who each channel accepted: (contact, how many of `outs` it accepted). A person counts as reached when at
    # least one message was accepted; sent_count is those people. Only accepted messages are recorded.
    reached: list[tuple[Contact, int]] = []
    unreached = 0  # people for whom nothing was accepted
    partial = 0  # reached people who did not get every message
    notes: list[str] = []

    line_by_id = {c.external_id: c for c in contacts if c.channel == "line"}
    if line_by_id:
        try:
            LineClient(bot.line_access_token).multicast(list(line_by_id), to_line_messages(outs))
            reached += [(c, len(outs)) for c in line_by_id.values()]
        except LineError as exc:  # does not stop Messenger/Instagram below
            partial_ids = set(exc.partial_ids)
            got = [line_by_id[i] for i in dict.fromkeys(exc.accepted_ids) if i in line_by_id]
            reached += [(c, min(exc.accepted_count, len(outs)) if c.external_id in partial_ids else len(outs)) for c in got]
            partial += sum(1 for c in got if c.external_id in partial_ids)
            unreached += len(line_by_id) - len(got)
            note = str(exc)
            if got:
                note += f"（LINE 已確認 {len(got)} 人收到，其餘 {len(line_by_id) - len(got)} 人未確認送達：失敗那一批可能已有人收到，之後的批次沒有送"
                note += f"；{partial} 人只收到部分內容）" if partial else "）"
            notes.append(note)

    # Messenger / Instagram have no multicast: send one by one. Meta only allows promotional
    # messages within 24 hours of the customer's last message, so some of these may be refused.
    # One person failing (even a connection error) never stops the others.
    missed: list[str] = []
    partial_msgs: list[str] = []
    uncertain = 0
    for c in [c for c in contacts if c.channel in ("messenger", "instagram")]:
        try:
            push(bot, c, outs)
            reached.append((c, len(outs)))
        except ChannelError as exc:
            uncertain += exc.uncertain
            if exc.accepted_count > 0:
                reached.append((c, min(exc.accepted_count, len(outs))))
                partial_msgs.append(str(exc))
            else:
                missed.append(str(exc))
    unreached += len(missed)
    partial += len(partial_msgs)
    if missed:
        notes.append(f"Messenger/Instagram {len(missed)} 人未送達：{missed[0][:200]}")
    if partial_msgs:
        notes.append(f"Messenger/Instagram {len(partial_msgs)} 人只收到部分內容：{partial_msgs[0][:200]}")
    if uncertain:
        notes.append(f"其中 {uncertain} 人因連線或傳送錯誤，結果不明，可能已送達")

    reached += [(c, len(outs)) for c in contacts if c.channel not in ("line", "messenger", "instagram")]  # WebChat: the widget polls
    for c, n in reached:
        for out in outs[:n]:
            record(db, c, "out", "broadcast", out)
    bc.sent_count = len(reached)
    if not unreached and not partial:
        bc.status = "sent"
    else:
        bc.status = "partial" if reached else "failed"
        bc.error = "\n".join(notes)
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
