"""Process each inbound webhook event once, even when the platform redelivers it.

Every event with a key is claimed in `inbound_events` (unique per bot, channel and key) *before* it is handled, and
the claim is committed at once. A redelivery finds the row and is skipped, so nothing is answered twice and no script,
journey or campaign runs twice.

  - Free key            -> claim() returns a Claim; the caller handles the event, then calls done().
  - Row is `done`       -> skipped.
  - Row is `processing` inside the lease (LEASE, 5 minutes) -> skipped: the first delivery may still be running.
  - Row is `processing` past the lease (the first attempt died, e.g. receive() raised) -> taken over with a
    conditional UPDATE on the old claimed_at, so only one of several concurrent redeliveries wins.

Keys: LINE webhookEventId; Messenger/Instagram message.mid or postback.mid, else "h:" + sha256(sender|timestamp|payload).
A key longer than 255 characters is stored as "sha256:<hex>" (never truncated, so two long keys cannot collide).
Events without a key are not de-duplicated.
"""

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from . import config
from .models import InboundEvent, utcnow

LEASE = timedelta(minutes=5)
KEY_MAX = 255
CLEANUP_BATCH = 1000


@dataclass
class Claim:
    id: int
    claimed_at: datetime


def store_key(raw: str) -> str:
    if len(raw) <= KEY_MAX:
        return raw
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def line_key(event: dict) -> str | None:
    return event.get("webhookEventId") or None


def meta_key(event: dict) -> str | None:
    """message.mid / postback.mid, else a hash of sender, timestamp and payload (postbacks only)."""
    for part in ("message", "postback"):
        mid = (event.get(part) or {}).get("mid")
        if mid:
            return str(mid)
    sender = (event.get("sender") or {}).get("id")
    payload = (event.get("postback") or {}).get("payload")
    timestamp = event.get("timestamp")
    if sender and timestamp is not None and payload is not None:
        return "h:" + hashlib.sha256(f"{sender}|{timestamp}|{payload}".encode()).hexdigest()
    return None


def claim(db: Session, bot_id: int, channel: str, raw_key: str, now: datetime | None = None) -> Claim | None:
    """Claim an event. Returns a Claim when the caller must handle it, None when it must be skipped."""
    now = now or utcnow()
    key = store_key(raw_key)
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    values = dict(bot_id=bot_id, channel=channel, event_key=key, status="processing", claimed_at=now)
    # RETURNING yields a row only when the insert happened; rowcount is not reliable for this statement on every driver.
    stmt = insert(InboundEvent).values(**values).on_conflict_do_nothing(index_elements=["bot_id", "channel", "event_key"])
    inserted = db.execute(stmt.returning(InboundEvent.id)).scalar_one_or_none()
    db.commit()  # the claim must be visible to a concurrent redelivery before the event is handled
    where = (InboundEvent.bot_id == bot_id, InboundEvent.channel == channel, InboundEvent.event_key == key)
    if inserted is not None:
        return Claim(inserted, now)

    row = db.execute(select(InboundEvent.id, InboundEvent.status, InboundEvent.claimed_at).where(*where)).first()
    if row is None or row.status != "processing" or row.claimed_at >= now - LEASE:
        return None  # done, still inside the lease, or removed meanwhile: skip
    taken = db.execute(
        update(InboundEvent)
        .where(InboundEvent.id == row.id, InboundEvent.status == "processing", InboundEvent.claimed_at == row.claimed_at)
        .values(claimed_at=now)
    )
    db.commit()
    return Claim(row.id, now) if taken.rowcount == 1 else None


def done(db: Session, c: Claim) -> None:
    db.execute(update(InboundEvent).where(InboundEvent.id == c.id, InboundEvent.claimed_at == c.claimed_at).values(status="done"))
    db.commit()


def cleanup(db: Session, now: datetime | None = None, days: float | None = None) -> int:
    """Delete records claimed before now - retention, 1000 at a time. Returns how many were deleted."""
    cutoff = (now or utcnow()) - timedelta(days=config.WEBHOOK_DEDUP_DAYS if days is None else days)
    total = 0
    while True:
        ids = db.scalars(select(InboundEvent.id).where(InboundEvent.claimed_at < cutoff).limit(CLEANUP_BATCH)).all()
        if not ids:
            return total
        db.execute(delete(InboundEvent).where(InboundEvent.id.in_(ids)))
        db.commit()
        total += len(ids)
