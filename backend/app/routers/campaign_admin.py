"""Admin API for marketing kits: campaigns, prizes, code pools, points, rewards, reports and CSV export."""

import copy
import csv
import io
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import campaigns as cp
from ..conversation import notify
from ..db import get_db
from ..models import Campaign, Code, CodePool, Contact, Entry, PointTxn, Prize, Reward, utcnow
from .admin import _bot, _get, require_admin

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])

ENTRY_LABEL = {
    "play": "抽獎", "survey": "填寫問卷", "checkin": "簽到", "redeem": "兌換序號", "redeem_fail": "序號錯誤",
    "invite": "使用邀請碼", "claim": "集點", "exchange": "點數兌換",
}

# A new campaign starts with sensible prizes so the page works right away.
STARTER_PRIZES: dict[str, list[dict[str, Any]]] = {
    "wheel": [
        {"name": "折價券 50 元", "kind": "text", "message": "結帳時出示此訊息即可折抵", "weight": 10, "quantity": 100},
        {"name": "免運券", "kind": "text", "message": "下次訂單免運費", "weight": 20, "quantity": 200},
        {"name": "銘謝惠顧", "kind": "none", "weight": 70},
    ],
    "stamp": [{"name": "飲品兌換券", "kind": "text", "message": "到店出示此訊息兌換一杯", "cost": 10}],
    "redeem": [{"name": "會員好禮", "kind": "text", "message": "感謝支持！"}],
}
STARTER_PRIZES["scratch"] = STARTER_PRIZES["wheel"]
STARTER_SETTINGS: dict[str, dict[str, Any]] = {
    "survey": {"once": True, "thanks": "感謝您的填寫！", "questions": [
        {"id": "q1", "title": "請問您的稱呼？", "type": "text", "param": "name"},
        {"id": "q2", "title": "最感興趣的商品類別？", "type": "choice", "options": [{"label": "保養", "tags": ["興趣-保養"]}, {"label": "彩妝", "tags": ["興趣-彩妝"]}]},
    ]},
    "wheel": {"plays_per_day": 1, "plays_total": 0},
    "scratch": {"plays_per_day": 1, "plays_total": 0},
    "stamp": {"claim_keys": []},
    "checkin": {"points_per_day": 1, "streak_days": 7},
    "redeem": {},
    "referral": {"max_invites": 10},
}


class CampaignIn(BaseModel):
    kind: str = Field(pattern="^(" + "|".join(cp.KINDS) + ")$")
    name: str = Field(min_length=1, max_length=100)


class CampaignPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    active: bool | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    settings: dict[str, Any] | None = None


class PrizeIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: str = Field(default="text", pattern="^(text|code|points|none)$")
    message: str = Field(default="", max_length=2000)
    weight: float = Field(default=1, ge=0)
    quantity: int | None = Field(default=None, ge=0)
    cost: int = Field(default=0, ge=0)
    code_pool_id: int | None = None
    points: int = Field(default=0, ge=0)
    points_campaign_id: int | None = None


class PoolIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CodesIn(BaseModel):
    codes: list[str] = Field(max_length=50_000)


class PointsIn(BaseModel):
    contact_id: int
    delta: int
    reason: str = Field(default="手動調整", max_length=100)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def prize_out(db: Session, p: Prize) -> dict[str, Any]:
    out = {k: getattr(p, k) for k in ("id", "name", "kind", "message", "weight", "quantity", "awarded", "cost", "code_pool_id", "points", "points_campaign_id")}
    if p.kind == "code" and p.code_pool_id:
        out["codes_left"] = db.scalar(select(func.count()).select_from(Code).where(Code.pool_id == p.code_pool_id, Code.used_at.is_(None)))
    return out


def campaign_out(db: Session, c: Campaign, full: bool = True) -> dict[str, Any]:
    bot = _bot(db, c.bot_id)
    out: dict[str, Any] = {
        "id": c.id, "bot_id": c.bot_id, "kind": c.kind, "kind_label": cp.KIND_LABEL[c.kind], "name": c.name,
        "active": c.active, "starts_at": _iso(c.starts_at), "ends_at": _iso(c.ends_at), "closed_reason": cp.closed_reason(c),
        "created_at": c.created_at.isoformat(),
        "participants": db.scalar(select(func.count(func.distinct(Entry.contact_id))).where(Entry.campaign_id == c.id)),
    }
    if full:
        out["settings"] = c.settings or {}
        out["prizes"] = [prize_out(db, p) for p in c.prizes]
        if c.kind == "stamp":
            out["claim_links"] = [
                {**k, "text": f"集點 {k.get('key', '')}", "line_link": cp.line_message_link(bot, f"集點 {k.get('key', '')}")}
                for k in (c.settings or {}).get("claim_keys", [])
            ]
    return out


