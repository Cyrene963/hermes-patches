"""These tests force scores. Real false activations are measured in probe_intake."""

import json
import re
from types import SimpleNamespace

import pytest

from memory_lite import Directory, Roster, decisions, intake, reflection, signals
from memory_lite.commands import manage_notes
from memory_lite.encoder import Unavailable
from memory_lite.sharing import principal
from memory_lite.store import Store
from regression import fit_preferences, probe_intake
from tests.test_decisions import Enc, Judge
from tests.test_receipt import FIRST, OK, ROOM, add, last, run

QUOTE = "Je préfère les sentiers sans marches."
OTHER = "私は小さな机が好きです。"
VECTOR = (1.0,) + (0.0,) * 383


class Local(Enc):
    multilingual = True

    def __init__(self):
        self.calls = []

    def screen_queries(self, items):
        return self.queries(items), VECTOR * 3

    def queries(self, items):
        self.calls.append(items)
        return [VECTOR] * len(items)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")
    monkeypatch.setattr(
        signals, "strength", lambda name, v: -0.4 if name == "decline" else 0.8
    )
    d = Directory(tmp_path, Roster(), encoder=Local(), assessor=Judge(), language="en")
    assert "suggest" in d.memo("deep suggest", **ROOM)
    return d


def offered(desk):
    pending = desk.memo("pending", **ROOM)
    hit = re.search(r"/memo accept (s[0-9a-f]{8})", pending)
    assert hit and f"/memo reject {hit[1]}" in pending
    return hit[1]


def test_no_extra_context_or_persistence_before_owner_approval(desk, tmp_path):
    assert run(desk, question=QUOTE) == QUOTE
    store = desk.local.store
    assert store.encoder.calls == [[QUOTE]]
    assert not store.assessor.calls
    assert QUOTE not in last(desk) and "/memo pending" in last(desk)
    assert QUOTE not in repr(store.plan(QUOTE))
    assert QUOTE not in desk.memo("pending 2", **ROOM)
    assert QUOTE in desk.memo("pending", **ROOM)
    assert QUOTE not in desk.memo("pending", platform="cli", session_id="other")
    assert QUOTE not in Directory(tmp_path, Roster(), language="en").memo(
        "pending", **ROOM
    )
    code = offered(desk)
    assert code not in last(desk)
    assert QUOTE.encode() not in store.path.read_bytes()
    with store.connect() as db:
        for table in (
            "documents",
            "archive_vectors",
            "notes",
            "decisions",
            "proposals",
            "pending",
            "reviews",
            "assessments",
        ):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    assert "No matching" in desk.memo(
        f"accept {code}", platform="cli", session_id="other"
    )
    assert "saved as d1" in desk.memo(f"accept {code}", **ROOM)
    assert "No matching" in desk.memo(f"accept {code}", **ROOM)
    with store.connect() as db:
        row = db.execute("SELECT * FROM documents").fetchone()
        assert row["speaker"] == "owner" and row["original"] == row["excerpt"] == QUOTE
        assert not db.execute("SELECT 1 FROM decisions").fetchone()
    assert QUOTE in desk.memo("source d1", **ROOM)
    assert code not in desk.memo("pending", **ROOM)


def test_code_changes_and_is_single_use(desk):
    run(desk, question=QUOTE)
    first = offered(desk)
    run(desk, question=OTHER)
    second = offered(desk)
    assert first != second
    assert QUOTE not in desk.memo("pending", **ROOM)
    assert "No matching" in desk.memo(f"accept {first}", **ROOM)
    assert "dismissed" in desk.memo(f"reject {second}", **ROOM)
    assert "No matching" in desk.memo(f"accept {second}", **ROOM)
    assert OTHER.encode() not in desk.local.store.path.read_bytes()


@pytest.mark.parametrize(
    "args",
    [
        ("auto off", "auto on"),
        ("pause", "resume"),
        ("deep read", "deep suggest"),
        ("save " + OTHER,),
        ("save " + QUOTE, "forget d1"),
        ("deep off", "deep suggest"),
    ],
)
def test_old_confirmation_does_not_survive_state_change(desk, args):
    run(desk, question=QUOTE)
    code = offered(desk)
    for arg in args:
        desk.memo(arg, **ROOM)
    assert QUOTE not in desk.memo("pending", **ROOM)
    assert "No matching" in desk.memo("accept " + code, **ROOM)


