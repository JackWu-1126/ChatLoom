"""Login, first-time setup, own account, and user management (admins)."""

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth
from ..config import ADMIN_TOKEN
from ..db import get_db
from ..models import AuthSession, Bot, User, UserBot
from .admin import caller, require_admin

public = APIRouter(prefix="/api/auth")
admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class SetupIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(max_length=200)


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


class UserIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(max_length=200)
    role: str = Field(pattern="^(admin|marketer|agent)$")
    bot_ids: list[int] = []


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    role: str | None = Field(default=None, pattern="^(admin|marketer|agent)$")
    active: bool | None = None
    bot_ids: list[int] | None = None
    password: str | None = Field(default=None, max_length=200)


def _email(raw: str) -> str:
    email = raw.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(400, "Email 格式不正確")
    return email


def _set_bots(db: Session, user: User, bot_ids: list[int]) -> None:
    valid = set(db.scalars(select(Bot.id).where(Bot.id.in_(bot_ids))).all()) if bot_ids else set()
    user.bots = [UserBot(user_id=user.id, bot_id=b) for b in sorted(valid)]


def _active_admins(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active.is_(True))) or 0


# ---- public ------------------------------------------------------------------------


@public.get("/status")
def status(db: Session = Depends(get_db)):
    """Lets the login page know whether first-time setup is still needed."""
    return {"has_users": db.scalar(select(func.count()).select_from(User)) > 0}


@public.post("/setup")
def setup(body: SetupIn, x_admin_token: str = Header(default=""), db: Session = Depends(get_db)):
    """Create the first admin. Needs the system key, so a stranger can't claim a fresh install."""
    if not hmac.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(401, "管理金鑰錯誤")
    if db.scalar(select(func.count()).select_from(User)):
        raise HTTPException(400, "已經設定過了，請直接登入")
    auth.check_password_strength(body.password)
    user = User(name=body.name.strip(), email=_email(body.email), password_hash=auth.hash_password(body.password), role="admin")
    db.add(user)
    db.flush()
    token = auth.create_session(db, user)
    db.commit()
    return {"token": token, "user": auth.user_out(user)}


@public.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if not auth.login_allowed(email):
        raise HTTPException(429, "嘗試次數過多，請 15 分鐘後再試")
    user = db.scalar(select(User).where(User.email == email))
    ok = user is not None and user.active and auth.verify_password(body.password, user.password_hash)
    auth.record_login(email, ok)
    if not ok:
        raise HTTPException(401, "Email 或密碼錯誤")
    token = auth.create_session(db, user)
    db.commit()
    return {"token": token, "user": auth.user_out(user)}


@public.post("/logout")
def logout(authorization: str = Header(default=""), db: Session = Depends(get_db)):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        auth.end_session(db, token)
        db.commit()
    return {"ok": True}


# ---- signed in ---------------------------------------------------------------------


@admin.get("/me")
def me(request: Request):
    who = caller(request)
    return {
        "user": auth.user_out(who.user) if who.user else None,
        "role": who.role,
        "role_label": auth.ROLE_LABEL[who.role] if who.user else "系統金鑰",
    }


@admin.post("/me/password")
def change_password(body: PasswordIn, request: Request, db: Session = Depends(get_db)):
    user = caller(request).user
    if user is None:
        raise HTTPException(400, "系統金鑰沒有密碼可以修改")
    user = db.get(User, user.id)
    if not auth.verify_password(body.current, user.password_hash):
        raise HTTPException(400, "目前密碼不正確")
    auth.check_password_strength(body.new)
    user.password_hash = auth.hash_password(body.new)
    db.commit()
    return {"ok": True}


# ---- user management (admins; enforced by auth.ADMIN_ONLY_PREFIX) --------------------


@admin.get("/users")
def list_users(db: Session = Depends(get_db)):
    return [auth.user_out(u) for u in db.scalars(select(User).order_by(User.id)).all()]


@admin.post("/users")
def create_user(body: UserIn, db: Session = Depends(get_db)):
    email = _email(body.email)
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(400, "這個 Email 已經有帳號")
    auth.check_password_strength(body.password)
    user = User(name=body.name.strip(), email=email, password_hash=auth.hash_password(body.password), role=body.role)
    db.add(user)
    db.flush()
    _set_bots(db, user, body.bot_ids)
    db.commit()
    return auth.user_out(user)


@admin.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, request: Request, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    me_ = caller(request).user
    demoting = (body.role is not None and body.role != "admin") or body.active is False
    if user.role == "admin" and user.active and demoting and _active_admins(db) <= 1:
        raise HTTPException(400, "至少要保留一位啟用中的管理員")
    if me_ is not None and me_.id == user.id and body.active is False:
        raise HTTPException(400, "不能停用自己的帳號")
    if body.name is not None:
        user.name = body.name.strip()
    if body.role is not None:
        user.role = body.role
    if body.active is not None:
        user.active = body.active
    if body.bot_ids is not None:
        _set_bots(db, user, body.bot_ids)
    if body.password:
        auth.check_password_strength(body.password)
        user.password_hash = auth.hash_password(body.password)
    if body.active is False or body.password:
        # Sign them out everywhere: a disabled account or reset password must not keep old sessions.
        for s in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id)).all():
            db.delete(s)
    db.commit()
    return auth.user_out(user)


@admin.delete("/users/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "user not found")
    me_ = caller(request).user
    if me_ is not None and me_.id == user.id:
        raise HTTPException(400, "不能刪除自己的帳號")
    if user.role == "admin" and user.active and _active_admins(db) <= 1:
        raise HTTPException(400, "至少要保留一位啟用中的管理員")
    db.delete(user)
    db.commit()
    return {"ok": True}
