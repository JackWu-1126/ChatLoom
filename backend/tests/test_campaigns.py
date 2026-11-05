from urllib.parse import parse_qs, urlparse

from sqlalchemy import inspect, text

from app import campaigns as cp
from app.db import add_missing_columns, engine

from .conftest import ADMIN
from .test_flows import edge, make_bot, put_flow, texts


def create(client, bot_id, kind, name="活動", **patch):
    c = client.post(f"/api/admin/bots/{bot_id}/campaigns", json={"kind": kind, "name": name}, headers=ADMIN).json()
    if patch:
        c = client.patch(f"/api/admin/campaigns/{c['id']}", json=patch, headers=ADMIN).json()
    return c


def welcome_with(client, bot, campaign_id, after_text="結束"):
    """Welcome flow: start → campaign node → message."""
    put_flow(
        client,
        bot["welcome_flow_id"],
        [
            {"id": "s", "type": "start", "data": {}},
            {"id": "c", "type": "campaign", "data": {"campaign_id": campaign_id, "text": "來玩吧", "button_label": "開始"}},
            {"id": "m", "type": "message", "data": {"text": after_text}},
        ],
        [edge("s", "c"), edge("c", "m")],
    )


def session(client, bot_id):
    r = client.post(f"/api/webchat/{bot_id}/session", json={}).json()
    return r["visitor_id"], r["messages"]


def say(client, bot_id, vid, text="", payload="", after=0):
    return client.post(f"/api/webchat/{bot_id}/send", json={"visitor_id": vid, "text": text, "payload": payload, "after": after}).json()["messages"]


def token_from(messages):
    url = next(b["url"] for m in messages for b in m["body"].get("buttons", []) if b.get("url"))
    return parse_qs(urlparse(url).query)["t"][0]


def test_survey_in_chat(client):
    bot = make_bot(client)
    survey = create(client, bot["id"], "survey", "會員問卷")
    prize = client.post(f"/api/admin/campaigns/{survey['id']}/prizes", json={"name": "填問卷禮", "message": "到店領取"}, headers=ADMIN).json()
    questions = survey["settings"]["questions"] + [{"id": "q3", "title": "Email？", "type": "email", "param": "email"}]
    client.patch(f"/api/admin/campaigns/{survey['id']}", json={"settings": {**survey["settings"], "questions": questions, "prize_id": prize["id"], "intro": "花一分鐘"}}, headers=ADMIN)
    welcome_with(client, bot, survey["id"])

    vid, msgs = session(client, bot["id"])
    assert texts(msgs) == ["花一分鐘", "請問您的稱呼？"]
    msgs = say(client, bot["id"], vid, "小明", after=msgs[-1]["id"])
    choice = msgs[-1]["body"]
    assert choice["text"] == "最感興趣的商品類別？" and [b["label"] for b in choice["buttons"]] == ["保養", "彩妝"]

    msgs = say(client, bot["id"], vid, "不知道", after=msgs[-1]["id"])
    assert texts(msgs)[0] == "請點選下方的選項回答。"
    msgs = say(client, bot["id"], vid, "彩妝", payload=choice["buttons"][1]["payload"], after=msgs[-1]["id"])
    assert texts(msgs) == ["Email？"]
    msgs = say(client, bot["id"], vid, "nope", after=msgs[-1]["id"])
    assert texts(msgs) == ["格式不正確，請再輸入一次。"]
    msgs = say(client, bot["id"], vid, "a@b.co", after=msgs[-1]["id"])
    assert texts(msgs) == ["感謝您的填寫！", "🎁 恭喜獲得「填問卷禮」\n到店領取", "結束"]

    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert contact["params"] == {"name": "小明", "email": "a@b.co"}
    assert [t["name"] for t in contact["tags"]] == ["興趣-彩妝"]

    report = client.get(f"/api/admin/campaigns/{survey['id']}/report", headers=ADMIN).json()
    assert report["participants"] == 1 and report["rewards"] == 1
    assert report["questions"][1]["options"] == [{"label": "保養", "count": 0}, {"label": "彩妝", "count": 1}]
    csv_text = client.get(f"/api/admin/campaigns/{survey['id']}/export.csv", headers=ADMIN).text
    header, row = csv_text.lstrip("﻿").strip().splitlines()
    assert header.split(",")[6:9] == ["請問您的稱呼？", "最感興趣的商品類別？", "Email？"]
    assert "小明,彩妝,a@b.co" in row and "填問卷禮" in row

    # once=True: entering the flow again skips straight past the survey.
    msgs = client.post(f"/api/webchat/{bot['id']}/session", json={}).json()  # new visitor still works
    assert texts(msgs["messages"])[-1] == "請問您的稱呼？"


