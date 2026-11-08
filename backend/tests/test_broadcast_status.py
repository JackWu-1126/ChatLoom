"""Broadcast delivery status: failed / partial / sent, who is counted, what is recorded.

The HTTP layer is a fake that is plugged into the real LineClient / MetaClient (so _post, multicast and send really
run). Every scenario runs on both paths: an immediate send (API) and a scheduled send (run_due_broadcasts).
Rules: sent_count = people with at least one accepted message + WebChat; only accepted messages are recorded as Message;
a connection error counts as not accepted but the error says the message may have arrived.
"""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.channels import line, meta
from app.channels.base import ChannelError
from app.db import SessionLocal
from app.models import Contact, Message

from .conftest import ADMIN
from .test_broadcasts import add_contact, future, get_bc, iso, post, run
from .test_flows import make_bot


class FakeNet:
    """Stands in for httpx.Client. `line_rule(batch_no, payload)` and `meta_rule(recipient_id, message)` return an HTTP
    status, or raise an httpx error. Default: everything is accepted."""

    def __init__(self):
        self.line_calls: list[list[str]] = []
        self.meta_calls: list[tuple[str, dict]] = []
        self.line_rule = lambda n, payload: 200
        self.meta_rule = lambda rid, message: 200

    def post(self, url, json=None, **kw):
        if "multicast" in url:
            n = len(self.line_calls)
            self.line_calls.append(list(json["to"]))  # recorded even when the call then fails
            status = self.line_rule(n, json)
        else:
            self.meta_calls.append((json["recipient"]["id"], json["message"]))
            status = self.meta_rule(json["recipient"]["id"], json["message"])
        return httpx.Response(status, text="refused" if status >= 400 else "{}", request=httpx.Request("POST", url))

    def get(self, url, **kw):
        return httpx.Response(404, request=httpx.Request("GET", url))


@pytest.fixture
def net(monkeypatch):
    fake = FakeNet()
    monkeypatch.setattr(line, "MULTICAST_BATCH", 5)  # 5 instead of 500 per call keeps the multi-batch scenarios small and fast
    line_init, meta_init = line.LineClient.__init__, meta.MetaClient.__init__
    monkeypatch.setattr(line.LineClient, "__init__", lambda self, token, http=None: line_init(self, token, http=fake))
    monkeypatch.setattr(meta.MetaClient, "__init__", lambda self, token, http=None: meta_init(self, token, http=fake))
    return fake


def add_many(bot_id, channel, n, prefix):
    with SessionLocal() as db:
        db.add_all([Contact(bot_id=bot_id, channel=channel, external_id=f"{prefix}{i}") for i in range(n)])
        db.commit()


def setup(client, *, line_n=0, meta_n=0, webchat_n=0, token="PT"):
    bot = make_bot(client)
    if token:
        client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_page_token": token}, headers=ADMIN)
    add_many(bot["id"], "line", line_n, "U")
    add_many(bot["id"], "messenger", meta_n, "M")
    add_many(bot["id"], "webchat", webchat_n, "W")
    return bot["id"]


def message_count(bot_id):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Message).where(Message.bot_id == bot_id, Message.sender == "broadcast"))


def send(client, bot_id, path, **extra):
    """Send one broadcast on the given path and return (status, sent_count, error) as stored in the history."""
    if path == "immediate":
        r = post(client, bot_id, **extra)
        assert r.status_code == 200, r.text  # a channel problem must never turn into a 500 that loses the row
    else:
        when = future()
        post(client, bot_id, scheduled_at=iso(when), **extra)
        assert run(when) == 1
    rows = client.get(f"/api/admin/bots/{bot_id}/broadcasts", headers=ADMIN).json()
    assert len(rows) == 1, "the broadcast record must exist"
    b = rows[0]
    return b["status"], b["sent_count"], b["error"]


PATHS = pytest.mark.parametrize("path", ["immediate", "scheduled"])


