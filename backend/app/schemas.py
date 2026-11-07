import os
from typing import Any

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator

from .models import AiConfig, Bot, Broadcast, Contact, Flow, KnowledgeItem, Message, Trigger
from .channels.meta import verify_token as meta_verify_token
from .config import AI_DEFAULT_MODEL, PUBLIC_BASE_URL


class BotIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class BotPatch(BaseModel):
    name: str | None = None
    line_channel_secret: str | None = None
    line_access_token: str | None = None
    welcome_flow_id: int | None = None
    fallback_flow_id: int | None = None
    line_basic_id: str | None = Field(default=None, max_length=50)
    meta_page_token: str | None = None
    meta_app_secret: str | None = Field(default=None, max_length=200)


class FlowIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    graph: dict[str, Any] | None = None


class TriggerIn(BaseModel):
    keywords: list[str]
    match: str = Field(default="exact", pattern="^(exact|contains)$")
    flow_id: int


class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ContactTagsIn(BaseModel):
    add: list[str] = []
    remove: list[str] = []


class ContactPatch(BaseModel):
    params: dict[str, Any] | None = None
    note: str | None = None


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class StatusIn(BaseModel):
    status: str = Field(pattern="^(bot|pending|open|closed)$")


class AudienceIn(BaseModel):
    conditions: list[dict[str, Any]] = []


class BroadcastIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    conditions: list[dict[str, Any]] = []
    text: str = Field(min_length=1, max_length=5000)
    image_url: str = ""
    scheduled_at: datetime | None = None  # future, timezone-aware; stored as UTC

    @field_validator("scheduled_at")
    @classmethod
    def _future_utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("scheduled_at must include a timezone")
        try:
            v = v.astimezone(timezone.utc)
        except (OverflowError, ValueError):
            raise ValueError("scheduled_at is out of range")
        if v <= datetime.now(timezone.utc):
            raise ValueError("scheduled_at must be in the future")
        return v


class WebchatSessionIn(BaseModel):
    visitor_id: str | None = None
    ref: str | None = Field(default=None, max_length=20)  # traffic link code from ?cl_ref=


class WebchatSendIn(BaseModel):
    visitor_id: str
    text: str = Field(default="", max_length=2000)
    payload: str = Field(default="", max_length=300)
    after: int = 0


def bot_out(bot: Bot) -> dict[str, Any]:
    return {
        "id": bot.id,
        "name": bot.name,
        "line_channel_secret_set": bool(bot.line_channel_secret),
        "line_access_token_set": bool(bot.line_access_token),
        "welcome_flow_id": bot.welcome_flow_id,
        "fallback_flow_id": bot.fallback_flow_id,
        "line_basic_id": bot.line_basic_id,
        "meta_page_token_set": bool(bot.meta_page_token),
        "meta_app_secret_set": bool(bot.meta_app_secret),
        "meta_verify_token": meta_verify_token(bot.id),
        "meta_webhook_url": f"{PUBLIC_BASE_URL}/webhook/meta/{bot.id}",
        "line_webhook_url": f"{PUBLIC_BASE_URL}/webhook/line/{bot.id}",
        "webchat_snippet": f'<script src="{PUBLIC_BASE_URL}/widget.js" data-bot-id="{bot.id}" defer></script>',
    }


def flow_out(flow: Flow, with_graph: bool = True) -> dict[str, Any]:
    out = {"id": flow.id, "bot_id": flow.bot_id, "name": flow.name, "updated_at": flow.updated_at.isoformat()}
    if with_graph:
        out["graph"] = flow.graph
    return out


def trigger_out(t: Trigger) -> dict[str, Any]:
    return {"id": t.id, "keywords": t.keywords, "match": t.match, "flow_id": t.flow_id}


def contact_out(c: Contact) -> dict[str, Any]:
    return {
        "id": c.id,
        "channel": c.channel,
        "external_id": c.external_id,
        "display_name": c.display_name or f"訪客 {c.id}",
        "params": c.params or {},
        "tags": [{"id": t.id, "name": t.name, "source": t.source} for t in c.tags],
        "inbox_status": c.inbox_status,
        "assignee_id": c.assignee_id,
        "note": c.note,
        "created_at": c.created_at.isoformat(),
        "last_seen_at": c.last_seen_at.isoformat(),
    }


def message_out(m: Message) -> dict[str, Any]:
    return {
        "id": m.id,
        "direction": m.direction,
        "sender": m.sender,
        "body": m.body,
        "agent_id": m.agent_id,
        "created_at": m.created_at.isoformat(),
    }


def broadcast_out(b: Broadcast) -> dict[str, Any]:
    return {
        "id": b.id,
        "name": b.name,
        "conditions": b.conditions,
        "message": b.message,
        "status": b.status,
        "sent_count": b.sent_count,
        "error": b.error,
        "created_at": b.created_at.isoformat(),
        "sent_at": b.sent_at.isoformat() if b.sent_at else None,
        "progress_at": b.progress_at.isoformat() if b.progress_at else None,
        **({"scheduled_at": b.scheduled_at.astimezone(timezone.utc).isoformat()} if b.scheduled_at else {}),
    }


class AiConfigPatch(BaseModel):
    enabled: bool | None = None
    api_key: str | None = None
    model: str | None = Field(default=None, max_length=100)
    persona: str | None = Field(default=None, max_length=4000)
    unknown_text: str | None = Field(default=None, max_length=1000)
    handoff_text: str | None = Field(default=None, max_length=1000)
    max_misses: int | None = Field(default=None, ge=0, le=10)
    auto_tag: bool | None = None
    tag_candidates: list[str] | None = None


class KnowledgeIn(BaseModel):
    kind: str = Field(pattern="^(faq|doc)$")
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1, max_length=200_000)
    verbatim: bool = False
    enabled: bool = True


class AiTurn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    text: str = Field(max_length=5000)


class AiTestIn(BaseModel):
    turns: list[AiTurn] = Field(min_length=1, max_length=40)
    instructions: str = Field(default="", max_length=4000)


def ai_config_out(cfg: AiConfig) -> dict[str, Any]:
    return {
        "enabled": cfg.enabled,
        "api_key_set": bool(cfg.api_key),
        "env_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "model": cfg.model,
        "default_model": AI_DEFAULT_MODEL,
        "persona": cfg.persona,
        "unknown_text": cfg.unknown_text,
        "handoff_text": cfg.handoff_text,
        "max_misses": cfg.max_misses,
        "auto_tag": cfg.auto_tag,
        "tag_candidates": cfg.tag_candidates or [],
    }


def knowledge_out(k: KnowledgeItem) -> dict[str, Any]:
    return {
        "id": k.id,
        "kind": k.kind,
        "title": k.title,
        "content": k.content,
        "verbatim": k.verbatim,
        "enabled": k.enabled,
        "updated_at": k.updated_at.isoformat(),
    }
