import hashlib
import hmac
import json

from app.channels import meta

from .conftest import ADMIN
from .test_flows import edge, make_bot, put_flow


def signed(secret, payload):
    body = json.dumps(payload).encode()
    return body, {"X-Hub-Signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}


def event(platform, sender, **message):
    obj = "page" if platform == "messenger" else "instagram"
    return {"object": obj, "entry": [{"id": "PAGE", "messaging": [{"sender": {"id": sender}, "recipient": {"id": "PAGE"}, **message}]}]}


def setup_bot(client, monkeypatch):
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_page_token": "PTOKEN", "meta_app_secret": "appsecret"}, headers=ADMIN)
    put_flow(client, bot["welcome_flow_id"], [
        {"id": "s", "type": "start", "data": {}},
        {"id": "m", "type": "message", "data": {"text": "想看什麼？", "buttons": [{"label": "新品"}, {"label": "官網", "url": "https://shop.example"}]}},
        {"id": "n", "type": "message", "data": {"text": "這是新品"}},
    ], [edge("s", "m"), edge("m", "n", "btn-0")])
    flow = client.post(f"/api/admin/bots/{bot['id']}/flows", json={"name": "hi"}, headers=ADMIN).json()
    client.post(f"/api/admin/bots/{bot['id']}/triggers", json={"keywords": ["你好"], "match": "contains", "flow_id": bot["welcome_flow_id"]}, headers=ADMIN)
    sent = []
    monkeypatch.setattr(meta.MetaClient, "_post", lambda self, path, payload: sent.append((self.token, path, payload)))
    monkeypatch.setattr(meta.MetaClient, "display_name", lambda self, uid, platform: {"messenger": "王小明", "instagram": "ig_amy"}[platform])
    return client.get(f"/api/admin/bots/{bot['id']}", headers=ADMIN).json(), flow, sent


def test_webhook_verification(client):
    bot = make_bot(client)
    token = bot["meta_verify_token"]
    assert bot["meta_webhook_url"].endswith(f"/webhook/meta/{bot['id']}")
    ok = client.get(f"/webhook/meta/{bot['id']}", params={"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    assert client.get(f"/webhook/meta/{bot['id']}", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}).status_code == 403


def test_messenger_conversation(client, monkeypatch):
    bot, _, sent = setup_bot(client, monkeypatch)
    url = f"/webhook/meta/{bot['id']}"
    body, headers = signed("appsecret", event("messenger", "PSID1", message={"mid": "m1", "text": "你好"}))
    assert client.post(url, content=body, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 401
    assert client.post(url, content=body, headers=headers).status_code == 200

    token, path, payload = sent[0]
    assert (token, path, payload["recipient"], payload["messaging_type"]) == ("PTOKEN", "/me/messages", {"id": "PSID1"}, "RESPONSE")
    msg = payload["message"]
    # Mixed reply + link buttons: quick reply for the reply button, link appended to the text.
    assert msg["text"] == "想看什麼？\n🔗 官網：https://shop.example"
    assert [q["title"] for q in msg["quick_replies"]] == ["新品"]

    sent.clear()
    tap = event("messenger", "PSID1", message={"mid": "m2", "text": "新品", "quick_reply": {"payload": msg["quick_replies"][0]["payload"]}})
    client.post(url, content=(b := signed("appsecret", tap))[0], headers=b[1])
    assert sent[0][2]["message"] == {"text": "這是新品"}

    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert (contact["channel"], contact["external_id"], contact["display_name"]) == ("messenger", "PSID1", "王小明")

    # Echoes of our own messages are ignored.
    sent.clear()
    echo = event("messenger", "PAGE", message={"mid": "m3", "text": "x", "is_echo": True})
    client.post(url, content=(b := signed("appsecret", echo))[0], headers=b[1])
    assert sent == []

    # Agent replies go out as UPDATE messages through the Send API.
    client.post(f"/api/admin/contacts/{contact['id']}/reply", json={"text": "您好，我是客服"}, headers=ADMIN)
    assert sent[-1][2]["messaging_type"] == "UPDATE" and sent[-1][2]["message"] == {"text": "您好，我是客服"}


def test_instagram_and_broadcast_failures(client, monkeypatch):
    bot, _, sent = setup_bot(client, monkeypatch)
    url = f"/webhook/meta/{bot['id']}"
    body, headers = signed("appsecret", event("instagram", "IGSID9", message={"mid": "i1", "text": "你好"}))
    client.post(url, content=body, headers=headers)
    assert sent[0][2]["recipient"] == {"id": "IGSID9"}
    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert (contact["channel"], contact["display_name"]) == ("instagram", "ig_amy")

    def refuse(self, path, payload):
        raise meta.MetaError("Meta /me/messages 400: outside the allowed window")
    monkeypatch.setattr(meta.MetaClient, "_post", refuse)
    bc = client.post(f"/api/admin/bots/{bot['id']}/broadcasts", json={"name": "通知", "conditions": [], "text": "新品上架"}, headers=ADMIN).json()
    assert bc["sent_count"] == 0 and "Messenger/Instagram 1 人未送達" in bc["error"]


def test_meta_message_conversion():
    outs = [
        {"type": "image", "url": "https://x/y.png"},
        {"type": "text", "text": "看看", "buttons": [{"label": "官網", "url": "https://a"}, {"label": "門市", "url": "https://b"}]},
        {"type": "text", "text": "選一個", "buttons": [{"label": f"選項{i}", "payload": f"p{i}"} for i in range(15)]},
    ]
    msgs = meta.to_meta_messages(outs, "messenger")
    assert msgs[0]["attachment"]["type"] == "image"
    template = msgs[1]["attachment"]["payload"]
    assert template["template_type"] == "button" and [b["type"] for b in template["buttons"]] == ["web_url", "web_url"]
    assert len(msgs[2]["quick_replies"]) == 13

    ig = meta.to_meta_messages(outs[1:2], "instagram")
    assert ig == [{"text": "看看\n🔗 官網：https://a\n🔗 門市：https://b"}]
    assert len(meta.to_meta_messages([{"type": "text", "text": "字" * 600, "buttons": []}], "instagram")[0]["text"].encode()) <= 1000

    assert meta.verify_signature("s", b"{}", "sha256=" + hmac.new(b"s", b"{}", hashlib.sha256).hexdigest())
    assert not meta.verify_signature("", b"{}", "sha256=x")