def timeout(*a):
    raise httpx.ReadTimeout("slow")


def test_the_real_batch_size_is_500():
    assert line.MULTICAST_BATCH == 500  # the scenarios below shrink it with a fixture


# ---- A4 / A5: LINE connection error on the 2nd batch, Messenger still tried ----------------------------------
# 12 LINE people in batches of 5 (5, 5, 2) stand in for 1200 in batches of 500.


@PATHS
def test_a_line_second_batch_connection_error_messenger_still_sent(client, net, path):
    bot_id = setup(client, line_n=12, meta_n=2)
    net.line_rule = lambda n, p: timeout() if n == 1 else 200
    status, count, error = send(client, bot_id, path)
    assert status == "partial" and count == 7  # first batch (5) + 2 Messenger
    assert len(net.line_calls) == 2  # stops at the first failed batch: the 3rd is never sent
    assert [rid for rid, _ in net.meta_calls] == ["M0", "M1"]  # LINE failing does not stop Messenger
    assert message_count(bot_id) == 7
    assert "可能已送達" in error and "LINE" in error
    assert "slow" not in error  # httpx messages can hold URLs/tokens: only the type is kept


@PATHS
def test_line_connection_error_on_first_call_is_failed_and_says_maybe_delivered(client, net, path):
    bot_id = setup(client, line_n=3)
    net.line_rule = lambda n, p: timeout()
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 0, 0)
    assert "連線失敗" in error and "可能已送達" in error


# ---- B1..B8 ---------------------------------------------------------------------------------------------------


@PATHS
def test_b1_messenger_all_refused_is_failed(client, net, path):
    bot_id = setup(client, meta_n=3)
    net.meta_rule = lambda rid, m: 400
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 0, 0)
    assert "Messenger/Instagram 3 人未送達" in error


@PATHS
def test_b2_messenger_one_of_three_refused_is_partial(client, net, path):
    bot_id = setup(client, meta_n=3)
    net.meta_rule = lambda rid, m: 400 if rid == "M1" else 200
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 2, 2)
    assert "Messenger/Instagram 1 人未送達" in error


@PATHS
def test_b3_line_second_batch_refused_is_partial_500(client, net, path):
    bot_id = setup(client, line_n=12)
    net.line_rule = lambda n, p: 400 if n == 1 else 200
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 5, 5)
    assert len(net.line_calls) == 2 and len(net.line_calls[0]) == 5 and len(net.line_calls[1]) == 5
    # 7 = the refused batch + the batch that was never sent; "未確認送達", not "未送達": after a timeout the failed batch may have arrived
    assert "已確認 5 人收到" in error and "其餘 7 人未確認送達" in error
    with SessionLocal() as db:  # the people recorded are exactly the first batch
        ids = set(db.scalars(select(Contact.external_id).join(Message, Message.contact_id == Contact.id).where(Message.sender == "broadcast")))
    assert ids == set(net.line_calls[0])


@PATHS
def test_b4_line_refused_messenger_and_webchat_ok_is_partial(client, net, path):
    bot_id = setup(client, line_n=3, meta_n=1, webchat_n=1)
    net.line_rule = lambda n, p: 400
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 2, 2)
    assert len(net.meta_calls) == 1


@PATHS
def test_b5_line_ok_messenger_all_refused_is_partial(client, net, path):
    bot_id = setup(client, line_n=3, meta_n=2)
    net.meta_rule = lambda rid, m: 400
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 3, 3)
    assert "Messenger/Instagram 2 人未送達" in error


@PATHS
def test_b6_image_accepted_text_refused_counts_person_but_is_partial(client, net, path):
    bot_id = setup(client, meta_n=1)
    net.meta_rule = lambda rid, m: 200 if "attachment" in m else 400
    status, count, error = send(client, bot_id, path, image_url="https://example.test/a.png")
    assert (status, count) == ("partial", 1)  # the person is counted, and still not "sent"
    assert message_count(bot_id) == 1  # only the image was accepted, so only the image is recorded
    with SessionLocal() as db:
        assert db.scalar(select(Message.body)).get("type") == "image"
    assert "1 人只收到部分內容" in error
    assert "未送達" not in error  # nobody got nothing


