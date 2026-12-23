"""Offline invariants with controlled vectors. Real weights live in probe_semantic."""

import hashlib
import time

import pytest

from memory_lite import manage_notes
from memory_lite.encoder import (
    ASSETS,
    ENGINE,
    VECTOR,
    LocalEncoder,
    Unavailable,
    unpack,
    verify_assets,
)
from memory_lite.semantic import index
from memory_lite.store import MAX_ROWS, Store

X = (1.0, *([0.0] * 383))
Y = (0.0, 1.0, *([0.0] * 382))


class Model:
    state = "正常"

    def __init__(self):
        self.docs = []
        self.pairs = []
        self.questions = []
        self.logit = 1.0

    def passages(self, docs):
        self.docs.extend(docs)
        return [VECTOR.pack(*(Y if "新备忘" in doc else X)) for doc in docs]

    def query(self, query):
        self.questions.append(query)
        return Y if "new" in query else X

    def rank(self, text, docs):
        self.pairs.extend(docs)
        return [self.logit for _ in docs]


def vectors(store):
    with store.connect() as db:
        return {r[0]: r[1] for r in db.execute("SELECT revision,vector FROM vectors")}


def test_versioned_index_lifecycle(tmp_path):
    model = Model()
    db = Store(tmp_path, encoder=model)
    original = db.put("note", ["锚点"], "旧备忘")
    assert "旧备忘" in db.recall("query with no keyword")
    assert "旧备忘" in db.context(db.plan("query with no keyword"))
    assert "相似记忆" in db.context(db.plan("query with no keyword"))
    assert model.docs == ["旧备忘"]
    assert "E5" in manage_notes(db, "why query with no keyword")
    assert "向量 1/1" in manage_notes(db, "status")
    plan = db.plan("query with no keyword")
    current = db.put("note", ["锚点"], "新备忘", replace=original)
    assert not db.context(plan)
    assert list(vectors(db)) == [current]
    assert not db.recall("old query")
    assert "新备忘" in db.recall("new query")
    restored = db.undo("note", current)
    assert restored > current and list(vectors(db)) == [restored]
    assert "旧备忘" in db.recall("old query")
    assert "重建 1" in manage_notes(db, "reindex")
    db.forget("note", restored)
    assert not vectors(db)
    assert not db.recall("old query")


def test_missing_or_damaged_vector_is_rebuilt_without_history(tmp_path):
    s = Store(tmp_path)
    s.put("memo", ["触发"], "试验资料")
    model = Model()
    reopened = Store(tmp_path, encoder=model)
    assert "试验资料" in reopened.recall("What do we have?")
    for tamper in ("vector=X'ff'", "engine='outdated'", "digest=X'00'"):
        with reopened.connect(write=True) as db:
            db.execute(f"UPDATE vectors SET {tamper}")
        assert "向量 0/1" in reopened.status()
        assert "试验资料" in reopened.recall("What do we have?")
        assert "向量 1/1" in reopened.status()
    assert model.docs == ["试验资料"] * 4
    with reopened.connect() as db:
        assert "What do we have?" not in "\n".join(db.iterdump())
        assert db.execute("SELECT engine FROM vectors").fetchone()[0] == ENGINE


def test_race_forget_during_embedding_never_reinserts_old_content(tmp_path):
    other = Store(tmp_path)
    rev = other.put("memo", ["触发"], "资料")

    class Concurrent(Model):
        def passages(self, docs):
            other.forget("memo", rev)
            return super().passages(docs)

    db = Store(tmp_path, encoder=Concurrent())
    assert not db.recall("meaning only")
    assert not db.notes() and not vectors(db)


def test_corrupt_or_unavailable_model_does_not_break_a_turn(tmp_path):
    model = LocalEncoder(tmp_path / "missing")
    db = Store(tmp_path, encoder=model)
    assert db.learn("星舟项目的数据库是 PostgreSQL。")
    assert db.put("note", ["文件"], "重要文件")
    assert "故障" in db.status()
    assert "PostgreSQL" in db.recall("星舟的数据库")
    assert "重要文件" in db.recall("文件")
    assert db.recall("unrelated") is None
    assert not vectors(db)
    with pytest.raises(Unavailable):
        db.reindex()
    model.close()
    with pytest.raises(Unavailable):
        index(Store(tmp_path), [])


