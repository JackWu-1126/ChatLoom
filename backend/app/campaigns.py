"""Marketing kits: draws, stamp cards, check-ins, serial-number redemption, referrals, surveys and prize delivery.

Campaign.settings by kind (all keys optional):
    common    intro, color
    survey    questions: [{id, title, type: text|choice|email|phone|number, options: [{label, tags}], param}],
              once (bool), thanks, prize_id
    wheel     plays_total, plays_per_day          (0 = no limit)
    scratch   same as wheel
    stamp     claim_keys: [{key, points, label}]  (chat「集點 KEY」, once per key per day)
    checkin   stamp_campaign_id, points_per_day, streak_days, streak_prize_id
    redeem    code_pool_id                        (each valid code wins the campaign's first prize)
    referral  max_invites, inviter_prize_id, invitee_prize_id, webchat_url
"""

import hashlib
import hmac
import random
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import PUBLIC_BASE_URL, SECRET_KEY, UTC_OFFSET_HOURS
from .models import Bot, Campaign, Code, CodePool, Contact, Entry, PointTxn, Prize, Reward, utcnow
from .tags import add_tags

KINDS = ("survey", "wheel", "scratch", "stamp", "checkin", "redeem", "referral")
KIND_LABEL = {
    "survey": "問卷表單",
    "wheel": "輪盤抽獎",
    "scratch": "刮刮樂",
    "stamp": "集點卡",
    "checkin": "每日簽到",
    "redeem": "序號兌換",
    "referral": "好友邀請",
}
MAX_REDEEM_FAILS_PER_DAY = 10

_LOCAL = timezone(timedelta(hours=UTC_OFFSET_HOURS))


class CampaignError(Exception):
    """A customer-facing reason the action can't be done (shown as-is)."""


# ---- links and identity ------------------------------------------------------


def _sign(text: str, length: int) -> str:
    return hmac.new(SECRET_KEY.encode(), text.encode(), hashlib.sha256).hexdigest()[:length]


def contact_token(contact_id: int) -> str:
    return f"{contact_id}.{_sign(f'contact:{contact_id}', 16)}"


def contact_from_token(db: Session, token: str) -> Contact | None:
    cid, _, sig = (token or "").partition(".")
    if not cid.isdigit() or not hmac.compare_digest(sig, _sign(f"contact:{cid}", 16)):
        return None
    return db.get(Contact, int(cid))


def campaign_url(campaign: Campaign, contact: Contact) -> str:
    return f"{PUBLIC_BASE_URL}/c/{campaign.id}?t={contact_token(contact.id)}"


def _base36(n: int) -> str:
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    out = ""
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if n == 0:
            return out


def invite_code(contact_id: int) -> str:
    """Short, unguessable code that encodes the inviter: base36 id + 3 signature characters."""
    head = _base36(contact_id)
    return head + _sign(f"invite:{head}", 3).upper()


def inviter_id(code: str) -> int | None:
    code = code.strip().upper()
    head, sig = code[:-3], code[-3:]
    if len(code) < 4 or not hmac.compare_digest(sig, _sign(f"invite:{head}", 3).upper()):
        return None
    return int(head, 36)


def line_message_link(bot: Bot, text: str) -> str:
    """Opens the LINE chat with `text` already typed, or "" when the bot's basic ID isn't set."""
    if not bot.line_basic_id:
        return ""
    return f"https://line.me/R/oaMessage/{quote(bot.line_basic_id.strip(), safe='')}/?{quote(text)}"


def new_claim_key() -> str:
    return secrets.token_hex(4).upper()


# ---- time and state ------------------------------------------------------------


def local_time(dt: datetime | None = None) -> datetime:
    dt = dt or utcnow()
    if dt.tzinfo is None:  # SQLite returns naive UTC datetimes
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_LOCAL)


def local_day(dt: datetime | None = None) -> date:
    return local_time(dt).date()


