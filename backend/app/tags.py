from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Contact, Tag


def get_or_create_tag(db: Session, bot_id: int, name: str, source: str = "rule") -> Tag:
    name = name.strip()[:100]
    tag = db.scalar(select(Tag).where(Tag.bot_id == bot_id, Tag.name == name))
    if tag is None:
        tag = Tag(bot_id=bot_id, name=name, source=source)
        db.add(tag)
        db.flush()
    return tag


def add_tags(db: Session, contact: Contact, names: list[str], source: str = "rule") -> None:
    have = {t.name for t in contact.tags}
    added = []
    for name in names:
        if name.strip() and name.strip() not in have:
            contact.tags.append(get_or_create_tag(db, contact.bot_id, name, source))
            have.add(name.strip())
            added.append(name.strip())
    if added:
        from .journeys import on_tags_added  # journeys imports this module

        db.flush()
        on_tags_added(db, contact, added)


def remove_tags(contact: Contact, names: list[str]) -> None:
    drop = {n.strip() for n in names}
    contact.tags = [t for t in contact.tags if t.name not in drop]