@pytest.mark.parametrize(
    "payload",
    [
        None,
        b"",
        b"bad",
        b"\x00" * VECTOR.size,
        VECTOR.pack(float("nan"), *X[1:]),
        VECTOR.pack(float("inf"), *X[1:]),
    ],
)
def test_only_finite_normalized_vectors_are_accepted(payload):
    assert unpack(payload) is None


def test_ambiguous_lexical_candidates_reranked_and_ties_abstain(tmp_path):
    model = Model()
    db = Store(tmp_path, encoder=model)
    db.put("first", ["项目文档"], "旧备忘")
    db.put("second", ["项目文档"], "新备忘")
    assert "旧备忘" in db.recall("项目文档怎么找") and "新备忘" not in db.recall(
        "项目文档怎么找"
    )
    assert "新备忘" in db.recall("项目文档 new version")
    db.put("duplicate", ["另一词"], "另一条")
    assert not db.recall("unscoped request")
    model.logit = -10
    assert not db.recall("new question")
    assert "旧备忘" in db.recall("项目文档怎么找")


def test_structural_scopes_survive_a_perfect_cosine(tmp_path):
    model = Model()
    s = Store(tmp_path, encoder=model)
    for m in (
        "星舟项目的数据库是 SQLite。",
        "星舟项目的别名是 Navi。",
        "秋水项目的别名是 Navi。",
        "星舟项目下一步整理资料。",
        "我写消息喜欢两句短句。",
        "我给客户的写作示例是十分感谢您的耐心。",
        "我给团队写消息时喜欢轻松活泼。",
        "我选方案时更看重易部署。",
    ):
        assert s.learn(m)
    assert not s.recall("另一个项目用哪个数据库")
    assert not s.recall("Navi 的数据库")
    assert not s.recall("a completely unrelated question")
    assert not model.pairs
    assert "SQLite" in s.recall("星舟的数据库")
    assert "两句短句" in s.recall("请用我的口吻起草回复")


def test_imported_descendants_do_not_escape_via_semantics(tmp_path):
    s = Store(tmp_path, encoder=Model())
    s.put("parent", ["林场"], "新备忘")
    s.put("child", ["备份"], "敏感的项目内说明")
    with s.connect(write=True) as db:
        db.execute("INSERT INTO links VALUES('parent','child')")
    assert not s.recall("备份需要注意什么")
    assert "敏感的项目内说明" in s.recall("林场的备份")


def test_explicit_personal_record_without_a_trigger(tmp_path):
    model = Model()
    s = Store(tmp_path, encoder=model)
    msg = "请记住，我的自行车停在蓝色门旁。"
    assert s.learn(msg)
    assert "蓝色门" in s.context(s.plan("where is the bike?"))
    assert not s.learn(msg) and len(s.notes()) == 1
    assert "蓝色门" in manage_notes(s, "profile")
    assert not s.learn("请记住，我的账号是 123456789。")
    assert not s.learn("我把自行车停在别处。")
    s.learning(False)
    assert not s.learn("记住，我的自行车放在学校里面。")


def test_query_filters_do_not_embed_secrets_or_background_text(tmp_path):
    model = Model()
    s = Store(tmp_path, encoder=model)
    s.put("test", ["触发"], "个人记录")
    for text in (
        "继续",
        "好的",
        "thank you",
        "x" * 769,
        "token=local-only",
        "我完成了。password=x",
    ):
        assert not s.recall(text)
    assert not model.questions
    model.logit = -6
    assert not s.recall("do you know my usual way?")
    assert model.questions