@PATHS
def test_b7_messenger_connection_error_does_not_stop_others(client, net, path):
    bot_id = setup(client, line_n=2, meta_n=3)
    net.meta_rule = lambda rid, m: timeout() if rid == "M1" else 200
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 4, 4)
    assert [rid for rid, _ in net.meta_calls] == ["M0", "M1", "M2"]  # M2 still got its message
    assert "Messenger/Instagram 1 人未送達" in error and "可能已送達" in error
    assert "其中 1 人因連線或傳送錯誤，結果不明，可能已送達" in error  # the summary line, not just the per-person message


@PATHS
def test_b7_error_never_contains_the_access_token(client, net, path):
    bot_id = setup(client, meta_n=2, token="SECRET-PT")
    net.meta_rule = lambda rid, m: (_ for _ in ()).throw(httpx.ConnectError("https://graph/me/messages?access_token=SECRET-PT")) if rid == "M0" else 200
    status, count, error = send(client, bot_id, path)
    assert (status, count) == ("partial", 1)
    assert "SECRET-PT" not in error and "ConnectError" in error


@PATHS
def test_b8_no_meta_token_is_failed(client, net, path):
    bot_id = setup(client, meta_n=2, token="")
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 0, 0)
    assert "Messenger/Instagram 2 人未送達" in error and "token" in error
    assert net.meta_calls == []


@PATHS
def test_all_accepted_is_sent_with_empty_error(client, net, path):
    bot_id = setup(client, line_n=3, meta_n=2, webchat_n=1)
    status, count, error = send(client, bot_id, path, image_url="https://example.test/a.png")
    assert (status, count, error) == ("sent", 6, "")
    assert message_count(bot_id) == 12  # image + text each


# An empty audience used to end as "sent 0 people". It is now refused (immediate and when scheduling) or ends as failed
# when the audience emptied by the time it was due: see test_broadcast_schedule_guards.py.


# ---- the clients: httpx errors become ChannelError ------------------------------------------------------------


def broken_http(message="t/o"):
    def handler(request):
        raise httpx.ConnectTimeout(message, request=request)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("call", ["reply", "push", "multicast"])
def test_line_client_turns_httpx_error_into_line_error(call):
    c = line.LineClient("tok", http=broken_http())
    msgs = [{"type": "text", "text": "x"}]
    with pytest.raises(line.LineError) as e:
        {"reply": lambda: c.reply("rt", msgs), "push": lambda: c.push("U1", msgs), "multicast": lambda: c.multicast(["U1"], msgs)}[call]()
    assert isinstance(e.value, ChannelError) and e.value.uncertain
    assert "連線失敗" in str(e.value) and "可能已送達" in str(e.value)


def test_meta_client_turns_httpx_error_into_meta_error():
    c = meta.MetaClient("secret-token", http=broken_http("https://graph/me/messages?access_token=secret-token"))
    with pytest.raises(meta.MetaError) as e:
        c.send("M1", [{"text": "x"}], reply=False)
    assert isinstance(e.value, ChannelError) and e.value.uncertain and e.value.accepted_count == 0
    assert "連線失敗" in str(e.value) and "可能已送達" in str(e.value)
    assert "secret-token" not in str(e.value) and "ConnectTimeout" in str(e.value)  # the type is kept, the (token-bearing) message is not