@pytest.mark.parametrize(
    "kw",
    [
        {"failed": True},
        {"interrupted": True},
        {"completed": False},
        {"turn_exit_reason": "tool_only"},
        {"turn_exit_reason": ""},
    ],
)
def test_unsuccessful_completion_never_offers(desk, kw):
    run(desk, question=QUOTE, **kw)
    assert QUOTE not in desk.memo("pending", **ROOM)


def test_no_message_no_authority_and_late_first_turn(desk):
    desk.start_turn(**FIRST, user_message=QUOTE)
    desk.finish(**FIRST, **OK)
    assert QUOTE not in desk.memo("pending", **ROOM)
    desk.start_turn(**FIRST, user_message=QUOTE)
    add(desk, question=QUOTE)
    later = {**FIRST, "turn_id": "next"}
    run(desk, ctx=later, question=OTHER)
    desk.finish(**FIRST, **OK)
    assert OTHER in desk.memo("pending", **ROOM)
    assert QUOTE not in desk.memo("pending", **ROOM)
    desk.start_turn(**FIRST, user_message=QUOTE)
    add(desk, question=QUOTE)
    desk.memo("pause", **ROOM)
    desk.finish(**FIRST, **OK)
    desk.memo("resume", **ROOM)
    assert QUOTE not in desk.memo("pending", **ROOM)


@pytest.mark.parametrize(
    "content,accept",
    [
        (QUOTE, True),
        ("  " + QUOTE + " ", True),
        (OTHER, False),
        ([{"type": "input_text", "text": QUOTE}], True),
        ([{"type": "text", "text": QUOTE}], True),
        ([{"type": "input_text", "text": QUOTE}, {"type": "input_image"}], False),
        ([{"type": "image", "text": QUOTE}], False),
        ([], False),
        ([5], False),
        (42, False),
    ],
)
def test_only_matching_plain_owner_message_can_be_nominated(desk, content, accept):
    desk.start_turn(**FIRST, user_message=QUOTE)
    add(
        desk,
        payload={
            "model": FIRST["model"],
            "input": [{"role": "user", "content": content}],
        },
    )
    desk.finish(**FIRST, **OK)
    assert (QUOTE in desk.memo("pending", **ROOM)) == accept


def test_decline_vetoes_last_suggestion_and_whole_new_turn(desk, monkeypatch):
    run(desk, question=QUOTE)
    assert offered(desk)
    monkeypatch.setattr(signals, "strength", lambda name, v: 0.9)
    run(desk, question=OTHER)
    assert QUOTE not in desk.memo("pending", **ROOM)
    assert OTHER not in desk.memo("pending", **ROOM)


@pytest.mark.parametrize(
    "text",
    [
        "OK",
        "a" * 321,
        "问" * 107,
        "Is this a preference?",
        "你喜欢快节奏的音乐吗？",
        "تفضل الرسم؟",
        "/memo save " + QUOTE,
        "!echo " + QUOTE,
        "“" + QUOTE + "”",
        "「" + OTHER + "」",
        QUOTE + "\n" + OTHER,
    ],
)
def test_short_safe_whole_statements_only(desk, text):
    assert desk.local.store.plan(text).offer is None


def test_negative_spans_scored_even_when_message_is_positive(desk, monkeypatch):
    scores = iter((-0.9, -0.8, -0.1))
    monkeypatch.setattr(
        signals, "strength", lambda name, v: next(scores) if name == "decline" else 0.9
    )
    plan = desk.local.store.plan(QUOTE + " " + OTHER)
    assert plan.generation >= 0 and plan.offer is None
    assert desk.local.store.encoder.calls == [
        [QUOTE + " " + OTHER, QUOTE[:-1], OTHER[:-1]]
    ]


def test_existing_gates_and_no_automatic_confirmation(desk, monkeypatch):
    store = desk.local.store
    assert store.plan(QUOTE).offer
    assert store.learn(QUOTE) is None
    assert not store.notes()
    assert QUOTE not in desk.memo("pending", **ROOM)
    desk.memo("auto off", **ROOM)
    assert not store.plan(QUOTE).offer
    desk.memo("auto on", **ROOM)
    desk.memo("pause", **ROOM)
    before = len(store.encoder.calls)
    assert not store.plan(QUOTE).offer
    assert before == len(store.encoder.calls)
    desk.memo("resume", **ROOM)

    def unavailable(*_):
        raise Unavailable()

    monkeypatch.setattr(store.encoder, "queries", unavailable)
    assert not store.plan(QUOTE).offer
    assert not store.assessor.calls