def day_start(day: date) -> datetime:
    """UTC instant at which local `day` begins, naive like the values SQLite stores."""
    return datetime(day.year, day.month, day.day, tzinfo=_LOCAL).astimezone(timezone.utc).replace(tzinfo=None)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt


def closed_reason(campaign: Campaign) -> str:
    now = utcnow()
    if not campaign.active:
        return "活動目前未開放"
    if campaign.starts_at and now < _aware(campaign.starts_at):
        return "活動尚未開始"
    if campaign.ends_at and now > _aware(campaign.ends_at):
        return "活動已結束"
    return ""


def ensure_open(campaign: Campaign) -> None:
    reason = closed_reason(campaign)
    if reason:
        raise CampaignError(reason)


def setting(campaign: Campaign, key: str, default: Any = None) -> Any:
    value = (campaign.settings or {}).get(key)
    return default if value in (None, "") else value


def _entries(db: Session, campaign: Campaign, contact: Contact, kind: str, since: datetime | None = None) -> int:
    q = select(func.count()).select_from(Entry).where(
        Entry.campaign_id == campaign.id, Entry.contact_id == contact.id, Entry.kind == kind
    )
    if since is not None:
        q = q.where(Entry.created_at >= since)
    return db.scalar(q) or 0


def _log(db: Session, campaign: Campaign, contact: Contact, **fields: Any) -> None:
    """Record a participation and start any journeys triggered by joining this campaign."""
    db.add(Entry(campaign_id=campaign.id, contact_id=contact.id, **fields))
    if fields.get("kind") != "redeem_fail":
        from .journeys import fire  # journeys imports this module

        fire(db, campaign.bot_id, contact, "campaign", campaign_id=campaign.id)


def balance(db: Session, campaign_id: int, contact_id: int) -> int:
    return db.scalar(
        select(func.coalesce(func.sum(PointTxn.delta), 0)).where(
            PointTxn.campaign_id == campaign_id, PointTxn.contact_id == contact_id
        )
    ) or 0


def add_points(db: Session, bot_id: int, campaign_id: int | None, contact: Contact, points: int, reason: str) -> Campaign | None:
    card = db.get(Campaign, campaign_id or 0)
    if card is None or card.bot_id != bot_id or card.kind != "stamp" or not points:
        return None
    db.add(PointTxn(campaign_id=card.id, contact_id=contact.id, delta=points, reason=reason[:100]))
    db.flush()
    return card


# ---- prizes ----------------------------------------------------------------------


def in_stock(db: Session, prize: Prize) -> bool:
    if prize.quantity is not None and prize.awarded >= prize.quantity:
        return False
    if prize.kind == "code":
        return _free_code(db, prize) is not None
    return True


def _free_code(db: Session, prize: Prize) -> Code | None:
    if not prize.code_pool_id:
        return None
    return db.scalar(select(Code).where(Code.pool_id == prize.code_pool_id, Code.used_at.is_(None)).order_by(Code.id).limit(1))


def award(db: Session, campaign: Campaign, contact: Contact, prize: Prize | None) -> Reward | None:
    """Give `prize` to the contact. Returns None for a "none" prize or when it ran out."""
    if prize is None or prize.kind == "none" or not in_stock(db, prize):
        return None
    code = ""
    if prize.kind == "code":
        row = _free_code(db, prize)
        row.contact_id, row.used_at = contact.id, utcnow()
        code = row.code
    elif prize.kind == "points":
        add_points(db, campaign.bot_id, prize.points_campaign_id, contact, prize.points, f"{campaign.name}：{prize.name}")
    prize.awarded += 1
    reward = Reward(
        bot_id=campaign.bot_id,
        contact_id=contact.id,
        campaign_id=campaign.id,
        prize_id=prize.id,
        name=prize.name,
        kind=prize.kind,
        code=code,
        message=prize.message,
    )
    db.add(reward)
    db.flush()
    return reward


def reward_text(reward: Reward) -> str:
    lines = [f"🎁 恭喜獲得「{reward.name}」"]
    if reward.code:
        lines.append(f"序號：{reward.code}")
    if reward.message:
        lines.append(reward.message)
    return "\n".join(lines)