def test_manifest_checks_do_not_trust_filenames(tmp_path):
    for filename in ASSETS:
        (tmp_path / filename).write_bytes(b"wrong")
    with pytest.raises(Unavailable, match="校验"):
        verify_assets(tmp_path)
    assert all(
        len(sha) == 64 and hashlib.sha256(b"wrong").hexdigest() != sha
        for *_, sha in ASSETS.values()
    )


def test_worker_failure_is_bounded_and_does_not_log_text(tmp_path, monkeypatch, caplog):
    import memory_lite.encoder as module

    enc = LocalEncoder(tmp_path)
    monkeypatch.setattr(enc, "_start", lambda: None)
    monkeypatch.setattr(enc, "_verify", lambda op: None)

    def failure(*args):
        raise TimeoutError("do not log this payload")

    monkeypatch.setattr(module, "_exchange", failure)
    for _ in range(2):
        with pytest.raises(Unavailable, match="关键词"):
            enc.query("private sample")
    assert "private sample" not in caplog.text
    assert "do not log" not in caplog.text
    assert enc._retry > time.monotonic()


def test_shared_semantic_scope_rechecked_before_use_and_never_copied(tmp_path):
    from memory_lite.sharing import principal

    reader = principal("222")
    publisher = Store(tmp_path, readers={"mei": reader})
    for line in (
        "星舟项目的数据库是 SQLite。",
        "星舟项目的部署方式是 Docker。",
        "星舟项目已完成验收，下一步更新使用手册。",
        "松林项目的数据库是 MySQL。",
    ):
        publisher.learn(line)
    publisher.share("星舟", "mei")

    class Select(Model):
        def rank(self, text, docs):
            self.pairs.extend(docs)
            return [4.0 if "Docker" in d else -9.0 for d in docs]

    model = Select()
    guest = Store(tmp_path, encoder=model, publisher=publisher, member=reader)
    plan = guest.plan("星舟 uses which runtime packaging system?")
    assert "E5" in str(plan.evidence)
    assert "Docker" in guest.context(plan)
    assert "SQLite" not in guest.context(plan)
    assert all("手册" not in d and "MySQL" not in d for d in model.docs + model.pairs)
    assert not vectors(guest)
    with guest.connect() as db:
        public = "\n".join(db.iterdump())
        assert all(t not in public for t in ("Docker", "MySQL", "SQLite", "验收"))
    publisher.share("星舟", "mei", revoke=True)
    assert not guest.context(plan)
    assert not guest.recall("星舟 uses which runtime packaging system?")


def test_imported_parent_unlocks_only_its_own_semantic_children(tmp_path):
    model = Model()
    s = Store(tmp_path, encoder=model)
    s.put("a", ["云舟"], "新备忘 A")
    s.put("ac", ["软件"], "属于云舟的工具")
    s.put("b", ["松林"], "新备忘 B")
    s.put("bc", ["软件"], "属于松林的工具")
    with s.connect(write=True) as db:
        db.executemany("INSERT INTO links VALUES(?,?)", [("a", "ac"), ("b", "bc")])
    assert "云舟的工具" in s.recall("云舟日常用什么")
    assert not any("松林" in r for r in model.pairs)
    assert not s.recall("日常用什么软件")


def test_full_sized_notebook_can_read_first_and_last_and_refuses_overflow(tmp_path):
    from memory_lite.store import _write

    s = Store(tmp_path)
    with s.connect(write=True) as db:
        for i in range(MAX_ROWS):
            _write(db, f"note{i}", [f"q{i}"], f"结果{i}", 1, None)
    assert len(s.notes()) == MAX_ROWS
    assert f"结果{MAX_ROWS - 1}" in s.recall(f"q{MAX_ROWS - 1} 是什么")
    assert "结果0" in s.recall("q0 是什么")
    with pytest.raises(ValueError, match="已满"):
        s.put("overflow", ["溢出"], "容量检查")
    s.put("note0", ["初始"], "修订", replace=1)
    assert len(s.notes()) == MAX_ROWS and "修订" in s.recall("初始")


