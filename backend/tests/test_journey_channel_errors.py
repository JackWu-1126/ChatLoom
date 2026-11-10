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


def test_second_send_timeout_does_not_strand_the_run_and_does_not_resend_the_first(client, net):
    """First send is committed by deliver(); the second times out. The run must stay findable by run_due (not active with
    wake_at NULL), must not send the first message again, and must send the second once the network is back."""
    from datetime import timedelta

    from app.models import utcnow

    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_access_token": "tok"}, headers=ADMIN)
    with SessionLocal() as db:
        db.add(Contact(bot_id=bot["id"], channel="line", external_id="U1"))
        db.commit()
    j = make_journey(
        client, bot["id"],
        [node("t", "trigger", event="manual"), node("s1", "send", text="一"), node("s2", "send", text="二")],
        [edge("t", "s1"), edge("s1", "s2")],
    )
    client.post(f"/api/admin/journeys/{j['id']}/enroll", json={"conditions": [{"kind": "channel", "value": "line"}]}, headers=ADMIN)
    net.rule = lambda kind, n, payload: timeout() if n == 1 else 200
    tick()  # scheduler_tick swallows the error and rolls back
    assert [p["messages"][0]["text"] for _, p in net.calls] == ["一", "二"]  # the second call is the one that timed out
    with SessionLocal() as db:
        run = db.scalar(select(JourneyRun))
        assert run.status == "active" and run.wake_at is not None and run.node_id == "s2"
        assert [e.kind for e in db.scalars(select(JourneyEvent).where(JourneyEvent.node_id == "s1")) if e.kind in ("send", "fail")] == ["send"]
    net.rule = lambda kind, n, payload: 200
    net.calls.clear()
    with SessionLocal() as db:
        assert jr.run_due(db, now=utcnow() + timedelta(minutes=6)) == 1
    assert [p["messages"][0]["text"] for _, p in net.calls] == ["二"]  # "一" is not sent again
    assert "active" not in runs()


def test_a_failure_after_the_last_send_does_not_leave_the_run_active_without_a_wake_time(client, net, monkeypatch):
    """deliver() commits. If the last send is accepted and something later in the same pass breaks, the committed run must
    already be finished, not active with wake_at NULL (it would be stuck forever, and never retried)."""
    setup(client, "line", 1)
    real = jr._event

    def boom(db, run, node_id, kind, **data):
        if kind == "done":
            raise RuntimeError("after the last send")
        return real(db, run, node_id, kind, **data)

    monkeypatch.setattr(jr, "_event", boom)
    with SessionLocal() as db:
        with pytest.raises(RuntimeError):
            jr.run_due(db)
        db.rollback()
    assert len(net.calls) == 1
    with SessionLocal() as db:
        run = db.scalar(select(JourneyRun))
        assert run.status == "done" and run.wake_at is None


def two_send_journey(client, extra_nodes=(), extra_edges=()):
    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_access_token": "tok"}, headers=ADMIN)
    with SessionLocal() as db:
        db.add(Contact(bot_id=bot["id"], channel="line", external_id="U1"))
        db.commit()
    j = make_journey(
        client, bot["id"],
        [node("t", "trigger", event="manual"), node("s1", "send", text="一"), node("s2", "send", text="二"), *extra_nodes],
        [edge("t", "s1"), edge("s1", "s2"), *extra_edges],
    )
    client.post(f"/api/admin/journeys/{j['id']}/enroll", json={"conditions": [{"kind": "channel", "value": "line"}]}, headers=ADMIN)


def texts_sent(net):
    return [p["messages"][0]["text"] for _, p in net.calls]


def test_another_worker_cannot_claim_the_run_while_the_first_is_still_sending(client, net, monkeypatch):
    """deliver() commits, which drops run_due's row lock. Right after the first send is accepted, a second worker (another
    session) runs run_due: it must find nothing, so the second message goes out once."""
    import app.conversation as conv

    two_send_journey(client)
    real, other = conv.deliver, []

    def deliver_then_other_worker(*a, **kw):
        real(*a, **kw)
        if not other:
            with SessionLocal() as db2:
                other.append(jr.run_due(db2))

    monkeypatch.setattr(conv, "deliver", deliver_then_other_worker)
    tick()
    assert other == [0]
    assert texts_sent(net) == ["一", "二"]
    assert runs() == ["done"]


def test_a_worker_that_dies_after_a_send_is_continued_after_the_lease_without_resending(client, net, monkeypatch):
    from datetime import timedelta

    from app.models import utcnow

    import app.conversation as conv

    two_send_journey(client)
    real = conv.deliver

    def deliver_then_die(*a, **kw):
        real(*a, **kw)
        raise RuntimeError("process died")

    monkeypatch.setattr(conv, "deliver", deliver_then_die)
    with SessionLocal() as db:
        with pytest.raises(RuntimeError):
            jr.run_due(db)
        db.rollback()
    monkeypatch.setattr(conv, "deliver", real)
    assert texts_sent(net) == ["一"]
    with SessionLocal() as db:
        assert jr.run_due(db) == 0  # inside the lease
        assert jr.run_due(db, now=utcnow() + timedelta(minutes=4)) == 0
        assert jr.run_due(db, now=utcnow() + timedelta(minutes=6)) == 1
    assert texts_sent(net) == ["一", "二"]
    assert runs() == ["done"]


def test_a_finished_pass_leaves_no_lease_behind(client, net):
    """After a send followed by a wait, wake_at is the wait's time; after the last send the run is done with no wake time."""
    from datetime import timedelta

    from app.models import utcnow

    two_send_journey(client, [node("w", "wait", mode="duration", amount=2, unit="hours"), node("s3", "send", text="三")], [edge("s2", "w"), edge("w", "s3")])
    tick()
    with SessionLocal() as db:
        run = db.scalar(select(JourneyRun))
        assert run.status == "active" and run.node_id == "w" and run.data.get("waited") == "w"
        assert timedelta(minutes=110) < run.wake_at - utcnow() < timedelta(minutes=130)  # the wait, not the 5-minute lease
        assert jr.run_due(db, now=utcnow() + timedelta(minutes=10)) == 0
        assert jr.run_due(db, now=utcnow() + timedelta(minutes=130)) == 1
    assert texts_sent(net) == ["一", "二", "三"]
    with SessionLocal() as db:
        run = db.scalar(select(JourneyRun))
        assert run.status == "done" and run.wake_at is None


def test_a_worker_whose_lease_ran_out_stops_when_another_worker_has_taken_the_run(client, net, monkeypatch):
    """A is slow: its lease runs out and worker B continues the run (sends the second message). When A comes back it must notice
    and stop, not send the second message again or overwrite B's state."""
    from datetime import timedelta

    from app.models import utcnow

    import app.conversation as conv

    two_send_journey(client)
    real, other = conv.deliver, []

    def deliver_then_lease_expires(*a, **kw):
        real(*a, **kw)
        if not other:
            other.append(None)  # B's own sends come through here too
            with SessionLocal() as db2:
                other[0] = jr.run_due(db2, now=utcnow() + timedelta(minutes=6))

    monkeypatch.setattr(conv, "deliver", deliver_then_lease_expires)
    tick()
    assert other == [1]
    assert texts_sent(net) == ["一", "二"]
    assert runs() == ["done"]
