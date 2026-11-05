"""Customer-facing campaign pages. The contact is identified by the signed token in the link the bot sent."""

from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import campaigns as cp
from ..config import PUBLIC_BASE_URL
from ..conversation import notify
from ..db import get_db
from ..models import Bot, Campaign, Contact, PointTxn, Reward

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
router = APIRouter()


class TokenIn(BaseModel):
    t: str


class ExchangeIn(TokenIn):
    prize_id: int


class RedeemIn(TokenIn):
    code: str = Field(min_length=1, max_length=100)


@router.get("/c/{campaign_id}", include_in_schema=False)
@router.get("/c/{campaign_id}/join", include_in_schema=False)
def campaign_page(campaign_id: int):
    return FileResponse(STATIC_DIR / "campaign.html", media_type="text/html")


@router.get("/campaign.js", include_in_schema=False)
def campaign_js():
    return FileResponse(STATIC_DIR / "campaign.js", media_type="application/javascript")


def _campaign(db: Session, campaign_id: int) -> Campaign:
    c = db.get(Campaign, campaign_id)
    if c is None or c.kind == "survey":
        raise HTTPException(404, "找不到活動")
    return c


def _contact(db: Session, c: Campaign, token: str) -> Contact:
    contact = cp.contact_from_token(db, token)
    if contact is None or contact.bot_id != c.bot_id:
        raise HTTPException(403, "連結無效，請從聊天室重新開啟活動")
    return contact


def _reward(r: Reward | None) -> dict[str, Any] | None:
    if r is None:
        return None
    return {"id": r.id, "name": r.name, "kind": r.kind, "code": r.code, "message": r.message,
            "created_at": r.created_at.isoformat(), "redeemed": r.redeemed_at is not None}


def _send_reward(db: Session, c: Campaign, contact: Contact, reward: Reward | None) -> None:
    """Also drop the prize into the chat, so it isn't lost when the page is closed."""
    if reward is not None:
        notify(db, db.get(Bot, c.bot_id), contact, cp.reward_text(reward), [{"label": "查看活動", "url": cp.campaign_url(c, contact)}])


def _state(db: Session, c: Campaign, contact: Contact) -> dict[str, Any]:
    s = c.settings or {}
    out: dict[str, Any] = {
        "campaign": {
            "id": c.id, "kind": c.kind, "kind_label": cp.KIND_LABEL[c.kind], "name": c.name,
            "intro": s.get("intro", ""), "color": s.get("color", ""), "closed_reason": cp.closed_reason(c),
            "starts_at": c.starts_at.isoformat() if c.starts_at else None, "ends_at": c.ends_at.isoformat() if c.ends_at else None,
        },
        "contact": {"name": contact.display_name},
        "rewards": [
            _reward(r) for r in db.scalars(
                select(Reward).where(Reward.campaign_id == c.id, Reward.contact_id == contact.id).order_by(Reward.id.desc()).limit(30)
            ).all()
        ],
    }
    if c.kind in ("wheel", "scratch"):
        out["prizes"] = [{"id": p.id, "name": p.name, "kind": p.kind} for p in c.prizes if p.weight > 0]
        out["plays_left"] = cp.plays_left(db, c, contact)
    elif c.kind == "stamp":
        bal = cp.balance(db, c.id, contact.id)
        out["balance"] = bal
        out["prizes"] = [
            {"id": p.id, "name": p.name, "cost": p.cost, "message": p.message, "in_stock": cp.in_stock(db, p), "affordable": bal >= p.cost}
            for p in sorted(c.prizes, key=lambda p: p.cost)
        ]
        out["history"] = [
            {"delta": t.delta, "reason": t.reason, "created_at": t.created_at.isoformat()}
            for t in db.scalars(
                select(PointTxn).where(PointTxn.campaign_id == c.id, PointTxn.contact_id == contact.id).order_by(PointTxn.id.desc()).limit(10)
            ).all()
        ]
    elif c.kind == "checkin":
        streak, today, week_done = cp.checkin_streak(db, c, contact)
        card = db.get(Campaign, s.get("stamp_campaign_id") or 0)
        week = [cp.local_day() - timedelta(days=i) for i in range(6, -1, -1)]
        prize = next((p for p in c.prizes if p.id == s.get("streak_prize_id")), None)
        out.update({
            "streak": streak, "checked_today": today,
            "week": [{"date": d.isoformat(), "done": d in week_done} for d in week],
            "points_per_day": s.get("points_per_day", 0) if card else 0, "card_name": card.name if card else "",
            "card_url": cp.campaign_url(card, contact) if card else "",
            "streak_days": s.get("streak_days", 0), "streak_prize": prize.name if prize else "",
        })
    elif c.kind == "referral":
        code = cp.invite_code(contact.id)
        prizes = {p.id: p.name for p in c.prizes}
        out.update({
            "invite_code": code,
            "share_url": f"{PUBLIC_BASE_URL}/c/{c.id}/join?ref={code}",
            "invited": cp.invites_by(db, c, contact),
            "max_invites": s.get("max_invites", 0),
            "inviter_prize": prizes.get(s.get("inviter_prize_id"), ""),
            "invitee_prize": prizes.get(s.get("invitee_prize_id"), ""),
        })
    return out


