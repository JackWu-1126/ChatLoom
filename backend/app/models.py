from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, TypeDecorator, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores naive UTC and always returns aware UTC, so isoformat() carries "+00:00" for the browser.

    SQLite drops the timezone, which made values read back from the database look like local time.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        return value.replace(tzinfo=timezone.utc) if value is not None else None


class Bot(Base):
    __tablename__ = "bots"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    line_channel_secret: Mapped[str] = mapped_column(String(200), default="")
    line_access_token: Mapped[str] = mapped_column(Text, default="")
    welcome_flow_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fallback_flow_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # LINE basic ID (e.g. "@abc1234"): lets QR codes and invite links open the chat with a message typed in.
    line_basic_id: Mapped[str] = mapped_column(String(50), default="", server_default="")
    # Meta (Messenger + Instagram Direct through the linked Facebook Page).
    meta_page_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    meta_app_secret: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Flow(Base):
    """A script: a graph of nodes and edges, stored in the same shape the canvas edits."""

    __tablename__ = "flows"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    graph: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class Trigger(Base):
    __tablename__ = "triggers"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    match: Mapped[str] = mapped_column(String(20), default="exact")  # exact | contains
    flow_id: Mapped[int] = mapped_column(ForeignKey("flows.id", ondelete="CASCADE"))


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("bot_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(20), default="rule")  # rule | ai | purchase


class ContactTag(Base):
    __tablename__ = "contact_tags"

    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[int] = mapped_column(ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("bot_id", "channel", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    channel: Mapped[str] = mapped_column(String(20))  # line | webchat
    external_id: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(100), default="")
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # Where the contact is waiting inside a flow: {"flow_id", "node_id", "await": "input"}.
    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # bot = the bot answers; pending = waiting for a human; open = a human is handling it; closed = done.
    inbox_status: Mapped[str] = mapped_column(String(20), default="bot")
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Set when a LINE user blocks the account; cleared when they add it again.
    unfollowed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # The dashboard user handling this chat (see app/assignment.py).
    assignee_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    tags: Mapped[list[Tag]] = relationship(secondary="contact_tags", lazy="selectin")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    direction: Mapped[str] = mapped_column(String(10))  # in | out
    sender: Mapped[str] = mapped_column(String(20))  # user | bot | agent | system
    body: Mapped[dict[str, Any]] = mapped_column(JSON)
    # Which dashboard user sent an agent reply (None for the system key and for non-agent messages).
    agent_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Broadcast(Base):
    __tablename__ = "broadcasts"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    conditions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    message: Mapped[dict[str, Any]] = mapped_column(JSON)
    # draft | scheduled | sending | sent | partial | failed | interrupted | missed | cancelled (meaning of each: app/broadcasts.py)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    # Last sign of life of a send: written when it starts and after every LINE batch / Messenger person. A "sending"
    # row whose progress_at is too old is marked "interrupted" by the scheduler.
    progress_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class AiConfig(Base):
    """AI customer-service settings, one row per bot (created on first read)."""

    __tablename__ = "ai_configs"

    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), primary_key=True)
    # Answer text that matched no keyword trigger (before the fallback flow). AI flow nodes work either way.
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    api_key: Mapped[str] = mapped_column(Text, default="")  # empty = ANTHROPIC_API_KEY from the environment
    model: Mapped[str] = mapped_column(String(100), default="")  # empty = config.AI_DEFAULT_MODEL
    persona: Mapped[str] = mapped_column(Text, default="")
    unknown_text: Mapped[str] = mapped_column(Text, default="")
    handoff_text: Mapped[str] = mapped_column(Text, default="")
    # Hand the chat to a human after this many unanswered questions in a row.
    max_misses: Mapped[int] = mapped_column(Integer, default=2)
    auto_tag: Mapped[bool] = mapped_column(Boolean, default=False)
    tag_candidates: Mapped[list[str]] = mapped_column(JSON, default=list)


class KnowledgeItem(Base):
    __tablename__ = "knowledge_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # faq | doc
    title: Mapped[str] = mapped_column(Text)  # FAQ question or document title
    content: Mapped[str] = mapped_column(Text)  # FAQ answer or document text
    # FAQ only: when the AI picks this item, send `content` word for word.
    verbatim: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class AiLog(Base):
    __tablename__ = "ai_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True, nullable=True)
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(String(20))  # answered | verbatim | unknown | handoff | error
    used_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


# ---- marketing kits ---------------------------------------------------------


class Campaign(Base):
    """A marketing kit. `kind` decides how `settings` is read (see app/campaigns.py)."""

    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # survey | wheel | scratch | stamp | checkin | redeem | referral
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)

    prizes: Mapped[list["Prize"]] = relationship(
        back_populates="campaign", lazy="selectin", order_by="Prize.id", cascade="all, delete-orphan"
    )


class Prize(Base):
    __tablename__ = "prizes"

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10), default="text")  # text | code | points | none
    message: Mapped[str] = mapped_column(Text, default="")  # how to use it, shown with the reward
    weight: Mapped[float] = mapped_column(default=1)  # draw games: relative chance
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = unlimited
    awarded: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[int] = mapped_column(Integer, default=0)  # stamp cards: points needed to exchange
    code_pool_id: Mapped[int | None] = mapped_column(ForeignKey("code_pools.id", ondelete="SET NULL"), nullable=True)
    points: Mapped[int] = mapped_column(Integer, default=0)  # kind=points: how many
    points_campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # kind=points: which stamp card

    campaign: Mapped[Campaign] = relationship(back_populates="prizes")


class CodePool(Base):
    """Serial numbers: handed out as prizes, or checked when a customer redeems one."""

    __tablename__ = "code_pools"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Code(Base):
    __tablename__ = "codes"
    __table_args__ = (UniqueConstraint("pool_id", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    pool_id: Mapped[int] = mapped_column(ForeignKey("code_pools.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(100))
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class Entry(Base):
    """One participation: a draw, survey submission, check-in, redemption, invite, stamp claim or exchange."""

    __tablename__ = "campaign_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # play | survey | checkin | redeem | invite | claim | exchange
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    prize_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class Reward(Base):
    """A prize a contact received. Name and code are copied so later prize edits don't rewrite history."""

    __tablename__ = "rewards"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    prize_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))
    code: Mapped[str] = mapped_column(String(100), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    redeemed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class PointTxn(Base):
    """Stamp-card points ledger; the balance is the sum of `delta`."""

    __tablename__ = "point_txns"

    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


# ---- journeys, traffic links and reporting ----------------------------------


class Journey(Base):
    """An automated sequence: trigger → conditions / waits / A-B splits / sends. Graph uses the canvas shape."""

    __tablename__ = "journeys"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    graph: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    allow_reentry: Mapped[bool] = mapped_column(Boolean, default=False)
    goal_tag: Mapped[str] = mapped_column(String(100), default="")  # conversion = contact gets this tag
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class JourneyRun(Base):
    """One contact going through a journey. The scheduler advances runs whose wake_at has passed."""

    __tablename__ = "journey_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    journey_id: Mapped[int] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)  # active | done | exited
    wake_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True, index=True)
    # {"waited": node_id being waited on, "variants": {node_id: branch}, "last_send": node_id}
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    converted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class JourneyEvent(Base):
    """Per-node activity used for node stats: enter | wait | send | fail | click | convert | done | exit."""

    __tablename__ = "journey_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    journey_id: Mapped[int] = mapped_column(ForeignKey("journeys.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("journey_runs.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(10))
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class TrackLink(Base):
    """Traffic link / QR: opens the chat and records where the contact came from."""

    __tablename__ = "track_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    channel: Mapped[str] = mapped_column(String(10), default="line")  # line | webchat
    message: Mapped[str] = mapped_column(String(200), default="")  # LINE: text typed in for the customer
    webchat_url: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    flow_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # script to run when they arrive
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class LinkHit(Base):
    __tablename__ = "link_hits"

    id: Mapped[int] = mapped_column(primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("track_links.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(10))  # open (link/QR opened) | join (contact attributed)
    new_contact: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)


class Handoff(Base):
    """A request for a human agent; used for the customer-service report."""

    __tablename__ = "handoffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(10))  # flow | ai | manual
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    first_reply_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    assignee_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    first_reply_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---- dashboard users ---------------------------------------------------------


class User(Base):
    """A dashboard account. role: admin (everything, manages users) | marketer | agent."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="agent")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # Agent availability for auto-assignment: the switch, plus optional shift hours
    # {"days": [0-6, Monday=0], "start": "09:00", "end": "18:00"} in local time.
    available: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    schedule: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    bots: Mapped[list["UserBot"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class UserBot(Base):
    """Which bots a marketer or agent may open (admins see every bot)."""

    __tablename__ = "user_bots"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), primary_key=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class AssignConfig(Base):
    """How chats that need a human are handed to agents, one row per bot (created on first read)."""

    __tablename__ = "assign_configs"

    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), primary_key=True)
    mode: Mapped[str] = mapped_column(String(20), default="manual")  # manual | round_robin | least_busy
    max_open: Mapped[int] = mapped_column(Integer, default=0)  # per agent; 0 = no limit
    only_on_duty: Mapped[bool] = mapped_column(Boolean, default=True)
    last_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # round robin position


class InboundEvent(Base):
    """A webhook event that was claimed for processing; the unique key makes a redelivery a no-op (see dedup.py)."""

    __tablename__ = "inbound_events"
    __table_args__ = (
        UniqueConstraint("bot_id", "channel", "event_key", name="uq_inbound_events_bot_channel_key"),
        Index("ix_inbound_events_claimed_at", "claimed_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    channel: Mapped[str] = mapped_column(String(16))  # line / messenger / instagram
    event_key: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))  # processing / done
    claimed_at: Mapped[datetime] = mapped_column(UTCDateTime())
