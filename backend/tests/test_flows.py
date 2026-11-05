import base64
import hashlib
import hmac
import json

from app.channels import line as line_mod
from app.channels.line import to_line_messages, verify_signature

from .conftest import ADMIN


def make_bot(client, name="測試機器人"):
    r = client.post("/api/admin/bots", json={"name": name}, headers=ADMIN)
    assert r.status_code == 200
    return r.json()


def put_flow(client, flow_id, nodes, edges, name="腳本"):
    graph = {"nodes": [{"position": {"x": 0, "y": 0}, **n} for n in nodes], "edges": edges}
    r = client.put(f"/api/admin/flows/{flow_id}", json={"name": name, "graph": graph}, headers=ADMIN)
    assert r.status_code == 200


def edge(source, target, handle="next"):
    return {"id": f"{source}-{handle}-{target}", "source": source, "sourceHandle": handle, "target": target}


def texts(messages):
    return [m["body"].get("text") for m in messages if m["sender"] != "user"]


def test_admin_requires_token(client):
    assert client.get("/api/admin/bots").status_code == 401
    assert client.get("/api/admin/bots", headers={"X-Admin-Token": "nope"}).status_code == 401


def test_welcome_buttons_tags_condition_and_input(client):
    bot = make_bot(client)
    flow_id = bot["welcome_flow_id"]
    put_flow(
        client,
        flow_id,
        [
            {"id": "s", "type": "start", "data": {}},
            {"id": "m", "type": "message", "data": {"text": "嗨 {{name}}，想看什麼？", "buttons": [
                {"label": "新品", "add_tags": ["新品興趣"]},
                {"label": "官網", "url": "https://example.com"},
                {"label": "留資料"},
            ]}},
            {"id": "c", "type": "condition", "data": {"rules": [{"kind": "tag", "tag": "新品興趣", "op": "has"}]}},
            {"id": "yes", "type": "message", "data": {"text": "這是新品清單"}},
            {"id": "no", "type": "message", "data": {"text": "沒有標籤"}},
            {"id": "ask", "type": "input", "data": {"prompt": "請輸入 Email", "param": "email", "validate": "email"}},
            {"id": "thanks", "type": "message", "data": {"text": "收到 {{param.email}}"}},
        ],
        [edge("s", "m"), edge("m", "c", "btn-0"), edge("c", "yes", "rule-0"), edge("c", "no", "else"),
         edge("m", "ask", "btn-2"), edge("ask", "thanks")],
    )

    r = client.post(f"/api/webchat/{bot['id']}/session", json={}).json()
    vid = r["visitor_id"]
    welcome = r["messages"][-1]["body"]
    assert welcome["text"].startswith("嗨")
    assert welcome["buttons"][1] == {"label": "官網", "url": "https://example.com"}

    after = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bot['id']}/send",
                    json={"visitor_id": vid, "text": "新品", "payload": welcome["buttons"][0]["payload"], "after": after}).json()
    assert texts(r["messages"]) == ["這是新品清單"]

    after = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bot['id']}/send",
                    json={"visitor_id": vid, "payload": welcome["buttons"][2]["payload"], "after": after}).json()
    assert texts(r["messages"]) == ["請輸入 Email"]

    after = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bot['id']}/send", json={"visitor_id": vid, "text": "not-an-email", "after": after}).json()
    assert texts(r["messages"]) == ["格式不正確，請再輸入一次。"]

    after = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bot['id']}/send", json={"visitor_id": vid, "text": "a@b.co", "after": after}).json()
    assert texts(r["messages"]) == ["收到 a@b.co"]

    contacts = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()
    assert contacts[0]["params"] == {"email": "a@b.co"}
    assert [t["name"] for t in contacts[0]["tags"]] == ["新品興趣"]


