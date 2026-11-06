"""What a journey send does when the channel answers badly. These tests lock the behavior from BEFORE ChannelError covered
connection errors, and must pass unchanged on that older code too (they only use the public API and the `http=` argument of
the clients):
  - an error answer (HTTP 4xx) is recorded as a `fail` event and the run moves on;
  - no answer at all (timeout, reset) or any other exception is NOT recorded: it escapes, the tick ends, the run stays
    active and is tried again on the next tick.
"""

import httpx
import pytest
from sqlalchemy import select

from app import journeys as jr
from app.channels import line, meta
from app.db import SessionLocal
from app.models import Contact, JourneyEvent, JourneyRun

from .conftest import ADMIN
from .test_flows import edge, make_bot
from .test_growth import make_journey, node


class Net:
    """Fake httpx.Client for both channels. `rule(kind, n, payload)` -> status code or raises; kind is "line" or "meta",
    n counts the calls of that kind (0-based). Calls are recorded before the rule runs."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.rule = lambda kind, n, payload: 200

    def post(self, url, json=None, **kw):
        kind = "line" if "/v2/bot/message/" in url else "meta"
        n = sum(1 for k, _ in self.calls if k == kind)
        self.calls.append((kind, json))
        status = self.rule(kind, n, json)
        return httpx.Response(status, text="no" if status >= 400 else "{}", request=httpx.Request("POST", url))

    def get(self, url, **kw):
        return httpx.Response(404, request=httpx.Request("GET", url))


@pytest.fixture
def net(monkeypatch):
    fake = Net()
    line_init, meta_init = line.LineClient.__init__, meta.MetaClient.__init__
    monkeypatch.setattr(line.LineClient, "__init__", lambda self, token, http=None: line_init(self, token, http=fake))
    monkeypatch.setattr(meta.MetaClient, "__init__", lambda self, token, http=None: meta_init(self, token, http=fake))
    return fake


def timeout(*a):
    raise httpx.ReadTimeout("slow")


def oserror(*a):
    raise OSError("socket gone")


def setup(client, channel, n, **send):
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_page_token": "PT", "line_access_token": "tok"}, headers=ADMIN)
    with SessionLocal() as db:
        db.add_all([Contact(bot_id=bot["id"], channel=channel, external_id=f"X{i}") for i in range(n)])
        db.commit()
    j = make_journey(client, bot["id"], [node("t", "trigger", event="manual"), node("s", "send", text="哈囉", **send)], [edge("t", "s")])
    r = client.post(f"/api/admin/journeys/{j['id']}/enroll", json={"conditions": [{"kind": "channel", "value": channel}]}, headers=ADMIN)
    assert r.json() == {"matched": n, "added": n}
    return bot["id"]


def tick():
    jr.scheduler_tick(SessionLocal)


def runs():
    with SessionLocal() as db:
        return [r.status for r in db.scalars(select(JourneyRun).order_by(JourneyRun.id))]


def events():
    with SessionLocal() as db:
        return [e.kind for e in db.scalars(select(JourneyEvent).where(JourneyEvent.node_id == "s").order_by(JourneyEvent.id)) if e.kind in ("send", "fail")]


CHANNELS = pytest.mark.parametrize("channel", ["line", "messenger"])


@CHANNELS
def test_all_timeouts_leave_runs_active_without_fail_events_and_recovery_sends_all(client, net, channel):
    setup(client, channel, 4)
    net.rule = timeout
    tick()
    assert runs() == ["active"] * 4
    assert events() == []  # no "fail", no "send"
    net.calls.clear()
    net.rule = lambda kind, n, payload: 200
    tick()
    assert "active" not in runs() and events() == ["send"] * 4
    assert len(net.calls) == 4  # one message for each of the 4 people, after the network came back


@CHANNELS
def test_other_exceptions_behave_like_a_timeout(client, net, channel):
    setup(client, channel, 2)
    net.rule = oserror
    tick()
    assert runs() == ["active"] * 2 and events() == []


@CHANNELS
def test_error_answer_is_recorded_as_fail_and_the_run_moves_on(client, net, channel):
    setup(client, channel, 4)
    net.rule = lambda kind, n, payload: 400
    tick()
    assert "active" not in runs()
    assert events().count("fail") == 4 and "send" not in events()
    assert len(net.calls) == 4  # not retried


def test_meta_second_message_timeout_keeps_the_run_active_and_retries_it(client, net):
    """Image accepted, text times out: the run is retried from the start (so the image goes out twice, as before)."""
    setup(client, "messenger", 1, image_url="https://example.test/a.png")
    net.rule = lambda kind, n, payload: timeout() if n == 1 else 200
    tick()
    assert runs() == ["active"] and events() == []
    assert ["attachment" in p["message"] for _, p in net.calls] == [True, False]
    net.rule = lambda kind, n, payload: 200
    tick()
    assert "active" not in runs() and events() == ["send"]
    assert ["attachment" in p["message"] for _, p in net.calls] == [True, False, True, False]


def test_meta_second_message_error_answer_is_a_fail_event_and_not_retried(client, net):
    setup(client, "messenger", 1, image_url="https://example.test/a.png")
    net.rule = lambda kind, n, payload: 400 if n == 1 else 200
    tick()
    assert "active" not in runs() and events() == ["fail"]
    assert len(net.calls) == 2
