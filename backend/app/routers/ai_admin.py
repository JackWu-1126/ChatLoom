"""Admin API for the AI agent: settings, knowledge base, test panel and analytics."""

from collections import Counter
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ai
from .. import schemas as s
from ..db import get_db
from ..models import AiLog, KnowledgeItem, utcnow
from .admin import _bot, _get, require_admin

router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])

INSIGHT_QUESTIONS = 200


# ---- settings --------------------------------------------------------------


@router.get("/bots/{bot_id}/ai/config")
def get_ai_config(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    cfg = ai.get_config(db, bot_id)
    db.commit()
    return s.ai_config_out(cfg)


@router.patch("/bots/{bot_id}/ai/config")
def patch_ai_config(bot_id: int, body: s.AiConfigPatch, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    cfg = ai.get_config(db, bot_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if field == "tag_candidates":
            value = list(dict.fromkeys(t.strip() for t in value or [] if t.strip()))
        elif isinstance(value, str):
            value = value.strip()
        setattr(cfg, field, value)
    db.commit()
    return s.ai_config_out(cfg)


# ---- knowledge base --------------------------------------------------------


@router.get("/bots/{bot_id}/knowledge")
def list_knowledge(bot_id: int, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    items = db.scalars(select(KnowledgeItem).where(KnowledgeItem.bot_id == bot_id).order_by(KnowledgeItem.id)).all()
    return [s.knowledge_out(k) for k in items]


@router.post("/bots/{bot_id}/knowledge")
def create_knowledge(bot_id: int, body: s.KnowledgeIn, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    item = KnowledgeItem(bot_id=bot_id, **body.model_dump())
    db.add(item)
    db.commit()
    return s.knowledge_out(item)


class FaqImportIn(BaseModel):
    rows: list[tuple[str, str]] = Field(min_length=1, max_length=2000)


@router.post("/bots/{bot_id}/knowledge/import")
def import_faq(bot_id: int, body: FaqImportIn, db: Session = Depends(get_db)):
    """Bulk-add FAQ rows (question, answer), e.g. pasted from a spreadsheet."""
    _bot(db, bot_id)
    added = 0
    for question, answer in body.rows:
        if question.strip() and answer.strip():
            db.add(KnowledgeItem(bot_id=bot_id, kind="faq", title=question.strip()[:500], content=answer.strip()))
            added += 1
    db.commit()
    return {"added": added}


@router.put("/knowledge/{item_id}")
def update_knowledge(item_id: int, body: s.KnowledgeIn, db: Session = Depends(get_db)):
    item = _get(db, KnowledgeItem, item_id)
    for field, value in body.model_dump().items():
        setattr(item, field, value)
    db.commit()
    return s.knowledge_out(item)


@router.delete("/knowledge/{item_id}")
def delete_knowledge(item_id: int, db: Session = Depends(get_db)):
    db.delete(_get(db, KnowledgeItem, item_id))
    db.commit()
    return {"ok": True}


# ---- test panel ------------------------------------------------------------


@router.post("/bots/{bot_id}/ai/test")
def test_ai(bot_id: int, body: s.AiTestIn, db: Session = Depends(get_db)):
    """Ask the agent without a real contact: nothing is logged, tagged or handed off."""
    bot = _bot(db, bot_id)
    cfg = ai.get_config(db, bot_id)
    db.commit()
    return asdict(ai.answer(db, bot, cfg, [t.model_dump() for t in body.turns], body.instructions))


# ---- analytics -------------------------------------------------------------


def _logs(db: Session, bot_id: int, days: int) -> list[AiLog]:
    since = utcnow() - timedelta(days=days)
    return list(
        db.scalars(select(AiLog).where(AiLog.bot_id == bot_id, AiLog.created_at >= since).order_by(AiLog.id.desc())).all()
    )


@router.get("/bots/{bot_id}/ai/stats")
def ai_stats(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    _bot(db, bot_id)
    logs = _logs(db, bot_id, max(1, min(days, 365)))
    outcomes = Counter(log.outcome for log in logs)
    total = len(logs)

    daily: dict[str, Counter[str]] = {}
    for log in logs:
        daily.setdefault(log.created_at.date().isoformat(), Counter())[log.outcome] += 1

    used = Counter(i for log in logs for i in log.used_ids or [])
    titles = {
        k.id: (k.title, k.kind)
        for k in db.scalars(select(KnowledgeItem).where(KnowledgeItem.id.in_(list(used)))).all()
    } if used else {}

    return {
        "total": total,
        "outcomes": {k: outcomes.get(k, 0) for k in ("answered", "verbatim", "unknown", "handoff", "error")},
        "resolved_rate": round((outcomes["answered"] + outcomes["verbatim"]) / total, 3) if total else 0,
        "handoff_rate": round(outcomes["handoff"] / total, 3) if total else 0,
        "tokens": {"input": sum(l.input_tokens for l in logs), "output": sum(l.output_tokens for l in logs)},
        "daily": [
            {"date": d, "total": sum(c.values()), "resolved": c["answered"] + c["verbatim"], "unknown": c["unknown"], "handoff": c["handoff"] + c["error"]}
            for d, c in sorted(daily.items())
        ],
        "unanswered": [
            {"id": l.id, "contact_id": l.contact_id, "question": l.question, "outcome": l.outcome, "error": l.error, "created_at": l.created_at.isoformat()}
            for l in logs
            if l.outcome in ("unknown", "handoff", "error")
        ][:50],
        "top_items": [
            {"id": i, "title": titles[i][0], "kind": titles[i][1], "count": n} for i, n in used.most_common(10) if i in titles
        ],
        "top_tags": [{"name": t, "count": n} for t, n in Counter(t for l in logs for t in l.tags or []).most_common(10)],
    }


INSIGHT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "count": {"type": "integer"},
                    "examples": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["name", "count", "examples"],
                "additionalProperties": False,
            },
        },
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"question": {"type": "string"}, "suggestion": {"type": "string"}},
                "required": ["question", "suggestion"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "themes", "gaps"],
    "additionalProperties": False,
}


@router.post("/bots/{bot_id}/ai/insights")
def ai_insights(bot_id: int, days: int = 30, db: Session = Depends(get_db)):
    """Have Claude group recent customer questions into themes and point out gaps in the knowledge base."""
    bot = _bot(db, bot_id)
    cfg = ai.get_config(db, bot_id)
    db.commit()
    logs = _logs(db, bot_id, max(1, min(days, 365)))[:INSIGHT_QUESTIONS]
    if not logs:
        raise HTTPException(400, "這段期間還沒有 AI 對話紀錄")
    lines = "\n".join(f"- [{l.outcome}] {l.question.replace(chr(10), ' ')[:300]}" for l in logs)
    system = (
        f"你是「{bot.name}」的客服資料分析師。以下是顧客最近問 AI 客服的問題，括號內是結果："
        "answered/verbatim＝已回答，unknown＝知識庫沒資料，handoff＝轉真人，error＝系統錯誤。\n"
        "請用繁體中文：summary 用兩三句話總結顧客最關心什麼；themes 列出最多 8 個主題（count 為大約題數，examples 放 2-3 個原句）；"
        "gaps 列出最多 8 個知識庫應該補上的問題，suggestion 說明要補什麼資料。"
    )
    messages = [{"role": "user", "content": f"<questions>\n{lines}\n</questions>"}]
    try:
        data, _, _ = ai.call_claude(cfg, system, messages, INSIGHT_SCHEMA, max_tokens=8000)
    except ai.AiError as exc:
        raise HTTPException(502, str(exc))
    return {**data, "question_count": len(logs)}
