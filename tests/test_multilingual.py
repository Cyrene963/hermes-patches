"""Script-independent evidence, explicit memory controls and isolated command locales."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from memory_lite import (
    Directory,
    Roster,
    archive,
    i18n,
    library,
    manage_notes,
    reflection,
)
from memory_lite.encoder import (
    MULTILINGUAL,
    VECTOR,
    LocalEncoder,
    Unavailable,
    verify_assets,
)
from memory_lite.routing import SOL
from memory_lite.sharing import principal
from memory_lite.store import Store
from regression.probe_languages import ADDITIONAL, EXAMPLES, TRANSFER


class Offline:
    multilingual = True
    state = "正常"

    def __init__(self):
        self.logit = 2.0
        self.sent = []
        self.answer = {"action": "skip"}

    def passages(self, texts):
        return [VECTOR.pack(1, *([0] * 383)) for _ in texts]

    def query(self, text):
        return (1.0, *([0.0] * 383))

    def rank(self, text, items):
        return [self.logit] * len(items)

    def nearest(self, *args):
        return [(1, 0.92)]

    def complete_structured(self, **kwargs):
        self.sent.append(json.loads(kwargs["input"][0]["text"]))
        return SimpleNamespace(provider="openai-codex", model=SOL, parsed=self.answer)


@pytest.mark.parametrize(
    "case", EXAMPLES + ADDITIONAL + TRANSFER, ids=lambda case: case[0]
)
def test_original_script_is_quoted_without_translation(tmp_path, case):
    code, source, same, cross, missing = case
    fake = Offline()
    s = Store(tmp_path, encoder=fake, assessor=fake, language="en")
    assert all(reflection.safe(q) for q in (same, cross, missing))
    assert archive.valid_name(code)
    assert "d1" in manage_notes(s, "save " + source)
    assert source in manage_notes(s, "source d1")
    assert source in manage_notes(s, "search " + same)
    assert source in s.context(s.plan(cross))
    assert not fake.sent
    manage_notes(s, "deep on")
    fake.answer = {"action": "lookup", "quotes": [source]}
    plan = s.plan(cross)
    assert source in s.context(plan)
    assert fake.sent[-1]["sources"][0]["text"] == source
    fake.answer = {"action": "unknown"}
    assert source not in s.context(s.plan(missing))
    manage_notes(s, "forget d1")
    assert not s.context(plan)
    assert source not in manage_notes(s, "search " + same)


def test_locales_are_per_notebook_and_do_not_change_evidence(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_FR")
    assert i18n.default_language() == "en"
    monkeypatch.setenv("LANGUAGE", "zh_CN.UTF-8")
    assert i18n.default_language() == "zh"
    a = Store(tmp_path, language="zh")
    b = Store(tmp_path, language="en", member=principal("222"), publisher=a)
    assert "English" in manage_notes(a, "lang en")
    assert "中文" in manage_notes(b, "lang zh")
    assert "English" in manage_notes(Store(tmp_path), "lang")
    assert "saved" in manage_notes(a, "save 茶壶放在蓝色盒子里。")
    assert "Owner" in manage_notes(a, "source d1")
    assert "仅限本人" in manage_notes(b, "source d1")
    assert "Saved" in manage_notes(a, "map violeta Notas marcadas en violeta")
    assert "Graph" not in manage_notes(a, "why violeta")
    assert "Trigger or relation" in manage_notes(a, "why violeta")
    assert "Local notes" in manage_notes(a, "find violeta")

    def check(store):
        for cmd in (
            "status",
            "help",
            "usage",
            "list",
            "pending",
            "auto",
            "graph",
            "deep",
            "cases",
            "profile",
            "work",
        ):
            out = manage_notes(store, cmd)
            if store is a:
                assert not any("\u4e00" <= c <= "\u9fff" for c in out), out
            elif cmd == "status":
                assert "个人库" in out

    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(check, (a, b)))
    with pytest.raises(ValueError, match="positive revision"):
        manage_notes(a, "forget d0")
    assert "中文" in manage_notes(a, "lang auto")


def test_visible_joiners_marks_and_controls_are_not_confused():
    for name in ("गीत संग्रह", "স্মৃতি ১", "خاطره‌ها", "Đà Nẵng", "e\u0301te\u0301"):
        assert archive.valid_name(name)
        assert archive.terms(name)
    assert archive.terms("کوه‌ها") == archive.terms("کوهها")
    assert archive.terms("CAFE\u0301") == archive.terms("café")
    assert archive.terms("ABC") == archive.terms("ＡｂＣ")
    assert archive.terms("कि") != archive.terms("क")
    assert archive.displayable("photo\u202f! 👩\u200d💻")
    for bad in ("foo\x1b[2J", "foo\u202ebab", "foo\x00", "A\nB", "a\u2067b"):
        assert not archive.displayable(bad)
        assert not reflection.safe(bad)
    for bad in ("pass\u200cword=test", "sk-\u200dtesttoken", "a\u200cb@domain.org"):
        assert not archive.public_text(bad)


def test_rerank_slots_remain_available_without_word_overlap():
    dense = list(range(1, 33))
    lex = list(range(33, 35)) + list(range(10, 21))
    keys = library._shortlist(dense, lex, set(dense + lex))
    assert set(keys) == {1, 2, 3, 4, 5, 6, 33, 34}
    assert library._shortlist(dense, lex, {2, 8, 11}) == [11, 2, 8]


def test_bad_optional_model_does_not_silently_use_the_legacy_cutoff(tmp_path):
    enc = LocalEncoder(tmp_path)
    assert not enc.multilingual
    assets = tmp_path / "assets"
    assets.mkdir()
    for name in MULTILINGUAL:
        (assets / name).write_bytes(b"wrong")
    assert LocalEncoder(tmp_path).multilingual
    with pytest.raises(Unavailable, match="校验"):
        verify_assets(assets, MULTILINGUAL)


def test_user_preference_does_not_suppress_archive(tmp_path):
    s = Store(tmp_path, encoder=Offline())
    assert s.learn("我习惯用英文回答。")
    source = "The notebook is on the second shelf."
    manage_notes(s, "save " + source)
    plan = s.plan("Where is my notebook?")
    assert plan.preferences_only
    assert source in s.context(plan) and "英文" in s.context(plan)


def test_pause_survives_reopen_and_revokes_in_flight_changes(tmp_path):
    fake = Offline()
    s = Store(tmp_path, encoder=fake, assessor=fake, language="en")
    m = Store(tmp_path, member=principal("222"))
    source = "Durante el invierno pinto al óleo."
    manage_notes(s, "save " + source)
    manage_notes(s, "deep auto 10")
    fake.answer = {"action": "lookup", "quotes": [source]}
    retrieval = s.plan("¿Qué hago en invierno?")
    assert source in s.context(retrieval)
    other = "夏には海の近くに住んでいます。"
    fake.answer = {"action": "propose", "kind": "fact", "quote": other}
    change = s.plan(other)
    assert change.statement
    assert "paused" in manage_notes(s, "pause")
    assert "已暂停" not in manage_notes(m, "status")
    assert not s.commit(change) and not s.context(retrieval)
    assert source in manage_notes(s, "source d1")
    new = Store(tmp_path, encoder=fake, assessor=fake)
    assert not new.context(new.plan("¿Qué hago en invierno?"))
    assert not new.learn(other)
    assert len(fake.sent) == 2
    assert not new.notes()
    manage_notes(new, "resume")
    assert not s.context(retrieval)
    assert "auto" in manage_notes(new, "deep")
    assert new.learn(other) == 2
    assert "d2" in manage_notes(s, "cases")


def test_pause_cancels_in_flight_local_fields(tmp_path):
    store = Store(tmp_path)
    note = store.plan("我习惯用英文回答。")
    assert note.changes
    manage_notes(store, "pause")
    assert not store.commit(note) and not store.notes()
    manage_notes(store, "resume")
    assert not store.commit(note) and not store.notes()


@pytest.mark.parametrize(
    "sentence",
    [
        "我习惯用英文回答。",
        "星舟项目的数据库是 PostgreSQL。",
        "Prefiero respuestas en inglés.",
        "أسجل ملاحظاتي في دفتر أزرق.",
    ],
)
def test_one_approved_writer_in_every_language_even_after_cap(tmp_path, sentence):
    fake = Offline()
    s = Store(tmp_path, encoder=fake, assessor=fake)
    manage_notes(s, "deep on 1")
    fake.answer = {"action": "propose", "kind": "fact", "quote": sentence}
    assert s.learn(sentence) == "p1"
    assert sentence in manage_notes(s, "pending")
    assert not s.notes()
    assert not s.learn("银杏项目的数据库是 DuckDB。")
    s.encoder = None
    assert not s.learn("彗星项目的数据库是 SQLite。")
    assert len(fake.sent) == 1 and not s.notes()
    assert "d1" in manage_notes(s, "accept p1")
    assert sentence in manage_notes(s, "source d1")
    assert not s.notes()
    manage_notes(s, "deep off")
    assert s.learn("银杏项目的数据库是 DuckDB。")


def test_followup_reuses_ids_only_in_same_session(tmp_path, monkeypatch):
    monkeypatch.setattr("memory_lite.bound", lambda _: "")
    fake = Offline()
    d = Directory(tmp_path, Roster(), encoder=fake, assessor=fake)
    s = d.local.store
    source = "I stored the winter gloves in a tin."
    manage_notes(s, "save " + source)
    manage_notes(s, "deep on 10")
    fake.answer = {"action": "lookup", "quotes": [source]}
    secret = "SYNTHETIC_HISTORY_DO_NOT_COPY"

    def turn(tid, session, ok=True):
        text = "¿Y después?"
        args = {
            "platform": "cli",
            "session_id": session,
            "turn_id": str(tid),
            "model": SOL,
        }
        d.start_turn(
            **args,
            user_message=text,
            conversation_history=[
                {"role": "user", "content": secret},
                {"role": "assistant", "content": "ok"},
            ],
        )
        d.rewrite(
            {"model": SOL, "input": [{"role": "user", "content": text}]},
            **args,
            provider="openai-codex",
            api_mode="codex_responses",
        )
        d.finish(**args, completed=ok, turn_exit_reason="text_response")
        assert secret not in json.dumps(fake.sent)
        return fake.sent[-1]["sources"]

    assert turn(1, "A")
    fake.logit = -11
    assert not turn(2, "B")
    assert turn(3, "A", False)[0]["prior_turn_candidate"]
    assert not turn(4, "A")
    fake.logit = 3
    assert turn(5, "A")
    manage_notes(s, "forget d1")
    assert not turn(6, "A")


def _ranked(*items):
    return [
        library.Source(
            library.Hit(i, score),
            {"kind": kind, "ended": None, "parent_ended": None, "parent": None},
        )
        for i, (score, kind) in enumerate(items, 1)
    ]


def test_partial_rank_is_not_a_clear_lead():
    assert not reflection.direct_matches(_ranked((-2, "source")), True)
    assert not reflection.direct_matches(
        _ranked((-2, "source"), (None, "source")), True
    )
    assert not reflection.direct_matches(_ranked((-2, "source"), (-3, "source")), True)
    assert not reflection.direct_matches(_ranked((-6, "source"), (-11, "source")), True)
    ranks = _ranked((-2, "source"), (-7, "source"))
    assert reflection.direct_matches(ranks, True) == (1,)
    assert not reflection.direct_matches(ranks, False)
    assert not reflection.direct_matches(
        _ranked((-2, "source"), (-3, "advice"), (-9, "source")), True
    )


def test_topical_advice_cannot_be_recast_as_the_owners_preference():
    assert not reflection.direct_matches(_ranked((4, "advice"), (1, "source")), True)
    assert reflection.direct_matches(
        _ranked((3, "source"), (1.5, "source"), (0, "source")), True
    ) == (1, 2)


def test_weak_neighbour_does_not_disclose_its_family():
    ranks = _ranked((-10, "choice"), (None, "outcome"))
    ranks[1].row["parent"] = 1
    assert not reflection._assessment_sources(ranks, True)
    ranks = _ranked(
        (1, "choice"), (-8, "choice"), (-11, "outcome"), (None, "counterexample")
    )
    ranks[2].row["parent"] = 1
    ranks[3].row["parent"] = 2
    assert [s.hit.key for s in reflection._assessment_sources(ranks, True)] == [1, 3]


@pytest.mark.parametrize(
    ("loc", "expected", "failure"),
    [
        ("es_ES", "Excerpts may be sent to the model", "differs from the preview"),
        ("zh_CN", "摘录可能发给回答模型", "预览和写入不一致"),
    ],
)
def test_maintainer_preview_localizes_risk_but_not_evidence(
    tmp_path, loc, expected, failure
):
    import os
    import subprocess
    import sys

    from install import ROOT

    home = tmp_path / "trial"
    data = tmp_path / "source.txt"
    text = "La caja de acuarelas está debajo del escritorio."
    data.write_text(text)

    def run(*args, success=True):
        result = subprocess.run(
            [sys.executable, "-B", *args],
            check=False,
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "LANGUAGE": loc},
        )
        assert (result.returncode == 0) == success
        assert text not in result.stdout + result.stderr
        return result.stdout if success else result.stderr

    run("install.py", "--home", home)
    base = (
        "-m",
        "migration.import_archive",
        "--home",
        home,
        "--file",
        data,
        "--source",
        "Pintura",
        "--speaker",
        "owner",
    )
    display = run(*base)
    assert expected in display
    receipt = display.split()[-1]
    data.write_text(text + " Otro detalle.")
    assert failure in run(*base, "--apply", receipt, success=False)
    data.write_text(text)
    assert "a1" in run(*base, "--apply", receipt)
    assert text in manage_notes(Store(home), "source d1")


def test_why_discloses_the_local_filter_without_auxiliary_calls(tmp_path):
    enc = Offline()
    s = Store(tmp_path, encoder=enc, assessor=enc, language="en")
    ask = "Where is my bird book?"
    source = "I keep my bird guide in the green desk."
    manage_notes(s, "save " + source)
    plain = s.context(s.plan(ask))
    manage_notes(s, "deep on 3")
    before = manage_notes(s, "deep")
    first = manage_notes(s, "why " + ask)
    assert f"d1 · {len(plain.encode())} bytes" in first
    assert "Sol was not called" in first and source in first
    enc.logit = -10
    weak = manage_notes(s, "why " + ask)
    assert "No quote attached" in weak and "BGE -10" in weak
    assert source in manage_notes(s, "search " + ask)
    assert manage_notes(s, "deep") == before
    assert not enc.sent
    manage_notes(s, "pause")
    assert source not in manage_notes(s, "why " + ask)
    assert source in manage_notes(s, "search " + ask)


def test_native_profile_agrees_with_model_policy():
    from install import ROOT
    from memory_lite.policy import ASTRA, SOL
    from memory_lite.routing import choose

    profile = (ROOT / "profile.yaml").read_text()
    assert f"default: {SOL}\n" in profile
    assert f"allowed_models: [{SOL}]" in profile
    for task, expected in [("review architecture", ASTRA), ("Bonjour", SOL)]:
        route = choose(task)
        assert route.model == expected
        assert f"{route.model}: {route.effort}" in profile


def test_advisories_use_the_process_locale_without_looking_up_a_sender(tmp_path):
    d = Directory(tmp_path, Roster(), language="en")
    problem = d.tool("terminal", {"command": "git reset --hard"})
    assert problem["action"] == "approve" and "Confirm" in problem["message"]
    assert not d.local.store.path.exists()


def test_automatic_instructions_keep_original_voices_and_command_language(tmp_path):
    owner = Store(tmp_path, language="zh")
    member = Store(tmp_path, language="en", member=principal("101"), publisher=owner)
    source = "La caja violeta se guarda debajo del banco."
    for person in (owner, member):
        person.put("boxes", ["violeta"], source)
    question = "La caja violeta"
    zh_plan = owner.plan(question)
    en_plan = member.plan(question)
    assert "备忘" in owner.context(zh_plan)
    assert "Local notes" in member.context(en_plan)
    assert source in member.context(en_plan)
    manage_notes(owner, "lang en")
    manage_notes(member, "lang zh")
    # The two message rewrites may interleave, or come after a preference change.
    with i18n.use("en"):
        assert "备忘" in owner.context(zh_plan)
        assert "备忘" in member.context(member.plan(question))
    with i18n.use("zh"):
        assert "Local notes" in member.context(en_plan)
        assert "Local notes" in owner.context(owner.plan(question))
    assert source in owner.context(owner.plan(question))
    assert "Local notes" in manage_notes(owner, "find violeta")
    manage_notes(owner, "lang auto")
    assert "备忘" in owner.context(owner.plan(question))


@pytest.mark.parametrize("legacy", [False, True])
def test_english_drafts_keep_guard_with_or_without_a_note(tmp_path, legacy):
    s = Store(tmp_path, language="zh")
    manage_notes(s, "lang en")
    if legacy:
        s.put("visit", ["workshop"], "Réunion mardi matin.")
    q = "Draft a short reply to my team about the workshop."
    p = s.plan(q)
    out = s.context(p)
    assert p.draft and "Draft only" in out and "No sending" in out
    assert "仅起草" not in out
    assert ("Réunion mardi matin." in out) == legacy
    assert len(out.encode()) <= 640


def test_shorthand_continuation_clarifies_ambiguity_without_forcing_chinese(tmp_path):
    s = Store(tmp_path, language="en")
    s.learn("星舟项目已完成接口联调，下一步做压力测试。")
    s.learn("银杏项目已完成部分设计，下一步整理文档。")
    p = s.plan("继续上次的项目")
    assert p.clarify and "Clarify" in s.context(p)
    manage_notes(s, "lang zh")
    assert "确认" in s.context(s.plan("继续上次的项目"))
