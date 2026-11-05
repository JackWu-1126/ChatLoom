from datetime import datetime, timezone

from app import assignment
from app.models import User

from .conftest import ADMIN
from .test_accounts import add_user, bearer, reset_login_limits, setup_admin  # noqa: F401  (fixture)
from .test_flows import edge, make_bot, put_flow


def handoff_bot(client):
    """A bot whose welcome flow hands every new visitor to a human."""
    bot = make_bot(client)
    put_flow(client, bot["welcome_flow_id"], [
        {"id": "s", "type": "start", "data": {}},
        {"id": "h", "type": "handoff", "data": {"text": "轉接中"}},
    ], [edge("s", "h")])
    return bot


def new_chat(client, bot_id):
    vid = client.post(f"/api/webchat/{bot_id}/session", json={}).json()["visitor_id"]
    contacts = client.get(f"/api/admin/bots/{bot_id}/contacts", headers=ADMIN).json()
    return vid, contacts[0]["id"]  # newest first


def assignee(client, contact_id):
    return client.get(f"/api/admin/contacts/{contact_id}", headers=ADMIN).json()["assignee_id"]


def test_round_robin_least_busy_and_duty(client):
    token = setup_admin(client)
    bot = handoff_bot(client)
    a, a_tok = add_user(client, token, "a@shop.tw", "agent", [bot["id"]])
    b, b_tok = add_user(client, token, "b@shop.tw", "agent", [bot["id"]])

    _, c0 = new_chat(client, bot["id"])
    assert assignee(client, c0) is None  # default mode is manual

    client.patch(f"/api/admin/bots/{bot['id']}/assign-config", json={"mode": "round_robin"}, headers=bearer(token))
    picks = [assignee(client, new_chat(client, bot["id"])[1]) for _ in range(3)]
    assert picks == [a["id"], b["id"], a["id"]]

    # Agent b goes off duty: everything goes to a.
    assert client.patch("/api/admin/me/availability", json={"available": False}, headers=bearer(b_tok)).json()["on_duty"] is False
    assert assignee(client, new_chat(client, bot["id"])[1]) == a["id"]

    # least_busy with a cap: a holds 3 open chats, b (back on duty) holds 1.
    client.patch("/api/admin/me/availability", json={"available": True}, headers=bearer(b_tok))
    client.patch(f"/api/admin/bots/{bot['id']}/assign-config", json={"mode": "least_busy", "max_open": 2}, headers=bearer(token))
    assert assignee(client, new_chat(client, bot["id"])[1]) == b["id"]
    assert assignee(client, new_chat(client, bot["id"])[1]) is None  # both at the cap

    team = {t["name"]: t for t in client.get(f"/api/admin/bots/{bot['id']}/team", headers=bearer(a_tok)).json()}
    assert team["a"]["open"] == 3 and team["b"]["open"] == 2 and team["店長"]["role"] == "admin"
    assert client.patch(f"/api/admin/bots/{bot['id']}/assign-config", json={"mode": "manual"}, headers=bearer(a_tok)).status_code == 403


def test_transfer_take_over_reply_and_report(client):
    token = setup_admin(client)
    bot = handoff_bot(client)
    a, a_tok = add_user(client, token, "a@shop.tw", "agent", [bot["id"]])
    b, b_tok = add_user(client, token, "b@shop.tw", "agent", [bot["id"]])
    outsider, _ = add_user(client, token, "x@shop.tw", "agent", [])

    _, c1 = new_chat(client, bot["id"])
    _, c2 = new_chat(client, bot["id"])
    unassigned = client.get(f"/api/admin/bots/{bot['id']}/inbox", params={"assignee": "none"}, headers=bearer(a_tok)).json()
    assert {r["contact"]["id"] for r in unassigned} == {c1, c2}

    # Replying to an unassigned chat takes it; the first reply is credited to the replier.
    client.post(f"/api/admin/contacts/{c1}/reply", json={"text": "您好"}, headers=bearer(a_tok))
    assert assignee(client, c1) == a["id"]
    mine = client.get(f"/api/admin/bots/{bot['id']}/inbox", params={"assignee": "me"}, headers=bearer(a_tok)).json()
    assert [r["contact"]["id"] for r in mine] == [c1]

    # Transfer to b, then b's reply doesn't steal the first-reply credit.
    assert client.post(f"/api/admin/contacts/{c1}/assign", json={"user_id": b["id"]}, headers=bearer(a_tok)).json() == {"assignee_id": b["id"]}
    assert client.post(f"/api/admin/contacts/{c1}/assign", json={"user_id": outsider["id"]}, headers=bearer(a_tok)).status_code == 400
    client.post(f"/api/admin/contacts/{c1}/reply", json={"text": "我是 b"}, headers=bearer(b_tok))
    msgs = client.get(f"/api/admin/contacts/{c1}/messages", headers=bearer(b_tok)).json()
    assert "指派給 b（由 a）" in [m["body"].get("text") for m in msgs]

    # 接手 assigns to yourself; closing clears the assignee.
    client.post(f"/api/admin/contacts/{c2}/status", json={"status": "open"}, headers=bearer(b_tok))
    assert assignee(client, c2) == b["id"]
    client.post(f"/api/admin/contacts/{c2}/status", json={"status": "closed"}, headers=bearer(b_tok))
    assert assignee(client, c2) is None

    report = client.get(f"/api/admin/bots/{bot['id']}/analytics/agents", headers=bearer(token)).json()
    rows = {r["name"]: r for r in report["agents"]}
    assert (rows["a"]["first_replies"], rows["a"]["messages"], rows["a"]["chats"]) == (1, 1, 1)
    assert (rows["b"]["assigned"], rows["b"]["closed"], rows["b"]["messages"], rows["b"]["open_now"]) == (2, 1, 1, 1)
    assert rows["a"]["avg_first_reply_min"] is not None and report["unassigned_now"] == 0


def test_shift_hours():
    def at(hour, weekday_offset=0):  # 2026-11-02 is a Monday; Taiwan = UTC+8
        return datetime(2026, 11, 2 + weekday_offset, hour - 8 if hour >= 8 else hour + 16, 0, tzinfo=timezone.utc)

    day = User(available=True, schedule={"days": [0, 1, 2, 3, 4], "start": "09:00", "end": "18:00"})
    assert assignment.on_duty(day, at(10)) and not assignment.on_duty(day, at(19))
    assert not assignment.on_duty(day, at(10, weekday_offset=5))  # Saturday
    night = User(available=True, schedule={"days": [], "start": "22:00", "end": "06:00"})
    assert assignment.on_duty(night, at(23)) and assignment.on_duty(night, at(5)) and not assignment.on_duty(night, at(12))
    assert not assignment.on_duty(User(available=False, schedule=None))


def test_availability_validation(client):
    token = setup_admin(client)
    assert client.patch("/api/admin/me/availability", json={"schedule": {"days": [0], "start": "9am", "end": "18:00"}}, headers=bearer(token)).status_code == 400
    r = client.patch("/api/admin/me/availability", json={"schedule": {"days": [4, 0, 9], "start": "09:00", "end": "18:00"}}, headers=bearer(token)).json()
    assert r["schedule"] == {"days": [0, 4], "start": "09:00", "end": "18:00"}
    assert client.get("/api/admin/me/availability", headers=bearer(token)).json()["schedule"]["days"] == [0, 4]