def test_project_name_is_scope_not_evidence_of_relevance(tmp_path):
    model = Model()
    db = Store(tmp_path, encoder=model)
    for seed in (
        "星舟项目的别名是 Orion。",
        "星舟项目的数据库是 SQLite。",
        "星舟项目已完成联调，下一步做测试。",
        "我给客户写邮件喜欢先感谢对方。",
    ):
        assert db.learn(seed)
    assert "SQLite" in db.recall("星舟")
    assert "SQLite" in db.recall("介绍一下 Orion 项目")
    assert not db.recall("星舟使用哪个键盘？")
    assert not db.recall("Which editor is the Orion project using for 写代码？")
    assert not db.recall("Orion 用哪个测试框架")
    assert not model.questions
    model.logit = -9.0
    assert not db.recall("Orion 的负责人是谁？")
    assert not db.recall("星舟的负责人是谁？")
    assert model.pairs and all(
        "星舟" not in p and "感谢" not in p and "测试" not in p for p in model.pairs
    )
    model.logit = 2.0
    out = db.recall("Orion 用什么保存用户信息？")
    assert "SQLite" in out and "Orion" in out


def test_digest_cache_is_process_local_split_by_model_and_rejects_changes(
    tmp_path, monkeypatch
):
    import os

    import memory_lite.encoder as module

    assets = tmp_path / "assets"
    assets.mkdir()
    for filename in ASSETS:
        (assets / filename).write_bytes(b"test")
    seen = []

    def verify(root, manifest):
        seen.append(tuple(manifest))
        if any((root / name).read_bytes() != b"test" for name in manifest):
            raise Unavailable("bad digest")

    monkeypatch.setattr(module, "verify_assets", verify)
    enc = LocalEncoder(tmp_path)
    enc._verify("query")
    enc.close()
    enc._verify("nearest")
    enc._verify("passage")
    assert seen == [tuple(module.EMBEDDING)]
    enc._verify("rank")
    assert seen[-1] == tuple(module.BASE)
    LocalEncoder(tmp_path)._verify("rank")
    assert len(seen) == 3
    file = assets / next(iter(module.BASE))
    original = file.stat()
    substitute = assets / "substitute"
    substitute.write_bytes(b"oops")
    os.utime(substitute, ns=(original.st_atime_ns, original.st_mtime_ns))
    os.replace(substitute, file)
    with pytest.raises(Unavailable, match="bad digest"):
        enc._verify("rank")
    with pytest.raises(Unavailable, match="bad digest"):
        enc._verify("rank")
    enc._verify("query")
    assert len(seen) == 5


def test_asset_writes_during_verification_are_rejected(tmp_path, monkeypatch):
    import memory_lite.encoder as module

    assets = tmp_path / "assets"
    assets.mkdir()
    for filename in module.EMBEDDING:
        (assets / filename).write_bytes(b"test")

    def race(root, manifest):
        (root / next(iter(manifest))).write_bytes(b"changed")

    monkeypatch.setattr(module, "verify_assets", race)
    enc = LocalEncoder(tmp_path)
    with pytest.raises(Unavailable, match="已变更"):
        enc._verify("query")
    assert not enc._verified


@pytest.mark.parametrize(
    "reply",
    [
        [],
        [0.55],
        [[0.1, 0.2]],
        [[0.1, False, 0.7]],
        [[float("nan"), 0.3, 0.7]],
        [[0.6, float("inf"), 0.4]],
        [[0.2, 0.2, -1.1]],
        [None, None],
    ],
)
def test_invalid_attribution_worker_frames_do_not_escape(tmp_path, monkeypatch, reply):
    import memory_lite.encoder as module

    enc = LocalEncoder(tmp_path)
    monkeypatch.setattr(enc, "_start", lambda: None)
    monkeypatch.setattr(enc, "_verify", lambda op: None)
    monkeypatch.setattr(module, "_exchange", lambda *a: reply)
    model = {"weights": [0.0] * 384, "typical": [0.0] * 384}
    with pytest.raises(Unavailable):
        enc.attribution("Question", ["Passage"], model)
    assert enc._retry > time.monotonic()
