import base64
import hashlib
import hmac
import json
from datetime import timedelta
from urllib.parse import parse_qs, unquote, urlparse

from app import journeys as jr
from app.channels import line as line_mod
from app.db import SessionLocal
from app.models import utcnow

from .conftest import ADMIN
from .test_campaigns import say, session
from .test_flows import edge, make_bot, put_flow, texts


def node(id, type, x=0, **data):
    return {"id": id, "type": type, "position": {"x": x, "y": 0}, "data": data}


def make_journey(client, bot_id, nodes, edges, name="旅程", **patch):
    j = client.post(f"/api/admin/bots/{bot_id}/journeys", json={"name": name, "graph": {"nodes": nodes, "edges": edges}}, headers=ADMIN)
    assert j.status_code == 200, j.text
    return client.patch(f"/api/admin/journeys/{j.json()['id']}", json={"active": True, **patch}, headers=ADMIN).json()


def tick(days=0):
    with SessionLocal() as db:
        return jr.run_due(db, now=utcnow() + timedelta(days=days, seconds=1))


def chat_log(client, bot_id, vid):
    return client.get(f"/api/webchat/{bot_id}/messages", params={"visitor_id": vid}).json()["messages"]


def contact_of(client, bot_id, index=0):
    return client.get(f"/api/admin/bots/{bot_id}/contacts", headers=ADMIN).json()[index]