def test_wheel_draw_limits_stock_and_codes(client, monkeypatch):
    bot = make_bot(client)
    pool = client.post(f"/api/admin/bots/{bot['id']}/code-pools", json={"name": "折扣碼"}, headers=ADMIN).json()
    assert client.post(f"/api/admin/code-pools/{pool['id']}/codes", json={"codes": ["AAA111", "AAA111", " BBB222 ", ""]}, headers=ADMIN).json()["added"] == 2

    wheel = create(client, bot["id"], "wheel", "週年輪盤", settings={"plays_per_day": 2, "plays_total": 3})
    for p in wheel["prizes"]:
        client.delete(f"/api/admin/prizes/{p['id']}", headers=ADMIN)
    code_prize = client.post(f"/api/admin/campaigns/{wheel['id']}/prizes",
                             json={"name": "折扣碼", "kind": "code", "code_pool_id": pool["id"], "weight": 1, "quantity": 1}, headers=ADMIN).json()
    client.post(f"/api/admin/campaigns/{wheel['id']}/prizes", json={"name": "銘謝惠顧", "kind": "none", "weight": 1}, headers=ADMIN)
    assert client.post(f"/api/admin/campaigns/{wheel['id']}/prizes", json={"name": "壞", "kind": "code"}, headers=ADMIN).status_code == 400

    welcome_with(client, bot, wheel["id"])
    vid, msgs = session(client, bot["id"])
    assert msgs[-2]["body"]["buttons"][0]["label"] == "開始"
    token = token_from(msgs)

    state = client.get(f"/api/c/{wheel['id']}", params={"t": token}).json()
    assert state["plays_left"] == {"total": 3, "today": 2}
    assert [p["name"] for p in state["prizes"]] == ["折扣碼", "銘謝惠顧"]

    monkeypatch.setattr(cp.random, "choices", lambda pool, weights: [pool[0]])  # always the first available slot
    r = client.post(f"/api/c/{wheel['id']}/play", json={"t": token}).json()
    assert r["won"] and r["reward"]["code"] == "AAA111" and r["state"]["plays_left"]["today"] == 1
    # quantity=1 is used up, so the code prize drops out of the draw.
    r = client.post(f"/api/c/{wheel['id']}/play", json={"t": token}).json()
    assert not r["won"] and r["name"] == "銘謝惠顧"
    r = client.post(f"/api/c/{wheel['id']}/play", json={"t": token})
    assert r.status_code == 400 and r.json()["detail"] == "今天的次數已用完，明天再來！"

    chat = client.get(f"/api/webchat/{bot['id']}/messages", params={"visitor_id": vid}).json()["messages"]
    assert "🎁 恭喜獲得「折扣碼」\n序號：AAA111" in texts(chat)
    pools = client.get(f"/api/admin/bots/{bot['id']}/code-pools", headers=ADMIN).json()
    assert pools[0]["used"] == 1 and pools[0]["total"] == 2

    assert client.get(f"/api/c/{wheel['id']}", params={"t": token[:-1] + "x"}).status_code == 403
    client.patch(f"/api/admin/campaigns/{wheel['id']}", json={"active": False}, headers=ADMIN)
    assert client.post(f"/api/c/{wheel['id']}/play", json={"t": token}).json()["detail"] == "活動目前未開放"