def _prize(campaign: Campaign, prize_id: Any) -> Prize | None:
    return next((p for p in campaign.prizes if p.id == prize_id), None) if prize_id else None


# ---- actions ---------------------------------------------------------------------


def plays_left(db: Session, campaign: Campaign, contact: Contact) -> dict[str, int | None]:
    total, per_day = int(setting(campaign, "plays_total", 0)), int(setting(campaign, "plays_per_day", 1))
    out: dict[str, int | None] = {"total": None, "today": None}
    if total:
        out["total"] = max(0, total - _entries(db, campaign, contact, "play"))
    if per_day:
        out["today"] = max(0, per_day - _entries(db, campaign, contact, "play", day_start(local_day())))
    return out


def draw(db: Session, campaign: Campaign, contact: Contact) -> tuple[Prize | None, Reward | None]:
    """Wheel / scratch card. Prizes that ran out are skipped; "none" prizes are the losing slots."""
    ensure_open(campaign)
    left = plays_left(db, campaign, contact)
    if left["total"] == 0:
        raise CampaignError("您的抽獎次數已用完")
    if left["today"] == 0:
        raise CampaignError("今天的次數已用完，明天再來！")
    pool = [p for p in campaign.prizes if p.weight > 0 and (p.kind == "none" or in_stock(db, p))]
    prize = random.choices(pool, weights=[p.weight for p in pool])[0] if pool else None
    reward = award(db, campaign, contact, prize)
    _log(db, campaign, contact, kind="play", prize_id=prize.id if prize else None)
    return prize, reward


def checkin_streak(db: Session, campaign: Campaign, contact: Contact) -> tuple[int, bool, list[date]]:
    """(current streak, checked in today, days checked in during the last 7 days)."""
    since = day_start(local_day() - timedelta(days=60))
    stamps = db.scalars(
        select(Entry.created_at).where(
            Entry.campaign_id == campaign.id, Entry.contact_id == contact.id, Entry.kind == "checkin", Entry.created_at >= since
        )
    ).all()
    days = {local_day(t) for t in stamps}
    today = local_day()
    day = today if today in days else today - timedelta(days=1)
    streak = 0
    while day in days:
        streak += 1
        day -= timedelta(days=1)
    week = [today - timedelta(days=i) for i in range(6, -1, -1)]
    return streak, today in days, [d for d in week if d in days]


def checkin(db: Session, campaign: Campaign, contact: Contact) -> dict[str, Any]:
    ensure_open(campaign)
    streak, done_today, _ = checkin_streak(db, campaign, contact)
    if done_today:
        raise CampaignError("今天已經簽到過囉！")
    streak += 1
    points = int(setting(campaign, "points_per_day", 0))
    card = add_points(db, campaign.bot_id, setting(campaign, "stamp_campaign_id"), contact, points, campaign.name)
    reward = None
    every = int(setting(campaign, "streak_days", 0))
    if every and streak % every == 0:
        reward = award(db, campaign, contact, _prize(campaign, setting(campaign, "streak_prize_id")))
    _log(db, campaign, contact, kind="checkin", data={"streak": streak}, prize_id=reward.prize_id if reward else None)
    return {"streak": streak, "points": points if card else 0, "card": card.name if card else "", "reward": reward}


def exchange(db: Session, campaign: Campaign, contact: Contact, prize_id: int) -> Reward:
    """Stamp card: spend points on a prize."""
    ensure_open(campaign)
    prize = _prize(campaign, prize_id)
    if prize is None:
        raise CampaignError("找不到這個獎項")
    if balance(db, campaign.id, contact.id) < prize.cost:
        raise CampaignError("點數不足")
    if not in_stock(db, prize):
        raise CampaignError("這個獎項已經換完了")
    db.add(PointTxn(campaign_id=campaign.id, contact_id=contact.id, delta=-prize.cost, reason=f"兌換「{prize.name}」"))
    reward = award(db, campaign, contact, prize)
    _log(db, campaign, contact, kind="exchange", prize_id=prize.id)
    return reward


