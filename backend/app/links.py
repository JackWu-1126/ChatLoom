"""Traffic links and QR codes: /l/{code} opens the chat and the contact is attributed to the link.

LINE can't carry a parameter through "add friend", so the link opens the chat with a message typed in that ends
in "#CODE"; when it arrives the code is stripped and the contact is attributed. WebChat links add ?cl_ref=CODE to
the site URL and the widget passes it along when the session starts.
"""

import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from .campaigns import line_message_link
from .config import PUBLIC_BASE_URL
from .models import Bot, Contact, LinkHit, TrackLink, utcnow
from .tags import add_tags

_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O, 1/I
_CODE_AT_END = re.compile(r"\s*#([2-9A-HJ-NP-Za-hj-np-z]{6})\s*$")
NEW_CONTACT_WINDOW = timedelta(hours=1)


def new_code(db: Session) -> str:
    while True:
        code = "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if db.scalar(select(TrackLink.id).where(TrackLink.code == code)) is None:
            return code


def short_url(link: TrackLink) -> str:
    return f"{PUBLIC_BASE_URL}/l/{link.code}"


def line_text(link: TrackLink) -> str:
    return f"{(link.message or '你好').strip()} #{link.code}"


def destination(bot: Bot, link: TrackLink) -> str:
    """Where /l/{code} redirects; "" when the bot isn't set up for this channel yet."""
    if link.channel == "webchat":
        if not link.webchat_url:
            return ""
        parts = urlparse(link.webchat_url)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != "cl_ref"] + [("cl_ref", link.code)]
        return urlunparse(parts._replace(query=urlencode(query)))
    return line_message_link(bot, line_text(link))


def extract(db: Session, bot: Bot, text: str) -> tuple[TrackLink | None, str]:
    """Find a trailing "#CODE" from one of this bot's links. Returns (link, text without the code)."""
    m = _CODE_AT_END.search(text or "")
    if not m:
        return None, text
    link = db.scalar(select(TrackLink).where(TrackLink.code == m.group(1).upper(), TrackLink.bot_id == bot.id))
    if link is None:
        return None, text
    return link, text[: m.start()].strip()


def by_code(db: Session, bot_id: int, code: str) -> TrackLink | None:
    return db.scalar(select(TrackLink).where(TrackLink.code == (code or "").strip().upper(), TrackLink.bot_id == bot_id))


def attribute(db: Session, link: TrackLink, contact: Contact) -> bool:
    """Record that the contact arrived through this link (once per contact) and apply its tags and params."""
    if db.scalar(select(LinkHit.id).where(LinkHit.link_id == link.id, LinkHit.contact_id == contact.id, LinkHit.kind == "join")):
        return False
    created = contact.created_at
    is_new = created is not None and utcnow() - created <= NEW_CONTACT_WINDOW
    params = {**(contact.params or {}), **(link.params or {})}
    params.setdefault("source", link.name)  # first touch wins
    contact.params = params
    db.add(LinkHit(link_id=link.id, contact_id=contact.id, kind="join", new_contact=is_new))
    db.flush()
    add_tags(db, contact, link.tags or [])

    from .journeys import fire  # journeys imports campaigns → links would be circular at import time

    fire(db, link.bot_id, contact, "link_join", link_id=link.id)
    return True
