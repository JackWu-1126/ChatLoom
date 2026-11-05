import pytest

from app import auth

from .conftest import ADMIN
from .test_flows import make_bot


@pytest.fixture(autouse=True)
def reset_login_limits():
    auth._failures.clear()
    yield


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def setup_admin(client, password="admin-pass-1"):
    r = client.post("/api/auth/setup", json={"name": "店長", "email": "Boss@Shop.tw", "password": password}, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def add_user(client, token, email, role, bot_ids, password="user-pass-1"):
    r = client.post("/api/admin/users", json={"name": email.split("@")[0], "email": email, "password": password, "role": role, "bot_ids": bot_ids}, headers=bearer(token))
    assert r.status_code == 200, r.text
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return r.json(), login.json()["token"]


def test_first_time_setup_and_login(client):
    assert client.get("/api/auth/status").json() == {"has_users": False}
    body = {"name": "店長", "email": "boss@shop.tw", "password": "admin-pass-1"}
    assert client.post("/api/auth/setup", json=body).status_code == 401
    assert client.post("/api/auth/setup", json={**body, "password": "short"}, headers=ADMIN).status_code == 400
    token = setup_admin(client)
    assert client.get("/api/auth/status").json() == {"has_users": True}
    assert client.post("/api/auth/setup", json=body, headers=ADMIN).status_code == 400

    me = client.get("/api/admin/me", headers=bearer(token)).json()
    assert me["user"]["email"] == "boss@shop.tw" and me["role"] == "admin"
    assert client.get("/api/admin/me", headers=ADMIN).json()["role_label"] == "系統金鑰"
    assert client.get("/api/admin/bots", headers=bearer("nope")).status_code == 401

    assert client.post("/api/auth/login", json={"email": "boss@shop.tw", "password": "wrong"}).status_code == 401
    ok = client.post("/api/auth/login", json={"email": " BOSS@shop.tw ", "password": "admin-pass-1"})
    assert ok.status_code == 200
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "boss@shop.tw", "password": "wrong"})
    assert client.post("/api/auth/login", json={"email": "boss@shop.tw", "password": "admin-pass-1"}).status_code == 429

    client.post("/api/auth/logout", headers=bearer(token))
    assert client.get("/api/admin/me", headers=bearer(token)).status_code == 401


def test_marketer_and_agent_permissions(client):
    token = setup_admin(client)
    shop = make_bot(client, "台北店")
    other = make_bot(client, "台中店")
    _, mk = add_user(client, token, "mk@shop.tw", "marketer", [shop["id"]])
    agent_user, ag = add_user(client, token, "cs@shop.tw", "agent", [shop["id"]])

    # Marketer: only assigned bots, no user management, no LINE credentials, can build things.
    assert [b["name"] for b in client.get("/api/admin/bots", headers=bearer(mk)).json()] == ["台北店"]
    assert client.get(f"/api/admin/bots/{other['id']}", headers=bearer(mk)).status_code == 403
    assert client.get(f"/api/admin/flows/{other['welcome_flow_id']}", headers=bearer(mk)).status_code == 403
    assert client.post(f"/api/admin/bots/{shop['id']}/campaigns", json={"kind": "wheel", "name": "輪盤"}, headers=bearer(mk)).status_code == 200
    assert client.patch(f"/api/admin/bots/{shop['id']}", json={"line_access_token": "x"}, headers=bearer(mk)).status_code == 403
    assert client.patch(f"/api/admin/bots/{shop['id']}", json={"line_basic_id": "@shop"}, headers=bearer(mk)).status_code == 200
    assert client.post("/api/admin/bots", json={"name": "新店"}, headers=bearer(mk)).status_code == 403
    assert client.get("/api/admin/users", headers=bearer(mk)).status_code == 403

    # Agent: read-only except inbox actions; replies are attributed.
    vid = client.post(f"/api/webchat/{shop['id']}/session", json={}).json()["visitor_id"]
    client.post(f"/api/webchat/{shop['id']}/send", json={"visitor_id": vid, "text": "你好"})
    cid = client.get(f"/api/admin/bots/{shop['id']}/contacts", headers=bearer(ag)).json()[0]["id"]
    assert client.put(f"/api/admin/flows/{shop['welcome_flow_id']}", json={"name": "x"}, headers=bearer(ag)).status_code == 403
    assert client.post(f"/api/admin/bots/{shop['id']}/flows", json={"name": "x"}, headers=bearer(ag)).status_code == 403
    assert client.post(f"/api/admin/contacts/{cid}/tags", json={"add": ["VIP"]}, headers=bearer(ag)).status_code == 200
    assert client.post(f"/api/admin/contacts/{cid}/reply", json={"text": "您好，我是客服"}, headers=bearer(ag)).status_code == 200
    assert client.post(f"/api/admin/contacts/{cid}/status", json={"status": "closed"}, headers=bearer(ag)).status_code == 200
    msgs = client.get(f"/api/admin/contacts/{cid}/messages", headers=bearer(ag)).json()
    reply = next(m for m in msgs if m["sender"] == "agent")
    assert reply["agent_id"] == agent_user["id"] and reply["agent_name"] == "cs"
    other_contact = client.post(f"/api/webchat/{other['id']}/session", json={}).json()
    other_cid = client.get(f"/api/admin/bots/{other['id']}/contacts", headers=ADMIN).json()[0]["id"]
    assert other_contact and client.get(f"/api/admin/contacts/{other_cid}/messages", headers=bearer(ag)).status_code == 403

    # Changing bot access takes effect on the next request; disabling signs the user out.
    client.patch(f"/api/admin/users/{agent_user['id']}", json={"bot_ids": [other["id"]]}, headers=bearer(token))
    assert [b["name"] for b in client.get("/api/admin/bots", headers=bearer(ag)).json()] == ["台中店"]
    client.patch(f"/api/admin/users/{agent_user['id']}", json={"active": False}, headers=bearer(token))
    assert client.get("/api/admin/bots", headers=bearer(ag)).status_code == 401
    assert client.post("/api/auth/login", json={"email": "cs@shop.tw", "password": "user-pass-1"}).status_code == 401


def test_admin_safeguards_and_password_change(client):
    token = setup_admin(client)
    me = client.get("/api/admin/me", headers=bearer(token)).json()["user"]
    assert client.patch(f"/api/admin/users/{me['id']}", json={"role": "agent"}, headers=bearer(token)).status_code == 400
    assert client.delete(f"/api/admin/users/{me['id']}", headers=bearer(token)).status_code == 400
    assert client.post("/api/admin/users", json={"name": "x", "email": "boss@shop.tw", "password": "abcdefgh", "role": "agent"}, headers=bearer(token)).status_code == 400

    second, second_token = add_user(client, token, "ops@shop.tw", "admin", [])
    assert client.patch(f"/api/admin/users/{me['id']}", json={"role": "marketer"}, headers=bearer(second_token)).status_code == 200

    assert client.post("/api/admin/me/password", json={"current": "nope", "new": "new-pass-123"}, headers=bearer(second_token)).status_code == 400
    assert client.post("/api/admin/me/password", json={"current": "user-pass-1", "new": "new-pass-123"}, headers=bearer(second_token)).status_code == 200
    assert client.post("/api/auth/login", json={"email": "ops@shop.tw", "password": "new-pass-123"}).status_code == 200

    # Admin reset of someone else's password ends their sessions.
    client.patch(f"/api/admin/users/{me['id']}", json={"password": "reset-pass-1"}, headers=bearer(second_token))
    assert client.get("/api/admin/me", headers=bearer(token)).status_code == 401


def test_password_hashing():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("scrypt$") and auth.verify_password("correct horse", stored)
    assert not auth.verify_password("wrong", stored) and not auth.verify_password("x", "garbage")
