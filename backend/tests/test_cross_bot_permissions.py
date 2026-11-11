"""Every path parameter in auth._SCOPED must keep a non-admin out of another bot's resources (read and write)."""

import pytest

from app import auth

from .conftest import ADMIN
from .test_accounts import add_user, bearer, reset_login_limits, setup_admin  # noqa: F401  (fixture)
from .test_broadcasts import add_contact, future, iso, post
from .test_campaigns import redeem_setup, say, session, token_from
from .test_flows import make_bot

pytestmark = pytest.mark.usefixtures("cheap_password_hash")  # logins still verify the stored hash; only the scrypt cost is lower


def build_world(client, bot, tag):
    """One resource of every scoped kind inside `bot`; returns {path_param: id}."""
    bid, flow_id = bot["id"], bot["welcome_flow_id"]
    pool, camp = redeem_setup(client, bot, (f"{tag}-001",))  # replaces the welcome graph with a campaign node
    vid, msgs = session(client, bid)
    client.post(f"/api/c/{camp['id']}/redeem", json={"t": token_from(msgs), "code": f"{tag}-001"})
    say(client, bid, vid, "hello", after=msgs[-1]["id"])
    reward = client.get(f"/api/admin/campaigns/{camp['id']}/rewards", headers=ADMIN).json()[0]["id"]
    contact = client.get(f"/api/admin/bots/{bid}/contacts", headers=ADMIN).json()[0]["id"]
    trigger = client.post(f"/api/admin/bots/{bid}/triggers", json={"keywords": [tag], "flow_id": flow_id}, headers=ADMIN).json()["id"]
    tag_id = client.post(f"/api/admin/bots/{bid}/tags", json={"name": f"t-{tag}"}, headers=ADMIN).json()["id"]
    item = client.post(f"/api/admin/bots/{bid}/knowledge", json={"kind": "faq", "title": "q", "content": "a"}, headers=ADMIN).json()["id"]
    journey = client.post(f"/api/admin/bots/{bid}/journeys", json={"name": "j"}, headers=ADMIN).json()["id"]
    link = client.post(f"/api/admin/bots/{bid}/links", json={"name": "l"}, headers=ADMIN).json()["id"]
    add_contact(bid, external_id=f"U-{tag}")
    broadcast = post(client, bid, scheduled_at=iso(future())).json()["id"]
    return {
        "bot_id": bid, "flow_id": flow_id, "trigger_id": trigger, "tag_id": tag_id, "contact_id": contact,
        "campaign_id": camp["id"], "prize_id": camp["prizes"][0]["id"], "pool_id": pool["id"], "reward_id": reward,
        "item_id": item, "journey_id": journey, "link_id": link, "broadcast_id": broadcast,
    }


# param -> (read, write, agent may write, probe). A route is (method, path template using {id}, json body).
# `probe` is a GET path whose answer must not change when a write is refused.
SPEC = {
    "bot_id": (("GET", "/bots/{id}", None), ("PATCH", "/bots/{id}", {"line_basic_id": "@x"}), False, "/bots/{id}"),
    "flow_id": (("GET", "/flows/{id}", None), ("PUT", "/flows/{id}", {"name": "renamed"}), False, "/flows/{id}"),
    "trigger_id": (None, ("PUT", "/triggers/{id}", {"keywords": ["zz"], "flow_id": "{flow_id}"}), False, "/bots/{bot}/triggers"),
    "tag_id": (None, ("DELETE", "/tags/{id}", None), False, "/bots/{bot}/tags"),
    "contact_id": (("GET", "/contacts/{id}", None), ("POST", "/contacts/{id}/tags", {"add": ["VIP"]}), True, "/contacts/{id}"),
    "campaign_id": (("GET", "/campaigns/{id}", None), ("PATCH", "/campaigns/{id}", {"name": "renamed"}), False, "/campaigns/{id}"),
    "prize_id": (None, ("PUT", "/prizes/{id}", {"name": "renamed"}), False, "/campaigns/{campaign_id}"),
    "pool_id": (None, ("POST", "/code-pools/{id}/codes", {"codes": ["NEW-1"]}), False, "/bots/{bot}/code-pools"),
    "reward_id": (None, ("POST", "/rewards/{id}/redeem", None), True, "/campaigns/{campaign_id}/rewards"),
    "item_id": (None, ("PUT", "/knowledge/{id}", {"kind": "faq", "title": "new", "content": "new"}), False, "/bots/{bot}/knowledge"),
    "journey_id": (("GET", "/journeys/{id}", None), ("PATCH", "/journeys/{id}", {"name": "renamed"}), False, "/journeys/{id}"),
    "link_id": (None, ("PUT", "/links/{id}", {"name": "renamed"}), False, "/bots/{bot}/links"),
    "broadcast_id": (None, ("POST", "/broadcasts/{id}/cancel", None), False, "/bots/{bot}/broadcasts"),
}


def test_spec_covers_every_scoped_path_parameter():
    assert set(SPEC) == set(auth._SCOPED)


def fill(value, world, param):
    if isinstance(value, str):
        return value.replace("{id}", str(world[param])).replace("{bot}", str(world["bot_id"])).replace("{campaign_id}", str(world["campaign_id"]))
    if isinstance(value, dict):
        return {k: world["flow_id"] if v == "{flow_id}" else v for k, v in value.items()}
    return value


def call(client, headers, world, param, route):
    method, path, body = route
    return client.request(method, "/api/admin" + fill(path, world, param), json=fill(body, world, param), headers=headers)


def snapshot(client, world, param):
    return client.get("/api/admin" + fill(SPEC[param][3], world, param), headers=ADMIN).json()


@pytest.fixture
def two_bots(client):
    token = setup_admin(client)
    a, b = make_bot(client, "A店"), make_bot(client, "B店")
    worlds = {"a": build_world(client, a, "AAA"), "b": build_world(client, b, "BBB")}
    users = {role: add_user(client, token, f"{role}@shop.tw", role, [a["id"]])[1] for role in ("admin", "marketer", "agent")}
    return worlds, {role: bearer(tok) for role, tok in users.items()}


@pytest.mark.parametrize("role", ["marketer", "agent"])
@pytest.mark.parametrize("param", sorted(SPEC))
def test_non_admin_is_kept_out_of_another_bots_resources(client, two_bots, param, role):
    worlds, heads = two_bots
    own, foreign = worlds["a"], worlds["b"]
    read, write, agent_may_write, _ = SPEC[param]
    h = heads[role]

    before = snapshot(client, foreign, param)
    # Foreign resource: refused for reads and writes, and the refusal changed nothing.
    if read:
        assert call(client, h, foreign, param, read).status_code == 403
    assert call(client, h, foreign, param, write).status_code == 403
    assert snapshot(client, foreign, param) == before

    # Control: the same routes on the user's own bot work (so the 403s above are about the bot, not the route or the data).
    if read:
        assert call(client, h, own, param, read).status_code == 200
    expected = 200 if role == "marketer" or agent_may_write else 403
    assert call(client, h, own, param, write).status_code == expected


@pytest.mark.parametrize("param", sorted(SPEC))
def test_admin_user_reaches_every_bot(client, two_bots, param):
    worlds, heads = two_bots
    foreign = worlds["b"]
    read, write, _, _ = SPEC[param]
    if read:
        assert call(client, heads["admin"], foreign, param, read).status_code == 200
    assert call(client, heads["admin"], foreign, param, write).status_code == 200
