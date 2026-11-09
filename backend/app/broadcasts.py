"""Broadcast delivery, immediate or scheduled.

The row is committed as "sending" BEFORE any outside call, for both kinds: an immediate send creates it that way, a
scheduled one is claimed scheduled -> sending with a conditional UPDATE (same on SQLite and PostgreSQL). Nothing is
held open while waiting for LINE or Meta: after every LINE batch / every Messenger person the accepted messages, the
people count (sent_count) and progress_at are committed together, so what is stored always matches what was accepted.

A process that dies mid-send leaves "sending" with an old progress_at. The scheduler (journeys.scheduler_tick) turns a
row whose progress_at is older than INTERRUPT_AFTER into "interrupted" (conditional UPDATE, so several workers cannot
overwrite each other). Nothing is ever retried or resumed: better to under-deliver than to message people twice.

Statuses: draft | scheduled | sending | sent | partial | failed | interrupted | missed | cancelled.
  sent         every message was accepted for everybody
  partial      some people got nothing or only part (sent_count = people with at least one accepted message)
  failed       nobody got anything, an unexpected error stopped the send (sent_count = who was reached before it), or
               the audience was empty when the scheduled time came (sent_count 0, nothing was sent)
  interrupted  the process stopped mid-send; sent_count is only a lower bound, the batch in flight may have arrived
  missed       a scheduled broadcast whose time was more than MAX_LATE ago when the scheduler got to it (it was down, or
               backed up). Nothing was sent, it is never sent automatically and cannot be cancelled: create it again.

Claiming a due scheduled row is ONE conditional UPDATE (status == "scheduled") that turns it into "sending" or, when
scheduled_at is older than MAX_LATE, into "missed". The database decides in that same statement, so one row can never be
both sent and missed, and workers racing for it cannot overwrite each other (only the one whose rowcount is 1 acts).
An empty audience is refused up front (admin API); a scheduled one that has become empty by the time it is due ends as
"failed" with sent_count 0 and an explanation, never as "sent 0 people".
"""

import logging
from datetime import timedelta, timezone
from typing import Any

from sqlalchemy import case, func, literal, select, update
from sqlalchemy.orm import Session

from .audience import select_audience
from .channels import line as line_channel
from .channels.base import ChannelError
from .channels.line import LineClient, LineError, to_line_messages
from .conversation import push, record
from .config import BROADCAST_MAX_LATE_HOURS
from .models import Bot, Broadcast, Contact, UTCDateTime, utcnow

log = logging.getLogger(__name__)

# A "sending" row whose last progress is older than this is declared "interrupted" by the scheduler.
# It must be longer than the longest gap between two progress commits of a send that is still alive. That gap is one
# unit of work: a LINE batch (one request) or a Messenger person (up to 2 requests: image + text), plus waiting for
# the database lock (5.5 s on SQLite). httpx timeout=10 applies to each phase (connect, write, read), so a request
# can last roughly 30 s and a Messenger person roughly 60 s. 5 minutes is about 4x that worst case; too short means a
# live send is called interrupted, too long only delays the label.
INTERRUPT_AFTER = timedelta(minutes=5)
# A scheduled broadcast due longer ago than this when the scheduler reaches it is "missed", not sent. Exactly this late
# is still sent; one second later is missed. Overridable with CHATLOOM_BROADCAST_MAX_LATE_HOURS.
MAX_LATE = timedelta(hours=BROADCAST_MAX_LATE_HOURS)
WEBCHAT_CHUNK = 500  # WebChat people are recorded without an outside call; committed in chunks so the lock stays short

INTERRUPTED_NOTE = (
    "傳送途中中斷（行程可能被關閉或當機）。已有部分人可能收到訊息，實際人數不明，「人數」只是已確認收到的下限，"
    "正在傳送的那一批也可能已送達。不會自動重送，請不要直接重送。"
)
NO_AUDIENCE_DETAIL = "受眾是 0 人，沒有人可以推播。請調整篩選條件後再試；沒有建立任何推播紀錄。"  # the frontend matches its start
NO_AUDIENCE_NOTE = "排程時間到時受眾是 0 人（沒有符合條件的用戶），沒有送出任何訊息。不會自動重送；需要的話請調整條件後重新建立。"
NO_AUDIENCE_NOW_NOTE = "傳送前受眾變成 0 人（沒有符合條件的用戶），沒有送出任何訊息。不會自動重送；需要的話請調整條件後重新建立。"
# {when} is an ISO time with a UTC offset: the page shows it in the viewer's local time (frontend broadcastErrorText).
MISSED_NOTE = (
    "排程時間 {when} 已過超過 {limit} 小時（上限），排程器才處理到（可能是服務當時沒有運作），為避免突然送出過期的推播，沒有送出。"
    "不會自動重送，也不能取消；需要的話請重新建立。"
)
SUPERSEDED_NOTE = "這則推播曾被判定為中斷，傳送端發現後已停止，其餘 {n} 人沒有送出。"