@router.get("/api/c/{campaign_id}")
def campaign_state(campaign_id: int, t: str, db: Session = Depends(get_db)):
    c = _campaign(db, campaign_id)
    return _state(db, c, _contact(db, c, t))


def _act(db: Session, c: Campaign, contact: Contact, fn) -> Any:
    try:
        result = fn()
    except cp.CampaignError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    db.commit()
    return result


@router.post("/api/c/{campaign_id}/play")
def play(campaign_id: int, body: TokenIn, db: Session = Depends(get_db)):
    c = _campaign(db, campaign_id)
    if c.kind not in ("wheel", "scratch"):
        raise HTTPException(400, "這個活動不能抽獎")
    contact = _contact(db, c, body.t)
    prize, reward = _act(db, c, contact, lambda: cp.draw(db, c, contact))
    _send_reward(db, c, contact, reward)
    won = reward is not None
    return {
        "prize_id": prize.id if prize else None,
        "name": prize.name if won else "銘謝惠顧",
        "won": won,
        "reward": _reward(reward),
        "state": _state(db, c, contact),
    }


@router.post("/api/c/{campaign_id}/checkin")
def do_checkin(campaign_id: int, body: TokenIn, db: Session = Depends(get_db)):
    c = _campaign(db, campaign_id)
    if c.kind != "checkin":
        raise HTTPException(400, "這個活動不能簽到")
    contact = _contact(db, c, body.t)
    result = _act(db, c, contact, lambda: cp.checkin(db, c, contact))
    _send_reward(db, c, contact, result["reward"])
    return {**result, "reward": _reward(result["reward"]), "state": _state(db, c, contact)}


@router.post("/api/c/{campaign_id}/exchange")
def do_exchange(campaign_id: int, body: ExchangeIn, db: Session = Depends(get_db)):
    c = _campaign(db, campaign_id)
    if c.kind != "stamp":
        raise HTTPException(400, "這個活動不能兌換")
    contact = _contact(db, c, body.t)
    reward = _act(db, c, contact, lambda: cp.exchange(db, c, contact, body.prize_id))
    _send_reward(db, c, contact, reward)
    return {"reward": _reward(reward), "state": _state(db, c, contact)}


@router.post("/api/c/{campaign_id}/redeem")
def do_redeem(campaign_id: int, body: RedeemIn, db: Session = Depends(get_db)):
    c = _campaign(db, campaign_id)
    if c.kind != "redeem":
        raise HTTPException(400, "這個活動不能兌換序號")
    contact = _contact(db, c, body.t)
    reward = _act(db, c, contact, lambda: cp.redeem(db, c, contact, body.code))
    _send_reward(db, c, contact, reward)
    return {"reward": _reward(reward), "state": _state(db, c, contact)}


@router.get("/api/c/{campaign_id}/join")
def join_info(campaign_id: int, ref: str, db: Session = Depends(get_db)):
    """Landing page for someone who received an invite link (not yet identified)."""
    c = _campaign(db, campaign_id)
    if c.kind != "referral" or cp.inviter_id(ref) is None:
        raise HTTPException(404, "邀請連結無效")
    bot = db.get(Bot, c.bot_id)
    s = c.settings or {}
    prize = next((p for p in c.prizes if p.id == s.get("invitee_prize_id")), None)
    text = f"邀請碼 {ref.strip().upper()}"
    return {
        "campaign": {"id": c.id, "name": c.name, "intro": s.get("intro", ""), "color": s.get("color", ""), "closed_reason": cp.closed_reason(c)},
        "bot_name": bot.name,
        "message": text,
        "line_link": cp.line_message_link(bot, text),
        "webchat_url": s.get("webchat_url", ""),
        "invitee_prize": prize.name if prize else "",
    }
