"""Dashboard authentication and authorization.

Requests are made either with a user session (`Authorization: Bearer <token>` from /api/auth/login) or with the
system key (`X-Admin-Token`, CHATLOOM_ADMIN_TOKEN), which acts as an admin for scripts, tests and first-time setup.

Roles:
    admin     every bot and feature, manages users
    marketer  assigned bots; everything except users, creating/deleting bots and LINE channel credentials
    agent     assigned bots; read-only except the inbox actions in AGENT_WRITES
"""

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import ADMIN_TOKEN
from .models import (
    AuthSession, Bot, Broadcast, Campaign, CodePool, Contact, Flow, Journey, KnowledgeItem, Prize, Reward, Tag,
    TrackLink, Trigger, User, utcnow,
)

ROLES = ("admin", "marketer", "agent")
ROLE_LABEL = {"admin": "管理員", "marketer": "行銷", "agent": "客服"}
SESSION_DAYS = 30
MIN_PASSWORD = 8

# Route templates an agent may call with a non-GET method.
AGENT_WRITES = {
    ("POST", "/api/admin/contacts/{contact_id}/reply"),
    ("POST", "/api/admin/contacts/{contact_id}/status"),
    ("POST", "/api/admin/contacts/{contact_id}/tags"),
    ("PATCH", "/api/admin/contacts/{contact_id}"),
    ("POST", "/api/admin/bots/{bot_id}/tags"),
    ("POST", "/api/admin/rewards/{reward_id}/redeem"),
    ("POST", "/api/admin/rewards/{reward_id}/unredeem"),
    ("POST", "/api/admin/campaigns/{campaign_id}/points"),
    ("POST", "/api/admin/me/password"),
    ("PATCH", "/api/admin/me/availability"),
    ("POST", "/api/admin/contacts/{contact_id}/assign"),
}
# Route templates only admins may call (any method).
ADMIN_ONLY = {
    ("POST", "/api/admin/bots"),
    ("DELETE", "/api/admin/bots/{bot_id}"),
    ("POST", "/api/admin/journeys/run-due"),
}
ADMIN_ONLY_PREFIX = "/api/admin/users"

# Path parameter → model, used to find which bot a request touches.
_SCOPED = {
    "bot_id": Bot, "flow_id": Flow, "trigger_id": Trigger, "tag_id": Tag, "contact_id": Contact,
    "campaign_id": Campaign, "prize_id": Prize, "pool_id": CodePool, "reward_id": Reward, "item_id": KnowledgeItem,
    "journey_id": Journey, "link_id": TrackLink, "broadcast_id": Broadcast,
}


# ---- passwords and sessions ----------------------------------------------------


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(digest) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), digest)


def check_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise HTTPException(400, f"密碼至少 {MIN_PASSWORD} 個字元")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(AuthSession(user_id=user.id, token_hash=_token_hash(token), expires_at=utcnow() + timedelta(days=SESSION_DAYS)))
    user.last_login_at = utcnow()
    return token


def end_session(db: Session, token: str) -> None:
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
    if session:
        db.delete(session)


# Failed logins per email, to slow down password guessing: (count, first failure time).
_failures: dict[str, tuple[int, float]] = {}
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60


def login_allowed(email: str) -> bool:
    count, since = _failures.get(email, (0, 0.0))
    if time.monotonic() - since > FAILURE_WINDOW:
        _failures.pop(email, None)
        return True
    return count < MAX_FAILURES


def record_login(email: str, ok: bool) -> None:
    if ok:
        _failures.pop(email, None)
        return
    count, since = _failures.get(email, (0, time.monotonic()))
    _failures[email] = (count + 1, since)


# ---- who is calling ------------------------------------------------------------


@dataclass
class Principal:
    user: User | None  # None = system key
    role: str
    bot_ids: set[int] | None  # None = every bot

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def can_open(self, bot_id: int) -> bool:
        return self.bot_ids is None or bot_id in self.bot_ids


def principal(db: Session, admin_token: str, authorization: str) -> Principal | None:
    if admin_token and hmac.compare_digest(admin_token, ADMIN_TOKEN):
        return Principal(None, "admin", None)
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
    if session is None or session.expires_at < utcnow():
        return None
    user = db.get(User, session.user_id)
    if user is None or not user.active:
        return None
    bots = None if user.role == "admin" else {ub.bot_id for ub in user.bots}
    return Principal(user, user.role, bots)


def _bot_of(obj: Any) -> int | None:
    if isinstance(obj, Bot):
        return obj.id
    if isinstance(obj, Prize):
        return obj.campaign.bot_id
    return getattr(obj, "bot_id", None)


def authorize(db: Session, who: Principal, method: str, route: str, path_params: dict[str, Any]) -> None:
    """Raise 403 unless `who` may call this route on the bot it touches. Missing objects fall through to a 404."""
    if not who.is_admin:
        if route.startswith(ADMIN_ONLY_PREFIX) or (method, route) in ADMIN_ONLY:
            raise HTTPException(403, "需要管理員權限")
        if who.role == "agent" and method != "GET" and (method, route) not in AGENT_WRITES:
            raise HTTPException(403, "客服帳號沒有這個操作的權限")
    for name, model in _SCOPED.items():
        raw = path_params.get(name)
        if raw is None or not str(raw).isdigit():
            continue
        obj = db.get(model, int(raw))
        bot_id = _bot_of(obj) if obj is not None else None
        if bot_id is not None and not who.can_open(bot_id):
            raise HTTPException(403, "沒有這個機器人的權限")


def user_out(user: User) -> dict[str, Any]:
    return {
        "id": user.id, "email": user.email, "name": user.name, "role": user.role, "role_label": ROLE_LABEL[user.role],
        "active": user.active, "bot_ids": sorted(ub.bot_id for ub in user.bots),
        "created_at": user.created_at.isoformat(), "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }
