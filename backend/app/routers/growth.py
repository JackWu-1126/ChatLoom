"""Journeys, traffic links and analytics: admin API plus the public /l/{code} and /j/... redirects."""

from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .. import campaigns as cp
from .. import journeys as jr
from .. import links as lk
from ..audience import select_audience
from ..db import get_db
from ..models import (
    Bot, Contact, Flow, Handoff, Journey, JourneyEvent, JourneyRun, LinkHit, Message, TrackLink, utcnow,
)
from .admin import _bot, _get, require_admin

admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])
public = APIRouter()


# ---- journeys --------------------------------------------------------------------


class JourneyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    graph: dict[str, Any] | None = None


class JourneyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    graph: dict[str, Any] | None = None
    active: bool | None = None
    allow_reentry: bool | None = None
    goal_tag: str | None = Field(default=None, max_length=100)


class EnrollIn(BaseModel):
    conditions: list[dict[str, Any]] = []


def blank_graph() -> dict[str, Any]:
    return {"nodes": [{"id": "trigger", "type": "trigger", "position": {"x": 40, "y": 120}, "data": {"event": "follow"}}], "edges": []}


def journey_out(db: Session, j: Journey, full: bool = True) -> dict[str, Any]:
    trigger = jr.trigger_node(j)
    event = (trigger or {}).get("data", {}).get("event", "")
    out: dict[str, Any] = {
        "id": j.id, "bot_id": j.bot_id, "name": j.name, "active": j.active, "allow_reentry": j.allow_reentry,
        "goal_tag": j.goal_tag, "trigger": event, "trigger_label": jr.TRIGGER_LABEL.get(event, ""),
        "updated_at": j.updated_at.isoformat(),
    }
    runs = db.execute(
        select(JourneyRun.status, func.count(), func.count(JourneyRun.converted_at)).where(JourneyRun.journey_id == j.id).group_by(JourneyRun.status)
    ).all()
    out["runs"] = sum(n for _, n, _ in runs)
    out["active_runs"] = sum(n for s, n, _ in runs if s == "active")
    out["converted"] = sum(c for _, _, c in runs)
    if full:
        out["graph"] = j.graph
    return out


def _check_graph(graph: dict[str, Any]) -> None:
    triggers = [n for n in graph.get("nodes", []) if n.get("type") == "trigger"]
    if len(triggers) != 1:
        raise HTTPException(400, "旅程需要剛好一個觸發節點")


@admin.get("/bots/{bot_id}/journeys")
def list_journeys(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    rows = db.scalars(select(Journey).where(Journey.bot_id == bot_id).order_by(Journey.id.desc())).all()
    return [journey_out(db, j, full=False) for j in rows]


@admin.post("/bots/{bot_id}/journeys")
def create_journey(bot_id: int, body: JourneyIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    graph = body.graph or blank_graph()
    _check_graph(graph)
    j = Journey(bot_id=bot_id, name=body.name, graph=graph)
    db.add(j)
    db.commit()
    return journey_out(db, j)


@admin.get("/journeys/{journey_id}")
def get_journey(journey_id: int, db: Session = Depends(get_db)):
    return journey_out(db, _get(db, Journey, journey_id))


@admin.patch("/journeys/{journey_id}")
def patch_journey(journey_id: int, body: JourneyPatch, db: Session = Depends(get_db)):
    j = _get(db, Journey, journey_id)
    values = body.model_dump(exclude_unset=True)
    if "graph" in values:
        _check_graph(values["graph"] or {})
    for field, value in values.items():
        setattr(j, field, value.strip() if isinstance(value, str) else value)
    if body.active is False:
        # Pausing ends everyone's run; they won't get sends scheduled for later.
        for run in db.scalars(select(JourneyRun).where(JourneyRun.journey_id == j.id, JourneyRun.status == "active")).all():
            run.status, run.wake_at = "exited", None
    db.commit()
    return journey_out(db, j)


@admin.delete("/journeys/{journey_id}")
def delete_journey(journey_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Journey, journey_id))
    db.commit()
    return {"ok": True}


@admin.get("/journeys/{journey_id}/stats")
def journey_stats(journey_id: int, db: Session = Depends(get_db)):
    return jr.stats(db, _get(db, Journey, journey_id))


@admin.post("/journeys/{journey_id}/enroll")
def enroll_audience(journey_id: int, body: EnrollIn, db: Session = Depends(get_db)):
    """Add everyone matching the audience conditions (e.g. for a "manual" trigger)."""
    j = _get(db, Journey, journey_id)
    if not j.active:
        raise HTTPException(400, "請先啟用旅程")
    contacts, _ = select_audience(db, j.bot_id, body.conditions)
    added = sum(1 for c in contacts if jr.enroll(db, j, c))
    db.commit()
    return {"matched": len(contacts), "added": added}


@admin.post("/journeys/run-due")
def run_due_now(db: Session = Depends(get_db)):
    """Process due journey runs immediately instead of waiting for the next scheduler tick (handy for testing).

    Journeys ONLY. Scheduled broadcasts and the "interrupted" marking are not touched here: they run in the background
    scheduler, whose interval (CHATLOOM_SCHEDULER_INTERVAL seconds, 0 = off) controls journeys, scheduled broadcasts
    and interrupted-marking together."""
    return {"processed": jr.run_due(db)}


@public.get("/j/{run_id}/{node_id}/{index}", include_in_schema=False)
def journey_click(run_id: int, node_id: str, index: int, s: str = "", db: Session = Depends(get_db)):
    run = db.get(JourneyRun, run_id)
    if run is None or not jr.check_click(run_id, node_id, index, s):
        raise HTTPException(404, "連結無效")
    journey = db.get(Journey, run.journey_id)
    node = jr._node(journey, node_id) if journey else None
    buttons = (node or {}).get("data", {}).get("buttons", [])
    if index >= len(buttons) or not buttons[index].get("url"):
        raise HTTPException(404, "連結無效")
    db.add(JourneyEvent(journey_id=run.journey_id, run_id=run.id, node_id=node_id, kind="click", data={"button": index}))
    db.commit()
    return RedirectResponse(buttons[index]["url"], status_code=302)


# ---- traffic links ---------------------------------------------------------------


class LinkIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    channel: str = Field(default="line", pattern="^(line|webchat)$")
    message: str = Field(default="", max_length=150)
    webchat_url: str = Field(default="", max_length=1000)
    tags: list[str] = []
    params: dict[str, str] = {}
    flow_id: int | None = None


def link_out(db: Session, bot: Bot, link: TrackLink) -> dict[str, Any]:
    hits = db.execute(
        select(LinkHit.kind, func.count(), func.sum(case((LinkHit.new_contact, 1), else_=0))).where(LinkHit.link_id == link.id).group_by(LinkHit.kind)
    ).all()
    counts = {k: (n, int(new or 0)) for k, n, new in hits}
    return {
        "id": link.id, "code": link.code, "name": link.name, "channel": link.channel, "message": link.message,
        "webchat_url": link.webchat_url, "tags": link.tags or [], "params": link.params or {}, "flow_id": link.flow_id,
        "short_url": lk.short_url(link), "destination": lk.destination(bot, link),
        "line_text": lk.line_text(link) if link.channel == "line" else "",
        "opens": counts.get("open", (0, 0))[0], "joins": counts.get("join", (0, 0))[0], "new_contacts": counts.get("join", (0, 0))[1],
        "created_at": link.created_at.isoformat(),
    }


def _apply_link(db: Session, link: TrackLink, body: LinkIn) -> None:
    if body.flow_id:
        flow = db.get(Flow, body.flow_id)
        if flow is None or flow.bot_id != link.bot_id:
            raise HTTPException(400, "腳本不屬於這個機器人")
    if body.channel == "webchat" and not body.webchat_url.startswith(("http://", "https://")):
        raise HTTPException(400, "WebChat 連結需要填寫有嵌入聊天視窗的網站網址")
    link.name, link.channel, link.message, link.webchat_url = body.name, body.channel, body.message.strip(), body.webchat_url.strip()
    link.tags = [t.strip() for t in body.tags if t.strip()]
    link.params = {k.strip(): v for k, v in body.params.items() if k.strip()}
    link.flow_id = body.flow_id


@admin.get("/bots/{bot_id}/links")
def list_links(bot_id: int, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    return [link_out(db, bot, l) for l in db.scalars(select(TrackLink).where(TrackLink.bot_id == bot_id).order_by(TrackLink.id.desc())).all()]


@admin.post("/bots/{bot_id}/links")
def create_link(bot_id: int, body: LinkIn, db: Session = Depends(get_db)):
    bot = _bot(db, bot_id)
    link = TrackLink(bot_id=bot_id, code=lk.new_code(db), name=body.name)
    _apply_link(db, link, body)
    db.add(link)
    db.commit()
    return link_out(db, bot, link)


@admin.put("/links/{link_id}")
def update_link(link_id: int, body: LinkIn, db: Session = Depends(get_db)):
    link = _get(db, TrackLink, link_id)
    _apply_link(db, link, body)
    db.commit()
    return link_out(db, _bot(db, link.bot_id), link)


@admin.delete("/links/{link_id}")
def delete_link(link_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, TrackLink, link_id))
    db.commit()
    return {"ok": True}


@public.get("/l/{code}", include_in_schema=False)
def open_link(code: str, db: Session = Depends(get_db)):
    link = db.scalar(select(TrackLink).where(TrackLink.code == code.upper()))
    if link is None:
        raise HTTPException(404, "連結不存在")
    db.add(LinkHit(link_id=link.id, kind="open"))
    db.commit()
    target = lk.destination(db.get(Bot, link.bot_id), link)
    if not target:
        return HTMLResponse("<!doctype html><meta charset='utf-8'><p style='font-family:sans-serif;padding:24px'>這個連結尚未設定完成。</p>", status_code=503)
    return RedirectResponse(target, status_code=302)


# ---- analytics -------------------------------------------------------------------


def _since(days: int):
    return utcnow() - timedelta(days=max(1, min(days, 365)))


@admin.get("/bots/{bot_id}/analytics")
def analytics(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    """User metrics, daily activity and channel mix for the period."""
    _bot(db, bot_id)
    since = _since(days)
    contacts = db.scalars(select(Contact).where(Contact.bot_id == bot_id)).all()
    msgs = db.execute(
        select(Message.contact_id, Message.direction, Message.sender, Message.created_at).where(Message.bot_id == bot_id, Message.created_at >= since)
    ).all()

    daily: dict[str, dict[str, Any]] = defaultdict(lambda: {"new": 0, "active": set(), "inbound": 0, "outbound": 0})
    for c in contacts:
        if c.created_at >= since:
            daily[cp.local_day(c.created_at).isoformat()]["new"] += 1
    active: set[int] = set()
    for contact_id, direction, sender, created in msgs:
        day = daily[cp.local_day(created).isoformat()]
        if direction == "in" and sender == "user":
            day["inbound"] += 1
            day["active"].add(contact_id)
            active.add(contact_id)
        elif direction == "out":
            day["outbound"] += 1

    reachable = [c for c in contacts if c.unfollowed_at is None]
    sources = Counter((c.params or {}).get("source") or "未標記" for c in contacts if c.created_at >= since)
    return {
        "total": len(contacts),
        "reachable": len(reachable),
        "new": sum(1 for c in contacts if c.created_at >= since),
        "active": len(active),
        "blocked": sum(1 for c in contacts if c.unfollowed_at and c.unfollowed_at >= since),
        "engagement_rate": round(len(active) / len(reachable), 3) if reachable else 0,
        "by_channel": dict(Counter(c.channel for c in contacts)),
        "sources": [{"name": k, "count": n} for k, n in sources.most_common(10)],
        "daily": [
            {"date": d, "new": v["new"], "active": len(v["active"]), "inbound": v["inbound"], "outbound": v["outbound"]}
            for d, v in sorted(daily.items())
        ],
    }


@admin.get("/bots/{bot_id}/analytics/hotspots")
def hotspots(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    """Reply-button click rates per message node, and where people stop (shown buttons, clicked none)."""
    _bot(db, bot_id)
    since = _since(days)
    flows = {f.id: f for f in db.scalars(select(Flow).where(Flow.bot_id == bot_id)).all()}
    rows = db.execute(
        select(Message.contact_id, Message.direction, Message.body).where(Message.bot_id == bot_id, Message.created_at >= since).order_by(Message.id)
    ).all()

    shown: dict[tuple[int, str], int] = Counter()
    clicks: dict[tuple[int, str, int], int] = Counter()
    stuck: dict[tuple[int, str], int] = Counter()
    pending: dict[int, tuple[int, str]] = {}  # contact → last node with buttons not yet answered
    for contact_id, direction, body in rows:
        body = body or {}
        if direction == "out":
            keys = {tuple(b["payload"].split(":")[1:3]) for b in body.get("buttons", []) if str(b.get("payload", "")).startswith("btn:")}
            for flow_id, node_id in keys:
                key = (int(flow_id), node_id)
                shown[key] += 1
                if contact_id in pending and pending[contact_id] != key:
                    stuck[pending[contact_id]] += 1
                pending[contact_id] = key
        elif body.get("type") == "postback" and str(body.get("payload", "")).startswith("btn:"):
            parts = body["payload"].split(":")
            if len(parts) == 4 and parts[1].isdigit() and parts[3].isdigit():
                clicks[(int(parts[1]), parts[2], int(parts[3]))] += 1
                pending.pop(contact_id, None)
    for key in pending.values():
        stuck[key] += 1

    nodes = []
    for (flow_id, node_id), n in shown.items():
        flow = flows.get(flow_id)
        node = next((x for x in (flow.graph or {}).get("nodes", []) if x.get("id") == node_id), None) if flow else None
        if node is None:
            continue
        buttons = node.get("data", {}).get("buttons", [])
        per = [{"label": b.get("label", ""), "clicks": clicks.get((flow_id, node_id, i), 0)} for i, b in enumerate(buttons) if not b.get("url")]
        total = sum(b["clicks"] for b in per)
        nodes.append({
            "flow_id": flow_id, "flow_name": flow.name, "node_id": node_id, "text": node.get("data", {}).get("text", "")[:80],
            "shown": n, "clicks": total, "click_rate": round(min(total, n) / n, 3) if n else 0,
            "dropped": stuck.get((flow_id, node_id), 0), "buttons": per,
        })
    nodes.sort(key=lambda x: x["shown"], reverse=True)
    return {"nodes": nodes[:50]}


@admin.get("/bots/{bot_id}/analytics/service")
def service_report(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    """Customer-service report: handoff volume, response times, agent messages."""
    _bot(db, bot_id)
    since = _since(days)
    handoffs = db.scalars(select(Handoff).where(Handoff.bot_id == bot_id, Handoff.requested_at >= since)).all()
    waits = [(h.first_reply_at - h.requested_at).total_seconds() / 60 for h in handoffs if h.first_reply_at]
    agent_msgs = db.scalar(
        select(func.count()).select_from(Message).where(Message.bot_id == bot_id, Message.sender == "agent", Message.created_at >= since)
    )
    return {
        "handoffs": len(handoffs),
        "by_source": dict(Counter(h.source for h in handoffs)),
        "replied": len(waits),
        "unreplied": sum(1 for h in handoffs if not h.first_reply_at),
        "closed": sum(1 for h in handoffs if h.closed_at),
        "avg_first_reply_min": round(sum(waits) / len(waits), 1) if waits else None,
        "median_first_reply_min": round(median(waits), 1) if waits else None,
        "agent_messages": agent_msgs,
        "waiting_now": db.scalar(select(func.count()).select_from(Contact).where(Contact.bot_id == bot_id, Contact.inbox_status == "pending")),
    }