def test_welcome_journey_waits_branches_and_tracks_clicks(client):
    bot = make_bot(client)
    j = make_journey(
        client, bot["id"],
        [
            node("t", "trigger", event="follow"),
            node("s1", "send", text="嗨 {{name}}，這是新朋友禮", buttons=[{"label": "看商品", "url": "https://shop.example/new"}]),
            node("w", "wait", mode="duration", amount=1, unit="days"),
            node("c", "condition", rules=[{"kind": "tag", "tag": "VIP", "op": "has"}]),
            node("vip", "send", text="VIP 專屬加碼"),
            node("tag", "tag", add=["未轉換"]),
        ],
        [edge("t", "s1"), edge("s1", "w"), edge("w", "c"), edge("c", "vip", "yes"), edge("c", "tag", "no")],
        name="新好友歡迎",
    )
    assert j["trigger"] == "follow" and j["runs"] == 0

    vid, _ = session(client, bot["id"])
    assert tick() == 1
    sent = [m for m in chat_log(client, bot["id"], vid) if m["sender"] == "journey"]
    assert sent[0]["body"]["text"] == "嗨 ，這是新朋友禮"
    url = sent[0]["body"]["buttons"][0]["url"]
    path = urlparse(url)
    r = client.get(path.path, params={"s": parse_qs(path.query)["s"][0]}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://shop.example/new"
    assert client.get(path.path, params={"s": "forged"}, follow_redirects=False).status_code == 404

    assert tick() == 0  # waiting for a day
    stats = client.get(f"/api/admin/journeys/{j['id']}/stats", headers=ADMIN).json()
    assert stats["active"] == 1 and stats["nodes"]["w"]["waiting"] == 1
    assert stats["nodes"]["s1"] == {"enter": 1, "send": 1, "click": 1}

    assert tick(days=2) == 1
    contact = contact_of(client, bot["id"])
    assert [t["name"] for t in contact["tags"]] == ["未轉換"]
    stats = client.get(f"/api/admin/journeys/{j['id']}/stats", headers=ADMIN).json()
    assert stats["done"] == 1 and stats["nodes"]["c"]["enter"] == 1 and "vip" not in stats["nodes"]

    # No re-entry by default: a second follow from the same contact does nothing.
    with SessionLocal() as db:
        from app.models import Contact
        c = db.get(Contact, contact["id"])
        assert jr.fire(db, bot["id"], c, "follow") == 0


def test_ab_split_control_group_and_conversion(client, monkeypatch):
    bot = make_bot(client)
    for _ in range(3):
        session(client, bot["id"])
    j = make_journey(
        client, bot["id"],
        [
            node("t", "trigger", event="manual"),
            node("ab", "split", branches=[{"label": "A 文案", "weight": 1}, {"label": "B 文案", "weight": 1}, {"label": "控制組", "weight": 1}]),
            node("a", "send", text="A：全館 9 折"),
            node("b", "send", text="B：滿千送百"),
        ],
        [edge("t", "ab"), edge("ab", "a", "branch-0"), edge("ab", "b", "branch-1")],
        name="雙 11 A/B", goal_tag="已購買",
    )
    picks = iter([0, 1, 2])
    monkeypatch.setattr(jr.random, "choices", lambda population, weights: [next(picks)])
    r = client.post(f"/api/admin/journeys/{j['id']}/enroll", json={"conditions": [{"kind": "channel", "value": "webchat"}]}, headers=ADMIN).json()
    assert r == {"matched": 3, "added": 3}
    assert tick() == 3

    contacts = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()
    for c in contacts:
        client.post(f"/api/admin/contacts/{c['id']}/tags", json={"add": ["已購買"]}, headers=ADMIN)

    stats = client.get(f"/api/admin/journeys/{j['id']}/stats", headers=ADMIN).json()
    branches = stats["splits"][0]["branches"]
    assert [(b["label"], b["control"], b["entered"], b["converted"]) for b in branches] == [
        ("A 文案", False, 1, 1), ("B 文案", False, 1, 1), ("控制組", True, 1, 1),
    ]
    assert stats["converted"] == 3 and stats["exited"] == 1 and stats["done"] == 2
    assert stats["nodes"]["a"]["convert"] == 1  # credited to the last send before converting
    assert client.get(f"/api/admin/bots/{bot['id']}/journeys", headers=ADMIN).json()[0]["converted"] == 3


def test_tag_and_campaign_triggers_and_pause(client):
    bot = make_bot(client)
    tagged = make_journey(client, bot["id"], [node("t", "trigger", event="tag_added", tag="興趣-保養"), node("s", "send", text="保養新品推薦")], [edge("t", "s")])
    survey = client.post(f"/api/admin/bots/{bot['id']}/campaigns", json={"kind": "survey", "name": "問卷"}, headers=ADMIN).json()
    joined = make_journey(
        client, bot["id"],
        [node("t", "trigger", event="campaign", campaign_id=survey["id"]), node("w", "wait", mode="duration", amount=3, unit="hours"), node("s", "send", text="謝謝填問卷")],
        [edge("t", "w"), edge("w", "s")],
    )
    put_flow(client, bot["welcome_flow_id"], [node("s", "start"), node("c", "campaign", campaign_id=survey["id"])], [edge("s", "c")])

    vid, msgs = session(client, bot["id"])
    msgs = say(client, bot["id"], vid, "小美", after=msgs[-1]["id"])
    say(client, bot["id"], vid, "保養", payload=msgs[-1]["body"]["buttons"][0]["payload"], after=msgs[-1]["id"])
    assert tick() == 2  # tag journey sends now; campaign journey starts waiting
    assert [m["body"]["text"] for m in chat_log(client, bot["id"], vid) if m["sender"] == "journey"] == ["保養新品推薦"]

    client.patch(f"/api/admin/journeys/{joined['id']}", json={"active": False}, headers=ADMIN)
    assert tick(days=1) == 0
    assert client.get(f"/api/admin/journeys/{joined['id']}/stats", headers=ADMIN).json()["exited"] == 1
    assert client.get(f"/api/admin/journeys/{tagged['id']}", headers=ADMIN).json()["trigger_label"] == "被貼上標籤"


def test_journey_requires_one_trigger(client):
    bot = make_bot(client)
    r = client.post(f"/api/admin/bots/{bot['id']}/journeys", json={"name": "x", "graph": {"nodes": [], "edges": []}}, headers=ADMIN)
    assert r.status_code == 400


def test_wait_time_of_day_and_until():
    now = utcnow().replace(hour=2, minute=0, second=0, microsecond=0)  # 10:00 in Taiwan
    assert jr.wake_time({"mode": "time_of_day", "time": "09:00"}, now) == now + timedelta(hours=23)
    assert jr.wake_time({"mode": "time_of_day", "time": "20:30"}, now) == now + timedelta(hours=10, minutes=30)
    assert jr.wake_time({"mode": "until", "until": "2030-01-01T00:00:00+00:00"}, now).year == 2030
    assert jr.wake_time({"mode": "duration", "amount": 90, "unit": "minutes"}, now) == now + timedelta(minutes=90)


def test_traffic_links(client):
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_basic_id": "@komori"}, headers=ADMIN)
    promo = client.post(f"/api/admin/bots/{bot['id']}/flows", json={"name": "門市優惠"}, headers=ADMIN).json()
    put_flow(client, promo["id"], [node("s", "start"), node("m", "message", text="門市專屬優惠碼：SHOP10")], [edge("s", "m")])
    journey = make_journey(client, bot["id"], [node("t", "trigger", event="link_join"), node("s", "send", text="歡迎從門市來")], [edge("t", "s")])

    link = client.post(f"/api/admin/bots/{bot['id']}/links", json={
        "name": "台北門市海報", "message": "我要門市優惠", "tags": ["來源-門市"], "params": {"store": "台北"}, "flow_id": promo["id"],
    }, headers=ADMIN).json()
    code = link["code"]
    assert link["short_url"].endswith(f"/l/{code}") and link["line_text"] == f"我要門市優惠 #{code}"
    r = client.get(f"/l/{code.lower()}", follow_redirects=False)
    assert r.status_code == 302 and unquote(r.headers["location"]).endswith(f"/?我要門市優惠 #{code}")

    vid, msgs = session(client, bot["id"])
    msgs = say(client, bot["id"], vid, f"我要門市優惠 #{code}", after=msgs[-1]["id"])
    assert texts(msgs) == ["門市專屬優惠碼：SHOP10"]
    contact = contact_of(client, bot["id"])
    assert contact["params"] == {"store": "台北", "source": "台北門市海報"}
    assert [t["name"] for t in contact["tags"]] == ["來源-門市"]
    say(client, bot["id"], vid, f"再一次 #{code}")  # attributed once only
    stats = client.get(f"/api/admin/bots/{bot['id']}/links", headers=ADMIN).json()[0]
    assert (stats["opens"], stats["joins"], stats["new_contacts"]) == (1, 1, 1)
    assert tick() == 1 and client.get(f"/api/admin/journeys/{journey['id']}/stats", headers=ADMIN).json()["nodes"]["s"]["send"] == 1

    web = client.post(f"/api/admin/bots/{bot['id']}/links", json={"name": "官網橫幅", "channel": "webchat", "webchat_url": "https://shop.example/?a=1"}, headers=ADMIN).json()
    assert web["destination"] == f"https://shop.example/?a=1&cl_ref={web['code']}"
    client.post(f"/api/webchat/{bot['id']}/session", json={"ref": web["code"]})
    newest = contact_of(client, bot["id"], 0)
    assert newest["params"]["source"] == "官網橫幅"
    assert client.post(f"/api/admin/bots/{bot['id']}/links", json={"name": "x", "channel": "webchat"}, headers=ADMIN).status_code == 400


def test_analytics_hotspots_and_service(client, monkeypatch):
    bot = make_bot(client)
    put_flow(client, bot["welcome_flow_id"], [
        node("s", "start"),
        node("m", "message", text="想看什麼？", buttons=[{"label": "新品"}, {"label": "優惠"}]),
        node("h", "handoff", text="幫您轉接"),
    ], [edge("s", "m"), edge("m", "h", "btn-1")])
    vid1, msgs = session(client, bot["id"])
    session(client, bot["id"])  # sees the buttons, never clicks
    say(client, bot["id"], vid1, "優惠", payload=msgs[-1]["body"]["buttons"][1]["payload"], after=msgs[-1]["id"])

    spots = client.get(f"/api/admin/bots/{bot['id']}/analytics/hotspots", headers=ADMIN).json()["nodes"]
    assert spots[0]["shown"] == 2 and spots[0]["clicks"] == 1 and spots[0]["click_rate"] == 0.5 and spots[0]["dropped"] == 1
    assert spots[0]["buttons"] == [{"label": "新品", "clicks": 0}, {"label": "優惠", "clicks": 1}]

    service = client.get(f"/api/admin/bots/{bot['id']}/analytics/service", headers=ADMIN).json()
    assert service["handoffs"] == 1 and service["by_source"] == {"flow": 1} and service["unreplied"] == 1
    cid = next(c["id"] for c in client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json() if c["inbox_status"] == "pending")
    client.post(f"/api/admin/contacts/{cid}/reply", json={"text": "您好"}, headers=ADMIN)
    client.post(f"/api/admin/contacts/{cid}/status", json={"status": "closed"}, headers=ADMIN)
    service = client.get(f"/api/admin/bots/{bot['id']}/analytics/service", headers=ADMIN).json()
    assert (service["replied"], service["closed"], service["agent_messages"], service["waiting_now"]) == (1, 1, 1, 0)
    assert service["avg_first_reply_min"] is not None

    # LINE: a follower who blocks the account stops counting as reachable.
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_channel_secret": "s3cret", "line_access_token": "tok"}, headers=ADMIN)
    monkeypatch.setattr(line_mod.LineClient, "_post", lambda self, path, payload: None)
    monkeypatch.setattr(line_mod.LineClient, "display_name", lambda self, uid: "小美")
    for kind in ("follow", "unfollow"):
        body = json.dumps({"events": [{"type": kind, "replyToken": "rt", "source": {"type": "user", "userId": "U1"}}]}).encode()
        sig = base64.b64encode(hmac.new(b"s3cret", body, hashlib.sha256).digest()).decode()
        assert client.post(f"/webhook/line/{bot['id']}", content=body, headers={"X-Line-Signature": sig}).status_code == 200

    data = client.get(f"/api/admin/bots/{bot['id']}/analytics", headers=ADMIN).json()
    assert (data["total"], data["reachable"], data["new"], data["blocked"], data["active"]) == (3, 2, 3, 1, 1)
    assert data["by_channel"] == {"webchat": 2, "line": 1}
    assert data["engagement_rate"] == 0.5
    assert data["daily"][-1]["new"] == 3 and data["sources"] == [{"name": "未標記", "count": 3}]
