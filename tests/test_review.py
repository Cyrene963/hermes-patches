from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from memory_lite import manage_notes
from memory_lite.review import suggest
from memory_lite.routing import SOL, TurnRoutes
from memory_lite.store import Store
from regression.probe_review import ASK

CTX = {"platform": "cli", "session_id": "owner", "model": SOL, "turn_id": "a"}


class Reviewer:
    def __init__(self, parsed, **changes):
        self.result = SimpleNamespace(
            **{"provider": "openai-codex", "model": SOL, "parsed": parsed, **changes}
        )
        self.calls = []

    def complete_structured(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result.parsed, Exception):
            raise self.result.parsed
        return self.result


def run(db, client, text=ASK, **status):
    turns = TurnRoutes(db, client)
    turns.start(
        **CTX, message=text, history=[{"role": "user", "content": "PRIVATE_HISTORY"}]
    )
    turns.rewrite(
        **CTX,
        request={"model": SOL, "input": [{"role": "user", "content": text}]},
        provider="openai-codex",
        api_mode="codex_responses",
    )
    turns.finish(
        **{
            **CTX,
            "completed": True,
            "turn_exit_reason": "text_response(stop)",
            **status,
        }
    )


def test_explicit_rule_is_local_and_queryable_by_another_term(tmp_path):
    db = Store(tmp_path)
    client = Reviewer({"topic": "发布流程"})
    run(db, client, "记住，星舟项目上线前必须先跑完整回归。")
    assert not client.calls and not db.pending()
    assert "完整回归" in db.recall("星舟怎么发版")
    assert not db.recall("青松怎么上线")


def test_topic_review_never_authors_or_activates_content(tmp_path):
    db = Store(tmp_path)
    client = Reviewer({"topic": "发布流程"})
    run(db, None)
    assert not db.pending()
    run(db, client)
    (call,) = client.calls
    assert call["provider"] == "openai-codex" and call["model"] == SOL
    assert "星舟" not in str(call) and "PRIVATE_HISTORY" not in str(call)
    assert call["input"] == [{"type": "text", "text": "每次交付都要附上版本对照表"}]
    assert not db.recall("星舟发版")
    (row,) = db.pending()
    assert "版本对照表" in manage_notes(db, "pending")
    manage_notes(db, f"accept {row['id']}")
    assert "每次交付都要附上版本对照表" in db.recall("星舟发版")
    assert not db.pending()


@pytest.mark.parametrize(
    "parsed",
    [
        None,
        "invalid",
        ["发布流程"],
        {"topic": "other"},
        {"topic": "发布流程", "body": "untrusted"},
        {"topic": ["发布流程"]},
        TimeoutError("demo"),
    ],
)
def test_bad_review_does_not_write(tmp_path, parsed):
    db = Store(tmp_path)
    run(db, Reviewer(parsed))
    assert not db.notes() and not db.pending()


def test_wrong_provider_or_model_never_accepted():
    for other in ({"model": "fallback"}, {"provider": "custom"}):
        assert (
            suggest(
                Reviewer({"topic": "评审要求"}, **other),
                ("星舟", "每次交付都要附上版本对照表"),
                model=SOL,
            )
            is None
        )


def test_disabled_interrupted_secret_and_ordinary_turns_do_not_spend(tmp_path):
    db = Store(tmp_path)
    client = Reviewer({"topic": "发布流程"})
    run(db, client, "今天聊聊项目")
    run(db, client, "星舟项目每次交付都要附上版本对照表。")
    run(db, client, "请记住，星舟项目每次交付都要附上密码。")
    run(db, client, interrupted=True)
    db.learning(False)
    run(db, client)
    assert not client.calls and not db.pending()


def test_atomic_daily_cap_counts_errors_across_process_handles(tmp_path):
    db = Store(tmp_path)
    plan = db.plan(ASK)
    with ThreadPoolExecutor(4) as pool:
        hits = list(pool.map(lambda _: Store(tmp_path).reserve_review(plan), range(10)))
    assert sum(hits) == 3
    client = Reviewer({"topic": "发布流程"})
    run(db, client)
    assert not client.calls


def test_opt_out_during_review_discards_result(tmp_path):
    db = Store(tmp_path)

    class Stop(Reviewer):
        def complete_structured(self, **kwargs):
            Store(tmp_path).learning(False)
            return super().complete_structured(**kwargs)

    run(db, Stop({"topic": "发布流程"}))
    assert not db.pending() and not db.notes()


@pytest.mark.parametrize("reply", [{"action": "skip"}, None, TimeoutError()])
def test_deep_mode_replaces_legacy_review_even_when_limit_exhausted(tmp_path, reply):
    client = Reviewer(reply)
    db = Store(tmp_path, encoder=object(), assessor=client)
    manage_notes(db, "deep on 1")
    for _ in range(2):
        run(db, client)
    assert [call["purpose"] for call in client.calls] == ["personal_evidence"]
    assert not db.pending() and not db.notes()
    manage_notes(db, "deep read")
    run(db, client)
    assert client.calls[-1]["purpose"] == "project_rule_topic"
