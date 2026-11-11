"""Guards that had no test of their own: channel secrets, sessions, redeem failure limit, campaign window, survey once."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import campaigns as cp
from app.db import SessionLocal
from app.models import AuthSession, Bot, Code, Entry, User

from .conftest import ADMIN
from .test_accounts import add_user, bearer, reset_login_limits, setup_admin  # noqa: F401  (fixture)
from .test_campaigns import create, redeem_setup, say, session, texts, token_from, welcome_with
from .test_flows import make_bot

pytestmark = pytest.mark.usefixtures("cheap_password_hash")  # logins still verify the stored hash; only the scrypt cost is lower

# ---- 2. a marketer cannot change channel secrets ---------------------------------------------------------------

SECRET_FIELDS = ("line_channel_secret", "line_access_token", "meta_page_token", "meta_app_secret")


def stored_secrets(bot_id):
    with SessionLocal() as db:
        bot = db.get(Bot, bot_id)
        db.refresh(bot)
        return {f: getattr(bot, f) for f in SECRET_FIELDS}


@pytest.mark.parametrize("field", SECRET_FIELDS)
def test_marketer_cannot_change_a_channel_secret_but_admin_can(client, field):
    token = setup_admin(client)
    bot = make_bot(client)
    _, mk = add_user(client, token, "mk@shop.tw", "marketer", [bot["id"]])
    url = f"/api/admin/bots/{bot['id']}"
    assert client.patch(url, json={field: "old-value"}, headers=ADMIN).status_code == 200

    r = client.patch(url, json={field: "hacked"}, headers=bearer(mk))
    assert r.status_code == 403
    assert client.patch(url, json={field: ""}, headers=bearer(mk)).status_code == 403  # clearing is a change too
    assert client.patch(url, json={field: "hacked", "line_basic_id": "@ok"}, headers=bearer(mk)).status_code == 403  # nor smuggled along
    assert stored_secrets(bot["id"])[field] == "old-value"
    assert client.get(url, headers=ADMIN).json()["line_basic_id"] == ""  # the whole request was refused

    # Control: the marketer's other edits work, and an admin session may change the secret.
    assert client.patch(url, json={"line_basic_id": "@ok"}, headers=bearer(mk)).status_code == 200
    _, boss = add_user(client, token, "boss2@shop.tw", "admin", [])
    assert client.patch(url, json={field: "new-value"}, headers=bearer(boss)).status_code == 200
    assert stored_secrets(bot["id"])[field] == "new-value"


# ---- 3. sessions ------------------------------------------------------------------------------------------------


def test_expired_session_is_refused_and_a_live_one_works(client):
    token = setup_admin(client)
    _, ag = add_user(client, token, "cs@shop.tw", "agent", [])
    assert client.get("/api/admin/me", headers=bearer(ag)).status_code == 200
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == "cs@shop.tw"))
        row = db.scalar(select(AuthSession).where(AuthSession.user_id == user.id))
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert client.get("/api/admin/me", headers=bearer(ag)).status_code == 401
    assert client.get("/api/admin/bots", headers=bearer(ag)).status_code == 401
    assert client.get("/api/admin/me", headers=bearer(token)).status_code == 200  # other sessions are not affected
    # Logging in again gives a working session.
    again = client.post("/api/auth/login", json={"email": "cs@shop.tw", "password": "user-pass-1"}).json()["token"]
    assert client.get("/api/admin/me", headers=bearer(again)).status_code == 200


def test_session_of_a_deactivated_account_is_refused_even_if_unexpired(client):
    token = setup_admin(client)
    _, mk = add_user(client, token, "mk@shop.tw", "marketer", [])
    assert client.get("/api/admin/me", headers=bearer(mk)).status_code == 200
    with SessionLocal() as db:  # straight in the database, not through the users API
        db.scalar(select(User).where(User.email == "mk@shop.tw")).active = False
        db.commit()
    assert client.get("/api/admin/me", headers=bearer(mk)).status_code == 401
    assert client.post("/api/auth/login", json={"email": "mk@shop.tw", "password": "user-pass-1"}).status_code == 401
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == "mk@shop.tw")).active = True
        db.commit()
    assert client.get("/api/admin/me", headers=bearer(mk)).status_code == 200  # only the flag mattered


# ---- 4. serial-number failure limit ----------------------------------------------------------------------------


def redeem_page(client, camp, token, code):
    return client.post(f"/api/c/{camp['id']}/redeem", json={"t": token, "code": code})


def fail_n(client, camp, token, n):
    for _ in range(n):
        r = redeem_page(client, camp, token, "WRONG")
        assert r.status_code == 400 and r.json()["detail"] == "序號無效或已被使用"


def code_used(code):
    with SessionLocal() as db:
        return db.scalar(select(Code).where(Code.code == code)).used_at is not None


def test_redeem_still_works_one_failure_below_the_daily_limit(client):
    bot = make_bot(client)
    _, camp = redeem_setup(client, bot)
    _, msgs = session(client, bot["id"])
    token = token_from(msgs)
    fail_n(client, camp, token, cp.MAX_REDEEM_FAILS_PER_DAY - 1)
    r = redeem_page(client, camp, token, "AAA-001")
    assert r.status_code == 200 and r.json()["reward"]
    assert code_used("AAA-001")


def test_redeem_refuses_even_the_right_code_after_the_daily_failure_limit(client):
    bot = make_bot(client)
    _, camp = redeem_setup(client, bot)
    vid, msgs = session(client, bot["id"])
    token = token_from(msgs)
    fail_n(client, camp, token, cp.MAX_REDEEM_FAILS_PER_DAY)
    r = redeem_page(client, camp, token, "AAA-001")
    assert r.status_code == 400 and r.json()["detail"] == "今天輸入錯誤次數太多，請明天再試" and "reward" not in r.json()
    assert not code_used("AAA-001")
    # The chat path shares the limit.
    msgs = say(client, bot["id"], vid, "序號 AAA-001", after=msgs[-1]["id"])
    assert texts(msgs) == ["今天輸入錯誤次數太多，請明天再試"]
    assert not code_used("AAA-001")
    # The limit is per person: a new visitor can still redeem.
    _, other_msgs = session(client, bot["id"])
    assert redeem_page(client, camp, token_from(other_msgs), "AAA-001").status_code == 200


def fail_all_at(client, camp, token, when):
    fail_n(client, camp, token, cp.MAX_REDEEM_FAILS_PER_DAY)
    with SessionLocal() as db:
        for entry in db.scalars(select(Entry).where(Entry.kind == "redeem_fail")):
            entry.created_at = when
        db.commit()


# "Now" is fixed at 03:00 on 2030-01-02 in Taipei (UTC+8) = 19:00 UTC on 2030-01-01, so the UTC date and the local date differ.
# The local day therefore began at 2030-01-01 16:00:00 UTC. These instants are written out on purpose, not computed with the code under test.
NOW = datetime(2030, 1, 1, 19, 0, tzinfo=timezone.utc)
LOCAL_MIDNIGHT = datetime(2030, 1, 1, 16, 0, 0, tzinfo=timezone.utc)
LAST_SECOND_OF_YESTERDAY = datetime(2030, 1, 1, 15, 59, 59, tzinfo=timezone.utc)


@pytest.fixture
def taipei_ten_am(monkeypatch):
    monkeypatch.setattr(cp, "utcnow", lambda: NOW)
    monkeypatch.setattr(cp, "_LOCAL", timezone(timedelta(hours=8)))  # whatever CHATLOOM_UTC_OFFSET_HOURS says


def test_failures_from_the_last_second_of_yesterday_do_not_count(client, taipei_ten_am):
    bot = make_bot(client)
    _, camp = redeem_setup(client, bot)
    _, msgs = session(client, bot["id"])
    token = token_from(msgs)
    fail_all_at(client, camp, token, LAST_SECOND_OF_YESTERDAY)
    assert redeem_page(client, camp, token, "AAA-001").status_code == 200


def test_failures_from_the_first_instant_of_today_count(client, taipei_ten_am):
    bot = make_bot(client)
    _, camp = redeem_setup(client, bot)
    _, msgs = session(client, bot["id"])
    token = token_from(msgs)
    fail_all_at(client, camp, token, LOCAL_MIDNIGHT)
    r = redeem_page(client, camp, token, "AAA-001")
    assert r.status_code == 400 and r.json()["detail"] == "今天輸入錯誤次數太多，請明天再試"
    assert not code_used("AAA-001")


# ---- 5. campaign window and survey once ------------------------------------------------------------------------


def iso(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


@pytest.mark.parametrize("starts,ends,ok,detail", [
    (timedelta(hours=1), timedelta(hours=2), False, "活動尚未開始"),
    (-timedelta(hours=2), -timedelta(hours=1), False, "活動已結束"),
    (-timedelta(hours=1), timedelta(hours=1), True, ""),
    (None, None, True, ""),
])
def test_campaign_window_is_enforced_on_the_page(client, starts, ends, ok, detail):
    bot = make_bot(client)
    _, camp = redeem_setup(client, bot)
    client.patch(f"/api/admin/campaigns/{camp['id']}", json={"starts_at": iso(starts) if starts else None, "ends_at": iso(ends) if ends else None}, headers=ADMIN)
    _, msgs = session(client, bot["id"])
    r = redeem_page(client, camp, token_from(msgs), "AAA-001")
    if ok:
        assert r.status_code == 200 and code_used("AAA-001")
    else:
        assert r.status_code == 400 and r.json()["detail"] == detail
        assert not code_used("AAA-001")
        assert client.get(f"/api/admin/campaigns/{camp['id']}", headers=ADMIN).json()["closed_reason"] == detail


def test_ensure_open_boundaries(monkeypatch):
    now = datetime(2030, 1, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(cp, "utcnow", lambda: now)

    def camp(**kw):  # naive datetimes, the way SQLite hands them back
        return SimpleNamespace(**{"active": True, "starts_at": None, "ends_at": None, **kw})

    cp.ensure_open(camp(starts_at=now.replace(tzinfo=None)))  # exactly at the start: open
    cp.ensure_open(camp(ends_at=now.replace(tzinfo=None)))  # exactly at the end: still open
    with pytest.raises(cp.CampaignError, match="尚未開始"):
        cp.ensure_open(camp(starts_at=(now + timedelta(seconds=1)).replace(tzinfo=None)))
    with pytest.raises(cp.CampaignError, match="已結束"):
        cp.ensure_open(camp(ends_at=(now - timedelta(seconds=1)).replace(tzinfo=None)))
    with pytest.raises(cp.CampaignError, match="未開放"):
        cp.ensure_open(SimpleNamespace(active=False, starts_at=None, ends_at=None))


def survey_setup(client, bot, **settings):
    survey = create(client, bot["id"], "survey", "問卷")
    client.patch(f"/api/admin/campaigns/{survey['id']}", json={"settings": {**survey["settings"], **settings}}, headers=ADMIN)
    welcome_with(client, bot, survey["id"])
    client.post(f"/api/admin/bots/{bot['id']}/triggers", json={"keywords": ["問卷"], "flow_id": bot["welcome_flow_id"]}, headers=ADMIN)
    return survey


def finish_survey(client, bot, vid, msgs):
    """Answer the starter survey (name, then the first choice) from the message that asked the first question."""
    msgs = say(client, bot["id"], vid, "小明", after=msgs[-1]["id"])
    choice = msgs[-1]["body"]["buttons"][0]
    return say(client, bot["id"], vid, choice["label"], payload=choice["payload"], after=msgs[-1]["id"])


def survey_entries(campaign_id):
    with SessionLocal() as db:
        return len(db.scalars(select(Entry).where(Entry.campaign_id == campaign_id, Entry.kind == "survey")).all())


def test_survey_once_blocks_the_same_person_the_second_time(client):
    bot = make_bot(client)
    survey = survey_setup(client, bot, once=True)
    vid, msgs = session(client, bot["id"])
    assert texts(msgs)[-1] == "請問您的稱呼？"
    msgs = finish_survey(client, bot, vid, msgs)
    assert "感謝您的填寫！" in texts(msgs) and survey_entries(survey["id"]) == 1

    msgs = say(client, bot["id"], vid, "問卷", after=msgs[-1]["id"])  # same visitor asks for it again
    assert texts(msgs)[0] == "您已經填寫過這份問卷囉，謝謝！" and "請問您的稱呼？" not in texts(msgs)
    assert survey_entries(survey["id"]) == 1
    # A different person may still take it.
    _, other = session(client, bot["id"])
    assert texts(other)[-1] == "請問您的稱呼？"


def test_survey_without_once_can_be_taken_again(client):
    bot = make_bot(client)
    survey = survey_setup(client, bot, once=False)
    vid, msgs = session(client, bot["id"])
    msgs = finish_survey(client, bot, vid, msgs)
    msgs = say(client, bot["id"], vid, "問卷", after=msgs[-1]["id"])
    assert texts(msgs)[-1] == "請問您的稱呼？"
    finish_survey(client, bot, vid, msgs)
    assert survey_entries(survey["id"]) == 2


def test_survey_outside_its_window_is_not_started(client):
    bot = make_bot(client)
    survey = survey_setup(client, bot, once=True)
    client.patch(f"/api/admin/campaigns/{survey['id']}", json={"starts_at": iso(timedelta(hours=1))}, headers=ADMIN)
    _, msgs = session(client, bot["id"])
    assert "活動尚未開始" in texts(msgs) and "請問您的稱呼？" not in texts(msgs)
    client.patch(f"/api/admin/campaigns/{survey['id']}", json={"starts_at": None, "ends_at": iso(-timedelta(hours=1))}, headers=ADMIN)
    _, msgs = session(client, bot["id"])
    assert "活動已結束" in texts(msgs) and "請問您的稱呼？" not in texts(msgs)
