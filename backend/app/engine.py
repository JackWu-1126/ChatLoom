"""Flow engine: turns one inbound event into a list of channel-neutral outbound messages.

Flow graphs use the canvas shape: {"nodes": [{id, type, data}], "edges": [{source, sourceHandle, target}]}.
Outbound messages:
    {"type": "text", "text": str, "buttons": [{"label", "payload"} | {"label", "url"}]}
    {"type": "image", "url": str}
"""

import random
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai, assignment, campaigns, links
from .models import Bot, Campaign, Contact, Flow, Handoff, Trigger
from .tags import add_tags, remove_tags

MAX_STEPS = 50
BUTTON_PREFIX = "btn"

_VALIDATORS = {
    "number": re.compile(r"^-?\d+(\.\d+)?$"),
    "email": re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    "phone": re.compile(r"^\+?[\d\- ]{8,15}$"),
}


@dataclass
class Inbound:
    kind: str  # text | postback | follow
    text: str = ""
    payload: str = ""


def button_payload(flow_id: int, node_id: str, index: int) -> str:
    return f"{BUTTON_PREFIX}:{flow_id}:{node_id}:{index}"


def render(template: str, contact: Contact) -> str:
    def sub(m: re.Match[str]) -> str:
        key = m.group(1).strip()
        if key == "name":
            return contact.display_name or ""
        if key.startswith("param."):
            return str((contact.params or {}).get(key[6:], ""))
        return m.group(0)

    return re.sub(r"\{\{\s*([\w.]+)\s*\}\}", sub, template or "")


def find_trigger(db: Session, bot_id: int, text: str) -> Trigger | None:
    norm = text.strip().lower()
    if not norm:
        return None
    triggers = db.scalars(select(Trigger).where(Trigger.bot_id == bot_id).order_by(Trigger.id)).all()
    for match in ("exact", "contains"):
        for trig in triggers:
            if trig.match != match:
                continue
            for kw in trig.keywords or []:
                k = kw.strip().lower()
                if k and (norm == k if match == "exact" else k in norm):
                    return trig
    return None