def test_line_multicast_reports_who_was_reached_when_a_later_message_call_fails(monkeypatch):
    monkeypatch.setattr(line, "MULTICAST_BATCH", 5)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(400 if len(calls) == 2 else 200, text="no")

    c = line.LineClient("tok", http=httpx.Client(transport=httpx.MockTransport(handler)))
    msgs = [{"type": "text", "text": str(i)} for i in range(7)]  # two calls per batch (5 + 2)
    with pytest.raises(line.LineError) as e:
        c.multicast([f"U{i}" for i in range(10)], msgs)
    assert len(e.value.accepted_ids) == 5 and len(e.value.partial_ids) == 5 and e.value.accepted_count == 5
    assert len(calls) == 2


def test_meta_send_reports_how_many_messages_were_accepted():
    n = []

    def handler(request):
        n.append(1)
        return httpx.Response(200 if len(n) == 1 else 400, text="no")

    c = meta.MetaClient("tok", http=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(meta.MetaError) as e:
        c.send("M1", [{"text": "a"}, {"text": "b"}], reply=False)
    assert e.value.accepted_count == 1 and not e.value.uncertain


def test_bare_channel_error_still_means_no_progress():
    e = line.LineError("down")
    assert str(e) == "down" and e.accepted_ids == [] and e.partial_ids == [] and e.accepted_count == 0 and not e.uncertain


# ---- other callers of the clients: what an httpx error does now -------------------------------------------------


class BrokenNet:
    """Every request times out; counts the attempts so a test can prove the code under test really tried to send."""

    def __init__(self):
        self.posts = 0

    def post(self, url, **kw):
        self.posts += 1
        raise httpx.ReadTimeout("t/o")

    def get(self, url, **kw):
        raise httpx.ReadTimeout("t/o")


def test_webhook_reply_failure_by_connection_error_still_answers_200(client, monkeypatch):
    """public.py catches LineError around reply(); a timeout used to escape as a 500, now it is logged like a 4xx."""
    import base64
    import hashlib
    import hmac
    import json as jsonlib

    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_channel_secret": "sec", "line_access_token": "tok"}, headers=ADMIN)
    dead, init = BrokenNet(), line.LineClient.__init__
    monkeypatch.setattr(line.LineClient, "__init__", lambda self, token, http=None: init(self, token, http=dead))
    body = jsonlib.dumps({"events": [{"type": "follow", "replyToken": "rt", "source": {"type": "user", "userId": "U1"}}]}).encode()  # the welcome flow answers a follow
    sig = base64.b64encode(hmac.new(b"sec", body, hashlib.sha256).digest()).decode()
    r = client.post(f"/webhook/line/{bot['id']}", content=body, headers={"X-Line-Signature": sig})
    assert r.status_code == 200
    assert dead.posts == 1  # the reply was really attempted
    with SessionLocal() as db:  # the event and the bot's answer were stored before the reply was attempted
        assert db.scalar(select(func.count()).select_from(Message).where(Message.direction == "out", Message.sender == "bot")) >= 1


def test_meta_webhook_reply_failure_by_connection_error_still_answers_200(client, monkeypatch):
    import hashlib
    import hmac
    import json as jsonlib

    bot = make_bot(client)
    client.patch(f"/api/admin/bots/{bot['id']}", json={"meta_app_secret": "sec", "meta_page_token": "PT"}, headers=ADMIN)
    client.post(f"/api/admin/bots/{bot['id']}/triggers", json={"keywords": ["你好"], "match": "contains", "flow_id": bot["welcome_flow_id"]}, headers=ADMIN)
    dead, init = BrokenNet(), meta.MetaClient.__init__
    monkeypatch.setattr(meta.MetaClient, "__init__", lambda self, token, http=None: init(self, token, http=dead))
    body = jsonlib.dumps({"object": "page", "entry": [{"id": "PAGE", "messaging": [{"sender": {"id": "M1"}, "message": {"text": "你好"}}]}]}).encode()
    sig = "sha256=" + hmac.new(b"sec", body, hashlib.sha256).hexdigest()
    r = client.post(f"/webhook/meta/{bot['id']}", content=body, headers={"X-Hub-Signature-256": sig})
    assert r.status_code == 200
    assert dead.posts >= 1  # the reply was really attempted
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Message).where(Message.direction == "out", Message.sender == "bot")) >= 1