def claim_points(db: Session, campaign: Campaign, contact: Contact, key: str) -> int:
    """Stamp card: a shop QR / link sends「集點 KEY」; each key works once per contact per day."""
    ensure_open(campaign)
    claim = next((c for c in setting(campaign, "claim_keys", []) if c.get("key", "").upper() == key.upper()), None)
    if claim is None:
        raise CampaignError("集點代碼無效")
    used = db.scalars(
        select(Entry.data).where(
            Entry.campaign_id == campaign.id, Entry.contact_id == contact.id, Entry.kind == "claim",
            Entry.created_at >= day_start(local_day()),
        )
    ).all()
    if any((d or {}).get("key") == claim["key"] for d in used):
        raise CampaignError("今天已經用這個代碼集過點了")
    points = int(claim.get("points") or 1)
    db.add(PointTxn(campaign_id=campaign.id, contact_id=contact.id, delta=points, reason=claim.get("label") or "集點"))
    _log(db, campaign, contact, kind="claim", data={"key": claim["key"], "points": points})
    return points


def redeem(db: Session, campaign: Campaign, contact: Contact, text: str) -> Reward | None:
    """Serial-number redemption: a valid unused code from the campaign's pool wins its first prize."""
    ensure_open(campaign)
    fails = db.scalar(
        select(func.count()).select_from(Entry).where(
            Entry.campaign_id == campaign.id, Entry.contact_id == contact.id, Entry.kind == "redeem_fail",
            Entry.created_at >= day_start(local_day()),
        )
    )
    if fails >= MAX_REDEEM_FAILS_PER_DAY:
        raise CampaignError("今天輸入錯誤次數太多，請明天再試")
    value = text.strip()
    pool_id = setting(campaign, "code_pool_id", 0)
    pool = db.get(CodePool, pool_id) if isinstance(pool_id, int) and not isinstance(pool_id, bool) else None
    if pool is None or pool.bot_id != campaign.bot_id:  # never touch another shop's codes, whatever the settings say
        raise CampaignError("此活動的序號池設定有誤，請聯絡店家")
    code = db.scalar(
        select(Code).where(Code.pool_id == pool.id, func.upper(Code.code) == value.upper())
    )
    if code is None or code.used_at is not None:
        _log(db, campaign, contact, kind="redeem_fail", data={"code": value[:100]})
        db.commit()  # keep the failed attempt even though the caller reports an error
        raise CampaignError("序號無效或已被使用")
    code.contact_id, code.used_at = contact.id, utcnow()
    reward = award(db, campaign, contact, campaign.prizes[0] if campaign.prizes else None)
    _log(db, campaign, contact, kind="redeem", data={"code": code.code}, prize_id=reward.prize_id if reward else None)
    return reward


def invites_by(db: Session, campaign: Campaign, inviter: Contact) -> int:
    rows = db.scalars(select(Entry.data).where(Entry.campaign_id == campaign.id, Entry.kind == "invite")).all()
    return sum(1 for d in rows if (d or {}).get("inviter") == inviter.id)


def accept_invite(db: Session, campaign: Campaign, invitee: Contact, code: str) -> tuple[Contact, Reward | None, Reward | None]:
    """Returns (inviter, invitee's reward, inviter's reward)."""
    ensure_open(campaign)
    inviter = db.get(Contact, inviter_id(code) or 0)
    if inviter is None or inviter.bot_id != campaign.bot_id:
        raise CampaignError("邀請碼無效")
    if inviter.id == invitee.id:
        raise CampaignError("不能使用自己的邀請碼喔")
    if _entries(db, campaign, invitee, "invite"):
        raise CampaignError("您已經使用過邀請碼了")
    if campaign.starts_at and _aware(invitee.created_at) < _aware(campaign.starts_at):
        raise CampaignError("邀請碼限活動開始後加入的新朋友使用")
    limit = int(setting(campaign, "max_invites", 0))
    if limit and invites_by(db, campaign, inviter) >= limit:
        raise CampaignError("這個邀請碼的名額已經用完了")
    _log(db, campaign, invitee, kind="invite", data={"inviter": inviter.id})
    mine = award(db, campaign, invitee, _prize(campaign, setting(campaign, "invitee_prize_id")))
    theirs = award(db, campaign, inviter, _prize(campaign, setting(campaign, "inviter_prize_id")))
    return inviter, mine, theirs