class Engine:
    def __init__(self, db: Session, bot: Bot, contact: Contact):
        self.db = db
        self.bot = bot
        self.contact = contact
        self.out: list[dict[str, Any]] = []
        # Messages for other contacts (e.g. the inviter when a referral code is used); the caller pushes them.
        self.notices: list[tuple[Contact, str]] = []

    # ---- entry point -------------------------------------------------------

    def handle(self, ev: Inbound) -> list[dict[str, Any]]:
        if ev.kind == "text":
            link, rest = links.extract(self.db, self.bot, ev.text)
            if link is not None:  # arrived through a traffic link / QR: "…message #CODE"
                links.attribute(self.db, link, self.contact)
                if link.flow_id:
                    self.start_flow(link.flow_id)
                    return self.out
                if not rest:
                    return self.out
                ev = Inbound("text", text=rest)

        if ev.kind == "follow":
            if self.bot.welcome_flow_id:
                self.start_flow(self.bot.welcome_flow_id)
            return self.out

        if (self.contact.state or {}).get("await") == "survey" and self._handle_survey(ev):
            return self.out

        if ev.kind == "postback" and self._handle_button(ev.payload):
            return self.out

        if ev.kind == "text":
            if self._handle_awaited_input(ev.text):
                return self.out
            command = campaigns.chat_command(self.db, self.bot, self.contact, ev.text)
            if command is not None:
                replies, self.notices = command
                for text in replies:
                    self._text(text)
                return self.out
            trig = find_trigger(self.db, self.bot.id, ev.text)
            if trig:
                self.start_flow(trig.flow_id)
            elif self._handle_ai_node():
                pass
            elif ai.get_config(self.db, self.bot.id).enabled and self._ai_reply():
                pass
            elif self.bot.fallback_flow_id:
                self.start_flow(self.bot.fallback_flow_id)
        return self.out

    def start_flow(self, flow_id: int) -> None:
        flow = self.db.get(Flow, flow_id)
        if flow is None or flow.bot_id != self.bot.id:
            return
        self._set_state({})
        start = next((n for n in _nodes(flow) if n.get("type") == "start"), None)
        if start:
            self.run(flow, start["id"])

    # ---- inbound helpers ---------------------------------------------------

    def _handle_button(self, payload: str) -> bool:
        parts = payload.split(":")
        if len(parts) != 4 or parts[0] != BUTTON_PREFIX:
            return False
        try:
            flow_id, index = int(parts[1]), int(parts[3])
        except ValueError:
            return False
        flow = self.db.get(Flow, flow_id)
        if flow is None or flow.bot_id != self.bot.id:
            return False
        node = _node(flow, parts[2])
        buttons = (node or {}).get("data", {}).get("buttons", [])
        if not node or index >= len(buttons):
            return False
        button = buttons[index]
        add_tags(self.db, self.contact, button.get("add_tags", []))
        self._set_state({})
        self.run(flow, _next(flow, node["id"], f"btn-{index}"))
        return True

    def _handle_awaited_input(self, text: str) -> bool:
        state = self.contact.state or {}
        if state.get("await") != "input":
            return False
        flow = self.db.get(Flow, state.get("flow_id") or 0)
        node = _node(flow, state.get("node_id", "")) if flow else None
        if not flow or not node:
            self._set_state({})
            return False
        data = node.get("data", {})
        pattern = _VALIDATORS.get(data.get("validate", "any"))
        if pattern and not pattern.match(text.strip()):
            self._text(data.get("error_text") or "格式不正確，請再輸入一次。")
            return True
        if data.get("param"):
            self.contact.params = {**(self.contact.params or {}), data["param"]: text.strip()}
        self._set_state({})
        self.run(flow, _next(flow, node["id"]))
        return True

    def _start_survey(self, flow: Flow, node_id: str, campaign: Campaign) -> bool:
        """Ask the first question. False (after saying why) when the survey can't be taken now."""
        reason = campaigns.closed_reason(campaign)
        if not reason and campaign.settings.get("once") and campaigns.survey_done(self.db, campaign, self.contact):
            reason = "您已經填寫過這份問卷囉，謝謝！"
        if reason or not campaign.settings.get("questions"):
            self._text(reason)
            return False
        self._text(render(campaign.settings.get("intro", ""), self.contact))
        self._set_state({"await": "survey", "flow_id": flow.id, "node_id": node_id, "campaign_id": campaign.id, "q": 0, "answers": {}})
        self.out.append(campaigns.survey_question(campaign, 0))
        return True

    def _handle_survey(self, ev: Inbound) -> bool:
        state = self.contact.state
        campaign = self.db.get(Campaign, state.get("campaign_id") or 0)
        flow = self.db.get(Flow, state.get("flow_id") or 0)
        questions = (campaign.settings or {}).get("questions", []) if campaign else []
        q = state.get("q", 0)
        if not flow or q >= len(questions):
            self._set_state({})
            return False
        if ev.kind == "postback" and not ev.payload.startswith("svy:"):
            return False  # tapped a button from an older message: leave the survey

        question, option = questions[q], None
        if question.get("type") == "choice":
            options = question.get("options", [])
            parts = ev.payload.split(":")
            if len(parts) == 4 and parts[1] == str(campaign.id) and parts[2] == str(q) and parts[3].isdigit():
                option = options[int(parts[3])] if int(parts[3]) < len(options) else None
            else:
                option = next((o for o in options if o.get("label", "").strip() == ev.text.strip()), None)
            if option is None:
                self._text("請點選下方的選項回答。")
                self.out.append(campaigns.survey_question(campaign, q))
                return True
            value = option.get("label", "")
        else:
            value = ev.text.strip()
            pattern = _VALIDATORS.get(question.get("type", "text"))
            if not value or (pattern and not pattern.match(value)):
                self._text("格式不正確，請再輸入一次。")
                return True

        campaigns.apply_answer(self.db, self.contact, question, value, option)
        answers = {**state.get("answers", {}), question.get("id") or str(q): value}
        if q + 1 < len(questions):
            self._set_state({**state, "q": q + 1, "answers": answers})
            self.out.append(campaigns.survey_question(campaign, q + 1))
            return True

        reward = campaigns.survey_submit(self.db, campaign, self.contact, answers)
        self._set_state({})
        self._text(render(campaign.settings.get("thanks") or "感謝您的填寫！", self.contact))
        if reward:
            self._text(campaigns.reward_text(reward))
        self.run(flow, _next(flow, state.get("node_id", "")))
        return True

    def _handle_ai_node(self) -> bool:
        """The contact is inside an AI node: Claude answers until it hands off (keyword triggers still win)."""
        state = self.contact.state or {}
        if state.get("await") != "ai":
            return False
        flow = self.db.get(Flow, state.get("flow_id") or 0)
        node = _node(flow, state.get("node_id", "")) if flow else None
        if not flow or not node:
            self._set_state({})
            return False
        result = ai.respond(self.db, self.bot, self.contact, node.get("data", {}).get("instructions", ""))
        if result.outcome in ("handoff", "error"):
            target = _next(flow, node["id"], "handoff")
            if target:
                self._set_state({})
                self.run(flow, target)
            else:
                self._handoff(result.reply, "ai")
        else:
            self._text(result.reply)
        return True

    def _ai_reply(self) -> bool:
        """Bot-wide AI answer for text that matched no trigger. False on API errors so the fallback flow can run."""
        result = ai.respond(self.db, self.bot, self.contact)
        if result.outcome == "error" and self.bot.fallback_flow_id:
            return False
        if result.outcome in ("handoff", "error"):  # with no fallback flow, a human beats silence
            self._handoff(result.reply, "ai")
        else:
            self._text(result.reply)
        return True

    def _handoff(self, text: str, source: str = "flow") -> None:
        self._text(render(text, self.contact))
        open_handoff(self.db, self.contact, source)
        self._set_state({})

    # ---- graph execution ---------------------------------------------------

    def run(self, flow: Flow, node_id: str | None) -> None:
        steps = 0
        while node_id and steps < MAX_STEPS:
            steps += 1
            node = _node(flow, node_id)
            if node is None:
                return
            kind, data = node.get("type"), node.get("data", {})

            if kind == "start":
                node_id = _next(flow, node_id)

            elif kind == "message":
                if data.get("image_url"):
                    self.out.append({"type": "image", "url": data["image_url"]})
                buttons = [
                    {"label": b.get("label", ""), "url": b["url"]}
                    if b.get("url")
                    else {"label": b.get("label", ""), "payload": button_payload(flow.id, node_id, i)}
                    for i, b in enumerate(data.get("buttons", []))
                ]
                if data.get("text") or buttons:
                    self.out.append({"type": "text", "text": render(data.get("text", ""), self.contact), "buttons": buttons})
                # A message with reply buttons pauses the flow; the button payload resumes it.
                if any("payload" in b for b in buttons):
                    return
                node_id = _next(flow, node_id)

            elif kind == "input":
                self._text(render(data.get("prompt", ""), self.contact))
                self._set_state({"flow_id": flow.id, "node_id": node_id, "await": "input"})
                return

            elif kind == "tag":
                add_tags(self.db, self.contact, data.get("add", []))
                remove_tags(self.contact, data.get("remove", []))
                node_id = _next(flow, node_id)

            elif kind == "set_param":
                if data.get("key"):
                    value = render(data.get("value", ""), self.contact)
                    self.contact.params = {**(self.contact.params or {}), data["key"]: value}
                node_id = _next(flow, node_id)

            elif kind == "condition":
                handle = "else"
                for i, rule in enumerate(data.get("rules", [])):
                    if self._rule_matches(rule):
                        handle = f"rule-{i}"
                        break
                node_id = _next(flow, node_id, handle)

            elif kind == "random":
                branches = data.get("branches", [])
                weights = [max(float(b.get("weight", 1)), 0) for b in branches]
                if not branches or sum(weights) == 0:
                    return
                i = random.choices(range(len(branches)), weights=weights)[0]
                node_id = _next(flow, node_id, f"branch-{i}")

            elif kind == "handoff":
                self._handoff(data.get("text", ""))
                return

            elif kind == "campaign":
                campaign = self.db.get(Campaign, int(data.get("campaign_id") or 0))
                if campaign is None or campaign.bot_id != self.bot.id:
                    return
                if campaign.kind == "survey":
                    if self._start_survey(flow, node_id, campaign):
                        return  # resumes in _handle_survey and continues from "next" when finished
                else:
                    button = {"label": data.get("button_label") or "立即參加", "url": campaigns.campaign_url(campaign, self.contact)}
                    self.out.append({"type": "text", "text": render(data.get("text") or campaign.name, self.contact), "buttons": [button]})
                node_id = _next(flow, node_id)

            elif kind == "ai":
                # Claude answers the contact's next messages; the "handoff" exit runs when it gives up.
                if data.get("text"):
                    self._text(render(data["text"], self.contact))
                self._set_state({"flow_id": flow.id, "node_id": node_id, "await": "ai"})
                return

            elif kind == "goto_flow":
                target = self.db.get(Flow, int(data.get("flow_id") or 0))
                if target is None or target.bot_id != self.bot.id:
                    return
                flow = target
                start = next((n for n in _nodes(flow) if n.get("type") == "start"), None)
                node_id = start["id"] if start else None

            else:
                return

    def _rule_matches(self, rule: dict[str, Any]) -> bool:
        if rule.get("kind") == "tag":
            has = rule.get("tag", "").strip() in {t.name for t in self.contact.tags}
            return has if rule.get("op", "has") == "has" else not has
        if rule.get("kind") == "param":
            value = (self.contact.params or {}).get(rule.get("key", ""))
            op, expected = rule.get("op", "eq"), str(rule.get("value", ""))
            if op == "exists":
                return value not in (None, "")
            if op == "not_exists":
                return value in (None, "")
            if op == "eq":
                return str(value) == expected
            if op == "neq":
                return str(value) != expected
            if op == "contains":
                return value is not None and expected in str(value)
        return False

    def _text(self, text: str) -> None:
        if text:
            self.out.append({"type": "text", "text": text, "buttons": []})

    def _set_state(self, state: dict[str, Any]) -> None:
        self.contact.state = state


def _nodes(flow: Flow) -> list[dict[str, Any]]:
    return (flow.graph or {}).get("nodes", [])


def _node(flow: Flow, node_id: str) -> dict[str, Any] | None:
    return next((n for n in _nodes(flow) if n.get("id") == node_id), None)


def _next(flow: Flow, node_id: str, handle: str = "next") -> str | None:
    for e in (flow.graph or {}).get("edges", []):
        if e.get("source") == node_id and (e.get("sourceHandle") or "next") == handle:
            return e.get("target")
    return None


def open_handoff(db: Session, contact: Contact, source: str) -> None:
    """Put the chat in the human queue and log the request (for the customer-service report)."""
    if contact.inbox_status not in ("pending", "open"):
        db.add(Handoff(bot_id=contact.bot_id, contact_id=contact.id, source=source))
        contact.inbox_status = "pending"
        assignment.auto_assign(db, contact)
    contact.inbox_status = "pending"