def test_keyword_trigger_fallback_and_handoff(client):
    bot = make_bot(client)
    bid = bot["id"]
    shop = client.post(f"/api/admin/bots/{bid}/flows", json={"name": "營業時間"}, headers=ADMIN).json()
    put_flow(client, shop["id"], [{"id": "s", "type": "start", "data": {}},
                                  {"id": "m", "type": "message", "data": {"text": "每天 10:00-22:00"}}], [edge("s", "m")])
    human = client.post(f"/api/admin/bots/{bid}/flows", json={"name": "轉真人"}, headers=ADMIN).json()
    put_flow(client, human["id"], [{"id": "s", "type": "start", "data": {}},
                                   {"id": "h", "type": "handoff", "data": {"text": "已為您轉接專人"}}], [edge("s", "h")])
    client.post(f"/api/admin/bots/{bid}/triggers", json={"keywords": ["營業時間", "幾點"], "match": "contains", "flow_id": shop["id"]}, headers=ADMIN)
    client.patch(f"/api/admin/bots/{bid}", json={"fallback_flow_id": human["id"]}, headers=ADMIN)

    vid = client.post(f"/api/webchat/{bid}/session", json={}).json()["visitor_id"]
    r = client.post(f"/api/webchat/{bid}/send", json={"visitor_id": vid, "text": "請問你們幾點開？", "after": 0}).json()
    assert texts(r["messages"])[-1] == "每天 10:00-22:00"

    last = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bid}/send", json={"visitor_id": vid, "text": "我要退貨", "after": last}).json()
    assert texts(r["messages"]) == ["已為您轉接專人"]

    inbox = client.get(f"/api/admin/bots/{bid}/inbox?status=pending", headers=ADMIN).json()
    assert len(inbox) == 1
    cid = inbox[0]["contact"]["id"]

    # While a human owns the chat the bot stays silent.
    last = r["messages"][-1]["id"]
    r = client.post(f"/api/webchat/{bid}/send", json={"visitor_id": vid, "text": "幾點", "after": last}).json()
    assert texts(r["messages"]) == []

    assert client.post(f"/api/admin/contacts/{cid}/reply", json={"text": "您好，我是小安"}, headers=ADMIN).status_code == 200
    polled = client.get(f"/api/webchat/{bid}/messages", params={"visitor_id": vid, "after": last}).json()["messages"]
    assert polled[-1]["sender"] == "agent" and polled[-1]["body"]["text"] == "您好，我是小安"

    client.post(f"/api/admin/contacts/{cid}/status", json={"status": "bot"}, headers=ADMIN)
    last = polled[-1]["id"]
    r = client.post(f"/api/webchat/{bid}/send", json={"visitor_id": vid, "text": "營業時間", "after": last}).json()
    assert texts(r["messages"]) == ["每天 10:00-22:00"]


def test_audience_preview_and_broadcast(client):
    bot = make_bot(client)
    bid = bot["id"]
    vids = [client.post(f"/api/webchat/{bid}/session", json={}).json()["visitor_id"] for _ in range(3)]
    contacts = client.get(f"/api/admin/bots/{bid}/contacts", headers=ADMIN).json()
    for c in contacts[:2]:
        client.post(f"/api/admin/contacts/{c['id']}/tags", json={"add": ["VIP"]}, headers=ADMIN)

    conds = [{"kind": "channel", "value": "webchat"}, {"kind": "tag", "tag": "VIP", "op": "has"}]
    preview = client.post(f"/api/admin/bots/{bid}/audience/preview", json={"conditions": conds}, headers=ADMIN).json()
    assert preview["layers"] == [3, 3, 2] and preview["total"] == 2

    bc = client.post(f"/api/admin/bots/{bid}/broadcasts", json={"name": "VIP 通知", "conditions": conds, "text": "VIP 專屬優惠"}, headers=ADMIN).json()
    assert bc["status"] == "sent" and bc["sent_count"] == 2

    got = [
        any(m["body"].get("text") == "VIP 專屬優惠"
            for m in client.get(f"/api/webchat/{bid}/messages", params={"visitor_id": v}).json()["messages"])
        for v in vids
    ]
    assert sorted(got) == [False, True, True]


def test_line_signature_and_conversion():
    body = b'{"events":[]}'
    sig = base64.b64encode(hmac.new(b"secret", body, hashlib.sha256).digest()).decode()
    assert verify_signature("secret", body, sig)
    assert not verify_signature("secret", body, "bad")
    assert not verify_signature("", body, sig)

    msgs = to_line_messages([
        {"type": "image", "url": "https://x/y.png"},
        {"type": "text", "text": "選一個", "buttons": [{"label": "A" * 30, "payload": "btn:1:m:0"}, {"label": "網站", "url": "https://x"}]},
    ])
    assert msgs[0]["type"] == "image"
    items = msgs[1]["quickReply"]["items"]
    assert items[0]["action"] == {"type": "postback", "label": "A" * 20, "data": "btn:1:m:0", "displayText": "A" * 20}
    assert items[1]["action"]["type"] == "uri"


def test_line_webhook_replies(client, monkeypatch):
    bot = make_bot(client)
    bid = bot["id"]
    client.patch(f"/api/admin/bots/{bid}", json={"line_channel_secret": "s3cret", "line_access_token": "tok"}, headers=ADMIN)

    calls = []
    monkeypatch.setattr(line_mod.LineClient, "_post", lambda self, path, payload: calls.append((path, payload)))
    monkeypatch.setattr(line_mod.LineClient, "display_name", lambda self, uid: "小美")

    body = json.dumps({"events": [{"type": "follow", "replyToken": "rt1", "source": {"type": "user", "userId": "U1"}}]}).encode()
    sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()

    assert client.post(f"/webhook/line/{bid}", content=body, headers={"X-Line-Signature": "wrong"}).status_code == 401
    assert client.post(f"/webhook/line/{bid}", content=body, headers={"X-Line-Signature": sig}).status_code == 200
    assert calls[0][0] == "/v2/bot/message/reply"
    assert calls[0][1]["messages"][0]["text"] == "嗨小美，歡迎！有什麼可以幫您？"


def test_unknown_api_path_is_404_not_dashboard(client):
    r = client.get("/api/admin/bots/1/no-such-thing", headers=ADMIN)
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
