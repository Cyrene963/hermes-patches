"""Owner-facing acceptance tests. No network, source-tree patches or private data."""

import pytest

from memory_lite import manage_notes
from memory_lite.store import Store


def test_natural_graph_crosses_one_edge_only(tmp_path):
    db = Store(tmp_path)
    for fact in (
        "星舟项目的数据库是 PostgreSQL。",
        "星舟项目的别名是 Orion。",
        "记住，PostgreSQL 的备份工具是 pgBackRest。",
        "记住，pgBackRest 的存储位置是本地磁盘。",
        "青松项目的数据库是 SQLite。",
        "记住，SQLite 的备份工具是 SQLiteBackup。",
    ):
        db.learn(fact)
    result = Store(tmp_path).recall("Orion 如何做备份？")
    assert "pgBackRest" in result and "PostgreSQL" in result
    assert "SQLite" not in result and "本地磁盘" not in result
    assert "SQLiteBackup" in db.recall("青松项目的备份方式")
    assert "pgBackRest" not in db.recall("青松项目的备份方式")
    assert "本地磁盘" not in (db.recall("星舟项目的存储位置") or "")
    assert not db.recall("解释一个数学概念")


def test_correction_conflict_and_undo(tmp_path):
    db = Store(tmp_path)
    db.learn("星舟项目的数据库是 PostgreSQL。")
    (first,) = db.notes()
    db.learn("星舟项目的数据库是 SQLite。")
    assert "PostgreSQL" in db.recall("星舟的数据库")
    assert "SQLite" not in db.recall("星舟的数据库")
    assert "SQLite" in manage_notes(db, "pending")
    db.learn("更正，星舟项目的数据库改为 MariaDB。")
    (new,) = db.notes()
    assert new["id"] > first["id"]
    assert "MariaDB" in db.recall("星舟的数据库")
    assert "SQLite" not in manage_notes(db, "pending")
    manage_notes(db, f"undo {new['name']} {new['id']}")
    assert "PostgreSQL" in db.recall("星舟的数据库")
    (restored,) = db.notes()
    assert restored["id"] > new["id"]
    db.forget(restored["name"], restored["id"])
    assert db.recall("星舟的数据库") is None


@pytest.mark.parametrize(
    "text",
    [
        "我习惯使用 VS Code 吗？",
        "如果星舟项目的数据库是 SQLite。",
        "星舟项目的数据库是 SQLite 吗",
        "他喜欢用英文回答。",
        "请帮我翻译：我偏好简体中文回答。",
        "不要记住星舟项目的数据库是 PostgreSQL。",
        "这次用英文回答。",
        "我想试试英文回复。",
        "记住，密码是 ABCDE12345678。",
        "记住，星舟项目的数据库是 sk-example123456。",
        "聊天记录\n星舟项目的数据库是 PostgreSQL",
        "我喜欢蓝色",
        "继续",
        "帮我看一下",
    ],
)
def test_do_not_learn_untrusted_or_transient(tmp_path, text):
    db = Store(tmp_path)
    db.learn(text)
    assert not db.notes() and not db.pending()


def test_concurrent_independent_and_conflicting_owner_turns(tmp_path):
    cli, dm = Store(tmp_path), Store(tmp_path)
    a = cli.plan("星舟项目的数据库是 PostgreSQL。")
    b = dm.plan("青松项目的数据库是 SQLite。")
    assert cli.commit(a)
    assert dm.commit(b)
    a = cli.plan("更正，星舟项目的数据库是 MariaDB。")
    b = dm.plan("更正，星舟项目的数据库是 DuckDB。")
    assert dm.commit(b)
    assert not cli.commit(a)
    assert "DuckDB" in cli.recall("星舟的数据库")
    assert "SQLite" in cli.recall("青松的数据库")


def test_no_unapproved_replacement_or_stale_accept(tmp_path):
    db = Store(tmp_path)
    db.learn("我偏好用简体中文回答。")
    db.learn("我习惯用英文回答。")
    (proposal,) = db.pending()
    assert "简体中文" in db.recall("读这篇文章")
    assert not db.recall("这次用英文回答")
    manage_notes(db, f"reject {proposal['id']}")
    with pytest.raises(ValueError):
        manage_notes(db, f"accept {proposal['id']}")
    db.learn("我习惯用英文回答。")
    (proposal,) = db.pending()
    manage_notes(db, f"accept {proposal['id']}")
    assert "英文" in db.recall("回答一道题")
    assert not db.pending()
    assert "关闭" in manage_notes(db, "auto off")
    db.learn("更正，我习惯用日语回答。")
    assert "英文" in db.recall("回答一道题")
    assert "开启" in manage_notes(db, "auto on")
    db.learn("更正，我习惯用日语回答。")
    assert "日语" in db.recall("回答一道题")


@pytest.mark.parametrize(
    "text,query,expected",
    [
        ("我平时用 Termius 连接服务器。", "SSH 怎么用", "Termius"),
        ("我日常使用 iPad Pro M4。", "键盘快捷键", "iPad Pro M4"),
        ("我习惯用 VS Code 写代码。", "用什么编辑器", "VS Code"),
        ("以后请用简体中文回复。", "请整理说明", "简体中文"),
        ("我偏好先给结论。", "如何设计", "先给结论"),
        ("星舟项目的测试框架是 pytest。", "星舟怎么做回归", "pytest"),
        ("星舟项目的部署方式是 Docker。", "星舟如何上线", "Docker"),
        ("星舟项目的开发语言是 Go。", "星舟用什么语言", "Go"),
    ],
)
def test_local_facts_do_not_copy_full_user_messages(tmp_path, text, query, expected):
    db = Store(tmp_path)
    db.learn(text)
    assert expected in manage_notes(db, "find " + query)
    assert text not in str(db.notes())


def test_ambiguous_alias_and_overlapping_project_names(tmp_path):
    db = Store(tmp_path)
    for name, engine in (("东岚", "MySQL"), ("东岚云", "DuckDB")):
        db.learn(f"{name}项目的数据库是 {engine}。")
        db.learn(f"{name}项目的别名是 Navi。")
    assert not db.recall("Navi 的数据库")
    assert "DuckDB" in db.recall("东岚云的数据库")
    assert "MySQL" not in db.recall("东岚云的数据库")


def test_spoken_change_checks_the_named_prior_database(tmp_path):
    store = Store(tmp_path)
    store.learn("星舟项目的数据库是 PostgreSQL。")
    store.learn("星舟项目的数据库从 MySQL 改为 SQLite。")
    assert "PostgreSQL" in store.recall("星舟的数据库")
    assert len(store.pending()) == 1
    store.learn("更正，星舟项目的数据库从 PostgreSQL 改为 MariaDB。")
    assert "MariaDB" in store.recall("星舟的数据库") and not store.pending()


@pytest.mark.parametrize(
    "tail", ["什么", "空的", "坏了", "待定", "未知", "NULL", "假的", "有问题"]
)
def test_unknown_or_faulty_is_not_a_product_name(tmp_path, tail):
    db = Store(tmp_path)
    db.learn(f"星舟项目的数据库是{tail}。")
    assert not db.notes()
