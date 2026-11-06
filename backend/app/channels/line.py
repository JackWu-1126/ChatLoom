"""LINE Messaging API adapter: signature check, message conversion and HTTP calls."""

import base64
import hashlib
import hmac
from typing import Any

import httpx

from ..config import LINE_API_BASE
from .base import ChannelError, connection_message

MAX_MESSAGES_PER_CALL = 5
MAX_QUICK_REPLIES = 13
MULTICAST_BATCH = 500


class LineError(ChannelError):
    pass


def verify_signature(channel_secret: str, body: bytes, signature: str) -> bool:
    if not channel_secret or not signature:
        return False
    digest = hmac.new(channel_secret.encode(), body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), signature)


def to_line_messages(outs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for out in outs:
        if out["type"] == "image":
            messages.append({"type": "image", "originalContentUrl": out["url"], "previewImageUrl": out["url"]})
        elif out["type"] == "text":
            msg: dict[str, Any] = {"type": "text", "text": out.get("text") or " "}
            items = [_quick_reply(b) for b in out.get("buttons", [])[:MAX_QUICK_REPLIES]]
            if items:
                msg["quickReply"] = {"items": items}
            messages.append(msg)
    return messages


def _quick_reply(button: dict[str, Any]) -> dict[str, Any]:
    label = (button.get("label") or "…")[:20]
    if button.get("url"):
        action = {"type": "uri", "label": label, "uri": button["url"]}
    else:
        action = {"type": "postback", "label": label, "data": button["payload"], "displayText": label}
    return {"type": "action", "action": action}


def _chunks(items: list[Any], size: int) -> list[list[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class LineClient:
    def __init__(self, access_token: str, http: httpx.Client | None = None):
        self._http = http
        self.headers = {"Authorization": f"Bearer {access_token}"}

    @property
    def http(self) -> httpx.Client:
        """Built on first use, so a failure to build it (e.g. unreadable CA bundle) is handled like any send failure."""
        if getattr(self, "_http", None) is None:
            self._http = httpx.Client(timeout=10)
        return self._http

    @http.setter
    def http(self, value: httpx.Client) -> None:
        self._http = value

    def _post(self, path: str, payload: dict[str, Any]) -> None:
        try:
            resp = self.http.post(f"{LINE_API_BASE}{path}", json=payload, headers=self.headers)
        except Exception as exc:  # httpx.HTTPError (timeout, reset...), but also OSError, a token httpx cannot encode...
            raise LineError(connection_message("LINE", path, exc), uncertain=True) from exc
        if resp.status_code >= 400:
            raise LineError(f"LINE {path} {resp.status_code}: {resp.text[:300]}")

    def reply(self, reply_token: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Reply with up to 5 messages; returns any that did not fit so the caller can push them."""
        if not messages:
            return []
        self._post("/v2/bot/message/reply", {"replyToken": reply_token, "messages": messages[:MAX_MESSAGES_PER_CALL]})
        return messages[MAX_MESSAGES_PER_CALL:]

    def push(self, to: str, messages: list[dict[str, Any]]) -> None:
        for chunk in _chunks(messages, MAX_MESSAGES_PER_CALL):
            self._post("/v2/bot/message/push", {"to": to, "messages": chunk})

    def multicast(self, user_ids: list[str], messages: list[dict[str, Any]]) -> None:
        """Stops at the first failed call. The LineError says who was already reached (see ChannelError)."""
        accepted: list[str] = []
        for ids in _chunks(user_ids, MULTICAST_BATCH):
            for n, chunk in enumerate(_chunks(messages, MAX_MESSAGES_PER_CALL)):
                try:
                    self._post("/v2/bot/message/multicast", {"to": ids, "messages": chunk})
                except LineError as exc:
                    if n > 0:  # earlier message calls of this batch went through: these people got part of it
                        accepted += ids
                        exc.partial_ids = list(ids)
                        exc.accepted_count = n * MAX_MESSAGES_PER_CALL
                    exc.accepted_ids = accepted
                    raise
            accepted += ids

    def display_name(self, user_id: str) -> str:
        try:
            resp = self.http.get(f"{LINE_API_BASE}/v2/bot/profile/{user_id}", headers=self.headers)
            return resp.json().get("displayName", "") if resp.status_code == 200 else ""
        except httpx.HTTPError:
            return ""