# ---- campaigns -------------------------------------------------------------------


@router.get("/bots/{bot_id}/campaigns")
def list_campaigns(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    rows = db.scalars(select(Campaign).where(Campaign.bot_id == bot_id).order_by(Campaign.id.desc())).all()
    return [campaign_out(db, c, full=False) for c in rows]


@router.post("/bots/{bot_id}/campaigns")
def create_campaign(bot_id: int, body: CampaignIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    c = Campaign(bot_id=bot_id, kind=body.kind, name=body.name, settings=copy.deepcopy(STARTER_SETTINGS.get(body.kind, {})))
    c.prizes = [Prize(**p) for p in STARTER_PRIZES.get(body.kind, [])]
    db.add(c)
    db.commit()
    return campaign_out(db, c)


@router.get("/campaigns/{campaign_id}")
def get_campaign(campaign_id: int, db: Session = Depends(get_db)):
    return campaign_out(db, _get(db, Campaign, campaign_id))


@router.patch("/campaigns/{campaign_id}")
def patch_campaign(campaign_id: int, body: CampaignPatch, db: Session = Depends(get_db)):
    c = _get(db, Campaign, campaign_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if field == "settings":
            value = _clean_settings(db, c, value or {})
        setattr(c, field, value)
    db.commit()
    return campaign_out(db, c)


def _clean_settings(db: Session, c: Campaign, settings: dict[str, Any]) -> dict[str, Any]:
    if c.kind == "stamp":
        keys = []
        for k in settings.get("claim_keys", []):
            key = str(k.get("key") or cp.new_claim_key()).strip().upper()
            if not key.isalnum():
                raise HTTPException(400, "集點代碼只能用英文與數字")
            keys.append({"key": key, "points": max(1, int(k.get("points") or 1)), "label": str(k.get("label", ""))[:50]})
        settings["claim_keys"] = keys
    if c.kind == "redeem" and settings.get("code_pool_id") not in (None, "", 0):
        pool_id = settings["code_pool_id"]
        pool = db.get(CodePool, pool_id) if isinstance(pool_id, int) and not isinstance(pool_id, bool) else None
        if pool is None or pool.bot_id != c.bot_id:
            raise HTTPException(400, "序號池必須是這個機器人的序號池")
    if c.kind == "survey":
        for i, q in enumerate(settings.get("questions", [])):
            q["id"] = q.get("id") or f"q{i + 1}"
    return settings


@router.delete("/campaigns/{campaign_id}")
def delete_campaign(campaign_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Campaign, campaign_id))
    db.commit()
    return {"ok": True}


@router.post("/campaigns/{campaign_id}/reset")
def reset_campaign(campaign_id: int, db: Session = Depends(get_db)):
    """Clear participation records, points and issued rewards (codes already handed out stay used)."""
    c = _get(db, Campaign, campaign_id)
    for model in (Entry, PointTxn, Reward):
        for row in db.scalars(select(model).where(model.campaign_id == c.id)).all():
            db.delete(row)
    for p in c.prizes:
        p.awarded = 0
    db.commit()
    return campaign_out(db, c)


# ---- prizes ----------------------------------------------------------------------


def _check_prize(db: Session, c: Campaign, body: PrizeIn) -> None:
    if body.kind == "code":
        pool = db.get(CodePool, body.code_pool_id or 0)
        if pool is None or pool.bot_id != c.bot_id:
            raise HTTPException(400, "序號獎項需要選擇序號池")
    if body.kind == "points":
        card = db.get(Campaign, body.points_campaign_id or 0)
        if card is None or card.bot_id != c.bot_id or card.kind != "stamp" or body.points <= 0:
            raise HTTPException(400, "點數獎項需要選擇集點卡並填寫點數")


@router.post("/campaigns/{campaign_id}/prizes")
def create_prize(campaign_id: int, body: PrizeIn, db: Session = Depends(get_db)):
    c = _get(db, Campaign, campaign_id)
    _check_prize(db, c, body)
    prize = Prize(campaign_id=c.id, **body.model_dump())
    db.add(prize)
    db.commit()
    return prize_out(db, prize)


@router.put("/prizes/{prize_id}")
def update_prize(prize_id: int, body: PrizeIn, db: Session = Depends(get_db)):
    prize = _get(db, Prize, prize_id)
    _check_prize(db, prize.campaign, body)
    for field, value in body.model_dump().items():
        setattr(prize, field, value)
    db.commit()
    return prize_out(db, prize)


@router.delete("/prizes/{prize_id}")
def delete_prize(prize_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Prize, prize_id))
    db.commit()
    return {"ok": True}


# ---- code pools ------------------------------------------------------------------


def pool_out(db: Session, pool: CodePool) -> dict[str, Any]:
    total = db.scalar(select(func.count()).select_from(Code).where(Code.pool_id == pool.id))
    used = db.scalar(select(func.count()).select_from(Code).where(Code.pool_id == pool.id, Code.used_at.is_not(None)))
    return {"id": pool.id, "name": pool.name, "total": total, "used": used, "created_at": pool.created_at.isoformat()}


@router.get("/bots/{bot_id}/code-pools")
def list_pools(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    return [pool_out(db, p) for p in db.scalars(select(CodePool).where(CodePool.bot_id == bot_id).order_by(CodePool.id)).all()]


@router.post("/bots/{bot_id}/code-pools")
def create_pool(bot_id: int, body: PoolIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    pool = CodePool(bot_id=bot_id, name=body.name)
    db.add(pool)
    db.commit()
    return pool_out(db, pool)


@router.post("/code-pools/{pool_id}/codes")
def add_codes(pool_id: int, body: CodesIn, db: Session = Depends(get_db)):
    pool = _get(db, CodePool, pool_id)
    have = set(db.scalars(select(Code.code).where(Code.pool_id == pool.id)).all())
    added = 0
    for raw in body.codes:
        code = raw.strip()[:100]
        if code and code not in have:
            db.add(Code(pool_id=pool.id, code=code))
            have.add(code)
            added += 1
    db.commit()
    return {**pool_out(db, pool), "added": added}


@router.delete("/code-pools/{pool_id}")
def delete_pool(pool_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, CodePool, pool_id))
    db.commit()
    return {"ok": True}


# ---- points and rewards ----------------------------------------------------------


@router.post("/campaigns/{campaign_id}/points")
def grant_points(campaign_id: int, body: PointsIn, db: Session = Depends(get_db)):
    c = _get(db, Campaign, campaign_id)
    contact = _get(db, Contact, body.contact_id)
    if c.kind != "stamp" or contact.bot_id != c.bot_id:
        raise HTTPException(400, "只能為同一個機器人的集點卡發點")
    db.add(PointTxn(campaign_id=c.id, contact_id=contact.id, delta=body.delta, reason=body.reason))
    db.commit()
    total = cp.balance(db, c.id, contact.id)
    if body.delta > 0:
        notify(db, _bot(db, c.bot_id), contact, f"「{c.name}」獲得 {body.delta} 點，目前共 {total} 點。",
               [{"label": "查看集點卡", "url": cp.campaign_url(c, contact)}])
    return {"balance": total}


@router.get("/contacts/{contact_id}/campaigns")
def contact_campaigns(contact_id: int, db: Session = Depends(get_db)):
    """Point balances and rewards for one contact (contact detail panel)."""
    contact = _get(db, Contact, contact_id)
    cards = db.scalars(select(Campaign).where(Campaign.bot_id == contact.bot_id, Campaign.kind == "stamp")).all()
    rewards = db.scalars(select(Reward).where(Reward.contact_id == contact.id).order_by(Reward.id.desc()).limit(50)).all()
    return {
        "cards": [{"id": c.id, "name": c.name, "balance": cp.balance(db, c.id, contact.id)} for c in cards],
        "rewards": [reward_out(r) for r in rewards],
    }


def reward_out(r: Reward, contact: Contact | None = None) -> dict[str, Any]:
    out = {
        "id": r.id, "campaign_id": r.campaign_id, "contact_id": r.contact_id, "name": r.name, "kind": r.kind,
        "code": r.code, "created_at": r.created_at.isoformat(), "redeemed_at": _iso(r.redeemed_at),
    }
    if contact is not None:
        out["contact_name"] = contact.display_name or f"訪客 {contact.id}"
    return out


@router.get("/campaigns/{campaign_id}/rewards")
def campaign_rewards(campaign_id: int, db: Session = Depends(get_db)):
    c = _get(db, Campaign, campaign_id)
    rows = db.execute(
        select(Reward, Contact).join(Contact, Contact.id == Reward.contact_id).where(Reward.campaign_id == c.id).order_by(Reward.id.desc()).limit(500)
    ).all()
    return [reward_out(r, contact) for r, contact in rows]


@router.post("/rewards/{reward_id}/redeem")
def mark_redeemed(reward_id: int, db: Session = Depends(get_db)):
    """Staff marks a prize as used (核銷). One way only: an already used prize keeps its time (use /unredeem to undo)."""
    r = _get(db, Reward, reward_id)
    if r.redeemed_at is None:
        r.redeemed_at = utcnow()
        db.commit()
    return reward_out(r)


@router.post("/rewards/{reward_id}/unredeem")
def unmark_redeemed(reward_id: int, db: Session = Depends(get_db)):
    """Undo a 核銷."""
    r = _get(db, Reward, reward_id)
    if r.redeemed_at is not None:
        r.redeemed_at = None
        db.commit()
    return reward_out(r)


# ---- reports -----------------------------------------------------------------------


@router.get("/campaigns/{campaign_id}/report")
def campaign_report(campaign_id: int, db: Session = Depends(get_db)):
    c = _get(db, Campaign, campaign_id)
    entries = db.scalars(select(Entry).where(Entry.campaign_id == c.id).order_by(Entry.id)).all()
    daily: dict[str, dict[str, Any]] = defaultdict(lambda: {"entries": 0, "contacts": set()})
    for e in entries:
        day = daily[cp.local_day(e.created_at).isoformat()]
        day["entries"] += 1
        day["contacts"].add(e.contact_id)

    report: dict[str, Any] = {
        "entries": len(entries),
        "participants": len({e.contact_id for e in entries}),
        "by_kind": [{"kind": k, "label": ENTRY_LABEL.get(k, k), "count": n} for k, n in Counter(e.kind for e in entries).most_common()],
        "daily": [{"date": d, "entries": v["entries"], "participants": len(v["contacts"])} for d, v in sorted(daily.items())],
        "prizes": [prize_out(db, p) for p in c.prizes],
        "rewards": db.scalar(select(func.count()).select_from(Reward).where(Reward.campaign_id == c.id)),
        "redeemed": db.scalar(select(func.count()).select_from(Reward).where(Reward.campaign_id == c.id, Reward.redeemed_at.is_not(None))),
    }
    if c.kind == "survey":
        questions = (c.settings or {}).get("questions", [])
        answers = [e.data or {} for e in entries if e.kind == "survey"]
        report["questions"] = [
            {
                "id": q.get("id"), "title": q.get("title"), "type": q.get("type"),
                "answered": sum(1 for a in answers if a.get(q.get("id"))),
                "options": [
                    {"label": o.get("label"), "count": sum(1 for a in answers if a.get(q.get("id")) == o.get("label"))}
                    for o in q.get("options", [])
                ] if q.get("type") == "choice" else [],
            }
            for q in questions
        ]
    if c.kind == "stamp":
        txns = db.scalars(select(PointTxn).where(PointTxn.campaign_id == c.id)).all()
        report["points"] = {
            "issued": sum(t.delta for t in txns if t.delta > 0),
            "spent": -sum(t.delta for t in txns if t.delta < 0),
            "holders": len({t.contact_id for t in txns}),
        }
    if c.kind == "referral":
        top = Counter((e.data or {}).get("inviter") for e in entries if e.kind == "invite")
        names = {x.id: x.display_name or f"訪客 {x.id}" for x in db.scalars(select(Contact).where(Contact.id.in_([i for i in top if i]))).all()} if top else {}
        report["top_inviters"] = [{"contact_id": i, "name": names.get(i, f"#{i}"), "count": n} for i, n in top.most_common(10) if i]
    return report


@router.get("/campaigns/{campaign_id}/export.csv")
def export_csv(campaign_id: int, db: Session = Depends(get_db)):
    """Participation list for Excel (UTF-8 with BOM)."""
    c = _get(db, Campaign, campaign_id)
    rows = db.execute(
        select(Entry, Contact).join(Contact, Contact.id == Entry.contact_id).where(Entry.campaign_id == c.id).order_by(Entry.id)
    ).all()
    prizes = {p.id: p.name for p in c.prizes}
    questions = (c.settings or {}).get("questions", []) if c.kind == "survey" else []

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["時間", "用戶名稱", "渠道", "用戶 ID", "動作", "獎項", *[q.get("title", "") for q in questions], "其他資料"])
    for e, contact in rows:
        data = dict(e.data or {})
        answers = [data.pop(q.get("id"), "") for q in questions]
        extra = "; ".join(f"{k}={v}" for k, v in data.items())
        writer.writerow([
            cp.local_time(e.created_at).strftime("%Y-%m-%d %H:%M"),
            contact.display_name or f"訪客 {contact.id}", contact.channel, contact.external_id,
            ENTRY_LABEL.get(e.kind, e.kind), prizes.get(e.prize_id, ""), *answers, extra,
        ])
    filename = f"campaign-{c.id}.csv"
    return Response(
        "﻿" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
