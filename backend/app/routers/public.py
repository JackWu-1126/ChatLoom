import hmac
import json
import logging
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import schemas as s
from ..channels import meta
from ..channels.line import LineClient, LineError, to_line_messages, verify_signature
from .. import dedup, links
from ..conversation import get_or_create_contact, receive, record
from ..db import get_db
from ..engine import Engine, Inbound
from ..models import Bot, Contact, Message, utcnow

log = logging.getLogger("chatloom")
router = APIRouter()


def _bot(db: Session, bot_id: int) -> Bot:
    bot = db.get(Bot, bot_id)
    if bot is None:
        raise HTTPException(404, "bot not found")
    return bot


def _claim(db: Session, bot_id: int, channel: str, key: str | None) -> "dedup.Claim | None | bool":
    """Claim an event for processing. False = already handled (or being handled): skip it. None = no key, no de-duplication."""
    if not key:
        log.info("webhook event without a key on bot %s (%s): not de-duplicated", bot_id, channel)
        return None
    return dedup.claim(db, bot_id, channel, key) or False


def _finish(db: Session, claim: "dedup.Claim | None") -> None:
    if claim is not None:
        dedup.done(db, claim)


# ---- LINE ------------------------------------------------------------------


def _line_inbound(event: dict) -> Inbound | None:
    kind = event.get("type")
    if kind == "follow":
        return Inbound("follow")
    if kind == "postback":
        return Inbound("postback", payload=event.get("postback", {}).get("data", ""))
    if kind == "message":
        message = event.get("message", {})
        if message.get("type") == "text":
            return Inbound("text", text=message.get("text", ""))
        return Inbound("text", text=f"[{message.get('type', 'unknown')}]")
    return None


@router.post("/webhook/line/{bot_id}")
async def line_webhook(bot_id: int, request: Request, x_line_signature: str = Header(default=""), db: Session = Depends(get_db)):
    body = await request.body()
    # Database and LINE API calls are blocking, so keep them off the event loop.
    await run_in_threadpool(_process_line_events, db, bot_id, body, x_line_signature)
    return {"ok": True}


def _process_line_events(db: Session, bot_id: int, body: bytes, signature: str) -> None:
    bot = _bot(db, bot_id)
    if not verify_signature(bot.line_channel_secret, body, signature):
        raise HTTPException(401, "bad signature")

    client = LineClient(bot.line_access_token)
    for event in json.loads(body or b"{}").get("events", []):
        user_id = event.get("source", {}).get("userId")
        if event.get("type") == "unfollow" and user_id:
            blocked, _ = get_or_create_contact(db, bot, "line", user_id)
            blocked.unfollowed_at = utcnow()
            db.commit()
            continue
        ev = _line_inbound(event)
        if not user_id or ev is None:
            continue
        claim = _claim(db, bot.id, "line", dedup.line_key(event))
        if claim is False:
            continue
        contact, created = get_or_create_contact(db, bot, "line", user_id)
        if created or not contact.display_name:
            contact.display_name = client.display_name(user_id)[:100]
        outs = receive(db, bot, contact, ev)
        try:
            rest = client.reply(event.get("replyToken", ""), to_line_messages(outs))
            if rest:
                client.push(user_id, rest)
        except LineError:
            log.exception("LINE reply failed for bot %s", bot_id)
        _finish(db, claim)


# ---- Messenger / Instagram ---------------------------------------------------


@router.get("/webhook/meta/{bot_id}", include_in_schema=False)
def meta_verify(
    bot_id: int,
    mode: str = Query("", alias="hub.mode"),
    token: str = Query("", alias="hub.verify_token"),
    challenge: str = Query("", alias="hub.challenge"),
    db: Session = Depends(get_db),
):
    """Meta's subscription handshake: echo the challenge when the verify token matches."""
    _bot(db, bot_id)
    if mode != "subscribe" or not hmac.compare_digest(token, meta.verify_token(bot_id)):
        raise HTTPException(403, "verify token mismatch")
    return PlainTextResponse(challenge)


