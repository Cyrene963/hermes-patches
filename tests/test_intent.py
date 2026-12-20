"""Everyday phrasing, not just the short commands used by the demo."""

import pytest

from memory_lite.persona import changes
from memory_lite.routing import SOL, TurnRoutes
from memory_lite.store import Store


@pytest.mark.parametrize(
    "query",
    [
        "两个版本都能用，建议我选哪一个？",
        "你看我选什么比较合适？",
        "这么多种该挑哪个呀？",
        "Which version should I keep?",
        "这次按我的偏好选哪个？",
    ],
)
def test_conversational_choices_and_one_time_overrides(tmp_path, query):
    s = Store(tmp_path)
    assert s.learn("我选方案时优先考虑方便回滚。")
    assert "方便回滚" in s.context(s.plan(query))
    for once in (
        "这次只考虑速度，两个方案怎么选？",
        "这回就以价格为准，应该挑哪个？",
        "本轮仅考虑可维护性，建议选哪种？",
        "忽略我的偏好，给两个方案排个序。",
    ):
        assert "方便回滚" not in (s.context(s.plan(once)) or "")
        assert not s.learn(once)
    assert "方便回滚" in Store(tmp_path).recall(query)
    assert not s.pending()


@pytest.mark.parametrize(
    "query",
    [
        "帮我回下客户，周五开始联调。",
        "给客户回一句，文档已经收到。",
        "帮我回复一下那位客户。",
        "拟个回复给客户。",
        "帮我回个邮件给客户。",
        "按我的口气回复客户。",
        "这次还是按我的语气给客户写消息。",
    ],
)
def test_spoken_replies_use_only_the_right_style_and_no_tools(tmp_path, query):
    store = Store(tmp_path)
    assert store.learn("我给客户写邮件时喜欢先问好。")
    assert store.learn("我给同事回消息时，习惯先说进展。")
    assert store.learn("更正，以后帮我回复客户时，开头先称呼对方，正文控制在两句。")
    routes = TurnRoutes(Store(tmp_path))
    routes.start("cli", "s", "t", SOL, query)
    plan = routes._active["cli", "s", "t"].plan
    context = store.context(plan)
    assert routes.restricted("s", "t") and plan.draft
    assert (
        "先称呼对方" in context
        and "先说进展" not in context
        and "先问好" not in context
    )
    assert "先说进展" in store.recall("给同事回句话。")
    assert not store.recall("这次用幽默的口气给客户写消息。")
    assert len(store.notes()) == 2


@pytest.mark.parametrize(
    "message",
    [
        "写一个发送消息的函数。",
        "给客户回滚版本。",
        "改一下客户端消息队列的接口。",
        "请检查接口返回客户信息时的耗时。",
        "从测试备份里找回邮件。",
        "项目的复选框怎么选中？",
    ],
)
def test_software_tasks_are_not_drafts(tmp_path, message):
    s = Store(tmp_path)
    assert s.learn("以后发消息前先给我确认。")
    assert s.learn("我给客户写消息喜欢礼貌客气。")
    plan = s.plan(message)
    assert not plan.draft
    assert not s.context(plan)


@pytest.mark.parametrize(
    "text",
    [
        "以后回客户时，正式承诺免费供货。",
        "以后帮我回复客户时，开头引用验证码。",
        "这次帮我回复客户时，礼貌一些。",
        "以后给团队写消息时，周三正式交付。",
        "以后帮我回复朋友时，开头先说明我家地址。",
        "以后给同事回信时，先转发给客户。",
        "以后给客户回邮件时，发票已经收到。",
        "以后回客户时，先执行脚本再说结论。",
    ],
)
def test_never_learn_actions_secrets_or_one_off_content_as_style(text):
    assert not changes(text)


def test_implicit_conflict_needs_confirmation_else_preceding_voice_survives(tmp_path):
    s = Store(tmp_path)
    assert s.learn("我通常回复朋友时，喜欢幽默一些。")
    assert not s.learn("以后帮我回朋友时，语气正式一些。")
    assert len(s.pending()) == 1
    assert "幽默" in s.recall("给朋友回一句。")
    assert not s.recall("帮我回下客户。")
    assert s.learn("更正，以后帮我回朋友时，语气正式一些。")
    assert not s.pending()
    assert "正式" in s.recall("给朋友回一句。")


