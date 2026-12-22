"""A private graph per principal. Publish explicit, immutable technical facts only."""

import hashlib
import re

from .facts import LABEL, normalize
from .i18n import label as ui_label
from .i18n import text as tx

SCHEMA = """
CREATE TABLE IF NOT EXISTS grants (
 reader TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(reader,revision)
);
CREATE TRIGGER IF NOT EXISTS expire_grant AFTER DELETE ON notes
 BEGIN DELETE FROM grants WHERE revision=OLD.id; END;
CREATE TABLE IF NOT EXISTS binding (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), principal TEXT NOT NULL
);
"""
PUBLIC_FIELDS = frozenset(
    (
        "数据库",
        "备份工具",
        "部署方式",
        "测试框架",
        "开发语言",
        "框架",
        "依赖",
        "别名",
    )
)


def principal(telegram_id):
    return hashlib.sha256(
        ("memory_lite/v3/telegram/" + str(telegram_id)).encode()
    ).hexdigest()


def publishable(row):
    return (
        row["field"] in PUBLIC_FIELDS
        and row["subject"] != "本人"
        and bool(re.fullmatch(rf"{LABEL}(?: {LABEL})?", row["value"]))
    )


class Publisher:
    def bind(self, owner):
        """Pin the local notebook to the first authenticated DM's configured owner."""
        with self.connect() as db:
            row = db.execute("SELECT principal FROM binding").fetchone()
            if row is not None:
                return row[0] == owner
        with self.connect(write=True) as db:
            db.execute("INSERT OR IGNORE INTO binding VALUES(1,?)", (owner,))
            return db.execute("SELECT principal FROM binding").fetchone()[0] == owner

    def _recipient(self, nickname):
        if self.publisher or nickname not in self.readers:
            raise ValueError("仅所有者可以向已配置的成员共享项目技术字段。")
        return self.readers[nickname]

    def share(self, subject, nickname, *, revoke=False):
        reader = self._recipient(nickname)
        with self.connect(write=True) as db:
            rows = db.execute(
                "SELECT n.id,f.* FROM notes n JOIN facts f ON n.name=f.name WHERE f.subject=?",
                (subject,),
            ).fetchall()
            visible = [r for r in rows if publishable(r)]
            if not visible and not revoke:
                raise ValueError("没有可共享的技术字段，请核对完整项目名。")
            if revoke:
                count = sum(
                    db.execute(
                        "DELETE FROM grants WHERE reader=? AND revision=?",
                        (reader, r["id"]),
                    ).rowcount
                    for r in rows
                )
                return tx(
                    f"Revoked {count} grants. Previously shared text cannot be recalled.",
                    f"已撤回 {count} 条共享，已发出的内容无法收回。",
                )
            db.executemany(
                "INSERT OR IGNORE INTO grants VALUES(?,?)",
                [(reader, r["id"]) for r in visible],
            )
            return tx(
                "Current version shared. Edits revoke sharing. ",
                "已共享当前版本，修改后需重新共享。",
            ) + "、".join(sorted(ui_label(r["field"]) for r in visible))

    def publications(self):
        if self.publisher:
            return [tx("Read only ", "只读 ") + r["body"] for r in self.published()]
        aliases = {v: k for k, v in self.readers.items()}
        with self.connect() as db:
            return [
                f"{aliases.get(r['reader'], tx('removed member', '已移除的成员'))} · {r['subject']}{tx(' / ', '的')}{ui_label(r['field'])}@{r['id']}"
                for r in db.execute(
                    "SELECT g.reader,n.id,f.* FROM grants g JOIN notes n ON n.id=g.revision "
                    "JOIN facts f ON f.name=n.name ORDER BY n.id DESC,g.reader"
                )
            ]

    def published(self):
        if not self.publisher or not self.publisher.path.is_file():
            return []
        with self.publisher.connect() as db:
            # Filter in SQL, prior to resolving aliases or building candidates.
            rows = db.execute(
                "SELECT n.*,f.subject,f.field,f.value,v.engine,v.digest,v.vector FROM grants g "
                "JOIN notes n ON n.id=g.revision JOIN facts f ON n.name=f.name "
                "LEFT JOIN vectors v ON n.id=v.revision "
                "WHERE g.reader=? ORDER BY n.id DESC",
                (self.member,),
            )
            return [
                {
                    **r,
                    "id": -r["id"],
                    "name": "shared-" + str(r["id"]),
                    "evidence": "指定成员共享",
                }
                for r in rows
                if publishable(r)
            ]

    def prune_grants(self):
        """Remove stale grants on an explicit membership change, even if a name is reused."""
        with self.connect(write=True) as db:
            db.executemany(
                "DELETE FROM grants WHERE reader=?",
                [
                    (r[0],)
                    for r in db.execute("SELECT DISTINCT reader FROM grants")
                    if r[0] not in self.readers.values()
                ],
            )


def local_first(rows, published):
    """Never join two different owners' entities through a matching name or alias."""
    private = {normalize(r["subject"]) for r in rows if r["subject"]}
    private.update(normalize(r["value"]) for r in rows if r["field"] == "别名")
    collisions = {
        normalize(r["subject"])
        for r in published
        if normalize(r["subject"]) in private
        or (r["field"] == "别名" and normalize(r["value"]) in private)
    }
    return [r for r in published if normalize(r["subject"]) not in collisions]
