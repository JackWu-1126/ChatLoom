import pytest

from app import ai
from app.knowledge import chunk, tokenize

from .conftest import ADMIN
from .test_flows import edge, make_bot, put_flow, texts


class FakeClaude:
    """Stands in for ai.call_claude: replays queued replies and records each request."""

    def __init__(self):
        self.replies: list = []
        self.calls: list[dict] = []

    def __call__(self, cfg, system, messages, schema, max_tokens=4000):
        self.calls.append({"system": system, "messages": messages, "schema": schema, "model": cfg.model})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, 100, 20


@pytest.fixture
def claude(monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(ai, "call_claude", fake)
    return fake


def reply(action="answer", text="", used=(), tags=None):
    data = {"action": action, "reply": text, "used_ids": list(used)}
    if tags is not None:
        data["tags"] = tags
    return data


def add_faq(client, bot_id, q, a, verbatim=False):
    r = client.post(f"/api/admin/bots/{bot_id}/knowledge", json={"kind": "faq", "title": q, "content": a, "verbatim": verbatim}, headers=ADMIN)
    assert r.status_code == 200
    return r.json()["id"]


def set_ai(client, bot_id, **cfg):
    r = client.patch(f"/api/admin/bots/{bot_id}/ai/config", json=cfg, headers=ADMIN)
    assert r.status_code == 200
    return r.json()


def chat(client, bot_id, vid, text, after):
    return client.post(f"/api/webchat/{bot_id}/send", json={"visitor_id": vid, "text": text, "after": after}).json()["messages"]


def start(client, bot_id):
    r = client.post(f"/api/webchat/{bot_id}/session", json={}).json()
    return r["visitor_id"], r["messages"][-1]["id"] if r["messages"] else 0


def test_tokenize_and_chunk():
    assert tokenize("營業時間 Open 24h") == ["營業", "業時", "時間", "open", "24h"]
    parts = chunk("第一段\n\n第二段\n\n" + "長" * 900, size=400)
    assert parts[0] == "第一段\n第二段"
    assert [len(p) for p in parts[1:]] == [400, 400, 100]


def test_unmatched_text_answered_from_knowledge(client, claude):
    bot = make_bot(client)
    hours = add_faq(client, bot["id"], "營業時間是幾點？", "平日 10:00-21:00，週末 11:00-22:00。")
    add_faq(client, bot["id"], "可以退貨嗎？", "收到商品 7 天內可退貨。")
    set_ai(client, bot["id"], enabled=True, persona="語氣活潑，自稱小幫手")
    vid, after = start(client, bot["id"])

    claude.replies.append(reply(text="我們平日 10 點開門喔！", used=[hours, 999]))
    msgs = chat(client, bot["id"], vid, "請問你們營業時間？", after)
    assert texts(msgs) == ["我們平日 10 點開門喔！"]

    call = claude.calls[0]
    assert "語氣活潑" in call["system"]
    last = call["messages"][-1]
    assert last["role"] == "user" and last["content"].endswith("請問你們營業時間？")
    assert f'<item id="{hours}" type="faq">' in last["content"]
    assert "tags" not in call["schema"]["properties"]

    stats = client.get(f"/api/admin/bots/{bot['id']}/ai/stats", headers=ADMIN).json()
    assert stats["total"] == 1 and stats["outcomes"]["answered"] == 1
    assert stats["top_items"] == [{"id": hours, "title": "營業時間是幾點？", "kind": "faq", "count": 1}]


def test_verbatim_answer_and_keyword_priority(client, claude):
    bot = make_bot(client)
    faq = add_faq(client, bot["id"], "運費多少？", "全館滿 999 免運，未滿酌收 80 元。", verbatim=True)
    set_ai(client, bot["id"], enabled=True)
    flow = client.post(f"/api/admin/bots/{bot['id']}/flows", json={"name": "菜單"}, headers=ADMIN).json()
    client.post(f"/api/admin/bots/{bot['id']}/triggers", json={"keywords": ["菜單"], "match": "exact", "flow_id": flow["id"]}, headers=ADMIN)
    vid, after = start(client, bot["id"])

    claude.replies.append(reply(text="大概 80 元左右", used=[faq]))
    msgs = chat(client, bot["id"], vid, "運費怎麼算", after)
    assert texts(msgs) == ["全館滿 999 免運，未滿酌收 80 元。"]

    msgs = chat(client, bot["id"], vid, "菜單", msgs[-1]["id"])
    assert texts(msgs) == ["嗨，歡迎！有什麼可以幫您？"]
    assert len(claude.calls) == 1


def test_unknown_streak_hands_off(client, claude):
    bot = make_bot(client)
    set_ai(client, bot["id"], enabled=True, max_misses=2, unknown_text="這題我不清楚", handoff_text="幫您找專人")
    vid, after = start(client, bot["id"])

    claude.replies += [reply("unknown"), reply("unknown")]
    msgs = chat(client, bot["id"], vid, "你們有賣火箭嗎", after)
    assert texts(msgs) == ["這題我不清楚"]
    msgs = chat(client, bot["id"], vid, "那太空船呢", msgs[-1]["id"])
    assert texts(msgs) == ["幫您找專人"]

    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert contact["inbox_status"] == "pending"
    # A human now owns the chat, so the AI stays quiet.
    chat(client, bot["id"], vid, "哈囉？", msgs[-1]["id"])
    assert len(claude.calls) == 2

    stats = client.get(f"/api/admin/bots/{bot['id']}/ai/stats", headers=ADMIN).json()
    assert stats["outcomes"]["unknown"] == 1 and stats["outcomes"]["handoff"] == 1
    assert [u["question"] for u in stats["unanswered"]] == ["那太空船呢", "你們有賣火箭嗎"]


def test_ai_tags_only_from_candidates(client, claude):
    bot = make_bot(client)
    set_ai(client, bot["id"], enabled=True, auto_tag=True, tag_candidates=["想買保養品", "價格敏感", " "])
    vid, after = start(client, bot["id"])

    claude.replies.append(reply(text="有的！", tags=["想買保養品", "亂加的標籤"]))
    chat(client, bot["id"], vid, "有推薦的精華液嗎", after)
    assert claude.calls[0]["schema"]["properties"]["tags"]["items"]["enum"] == ["想買保養品", "價格敏感"]

    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert [(t["name"], t["source"]) for t in contact["tags"]] == [("想買保養品", "ai")]


def test_api_error_runs_fallback_flow(client, claude):
    bot = make_bot(client)
    set_ai(client, bot["id"], enabled=True)
    fallback = client.post(f"/api/admin/bots/{bot['id']}/flows", json={"name": "預設"}, headers=ADMIN).json()
    client.patch(f"/api/admin/bots/{bot['id']}", json={"fallback_flow_id": fallback["id"]}, headers=ADMIN)
    vid, after = start(client, bot["id"])

    claude.replies.append(ai.AiError("Claude API key 無效或未設定"))
    msgs = chat(client, bot["id"], vid, "你好", after)
    assert texts(msgs) == ["嗨，歡迎！有什麼可以幫您？"]
    stats = client.get(f"/api/admin/bots/{bot['id']}/ai/stats", headers=ADMIN).json()
    assert stats["unanswered"][0]["error"] == "Claude API key 無效或未設定"


def test_api_error_without_fallback_flow_hands_off(client, claude):
    bot = make_bot(client)
    set_ai(client, bot["id"], enabled=True, handoff_text="系統忙碌，幫您轉專人")
    vid, after = start(client, bot["id"])

    claude.replies.append(ai.AiError("無法連線到 Claude API"))
    msgs = chat(client, bot["id"], vid, "你好", after)
    assert texts(msgs) == ["系統忙碌，幫您轉專人"]
    contact = client.get(f"/api/admin/bots/{bot['id']}/contacts", headers=ADMIN).json()[0]
    assert contact["inbox_status"] == "pending"


def test_ai_node_answers_until_handoff_exit(client, claude):
    bot = make_bot(client)
    put_flow(
        client,
        bot["welcome_flow_id"],
        [
            {"id": "s", "type": "start", "data": {}},
            {"id": "a", "type": "ai", "data": {"text": "請直接問我退換貨問題", "instructions": "只回答退換貨"}},
            {"id": "h", "type": "message", "data": {"text": "我請同事來幫您"}},
        ],
        [edge("s", "a"), edge("a", "h", "handoff")],
    )
    vid, after = start(client, bot["id"])
    assert after  # welcome message shown

    claude.replies += [reply(text="7 天內可以退。"), reply("handoff")]
    msgs = chat(client, bot["id"], vid, "可以退貨嗎", after)
    assert texts(msgs) == ["7 天內可以退。"]
    assert "只回答退換貨" in claude.calls[0]["system"]

    msgs = chat(client, bot["id"], vid, "我要找真人", msgs[-1]["id"])
    assert texts(msgs) == ["我請同事來幫您"]
    # Left the AI node: the next message goes through the normal (AI-off) path, which has no fallback.
    msgs = chat(client, bot["id"], vid, "還在嗎", msgs[-1]["id"])
    assert texts(msgs) == [] and len(claude.calls) == 2


def test_test_panel_knowledge_import_and_config(client, claude):
    bot = make_bot(client)
    r = client.post(f"/api/admin/bots/{bot['id']}/knowledge/import", json={"rows": [["會員怎麼加入？", "填寫表單即可"], ["", "x"]]}, headers=ADMIN)
    assert r.json() == {"added": 1}
    doc = client.post(
        f"/api/admin/bots/{bot['id']}/knowledge",
        json={"kind": "doc", "title": "會員條款", "content": "會員每消費 100 元累積 1 點。\n\n點數一年內有效。"},
        headers=ADMIN,
    ).json()
    items = client.get(f"/api/admin/bots/{bot['id']}/knowledge", headers=ADMIN).json()
    assert [i["kind"] for i in items] == ["faq", "doc"]

    claude.replies.append(reply(text="每 100 元 1 點", used=[doc["id"]]))
    r = client.post(
        f"/api/admin/bots/{bot['id']}/ai/test",
        json={"turns": [{"role": "assistant", "text": "您好"}, {"role": "user", "text": "會員點數怎麼累積"}]},
        headers=ADMIN,
    ).json()
    assert r["outcome"] == "answered" and r["used_ids"] == [doc["id"]]
    assert r["passages"][0]["title"] == "會員條款"
    # The leading assistant greeting is dropped: Claude conversations start with the user.
    assert [m["role"] for m in claude.calls[0]["messages"]] == ["user"]
    assert client.get(f"/api/admin/bots/{bot['id']}/ai/stats", headers=ADMIN).json()["total"] == 0

    cfg = set_ai(client, bot["id"], api_key="sk-test", model="claude-sonnet-5-5")
    assert cfg["api_key_set"] and "api_key" not in cfg and cfg["model"] == "claude-sonnet-5-5"


def test_insights_requires_logs(client, claude):
    bot = make_bot(client)
    assert client.post(f"/api/admin/bots/{bot['id']}/ai/insights", headers=ADMIN).status_code == 400