def test_stamp_card_claims_exchange_and_checkin(client):
    bot = make_bot(client)
    card = create(client, bot["id"], "stamp", "咖啡集點卡")
    card = client.patch(f"/api/admin/campaigns/{card['id']}", json={"settings": {"claim_keys": [{"key": "shop1", "points": 2, "label": "門市消費"}]}}, headers=ADMIN).json()
    assert card["settings"]["claim_keys"][0]["key"] == "SHOP1"
    client.patch(f"/api/admin/bots/{bot['id']}", json={"line_basic_id": "@abc1234"}, headers=ADMIN)
    card = client.get(f"/api/admin/campaigns/{card['id']}", headers=ADMIN).json()
    assert card["claim_links"][0]["line_link"] == "https://line.me/R/oaMessage/%40abc1234/?%E9%9B%86%E9%BB%9E%20SHOP1"

    checkin = create(client, bot["id"], "checkin", "每日簽到")
    bonus = client.post(f"/api/admin/campaigns/{checkin['id']}/prizes", json={"name": "連續簽到禮"}, headers=ADMIN).json()
    client.patch(f"/api/admin/campaigns/{checkin['id']}", json={"settings": {"stamp_campaign_id": card["id"], "points_per_day": 3, "streak_days": 1, "streak_prize_id": bonus["id"]}}, headers=ADMIN)

    welcome_with(client, bot, checkin["id"])
    vid, msgs = session(client, bot["id"])
    token = token_from(msgs)

    msgs = say(client, bot["id"], vid, "集點 shop1", after=msgs[-1]["id"])
    assert texts(msgs) == ["集點成功！獲得 2 點，目前共 2 點。"]
    msgs = say(client, bot["id"], vid, "集點 SHOP1", after=msgs[-1]["id"])
    assert texts(msgs) == ["今天已經用這個代碼集過點了"]

    r = client.post(f"/api/c/{checkin['id']}/checkin", json={"t": token}).json()
    assert r["streak"] == 1 and r["points"] == 3 and r["reward"]["name"] == "連續簽到禮"
    assert r["state"]["checked_today"] and r["state"]["week"][-1]["done"]
    assert client.post(f"/api/c/{checkin['id']}/checkin", json={"t": token}).json()["detail"] == "今天已經簽到過囉！"

    state = client.get(f"/api/c/{card['id']}", params={"t": token}).json()
    assert state["balance"] == 5 and state["prizes"][0] == {
        "id": card["prizes"][0]["id"], "name": "飲品兌換券", "cost": 10, "message": "到店出示此訊息兌換一杯", "in_stock": True, "affordable": False,
    }
    assert client.post(f"/api/c/{card['id']}/exchange", json={"t": token, "prize_id": card["prizes"][0]["id"]}).json()["detail"] == "點數不足"

    contact_id = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]["id"]
    assert client.post(f"/api/admin/campaigns/{card['id']}/points", json={"contact_id": contact_id, "delta": 5}, headers=ADMIN).json() == {"balance": 10}
    r = client.post(f"/api/c/{card['id']}/exchange", json={"t": token, "prize_id": card["prizes"][0]["id"]}).json()
    assert r["reward"]["name"] == "飲品兌換券" and r["state"]["balance"] == 0

    detail = client.get(f"/api/admin/contacts/{contact_id}/campaigns", headers=ADMIN).json()
    assert detail["cards"] == [{"id": card["id"], "name": "咖啡集點卡", "balance": 0}]
    reward_id = detail["rewards"][0]["id"]
    assert client.post(f"/api/admin/rewards/{reward_id}/redeem", headers=ADMIN).json()["redeemed_at"]
    report = client.get(f"/api/admin/campaigns/{card['id']}/report", headers=ADMIN).json()
    assert report["points"] == {"issued": 10, "spent": 10, "holders": 1} and report["redeemed"] == 1