def build_outs(text: str, image_url: str = "") -> list[dict[str, Any]]:
    outs: list[dict[str, Any]] = []
    if image_url:
        outs.append({"type": "image", "url": image_url})
    outs.append({"type": "text", "text": text, "buttons": []})
    return outs


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def deliver_broadcast(db: Session, bot: Bot, bc: Broadcast) -> None:
    """Send a broadcast that is already committed as "sending", and write its final status.

    Commits after every LINE batch / Messenger person / WebChat chunk. The audience is computed now. Progress writes
    are conditional on status == "sending": if another process has meanwhile declared this row interrupted, the batch
    in hand is still recorded (it was accepted) but nothing further is sent. The final write is conditional on
    sending/interrupted: a late finish replaces "interrupted" with the real result.
    """
    bid = bc.id
    outs = bc.message["outs"]
    contacts, _ = select_audience(db, bc.bot_id, bc.conditions)
    if not contacts:  # emptied between scheduling and sending: nothing goes out and it must not read as "sent 0 people"
        now = utcnow()
        # A scheduled row went from "scheduled" to here; an immediate one has no scheduled_at (the audience emptied in the
        # moment between the admin API's check and this send), and the note must not claim a schedule that never existed.
        note = NO_AUDIENCE_NOTE if bc.scheduled_at is not None else NO_AUDIENCE_NOW_NOTE
        db.execute(
            update(Broadcast)
            .where(Broadcast.id == bid, Broadcast.status == "sending")
            .values(status="failed", sent_count=0, error=note, sent_at=now, progress_at=now)
        )
        db.commit()
        return

    sent = 0  # people with at least one accepted message (+ WebChat) == sent_count
    superseded = False  # the row was declared interrupted by someone else while we were sending
    partial = 0  # reached people who did not get every message
    notes: list[str] = []

    def checkpoint(newly: list[tuple[Contact, int]]) -> None:
        """Commit the accepted messages, the people count and the progress time in one transaction."""
        nonlocal sent, superseded
        for c, n in newly:
            for out in outs[:n]:
                record(db, c, "out", "broadcast", out)
        sent += len(newly)
        db.flush()  # the Message rows
        res = db.execute(
            update(Broadcast)
            .where(Broadcast.id == bid, Broadcast.status == "sending")
            .values(progress_at=utcnow(), sent_count=sent)
        )
        if res.rowcount != 1:  # no longer "sending": keep the count right, but stop sending
            superseded = True
            db.execute(update(Broadcast).where(Broadcast.id == bid).values(sent_count=sent))
        db.commit()

    line_by_id = {c.external_id: c for c in contacts if c.channel == "line"}
    if line_by_id:
        line_msgs = to_line_messages(outs)
        client = LineClient(bot.line_access_token)
        line_reached = 0
        for batch in _chunks(list(line_by_id), line_channel.MULTICAST_BATCH):
            try:
                client.multicast(batch, line_msgs)
            except LineError as exc:  # does not stop Messenger/Instagram below
                partial_ids = set(exc.partial_ids)
                got = [line_by_id[i] for i in dict.fromkeys(exc.accepted_ids) if i in line_by_id]
                line_reached += len(got)
                batch_partial = sum(1 for c in got if c.external_id in partial_ids)
                partial += batch_partial
                note = str(exc)
                if line_reached:
                    note += f"（LINE 已確認 {line_reached} 人收到，其餘 {len(line_by_id) - line_reached} 人未確認送達：失敗那一批可能已有人收到，之後的批次沒有送"
                    note += f"；{batch_partial} 人只收到部分內容）" if batch_partial else "）"
                notes.append(note)
                checkpoint([(c, min(exc.accepted_count, len(outs)) if c.external_id in partial_ids else len(outs)) for c in got])
                break
            line_reached += len(batch)
            checkpoint([(line_by_id[i], len(outs)) for i in batch])
            if superseded:
                break

    # Messenger / Instagram have no multicast: send one by one. Meta only allows promotional
    # messages within 24 hours of the customer's last message, so some of these may be refused.
    # One person failing (even a connection error) never stops the others.
    missed: list[str] = []
    partial_msgs: list[str] = []
    uncertain = 0
    for c in [c for c in contacts if c.channel in ("messenger", "instagram")]:
        if superseded:
            break
        newly: list[tuple[Contact, int]] = []
        try:
            push(bot, c, outs)
            newly.append((c, len(outs)))
        except ChannelError as exc:
            uncertain += exc.uncertain
            if exc.accepted_count > 0:
                newly.append((c, min(exc.accepted_count, len(outs))))
                partial_msgs.append(str(exc))
                partial += 1
            else:
                missed.append(str(exc))
        checkpoint(newly)  # also when nothing was accepted: the progress time is the sign of life
    if missed:
        notes.append(f"Messenger/Instagram {len(missed)} 人未送達：{missed[0][:200]}")
    if partial_msgs:
        notes.append(f"Messenger/Instagram {len(partial_msgs)} 人只收到部分內容：{partial_msgs[0][:200]}")
    if uncertain:
        notes.append(f"其中 {uncertain} 人因連線或傳送錯誤，結果不明，可能已送達")

    # WebChat: the widget polls, so recording the message is the delivery.
    webchat = [c for c in contacts if c.channel not in ("line", "messenger", "instagram")]
    for chunk in _chunks(webchat, WEBCHAT_CHUNK):
        if superseded:
            break
        checkpoint([(c, len(outs)) for c in chunk])

    unreached = len(contacts) - sent  # people for whom nothing was accepted (refused, or never attempted)
    if superseded:
        notes.append(SUPERSEDED_NOTE.format(n=unreached))
    if not unreached and not partial:
        status, error = "sent", ""
    else:
        status, error = ("partial" if sent else "failed"), "\n".join(notes)
    now = utcnow()
    db.execute(
        update(Broadcast)
        .where(Broadcast.id == bid, Broadcast.status.in_(("sending", "interrupted")))
        .values(status=status, sent_count=sent, error=error, sent_at=now, progress_at=now)
    )
    db.commit()