def test_push_connection_error_is_channel_error_so_callers_that_catch_it_cope(client, monkeypatch):
    """conversation.deliver (used by journeys, agent replies, notify) now raises ChannelError for a timeout and records nothing."""
    from app.conversation import deliver
    from app.models import Bot

    bot_id = setup(client, line_n=1)
    dead, init = BrokenNet(), line.LineClient.__init__
    monkeypatch.setattr(line.LineClient, "__init__", lambda self, token, http=None: init(self, token, http=dead))
    with SessionLocal() as db:
        contact = db.scalar(select(Contact).where(Contact.bot_id == bot_id))
        with pytest.raises(ChannelError):
            deliver(db, db.get(Bot, bot_id), contact, [{"type": "text", "text": "x", "buttons": []}], sender="journey")
        assert db.scalar(select(func.count()).select_from(Message).where(Message.sender == "journey")) == 0


# ---- exceptions that are neither httpx errors nor ChannelError ---------------------------------------------------
# They used to turn an immediate send into a 500 (record lost, but people already reached) or a scheduled one into
# "failed" with 0 people, and the other channel was never tried. The clients now convert them: only the type is kept.


@PATHS
def test_line_token_httpx_cannot_encode_fails_only_line_and_leaks_nothing(client, path):
    """A zero-width character in the token makes httpx raise UnicodeEncodeError while building the request: real client, no network."""
    bot_id = setup(client, line_n=2)
    token = "tok​en"
    assert client.patch(f"/api/admin/bots/{bot_id}", json={"line_access_token": token}, headers=ADMIN).status_code == 200
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 0, 0)
    assert "UnicodeEncodeError" in error and "可能已送達" in error
    assert "tok" not in error and "​" not in error


@PATHS
def test_line_token_encoding_error_does_not_stop_the_other_channels(client, path):
    bot_id = setup(client, line_n=2, meta_n=0, webchat_n=1)
    client.patch(f"/api/admin/bots/{bot_id}", json={"line_access_token": "tok​en"}, headers=ADMIN)
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 1, 1)  # WebChat still reached


@PATHS
def test_line_non_httpx_exception_still_lets_messenger_go(client, net, path):
    bot_id = setup(client, line_n=2, meta_n=2)
    net.line_rule = lambda n, p: (_ for _ in ()).throw(OSError("SECRET-in-message"))
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 2, 2)
    assert len(net.meta_calls) == 2
    assert "OSError" in error and "SECRET-in-message" not in error


@PATHS
def test_one_messenger_contact_raising_a_non_httpx_exception_does_not_stop_the_rest(client, net, path):
    bot_id = setup(client, line_n=2, meta_n=3, token="SECRET-PT")
    net.meta_rule = lambda rid, m: (_ for _ in ()).throw(httpx.InvalidURL("bad https://x?access_token=SECRET-PT")) if rid == "M1" else 200
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("partial", 4, 4)
    assert [rid for rid, _ in net.meta_calls] == ["M0", "M1", "M2"]
    assert "InvalidURL" in error and "SECRET-PT" not in error and "Messenger/Instagram 1 人未送達" in error


@PATHS
def test_building_the_http_client_failing_is_a_send_failure_not_a_crash(client, monkeypatch, path):
    bot_id = setup(client, line_n=1, meta_n=1)

    def cannot_build(*a, **k):
        raise OSError("CA bundle at /secret/path unreadable")

    monkeypatch.setattr(httpx, "Client", cannot_build)  # restored after the test; the app's TestClient already exists
    status, count, error = send(client, bot_id, path)
    assert (status, count, message_count(bot_id)) == ("failed", 0, 0)
    assert "OSError" in error and "/secret/path" not in error and "Messenger/Instagram 1 人未送達" in error