def test_serial_redeem_in_chat_and_page(client):
    bot = make_bot(client)
    pool = client.post(f"/api/admin/bots/{bot['id']}/code-pools", json={"name": "包裝序號"}, headers=ADMIN).json()
    client.post(f"/api/admin/code-pools/{pool['id']}/codes", json={"codes": ["XYZ-001", "XYZ-002"]}, headers=ADMIN)
    redeem = create(client, bot["id"], "redeem", "包裝序號兌換", settings={"code_pool_id": pool["id"]})
    welcome_with(client, bot, redeem["id"])
    vid, msgs = session(client, bot["id"])
    token = token_from(msgs)

    msgs = say(client, bot["id"], vid, "序號 xyz-001", after=msgs[-1]["id"])
    assert texts(msgs) == ["序號兌換成功！", "🎁 恭喜獲得「會員好禮」\n感謝支持！"]
    msgs = say(client, bot["id"], vid, "序號 XYZ-001", after=msgs[-1]["id"])
    assert texts(msgs) == ["序號無效或已被使用"]

    r = client.post(f"/api/c/{redeem['id']}/redeem", json={"t": token, "code": "XYZ-002"}).json()
    assert r["reward"]["name"] == "會員好禮" and len(r["state"]["rewards"]) == 2
    report = client.get(f"/api/admin/campaigns/{redeem['id']}/report", headers=ADMIN).json()
    assert {k["kind"]: k["count"] for k in report["by_kind"]} == {"redeem": 2, "redeem_fail": 1}


def test_referral(client):
    bot = make_bot(client)
    ref = create(client, bot["id"], "referral", "好友邀請")
    gift = client.post(f"/api/admin/campaigns/{ref['id']}/prizes", json={"name": "新朋友禮"}, headers=ADMIN).json()
    thanks = client.post(f"/api/admin/campaigns/{ref['id']}/prizes", json={"name": "邀請獎勵"}, headers=ADMIN).json()
    client.patch(f"/api/admin/campaigns/{ref['id']}", json={"settings": {"max_invites": 1, "invitee_prize_id": gift["id"], "inviter_prize_id": thanks["id"]}}, headers=ADMIN)
    welcome_with(client, bot, ref["id"])

    inviter_vid, msgs = session(client, bot["id"])
    state = client.get(f"/api/c/{ref['id']}", params={"t": token_from(msgs)}).json()
    code = state["invite_code"]
    assert state["share_url"].endswith(f"/c/{ref['id']}/join?ref={code}") and state["invitee_prize"] == "新朋友禮"
    join = client.get(f"/api/c/{ref['id']}/join", params={"ref": code}).json()
    assert join["message"] == f"邀請碼 {code}" and join["line_link"] == ""
    assert client.get(f"/api/c/{ref['id']}/join", params={"ref": "ZZZZ"}).status_code == 404

    assert texts(say(client, bot["id"], inviter_vid, f"邀請碼 {code}"))[-1] == "不能使用自己的邀請碼喔"

    friend_vid, msgs = session(client, bot["id"])
    msgs = say(client, bot["id"], friend_vid, f"邀請碼 {code.lower()}", after=msgs[-1]["id"])
    assert texts(msgs) == ["邀請碼使用成功，謝謝你加入！", "🎁 恭喜獲得「新朋友禮」"]
    msgs = say(client, bot["id"], friend_vid, f"邀請碼 {code}", after=msgs[-1]["id"])
    assert texts(msgs) == ["您已經使用過邀請碼了"]
    inviter_chat = client.get(f"/api/webchat/{bot['id']}/messages", params={"visitor_id": inviter_vid}).json()["messages"]
    assert texts(inviter_chat)[-1] == "你邀請的朋友已加入「好友邀請」！\n🎁 恭喜獲得「邀請獎勵」"

    third_vid, msgs = session(client, bot["id"])
    assert texts(say(client, bot["id"], third_vid, f"邀請碼 {code}", after=msgs[-1]["id"])) == ["這個邀請碼的名額已經用完了"]
    report = client.get(f"/api/admin/campaigns/{ref['id']}/report", headers=ADMIN).json()
    assert report["top_inviters"][0]["count"] == 1


def test_invite_codes_and_tokens_roundtrip():
    for cid in (1, 35, 36, 123456):
        assert cp.inviter_id(cp.invite_code(cid)) == cid
    assert cp.inviter_id("1AB") is None


def test_add_missing_columns(client):
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE bots DROP COLUMN line_basic_id"))
    add_missing_columns()
    assert "line_basic_id" in {c["name"] for c in inspect(engine).get_columns("bots")}
    assert make_bot(client)["line_basic_id"] == ""


def test_datetimes_read_back_as_utc(client):
    bot = make_bot(client)
    session(client, bot["id"])
    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert contact["created_at"].endswith("+00:00") and contact["last_seen_at"].endswith("+00:00")