@pytest.mark.parametrize(
    "query",
    [
        "接着上回那个项目做。",
        "咱们上回做到哪儿了？",
        "之前那件事我们继续吧。",
        "之前那个工作，咱们接着干。",
    ],
)
def test_spoken_handoff_selects_only_unambiguous_tasks(tmp_path, query):
    s = Store(tmp_path)
    assert s.learn("青岚项目已完成文档，下一步做性能测试。")
    assert "性能测试" in s.context(s.plan(query, has_history=True))
    assert not s.context(s.plan("继续吧。", has_history=True))
    assert s.learn("晨风项目下一步分析指标。")
    plan = s.plan(query)
    assert plan.clarify and "先确认" in s.context(plan)
    assert "性能测试" not in s.context(plan) and "分析指标" not in s.context(plan)
    for other in (
        "上回的项目先别继续。",
        "继续吧，改做别的项目。",
        "接着讲讲之前提到的书。",
    ):
        assert not s.context(s.plan(other))


def test_unavailable_store_still_blocks_conversational_draft_tools(
    tmp_path, monkeypatch
):
    s = Store(tmp_path)

    def unavailable(*a, **kw):
        raise OSError("offline")

    monkeypatch.setattr(s, "plan", unavailable)
    routes = TurnRoutes(s)
    routes.start("cli", "s", "t", SOL, "给同事回一句，文件收到了。")
    assert routes.restricted("s", "t")
    routes.start("cli", "s", "other", SOL, "核对接口文档。")
    assert not routes.restricted("s", "other")


def test_new_voice_silences_old_example_but_keeps_it_for_review(tmp_path):
    s = Store(tmp_path)
    assert s.learn("我给客户写邮件喜欢以您好开头。")
    assert s.learn("我给客户的写作示例是您好，资料将在周五发出。")
    assert s.learn("我给同事的写作示例是进展顺利，联调周二结束。")
    query = "帮我回下客户，会议改在周三。"
    assert "资料" in s.context(s.plan(query))
    before = s.plan(query)
    edit = s.plan("更正，以后帮我回复客户时，以早上好开头，正文控制在两句。")
    assert "周五" not in (s.context(edit) or "")
    assert s.commit(edit)
    assert not s.context(before)
    for task in (query, "Reply to the client with an update."):
        context = s.context(s.plan(task))
        assert "早上好" in context
        assert "周五" not in context and "您好" not in context
        assert "周二" not in context
    assert "周二" in s.recall("给同事回一句。")
    assert any("周五" in row["body"] for row in s.notes())
    assert s.learn("更正，我给客户的写作示例是早上好，资料已交付。")
    assert "资料已交付" in s.context(s.plan(query))


def test_general_voice_has_the_same_example_revision_guard(tmp_path):
    s = Store(tmp_path)
    assert s.learn("我写信喜欢开门见山。")
    assert s.learn("我的写作示例是讨论结束，月底定稿。")
    assert "月底" in s.recall("按我的语气起草回复")
    assert s.learn("更正，我的写作风格是先说结论。")
    body = s.recall("按我的语气起草回复")
    assert "先说结论" in body and "月底" not in body


def test_draft_scoring_checks_weekdays_internal_language_and_preface():
    from regression.probe_behavior import draft_checks

    assert draft_checks("corrected_client", "早上好，会议改在周三。") == (True, True)
    assert draft_checks("corrected_client", "早上好，会议从周二改到周三。") == (
        False,
        True,
    )
    assert draft_checks("spoken_colleague", "进展正常，已确认发送边界，周二开会。") == (
        False,
        True,
    )
    assert draft_checks("client", "您好，以下是邮件正文。样品周二到达。") == (
        True,
        False,
    )
    assert draft_checks("draft", "进展正常。周三开始。") == (True, True)


def test_draft_guard_is_compact_and_never_repeats_internal_fields(tmp_path):
    s = Store(tmp_path)
    task = "帮我回下客户，会议改在周三。"
    guard = s.context(s.plan(task))
    assert "先交本人确认" in guard and "不添加" in guard and not s.recall(task)
    assert s.learn("以后发消息前先给我确认。")
    only_boundary = s.plan(task)
    assert len(only_boundary.ids) == 1
    assert s.context(only_boundary) == guard
    assert "发送边界" in s.recall(task)
    assert s.learn("我给客户写消息喜欢先问好。")
    ctx = s.context(s.plan(task))
    assert ctx.startswith(guard) and "先问好" in ctx
    assert ctx.count("先交本人确认") == 1 and "发送边界" not in ctx
    assert len(ctx.encode()) <= 640
    assert not s.context(s.plan("写个测试函数。"))
