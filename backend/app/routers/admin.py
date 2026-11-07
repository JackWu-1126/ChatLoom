import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import assignment
from .. import schemas as s
from ..audience import select_audience
from ..broadcasts import NO_AUDIENCE_DETAIL, build_outs, cancel_broadcast, deliver_claimed
from ..channels.base import ChannelError
from ..channels.line import LineClient, LineError, to_line_messages
from ..auth import Principal, authorize, principal
from ..conversation import deliver, push, record
from ..engine import open_handoff
from ..db import get_db
from ..models import Bot, Broadcast, Contact, ContactTag, Flow, Handoff, Message, Tag, Trigger, User, utcnow
from ..tags import add_tags, get_or_create_tag, remove_tags


def require_admin(
    request: Request,
    x_admin_token: str = Header(default=""),
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Principal:
    """Every /api/admin route: identify the caller (session or system key), then check role and bot access."""
    who = principal(db, x_admin_token, authorization)
    if who is None:
        raise HTTPException(401, "請先登入")
    route = request.scope.get("route")
    authorize(db, who, request.method, getattr(route, "path", request.url.path), request.path_params)
    request.state.principal = who
    return who


def caller(request: Request) -> Principal:
    return request.state.principal


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


def _bot(db: Session, bot_id: int) -> Bot:
    bot = db.get(Bot, bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    return bot


def _get(db: Session, model: type, obj_id: int) -> Any:
    obj = db.get(model, obj_id)
    if obj is None:
        raise HTTPException(404, f"{model.__name__.lower()} not found")
    return obj


def default_graph() -> dict[str, Any]:
    start, msg = f"start-{uuid.uuid4().hex[:6]}", f"message-{uuid.uuid4().hex[:6]}"
    return {
        "nodes": [
            {"id": start, "type": "start", "position": {"x": 40, "y": 120}, "data": {}},
            {"id": msg, "type": "message", "position": {"x": 300, "y": 100}, "data": {"text": "嗨{{name}}，歡迎！有什麼可以幫您？", "buttons": []}},
        ],
        "edges": [{"id": f"e-{start}-{msg}", "source": start, "sourceHandle": "next", "target": msg}],
    }


# ---- bots ------------------------------------------------------------------


@router.get("/bots")
def list_bots(request: Request, db: Session = Depends(get_db)):
    who = caller(request)
    return [s.bot_out(b) for b in db.scalars(select(Bot).order_by(Bot.id)).all() if who.can_open(b.id)]


@router.post("/bots")
def create_bot(body: s.BotIn, db: Session = Depends(get_db)):
    bot = Bot(name=body.name)
    db.add(bot)
    db.flush()
    welcome = Flow(bot_id=bot.id, name="歡迎訊息", graph=default_graph())
    db.add(welcome)
    db.flush()
    bot.welcome_flow_id = welcome.id
    db.commit()
    return s.bot_out(bot)


@router.get("/bots/{bot_id}")
def get_bot(bot_id: int, db: Session = Depends(get_db)):
    return s.bot_out(_bot(db, bot_id))


@router.patch("/bots/{bot_id}")
def patch_bot(bot_id: int, body: s.BotPatch, request: Request, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    values = body.model_dump(exclude_unset=True)
    if not caller(request).is_admin and {"line_channel_secret", "line_access_token", "meta_page_token", "meta_app_secret"} & values.keys():
        raise HTTPException(403, "只有管理員可以修改渠道金鑰")
    for field, value in values.items():
        if field in ("welcome_flow_id", "fallback_flow_id") and value is not None:
            flow = db.get(Flow, value)
            if flow is None or flow.bot_id != bot.id:
                raise HTTPException(400, "flow does not belong to this bot")
        setattr(bot, field, value)
    db.commit()
    return s.bot_out(bot)


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: int, db: Session = Depends(get_db)):
    db.delete(_bot(db, bot_id))
    db.commit()
    return {"ok": True}


@router.get("/bots/{bot_id}/stats")
def bot_stats(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    contacts = db.scalar(select(func.count()).select_from(Contact).where(Contact.bot_id == bot_id))
    waiting = db.scalar(
        select(func.count()).select_from(Contact).where(Contact.bot_id == bot_id, Contact.inbox_status == "pending")
    )
    messages = db.scalar(select(func.count()).select_from(Message).where(Message.bot_id == bot_id))
    return {"contacts": contacts, "waiting": waiting, "messages": messages}


# ---- flows -----------------------------------------------------------------


@router.get("/bots/{bot_id}/flows")
def list_flows(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    flows = db.scalars(select(Flow).where(Flow.bot_id == bot_id).order_by(Flow.id)).all()
    return [s.flow_out(f, with_graph=False) for f in flows]


@router.post("/bots/{bot_id}/flows")
def create_flow(bot_id: int, body: s.FlowIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    flow = Flow(bot_id=bot_id, name=body.name, graph=body.graph or default_graph())
    db.add(flow)
    db.commit()
    return s.flow_out(flow)


@router.get("/flows/{flow_id}")
def get_flow(flow_id: int, db: Session = Depends(get_db)):
    return s.flow_out(_get(db, Flow, flow_id))


@router.put("/flows/{flow_id}")
def update_flow(flow_id: int, body: s.FlowIn, db: Session = Depends(get_db)):
    flow = _get(db, Flow, flow_id)
    flow.name = body.name
    if body.graph is not None:
        flow.graph = body.graph
    db.commit()
    return s.flow_out(flow)


@router.delete("/flows/{flow_id}")
def delete_flow(flow_id: int, db: Session = Depends(get_db)):
    flow = _get(db, Flow, flow_id)
    bot = _bot(db, flow.bot_id)
    if bot.welcome_flow_id == flow.id:
        bot.welcome_flow_id = None
    if bot.fallback_flow_id == flow.id:
        bot.fallback_flow_id = None
    db.delete(flow)
    db.commit()
    return {"ok": True}


# ---- triggers --------------------------------------------------------------


@router.get("/bots/{bot_id}/triggers")
def list_triggers(bot_id: int, db: Session = Depends(get_db)):
    return [s.trigger_out(t) for t in db.scalars(select(Trigger).where(Trigger.bot_id == bot_id).order_by(Trigger.id))]


def _check_trigger(db: Session, bot_id: int, body: s.TriggerIn) -> list[str]:
    flow = db.get(Flow, body.flow_id)
    if flow is None or flow.bot_id != bot_id:
        raise HTTPException(400, "flow does not belong to this bot")
    keywords = [k.strip() for k in body.keywords if k.strip()]
    if not keywords:
        raise HTTPException(400, "at least one keyword is required")
    return keywords


@router.post("/bots/{bot_id}/triggers")
def create_trigger(bot_id: int, body: s.TriggerIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    trig = Trigger(bot_id=bot_id, keywords=_check_trigger(db, bot_id, body), match=body.match, flow_id=body.flow_id)
    db.add(trig)
    db.commit()
    return s.trigger_out(trig)


@router.put("/triggers/{trigger_id}")
def update_trigger(trigger_id: int, body: s.TriggerIn, db: Session = Depends(get_db)):
    trig = _get(db, Trigger, trigger_id)
    trig.keywords = _check_trigger(db, trig.bot_id, body)
    trig.match, trig.flow_id = body.match, body.flow_id
    db.commit()
    return s.trigger_out(trig)


@router.delete("/triggers/{trigger_id}")
def delete_trigger(trigger_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Trigger, trigger_id))
    db.commit()
    return {"ok": True}


# ---- tags and contacts -----------------------------------------------------


@router.get("/bots/{bot_id}/tags")
def list_tags(bot_id: int, db: Session = Depends(get_db)):
    rows = db.execute(
        select(Tag, func.count(ContactTag.contact_id))
        .outerjoin(ContactTag, ContactTag.tag_id == Tag.id)
        .where(Tag.bot_id == bot_id)
        .group_by(Tag.id)
        .order_by(Tag.name)
    ).all()
    return [{"id": t.id, "name": t.name, "source": t.source, "count": n} for t, n in rows]


@router.post("/bots/{bot_id}/tags")
def create_tag(bot_id: int, body: s.TagIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    tag = get_or_create_tag(db, bot_id, body.name)
    db.commit()
    return {"id": tag.id, "name": tag.name, "source": tag.source, "count": 0}


@router.delete("/tags/{tag_id}")
def delete_tag(tag_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Tag, tag_id))
    db.commit()
    return {"ok": True}


@router.get("/bots/{bot_id}/contacts")
def list_contacts(bot_id: int, q: str = "", tag: str = "", db: Session = Depends(get_db)):
    contacts = db.scalars(select(Contact).where(Contact.bot_id == bot_id).order_by(Contact.last_seen_at.desc())).all()
    if q:
        contacts = [c for c in contacts if q.lower() in (c.display_name or "").lower() or q in c.external_id]
    if tag:
        contacts = [c for c in contacts if tag in {t.name for t in c.tags}]
    return [s.contact_out(c) for c in contacts[:500]]


@router.get("/contacts/{contact_id}")
def get_contact(contact_id: int, db: Session = Depends(get_db)):
    return s.contact_out(_get(db, Contact, contact_id))


@router.patch("/contacts/{contact_id}")
def patch_contact(contact_id: int, body: s.ContactPatch, db: Session = Depends(get_db)):
    contact = _get(db, Contact, contact_id)
    if body.params is not None:
        contact.params = body.params
    if body.note is not None:
        contact.note = body.note
    db.commit()
    return s.contact_out(contact)


@router.post("/contacts/{contact_id}/tags")
def edit_contact_tags(contact_id: int, body: s.ContactTagsIn, db: Session = Depends(get_db)):
    contact = _get(db, Contact, contact_id)
    add_tags(db, contact, body.add)
    remove_tags(contact, body.remove)
    db.commit()
    return s.contact_out(contact)


# ---- inbox -----------------------------------------------------------------


@router.get("/bots/{bot_id}/inbox")
def inbox(bot_id: int, request: Request, status: str = "", assignee: str = "", db: Session = Depends(get_db)):
    """status filters by inbox state; assignee is "me", "none" or a user id."""
    last_msg = (
        select(Message.contact_id, func.max(Message.id).label("last_id"))
        .where(Message.bot_id == bot_id)
        .group_by(Message.contact_id)
        .subquery()
    )
    query = (
        select(Contact, Message)
        .join(last_msg, last_msg.c.contact_id == Contact.id)
        .join(Message, Message.id == last_msg.c.last_id)
        .order_by(Message.id.desc())
    )
    if status:
        query = query.where(Contact.inbox_status == status)
    if assignee == "me":
        me = caller(request).user
        query = query.where(Contact.assignee_id == (me.id if me else -1))
    elif assignee == "none":
        query = query.where(Contact.assignee_id.is_(None))
    elif assignee.isdigit():
        query = query.where(Contact.assignee_id == int(assignee))
    return [{"contact": s.contact_out(c), "last_message": s.message_out(m)} for c, m in db.execute(query.limit(200)).all()]


@router.get("/contacts/{contact_id}/messages")
def contact_messages(contact_id: int, after: int = 0, db: Session = Depends(get_db)):
    _get(db, Contact, contact_id)
    msgs = db.scalars(
        select(Message).where(Message.contact_id == contact_id, Message.id > after).order_by(Message.id).limit(500)
    ).all()
    agent_ids = {m.agent_id for m in msgs if m.agent_id}
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(agent_ids))).all()} if agent_ids else {}
    return [{**s.message_out(m), "agent_name": names.get(m.agent_id, "")} for m in msgs]


@router.post("/contacts/{contact_id}/reply")
def agent_reply(contact_id: int, body: s.ReplyIn, request: Request, db: Session = Depends(get_db)):
    contact = _get(db, Contact, contact_id)
    user = caller(request).user
    bot = _bot(db, contact.bot_id)
    if contact.inbox_status in ("bot", "pending", "closed"):
        contact.inbox_status = "open"
    assignment.note_reply(db, contact, user)
    try:
        deliver(db, bot, contact, [{"type": "text", "text": body.text, "buttons": []}], sender="agent", agent_id=user.id if user else None)
    except ChannelError as exc:
        db.rollback()
        raise HTTPException(502, str(exc))
    return s.contact_out(contact)


@router.post("/contacts/{contact_id}/status")
def set_status(contact_id: int, body: s.StatusIn, request: Request, db: Session = Depends(get_db)):
    contact = _get(db, Contact, contact_id)
    user = caller(request).user
    if body.status == "pending":
        open_handoff(db, contact, "manual")
    elif body.status == "open" and user is not None and not contact.assignee_id:
        if contact.inbox_status not in ("pending", "open"):
            db.add(Handoff(bot_id=contact.bot_id, contact_id=contact.id, source="manual"))
            db.flush()
        assignment.assign(db, contact, user.id)  # "接手": take it yourself
    elif body.status in ("bot", "closed"):
        for h in _open_handoffs(db, contact):
            h.closed_at = utcnow()
        contact.assignee_id = None
    contact.inbox_status = body.status
    if body.status == "bot":
        contact.state = {}
    labels = {"bot": "已交回機器人", "pending": "等待真人客服", "open": "真人客服接手", "closed": "已結案"}
    record(db, contact, "out", "system", {"type": "event", "text": labels[body.status]})
    db.commit()
    return s.contact_out(contact)


def _open_handoffs(db: Session, contact: Contact) -> list[Handoff]:
    return list(db.scalars(select(Handoff).where(Handoff.contact_id == contact.id, Handoff.closed_at.is_(None))).all())


# ---- audience and broadcasts -----------------------------------------------


@router.post("/bots/{bot_id}/audience/preview")
def audience_preview(bot_id: int, body: s.AudienceIn, db: Session = Depends(get_db)):
    contacts, counts = select_audience(db, bot_id, body.conditions)
    by_channel: dict[str, int] = {}
    for c in contacts:
        by_channel[c.channel] = by_channel.get(c.channel, 0) + 1
    return {"total": len(contacts), "layers": counts, "by_channel": by_channel}


@router.get("/bots/{bot_id}/broadcasts")
def list_broadcasts(bot_id: int, db: Session = Depends(get_db)):
    rows = db.scalars(select(Broadcast).where(Broadcast.bot_id == bot_id).order_by(Broadcast.id.desc())).all()
    return [s.broadcast_out(b) for b in rows]


@router.post("/bots/{bot_id}/broadcasts")
def send_broadcast(bot_id: int, body: s.BroadcastIn, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    # Nobody to send to: refuse before any record exists or any channel is called (also for a scheduled one: an empty
    # filter at scheduling time is far more likely a typo than a plan; if it empties later the due-time check handles it).
    if not select_audience(db, bot_id, body.conditions)[0]:
        raise HTTPException(422, NO_AUDIENCE_DETAIL)
    bc = Broadcast(
        bot_id=bot_id, name=body.name, conditions=body.conditions, message={"outs": build_outs(body.text, body.image_url)}
    )
    if body.scheduled_at is not None:
        bc.status, bc.scheduled_at = "scheduled", body.scheduled_at  # sent later by run_due_broadcasts
        db.add(bc)
        db.commit()
        return s.broadcast_out(bc)
    # Committed as "sending" before anything is sent, so the record exists even if the process dies mid-send.
    bc.status, bc.progress_at = "sending", utcnow()
    db.add(bc)
    db.commit()
    deliver_claimed(db, bc.id)
    db.expire_all()  # the delivery wrote status and counts with UPDATE statements; read the row as it is now
    return s.broadcast_out(db.get(Broadcast, bc.id))


@router.post("/broadcasts/{broadcast_id}/cancel")
def cancel_scheduled_broadcast(broadcast_id: int, db: Session = Depends(get_db)):
    if db.get(Broadcast, broadcast_id) is None:
        raise HTTPException(404, "broadcast not found")
    if not cancel_broadcast(db, broadcast_id):
        raise HTTPException(409, "只有排程中的推播可以取消")
    bc = db.execute(select(Broadcast).where(Broadcast.id == broadcast_id).execution_options(populate_existing=True)).scalar_one()
    return s.broadcast_out(bc)
