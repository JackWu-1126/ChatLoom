"""Audience filters: a list of conditions that are all required (layered AND)."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Contact


def matches(contact: Contact, cond: dict[str, Any]) -> bool:
    kind = cond.get("kind")
    if kind == "tag":
        has = cond.get("tag", "") in {t.name for t in contact.tags}
        return has if cond.get("op", "has") == "has" else not has
    if kind == "channel":
        return contact.channel == cond.get("value")
    if kind == "param":
        value = (contact.params or {}).get(cond.get("key", ""))
        op, expected = cond.get("op", "eq"), str(cond.get("value", ""))
        if op == "exists":
            return value not in (None, "")
        if op == "eq":
            return str(value) == expected
        if op == "contains":
            return value is not None and expected in str(value)
    return False


def select_audience(db: Session, bot_id: int, conditions: list[dict[str, Any]]) -> tuple[list[Contact], list[int]]:
    """Return matching contacts and the remaining count after each layer, for the funnel preview."""
    contacts = list(db.scalars(select(Contact).where(Contact.bot_id == bot_id)).all())
    counts = [len(contacts)]
    for cond in conditions:
        contacts = [c for c in contacts if matches(c, cond)]
        counts.append(len(contacts))
    return contacts, counts