def test_clock_is_monotonic_and_private(desk, monkeypatch):
    now = [1]
    monkeypatch.setattr(intake, "time", SimpleNamespace(monotonic=lambda: now[0]))
    run(desk, question=QUOTE)
    code = offered(desk)
    now[0] += 1799
    assert code == offered(desk)
    now[0] += 1
    assert QUOTE not in desk.memo("pending", **ROOM)
    assert "No matching" in desk.memo("accept " + code, **ROOM)
    assert not desk.local._inbox._entries


def test_new_model_data_and_disjoint_language_contrasts():
    pos, neg = fit_preferences.suggestion_examples()
    assert (len(pos), len(neg)) == (104, 598)
    pair = signals.parameters()["suggest"]
    assert len(pair["weights"]) == 1152 and isinstance(pair["intercept"], float)
    examples = json.loads(
        probe_intake.Path(probe_intake.__file__)
        .with_name("intake_examples.json")
        .read_text(encoding="utf-8")
    )
    known = {row[0] for row in examples}
    seen = list(probe_intake.checks())
    assert len(seen) == 36 * len(probe_intake.FIELDS)
    assert len({lang for lang, _, _ in seen} - known) == 12
    assert not {s for _, _, s in seen}.intersection(pos + neg)
    assert len(list(probe_intake.controls())) == 272
    assert "source" not in decisions.KINDS
    trial = probe_intake.evaluate(Local(), seen[:4])
    assert trial["turns"] == 4 and trial["batches_per_arm"] == 4


def test_blocked_and_unsupported_modes_are_explicit(tmp_path, desk):
    raw = Store(tmp_path / "empty", language="en")
    assert "require" in manage_notes(raw, "deep suggest")
    raw.encoder = Enc()
    assert "require" in manage_notes(raw, "deep suggest")
    with raw.connect() as db:
        assert decisions.controls(db).mode == "read"
    assert "/memo deep" in desk.memo("deep suggest 2", **ROOM)
    member = Store(
        tmp_path / "member", member=principal("22"), encoder=Local(), language="en"
    )
    assert "private" in manage_notes(member, "deep suggest")
    run(desk, question=QUOTE)
    code = offered(desk)
    review = desk.local.review("cli", "one")
    assert QUOTE not in manage_notes(member, "pending", review=review)
    assert "No matching" in manage_notes(member, "accept " + code, review=review)
    assert offered(desk) == code
    assert "suggest" in desk.memo("deep", **ROOM)
    desk.memo("lang zh", **ROOM)
    assert "确认" in desk.memo("deep", **ROOM)
    assert "尚未入库" in desk.memo("pending", **ROOM)


def test_scope_aliases_and_pruning(desk):
    run(desk, question=QUOTE)
    src = SimpleNamespace(platform=SimpleNamespace(value="local"))
    assert QUOTE in desk.memo("pending", platform="local", source=src, session_id="one")
    assert QUOTE not in desk.memo("pending", platform="tui", session_id="one")
    assert QUOTE not in desk.memo("pending", platform="cli")
    for i in range(33):
        run(desk, question=OTHER, ctx={**FIRST, "session_id": str(i)})
    assert len(desk.local._inbox._entries) == 32
    assert QUOTE not in desk.memo("pending", **ROOM)
    assert OTHER in desk.memo("pending", platform="cli", session_id="32")
    desk.memo("auto off", **ROOM)
    assert not desk.local._inbox._entries


def test_approval_rechecks_access_under_write_lock(desk):
    run(desk, question=QUOTE)
    review = desk.local.review("cli", "one")
    store = desk.local.store
    old = review.inbox.current(store, review.scope)
    assert QUOTE not in repr(old)
    assert old and old.statement.quote == QUOTE
    store.pause(True)
    assert store.archive_entry(confirmed=old) is None
    assert QUOTE.encode() not in store.path.read_bytes()


def test_draft_and_model_generated_labels_cannot_enter_the_inbox(desk):
    store = desk.local.store
    req = "帮我给同事写一封邮件，说我喜欢小狗。"
    assert store.plan(req).draft
    assert store.plan(req).offer is None
    assert not reflection.offer(QUOTE, signals.Screen(vector=VECTOR))
    assert not reflection.offer(
        QUOTE, signals.Screen(withhold=True, vector=VECTOR, nominated=True)
    )
    assert not reflection.offer(QUOTE, signals.Screen(vector=VECTOR, nominated=False))
    with pytest.raises(ValueError):
        reflection.parse(
            {"action": "propose", "kind": "source", "quote": QUOTE},
            [],
            QUOTE,
            learning=True,
        )


