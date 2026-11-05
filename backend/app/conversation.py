"""Records messages and routes them between contacts, the flow engine and human agents."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .channels.base import ChannelError
from .channels.line import LineClient, to_line_messages
from .channels.meta import MetaClient, to_meta_messages
from .engine import Engine, Inbound
from .models import Bot, Contact, Message, utcnow


def get_or_create_contact(db: Session, bot: Bot, channel: str, external_id: str, display_name: str = "") -> tuple[Contact, bool]:
    contact = db.scalar(
        select(Contact).where(Contact.bot_id == bot.id, Contact.channel == channel, Contact.external_id == external_id)
    )
    if contact:
        return contact, False
    contact = Contact(bot_id=bot.id, channel=channel, external_id=external_id, display_name=display_name[:100], params={}, state={})
    db.add(contact)
    db.flush()
    return contact, True


def record(db: Session, contact: Contact, direction: str, sender: str, body: dict[str, Any], agent_id: int | None = None) -> Message:
    msg = Message(bot_id=contact.bot_id, contact_id=contact.id, direction=direction, sender=sender, body=body, agent_id=agent_id)
    db.add(msg)
    return msg


def inbound_body(ev: Inbound) -> dict[str, Any]:
    if ev.kind == "postback":
        return {"type": "postback", "text": ev.text, "payload": ev.payload}
    if ev.kind == "follow":
        return {"type": "event", "text": "加入好友 / 開啟對話"}
    return {"type": "text", "text": ev.text}


def receive(db: Session, bot: Bot, contact: Contact, ev: Inbound) -> list[dict[str, Any]]:
    """Store an inbound event and return the bot's replies (already stored). Humans own pending/open chats."""
    contact.last_seen_at = utcnow()
    record(db, contact, "in", "user" if ev.kind != "follow" else "system", inbound_body(ev))
    if contact.inbox_status in ("pending", "open"):
        db.commit()
        return []
    if contact.inbox_status == "closed":
        contact.inbox_status = "bot"
    if ev.kind == "follow":
        from .journeys import fire  # journeys → conversation would be circular at import time

        contact.unfollowed_at = None
        fire(db, bot.id, contact, "follow")
    engine = Engine(db, bot, contact)
    outs = engine.handle(ev)
    for out in outs:
        record(db, contact, "out", "bot", out)
    db.commit()
    for other, text in engine.notices:
        notify(db, bot, other, text)
    return outs


def notify(db: Session, bot: Bot, contact: Contact, text: str, buttons: list[dict[str, Any]] | None = None) -> None:
    """Best-effort message to a contact outside the current reply (e.g. a prize won on a campaign page)."""
    try:
        deliver(db, bot, contact, [{"type": "text", "text": text, "buttons": buttons or []}], sender="bot")
    except ChannelError:
        db.rollback()
        record(db, contact, "out", "bot", {"type": "text", "text": text, "buttons": buttons or []})
        db.commit()


def deliver(db: Session, bot: Bot, contact: Contact, outs: list[dict[str, Any]], sender: str, agent_id: int | None = None) -> None:
    """Send messages outside a reply window (agent replies, broadcasts). WebChat picks them up by polling."""
    push(bot, contact, outs)
    for out in outs:
        record(db, contact, "out", sender, out, agent_id)
    db.commit()


def push(bot: Bot, contact: Contact, outs: list[dict[str, Any]]) -> None:
    """Send outside a webhook reply. Raises ChannelError. WebChat needs nothing: the widget polls."""
    if contact.channel == "line":
        LineClient(bot.line_access_token).push(contact.external_id, to_line_messages(outs))
    elif contact.channel in ("messenger", "instagram"):
        MetaClient(bot.meta_page_token).send(contact.external_id, to_meta_messages(outs, contact.channel), reply=False)
