"""Facebook Messenger and Instagram Direct via the Meta Messenger Platform: signature check, message conversion, Send API.

Both channels use the Page access token and POST /me/messages. Messenger shows URL buttons as a button template;
Instagram has no button template, so URL buttons become links in the text. Reply buttons become quick replies.
"""

import hashlib
import hmac
from typing import Any

import httpx

from ..config import META_GRAPH_BASE, META_GRAPH_VERSION, SECRET_KEY
from .base import ChannelError, connection_message

MAX_QUICK_REPLIES = 13
MAX_BUTTONS = 3  # Messenger button template
TEXT_LIMIT = {"messenger": 2000, "instagram": 1000}


class MetaError(ChannelError):
    pass


def verify_token(bot_id: int) -> str:
    """Per-bot token for Meta's webhook verification handshake; derived, so nothing to store."""
    return hmac.new(SECRET_KEY.encode(), f"meta-verify:{bot_id}".encode(), hashlib.sha256).hexdigest()[:24]


def verify_signature(app_secret: str, body: bytes, header: str) -> bool:
    if not app_secret or not header.startswith("sha256="):
        return False
    digest = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, header[7:])


def _clip(text: str, platform: str) -> str:
    limit = TEXT_LIMIT[platform]
    if platform == "instagram":  # the limit is in bytes
        raw = text.encode()
        return raw[:limit].decode(errors="ignore") if len(raw) > limit else text
    return text[:limit]


def to_meta_messages(outs: list[dict[str, Any]], platform: str) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for out in outs:
        if out["type"] == "image":
            messages.append({"attachment": {"type": "image", "payload": {"url": out["url"], "is_reusable": True}}})
            continue
        if out["type"] != "text":
            continue
        text = out.get("text") or " "
        buttons = out.get("buttons", [])
        replies = [b for b in buttons if b.get("payload")][:MAX_QUICK_REPLIES]
        links = [b for b in buttons if b.get("url")]
        if links and not replies and platform == "messenger" and len(links) <= MAX_BUTTONS:
            messages.append({"attachment": {"type": "template", "payload": {
                "template_type": "button",
                "text": text[:640],
                "buttons": [{"type": "web_url", "url": b["url"], "title": (b.get("label") or "開啟")[:20]} for b in links],
            }}})
            continue
        if links:
            text += "".join(f"\n🔗 {b.get('label') or '連結'}：{b['url']}" for b in links)
        msg: dict[str, Any] = {"text": _clip(text, platform)}
        if replies:
            msg["quick_replies"] = [
                {"content_type": "text", "title": (b.get("label") or "…")[:20], "payload": b["payload"]} for b in replies
            ]
        messages.append(msg)
    return messages


class MetaClient:
    def __init__(self, page_token: str, http: httpx.Client | None = None):
        self.token = page_token
        self._http = http

    @property
    def http(self) -> httpx.Client:
        """Built on first use, so a failure to build it (e.g. unreadable CA bundle) is handled like any send failure."""
        if getattr(self, "_http", None) is None:
            self._http = httpx.Client(timeout=10)
        return self._http

    @http.setter
    def http(self, value: httpx.Client) -> None:
        self._http = value

    def _url(self, path: str) -> str:
        return f"{META_GRAPH_BASE}/{META_GRAPH_VERSION}/{path.lstrip('/')}"

    def _post(self, path: str, payload: dict[str, Any]) -> None:
        try:
            resp = self.http.post(self._url(path), params={"access_token": self.token}, json=payload)
        except Exception as exc:  # httpx.HTTPError (timeout, reset...), but also OSError, an invalid URL...
            raise MetaError(connection_message("Meta", path, exc), uncertain=True) from exc
        if resp.status_code >= 400:
            raise MetaError(f"Meta {path} {resp.status_code}: {resp.text[:300]}")

    def send(self, recipient_id: str, messages: list[dict[str, Any]], reply: bool = True) -> None:
        """reply=True inside the 24-hour window after the customer wrote; False for agent, broadcast and journey sends."""
        if not self.token:
            raise MetaError("尚未設定 Meta Page access token")
        for accepted, message in enumerate(messages):
            try:
                self._post("/me/messages", {
                    "recipient": {"id": recipient_id},
                    "messaging_type": "RESPONSE" if reply else "UPDATE",
                    "message": message,
                })
            except MetaError as exc:
                exc.accepted_count = accepted  # this recipient's messages that went through before the failed one
                raise

    def display_name(self, user_id: str, platform: str) -> str:
        fields = "name,username" if platform == "instagram" else "first_name,last_name"
        try:
            resp = self.http.get(self._url(user_id), params={"fields": fields, "access_token": self.token})
            data = resp.json() if resp.status_code < 400 else {}
        except (httpx.HTTPError, ValueError):
            return ""
        if platform == "instagram":
            return data.get("name") or data.get("username") or ""
        return " ".join(p for p in (data.get("first_name"), data.get("last_name")) if p)