def _meta_inbound(event: dict) -> Inbound | None:
    if "postback" in event:
        pb = event["postback"]
        return Inbound("postback", text=pb.get("title", ""), payload=pb.get("payload", ""))
    message = event.get("message")
    if not message or message.get("is_echo"):
        return None
    if message.get("quick_reply", {}).get("payload"):
        return Inbound("postback", text=message.get("text", ""), payload=message["quick_reply"]["payload"])
    if message.get("text"):
        return Inbound("text", text=message["text"])
    kinds = {a.get("type", "file") for a in message.get("attachments", [])}
    return Inbound("text", text=f"[{'/'.join(sorted(kinds)) or 'unknown'}]")


@router.post("/webhook/meta/{bot_id}")
async def meta_webhook(bot_id: int, request: Request, x_hub_signature_256: str = Header(default=""), db: Session = Depends(get_db)):
    body = await request.body()
    await run_in_threadpool(_process_meta_events, db, bot_id, body, x_hub_signature_256)
    return {"ok": True}


def _process_meta_events(db: Session, bot_id: int, body: bytes, signature: str) -> None:
    bot = _bot(db, bot_id)
    if not meta.verify_signature(bot.meta_app_secret, body, signature):
        raise HTTPException(401, "bad signature")
    payload = json.loads(body or b"{}")
    platform = {"page": "messenger", "instagram": "instagram"}.get(payload.get("object", ""))
    if platform is None:
        return
    client = meta.MetaClient(bot.meta_page_token)
    for entry in payload.get("entry", []):
        for event in entry.get("messaging", []):
            sender = event.get("sender", {}).get("id")
            ev = _meta_inbound(event)
            if not sender or ev is None or sender == entry.get("id"):  # skip our own page/account
                continue
            claim = _claim(db, bot.id, platform, dedup.meta_key(event))
            if claim is False:
                continue
            contact, created = get_or_create_contact(db, bot, platform, sender)
            if created or not contact.display_name:
                contact.display_name = client.display_name(sender, platform)[:100]
            outs = receive(db, bot, contact, ev)
            try:
                client.send(sender, meta.to_meta_messages(outs, platform), reply=True)
            except meta.MetaError:
                log.exception("Meta send failed for bot %s", bot_id)
            _finish(db, claim)


# ---- WebChat ---------------------------------------------------------------


def _public_messages(db: Session, contact: Contact, after: int) -> list[dict]:
    msgs = db.scalars(
        select(Message).where(Message.contact_id == contact.id, Message.id > after).order_by(Message.id).limit(200)
    ).all()
    return [{"id": m.id, "sender": m.sender, "body": m.body} for m in msgs if m.sender != "system"]


def _visitor(db: Session, bot: Bot, visitor_id: str) -> Contact:
    contact = db.scalar(
        select(Contact).where(Contact.bot_id == bot.id, Contact.channel == "webchat", Contact.external_id == visitor_id)
    )
    if contact is None:
        raise HTTPException(404, "unknown visitor")
    return contact


@router.post("/api/webchat/{bot_id}/session")
def webchat_session(bot_id: int, body: s.WebchatSessionIn, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    contact = None
    if body.visitor_id:
        contact = db.scalar(
            select(Contact).where(Contact.bot_id == bot.id, Contact.channel == "webchat", Contact.external_id == body.visitor_id)
        )
    if contact is None:
        contact, _ = get_or_create_contact(db, bot, "webchat", uuid.uuid4().hex)
        receive(db, bot, contact, Inbound("follow"))
    link = links.by_code(db, bot.id, body.ref) if body.ref else None
    if link is not None and links.attribute(db, link, contact):
        if link.flow_id:
            engine = Engine(db, bot, contact)
            engine.start_flow(link.flow_id)
            for out in engine.out:
                record(db, contact, "out", "bot", out)
        db.commit()
    return {"visitor_id": contact.external_id, "bot_name": bot.name, "messages": _public_messages(db, contact, 0)}


@router.post("/api/webchat/{bot_id}/send")
def webchat_send(bot_id: int, body: s.WebchatSendIn, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    contact = _visitor(db, bot, body.visitor_id)
    if body.payload:
        receive(db, bot, contact, Inbound("postback", text=body.text, payload=body.payload))
    elif body.text.strip():
        receive(db, bot, contact, Inbound("text", text=body.text))
    return {"messages": _public_messages(db, contact, body.after)}


@router.get("/api/webchat/{bot_id}/messages")
def webchat_poll(bot_id: int, visitor_id: str, after: int = 0, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    return {"messages": _public_messages(db, _visitor(db, bot, visitor_id), after)}