# ---- chat commands -----------------------------------------------------------------

_COMMANDS = [
    (re.compile(r"^邀請碼\s*[:：]?\s*([0-9A-Za-z]{4,12})$"), "referral"),
    (re.compile(r"^集點\s*[:：]?\s*([0-9A-Za-z]{4,16})$"), "stamp"),
    (re.compile(r"^序號\s*[:：]?\s*(\S{3,100})$"), "redeem"),
]


def chat_command(db: Session, bot: Bot, contact: Contact, text: str) -> tuple[list[str], list[tuple[Contact, str]]] | None:
    """Handle「邀請碼 X」「集點 X」「序號 X」. Returns (replies, [(other contact, notice)]) or None if not a command."""
    for pattern, kind in _COMMANDS:
        m = pattern.match(text.strip())
        if not m:
            continue
        candidates = db.scalars(
            select(Campaign).where(Campaign.bot_id == bot.id, Campaign.kind == kind).order_by(Campaign.id.desc())
        ).all()
        if kind == "stamp":
            key = m.group(1).upper()
            candidates = [c for c in candidates if any(k.get("key", "").upper() == key for k in setting(c, "claim_keys", []))]
        campaign = next((c for c in candidates if not closed_reason(c)), candidates[0] if candidates else None)
        if campaign is None:
            return None
        try:
            if kind == "referral":
                inviter, mine, theirs = accept_invite(db, campaign, contact, m.group(1))
                replies = ["邀請碼使用成功，謝謝你加入！"] + ([reward_text(mine)] if mine else [])
                notices = [(inviter, f"你邀請的朋友已加入「{campaign.name}」！\n" + reward_text(theirs))] if theirs else []
                return replies, notices
            if kind == "stamp":
                points = claim_points(db, campaign, contact, m.group(1))
                return [f"集點成功！獲得 {points} 點，目前共 {balance(db, campaign.id, contact.id)} 點。"], []
            reward = redeem(db, campaign, contact, m.group(1))
            return ["序號兌換成功！"] + ([reward_text(reward)] if reward else []), []
        except CampaignError as exc:
            return [str(exc)], []
    return None


# ---- surveys -------------------------------------------------------------------------


def survey_payload(campaign_id: int, q: int, option: int) -> str:
    return f"svy:{campaign_id}:{q}:{option}"


def survey_question(campaign: Campaign, q: int) -> dict[str, Any]:
    question = setting(campaign, "questions", [])[q]
    buttons = []
    if question.get("type") == "choice":
        buttons = [{"label": o.get("label", ""), "payload": survey_payload(campaign.id, q, i)} for i, o in enumerate(question.get("options", []))]
    return {"type": "text", "text": question.get("title", ""), "buttons": buttons}


def survey_done(db: Session, campaign: Campaign, contact: Contact) -> bool:
    return _entries(db, campaign, contact, "survey") > 0


def survey_submit(db: Session, campaign: Campaign, contact: Contact, answers: dict[str, str]) -> Reward | None:
    reward = award(db, campaign, contact, _prize(campaign, setting(campaign, "prize_id")))
    _log(db, campaign, contact, kind="survey", data=answers, prize_id=reward.prize_id if reward else None)
    return reward


def apply_answer(db: Session, contact: Contact, question: dict[str, Any], value: str, option: dict[str, Any] | None) -> None:
    if question.get("param"):
        contact.params = {**(contact.params or {}), question["param"]: value}
    if option and option.get("tags"):
        add_tags(db, contact, option["tags"])