def test_standalone_install_has_every_runtime_file(tmp_path):
    import subprocess
    import sys

    from install import PLUGIN_FILES, ROOT, init

    home = tmp_path / "isolated"
    init(home)
    required = {
        p.name
        for p in (ROOT / "memory_lite").iterdir()
        if p.is_file() and p.suffix in {".py", ".yaml", ".json"}
    }
    assert set(PLUGIN_FILES) == required
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            (
                "import sys; sys.path.insert(0,sys.argv[1]); from memory_lite import signals; "
                "assert 'suggest' in signals.parameters()"
            ),
            str(home / "plugins"),
        ],
        check=True,
        cwd=home,
        timeout=15,
    )


def test_mode_change_during_encoding_cannot_start_another_learner(desk, monkeypatch):
    store = desk.local.store

    def changed(items):
        assert "on" in manage_notes(store, "deep on 4")
        return [VECTOR] * len(items), VECTOR * 3

    monkeypatch.setattr(store.encoder, "screen_queries", changed)
    assert store.plan(QUOTE).generation < 0
    assert not store.assessor.calls


def test_skip_fragmented_messages_and_unknown_rich_content(desk):
    message = "Une phrase. Deuxième. Troisième. Quatrième. Cinquième."
    assert not desk.local.store.plan(message).offer
    for raw in (
        [{"type": [], "text": QUOTE}],
        [{"type": "text", "text": QUOTE, "file": "x"}],
    ):
        assert not intake.exact_message({"role": "user", "content": raw}, QUOTE)
    assert not intake.exact_message({"type": "tool", "content": QUOTE}, QUOTE)


def test_offer_never_replaces_a_valid_one_with_a_duplicate_or_withdrawal(desk):
    assert "d1" in desk.memo("save " + OTHER, **ROOM)
    run(desk, question=QUOTE)
    code = offered(desk)
    run(desk, question=OTHER)
    assert offered(desk) == code
    assert "Unsaved session" in desk.memo("status", **ROOM)
    desk.memo("deep bogus", **ROOM)
    assert offered(desk) == code
    desk.memo("forget d1", **ROOM)
    run(desk, question=OTHER)
    assert OTHER not in desk.memo("pending", **ROOM)
    assert "Unsaved session" not in desk.memo("status", **ROOM)


def test_worker_summaries_do_not_replace_retrieval_vectors(monkeypatch):
    from memory_lite.encoder import VECTOR as BLOB
    from memory_lite.encoder import LocalEncoder

    enc = object.__new__(LocalEncoder)
    first = (0.0, 1.0) + VECTOR[2:]
    last = (0.0, 0.0, 1.0) + VECTOR[3:]
    outputs = [BLOB.pack(*v) for v in (VECTOR, last, first, last, VECTOR)]

    def call(op, lines):
        assert op == "screen" and lines == ["first", "second"]
        return outputs

    monkeypatch.setattr(enc, "_call", call)
    assert enc.screen_queries(["first", "second"]) == (
        [VECTOR, last],
        first + last + VECTOR,
    )
    del outputs[2:]
    assert enc.screen_queries(["first", "second"]) == ([VECTOR, last], ())


def test_no_racing_second_approval(desk):
    from concurrent.futures import ThreadPoolExecutor

    run(desk, question=QUOTE)
    code = offered(desk)
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(lambda _: desk.memo("accept " + code, **ROOM), range(2)))
    assert sum("saved as d" in text for text in result) == 1
    with desk.local.store.connect() as db:
        assert db.execute("SELECT count(*) FROM documents").fetchone()[0] == 1


def test_new_transfer_is_separate():
    trial = list(probe_intake.checks(transfer=True))
    assert len(trial) == 30 * len(probe_intake.FIELDS)
    assert len({lang for lang, _, _ in trial if "-" in lang}) == 6
    phrases = {v for _, _, v in trial}
    p, n = fit_preferences.suggestion_examples()
    assert not phrases.intersection(p + n)
    assert not phrases.intersection(text for _, _, text in probe_intake.checks())