def cancel_broadcast(db: Session, broadcast_id: int) -> bool:
    """Atomically scheduled -> cancelled. False if it was no longer scheduled."""
    res = db.execute(
        update(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.status == "scheduled").values(status="cancelled")
    )
    db.commit()
    return res.rowcount == 1


def _mark_failed(db: Session, broadcast_id: int, error: str) -> None:
    """An unexpected error stopped the send. sent_count keeps what was committed before it."""
    db.execute(
        update(Broadcast)
        .where(Broadcast.id == broadcast_id, Broadcast.status == "sending")
        .values(status="failed", error=error[:1000], sent_at=utcnow())
    )
    db.commit()


def deliver_claimed(db: Session, bid: int) -> None:
    """Send the broadcast `bid`, which is already committed as "sending". Never raises: whatever goes wrong the row
    leaves "sending" (failed) when the database still answers; if it does not, the scheduler marks it interrupted later."""
    try:
        bc = db.execute(select(Broadcast).where(Broadcast.id == bid).execution_options(populate_existing=True)).scalar_one()
        bot = db.get(Bot, bc.bot_id)
        if bot is None:
            raise RuntimeError("bot not found")
        deliver_broadcast(db, bot, bc)
    except Exception as exc:  # one bad broadcast must not stop the others
        log.exception("broadcast %s failed", bid)
        try:
            db.rollback()
            _mark_failed(db, bid, f"{type(exc).__name__}: {exc}")
        except Exception:
            log.exception("could not mark broadcast %s failed", bid)
            db.rollback()


def mark_interrupted(db: Session, now=None, after: timedelta | None = None) -> int:
    """Turn "sending" rows with no progress for longer than `after` into "interrupted". Returns how many.

    One conditional UPDATE: a row whose progress_at was refreshed meanwhile (the send is alive) or that another worker
    already changed does not match. Rows without progress_at (written by older code) count from created_at.
    """
    cutoff = (now or utcnow()) - (INTERRUPT_AFTER if after is None else after)
    last_progress = func.coalesce(Broadcast.progress_at, Broadcast.created_at)
    res = db.execute(
        update(Broadcast)
        .where(Broadcast.status == "sending", last_progress < cutoff)
        .values(status="interrupted", error=INTERRUPTED_NOTE)
    )
    db.commit()
    return res.rowcount


def _format_when(when) -> str:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds")


def claim_due(db: Session, bid: int, now) -> str | None:
    """Claim the due scheduled broadcast `bid` with ONE conditional UPDATE. Returns "sending" (the caller must deliver it),
    "missed" (it was too late: nothing may be sent) or None (cancelled or taken by another process meanwhile).

    The statement itself decides between the two from scheduled_at, so there is no gap between "claim" and "mark missed"
    in which the row could be sent and also marked missed. The status is read back in the same transaction (the row is
    locked by our UPDATE, so it is our value).
    """
    scheduled_at = db.scalar(select(Broadcast.scheduled_at).where(Broadcast.id == bid))
    if scheduled_at is None:
        return None
    too_late = Broadcast.scheduled_at < now - MAX_LATE
    note = MISSED_NOTE.format(when=_format_when(scheduled_at), limit=f"{MAX_LATE.total_seconds() / 3600:g}")
    claim = db.execute(
        update(Broadcast)
        .where(Broadcast.id == bid, Broadcast.status == "scheduled")
        .values(
            status=case((too_late, "missed"), else_="sending"),
            error=case((too_late, note), else_=Broadcast.error),
            progress_at=case((too_late, Broadcast.progress_at), else_=literal(utcnow(), type_=UTCDateTime())),
        )
    )
    outcome = db.scalar(select(Broadcast.status).where(Broadcast.id == bid)) if claim.rowcount == 1 else None
    db.commit()
    return outcome


def run_due_broadcasts(db: Session, now=None, limit: int = 50) -> int:
    """Send scheduled broadcasts whose time has come. Returns how many were claimed for sending (sent or failed); the ones
    that were too late are marked "missed" on the way and are not counted."""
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
        outcome = claim_due(db, bid, now)
        if outcome == "missed":
            log.warning("scheduled broadcast %s is more than %s late: marked missed, not sent", bid, MAX_LATE)
            continue
        if outcome != "sending":  # cancelled or taken by another process; it is no longer "scheduled"
            continue
        done += 1
        deliver_claimed(db, bid)
    return done
