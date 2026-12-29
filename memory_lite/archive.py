"""Owner-authorized source excerpts. Independent of small notes and decision rules."""

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from .decisions import discard_recorded, today
from .encoder import ENGINE, Unavailable, unpack
from .facts import SECRET, normalize
from .i18n import text as tx

CAPACITY = 100_000
MAX_EXCERPT = 480
MAX_ORIGINAL = 8192
JOINERS = "\u200c\u200d"


def displayable(text):
    """Keep orthographic joiners and spacing. Exclude controls and bidi overrides."""
    return text.isprintable() or all(
        c.isprintable() or c in JOINERS or unicodedata.category(c) == "Zs" for c in text
    )


def _fold(text):
    return normalize(text.replace("\u200c", "").replace("\u200d", ""))


def valid_name(name):
    """Names are data, not paths. Allow any script, combining marks and ordinary spaces."""
    return (
        isinstance(name, str)
        and 1 <= len(name) <= 64
        and name[0].isalnum()
        and name == name.strip()
        and all(
            c in " ._-" + JOINERS
            or c.isalnum()
            or unicodedata.category(c).startswith("M")
            for c in name
        )
    )


ROLES = {"owner": "本人", "other": "他人", "unknown": "未确认"}
PRIVATE = re.compile(
    r"(?i)密码|密钥|私钥|验证码|口令|凭据|身份证|住址|银行卡|护照号|手机号码?|"
    r"cookie|password|bearer\s|access[_ -]?token|private[_ -]?key|"
    r"(?<![a-z0-9_.+-])[a-z0-9_.+-]+@[\w.-]+\.[a-z]{2,}|\d{10,}|"
    r"(?<![a-z0-9_-])[a-z0-9_-]{32,}\.[a-z0-9_-]{16,}\.[a-z0-9_-]{12,}"
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS collections(
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, receipt TEXT NOT NULL UNIQUE,
 created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents(
 id INTEGER PRIMARY KEY AUTOINCREMENT, collection INTEGER NOT NULL, locator TEXT NOT NULL,
 dated TEXT NOT NULL, speaker TEXT NOT NULL, excerpt TEXT NOT NULL, original TEXT NOT NULL,
 fingerprint BLOB NOT NULL UNIQUE, UNIQUE(collection,locator)
);
CREATE TABLE IF NOT EXISTS archive_vectors(
 id INTEGER PRIMARY KEY, engine TEXT NOT NULL, vector BLOB NOT NULL, checksum BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS document_access ON documents(speaker,id,fingerprint);
CREATE INDEX IF NOT EXISTS archive_engines ON archive_vectors(engine,id);
CREATE TABLE IF NOT EXISTS archive_withdrawals(fingerprint BLOB PRIMARY KEY);
CREATE TABLE IF NOT EXISTS archive_manual(id INTEGER PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS manual_withdraw AFTER DELETE ON documents
 BEGIN DELETE FROM archive_manual WHERE id=old.id; END;
CREATE TABLE IF NOT EXISTS archive_excerpts(id INTEGER PRIMARY KEY, fingerprint BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS excerpt_fingerprint ON archive_excerpts(fingerprint);
CREATE TRIGGER IF NOT EXISTS withdraw_excerpt AFTER DELETE ON documents
 BEGIN
    INSERT OR IGNORE INTO archive_withdrawals SELECT fingerprint FROM archive_excerpts WHERE id=old.id;
    DELETE FROM archive_excerpts WHERE id=old.id;
 END;
CREATE TABLE IF NOT EXISTS archive_state(id INTEGER PRIMARY KEY CHECK(id=1), stamp TEXT NOT NULL);
INSERT OR IGNORE INTO archive_state VALUES(1,hex(randomblob(16)));
CREATE TRIGGER IF NOT EXISTS remove_collection AFTER DELETE ON collections
 BEGIN DELETE FROM documents WHERE collection=old.id; END;
CREATE TRIGGER IF NOT EXISTS withdraw_document AFTER DELETE ON documents
 BEGIN
    INSERT OR IGNORE INTO archive_withdrawals VALUES(old.fingerprint);
    DELETE FROM archive_vectors WHERE id=old.id;
    UPDATE archive_state SET stamp=hex(randomblob(16));
 END;
"""
# Lazily created during the first approved import. A system without FTS5 can still
# use the plugin. External content keeps a single canonical copy of each original.
FTS = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS archive_text USING fts5(original,content='documents',content_rowid='id',tokenize='trigram')",
    "CREATE VIRTUAL TABLE IF NOT EXISTS archive_terms USING fts5(terms,tokenize='unicode61')",
    """CREATE TRIGGER IF NOT EXISTS archive_insert AFTER INSERT ON documents
       BEGIN INSERT INTO archive_text(rowid,original) VALUES(new.id,new.original); END""",
    """CREATE TRIGGER IF NOT EXISTS archive_remove AFTER DELETE ON documents
       BEGIN INSERT INTO archive_text(archive_text,rowid,original) VALUES('delete',old.id,old.original); END""",
    """CREATE TRIGGER IF NOT EXISTS archive_unlist AFTER DELETE ON documents
       BEGIN DELETE FROM archive_terms WHERE rowid=old.id; END""",
)


@dataclass(frozen=True)
class Document:
    locator: str
    speaker: str
    dated: str
    excerpt: str = field(repr=False)
    original: str = field(repr=False)

    def validate(self):
        if not all(
            isinstance(t, str)
            for t in (
                self.locator,
                self.speaker,
                self.dated,
                self.excerpt,
                self.original,
            )
        ):
            raise ValueError("档案格式无效")
        if (
            not valid_name(self.locator)
            or self.speaker not in ROLES
            or not displayable(self.excerpt)
            or not self.excerpt.strip()
            or not self.original.strip()
            or len(self.excerpt.encode()) > MAX_EXCERPT
            or len(self.original.encode()) > MAX_ORIGINAL
            or not displayable(self.original.replace("\n", " ").replace("\t", " "))
        ):
            raise ValueError("档案内容、作者或长度不合要求")
        if self.dated:
            try:
                valid = date.fromisoformat(self.dated).isoformat()
            except ValueError:
                raise ValueError("档案日期无效") from None
            if valid != self.dated or valid > today():
                raise ValueError("日期应为已发生的 YYYY-MM-DD")
        if not public_text(self.original + "\n" + self.excerpt + "\n" + self.locator):
            raise ValueError("发现疑似私密字段，未导入")
        if self.excerpt not in self.original:
            raise ValueError("摘录必须逐字来自原文")
        return self

    def fingerprint(self):
        # Duplicated files, labels or timestamps are not independent corroboration.
        return fingerprint(self.original)


def fingerprint(original):
    return hashlib.sha256(normalize(original).encode()).digest()


def public_text(text):
    lower = _fold(text)
    return not (SECRET.search(lower) or PRIVATE.search(lower))


def units(text):
    """Unicode letter, mark and number runs, independent of language and word breaks."""
    part = []
    for c in _fold(text):
        if c.isalnum() or unicodedata.category(c).startswith("M"):
            part.append(c)
        elif part:
            yield "".join(part)
            part = []
    if part:
        yield "".join(part)


def terms(text):
    # Encode code points for FTS5 so its older Unicode tables cannot drop marks or
    # split different scripts inconsistently. The boundary token stops cross-word hits.
    return " sep ".join(
        " ".join(f"u{ord(c):x}" for c in token) for token in units(text)
    )


def prepare(db):
    for ddl in FTS:
        db.execute(ddl)


def collection(db, name, receipt):
    if not valid_name(name) or not public_text(name):
        raise ValueError("请用不含私人信息的简短来源名称")
    return db.execute(
        "INSERT INTO collections(name,receipt,created) VALUES(?,?,?)",
        (name, receipt, today()),
    ).lastrowid


def backfill_excerpts(db):
    """One-time upgrade for early archive databases. Keep every existing ID."""
    rows = db.execute(
        "SELECT id,excerpt,fingerprint FROM documents WHERE original!=excerpt"
    )
    for key, quote, original in rows:
        digest = fingerprint(quote)
        if digest != original:
            db.execute(
                "INSERT OR IGNORE INTO archive_excerpts VALUES(?,?)", (key, digest)
            )
    discard_recorded(db)


def _seen(db, digest):
    # One identity across manual quotes, approved excerpts and whole sources.
    # All branches use an index. Never scan raw documents during a normal save.
    return (
        db.execute(
            """SELECT 1 FROM documents WHERE fingerprint=?1
           UNION ALL SELECT 1 FROM archive_excerpts WHERE fingerprint=?1
           UNION ALL SELECT 1 FROM archive_withdrawals WHERE fingerprint=?1 LIMIT 1""",
            (digest,),
        ).fetchone()
        is not None
    )


def append(db, source, doc):
    doc.validate()
    basis = doc.fingerprint()
    excerpt = basis if doc.excerpt == doc.original else fingerprint(doc.excerpt)
    if _seen(db, basis) or (excerpt != basis and _seen(db, excerpt)):
        return None
    row = db.execute(
        """
        INSERT INTO documents(collection,locator,dated,speaker,excerpt,original,fingerprint)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING""",
        (source, doc.locator, doc.dated, doc.speaker, doc.excerpt, doc.original, basis),
    )
    if not row.rowcount:
        return None
    key = row.lastrowid
    if excerpt != basis:
        db.execute("INSERT INTO archive_excerpts VALUES(?,?)", (key, excerpt))
    db.execute(
        "INSERT INTO archive_terms(rowid,terms) VALUES(?,?)",
        (key, terms(doc.excerpt)),
    )
    return key


def remember(db, doc):
    prepare(db)
    if db.execute("SELECT count(*) FROM documents").fetchone()[0] >= CAPACITY:
        raise ValueError("档案已满")
    db.execute(
        "INSERT OR IGNORE INTO collections(name,receipt,created) VALUES('Verbatim','native',?)",
        (today(),),
    )
    source = db.execute("SELECT id FROM collections WHERE receipt='native'").fetchone()[
        0
    ]
    key = append(db, source, doc)
    if key:
        discard_recorded(db)
    return key


def seen(db, original):
    return _seen(db, fingerprint(original))


def spoken(text, day):
    if not isinstance(text, str) or len(text.strip()) < 3:
        raise ValueError("需要本人的一段原话")
    return Document(
        "voice-" + hashlib.sha256(text.encode()).digest()[:12].hex("-", 4),
        "owner",
        day,
        text,
        text,
    ).validate()


def invalidate(db):
    db.execute("UPDATE preferences SET generation=generation+1,epoch=epoch+1")


# Include both directions of each relationship. Hiding just a counterexample
# would make an automatic summary of the decision misleading. UNION terminates
# even for a malformed cycle. Rows keep their own policy if a link is deleted.
FAMILY = """WITH RECURSIVE family(id) AS (
    SELECT id FROM documents WHERE id=? AND speaker='owner'
    UNION SELECT x.parent FROM decisions x JOIN family f ON f.id=x.id WHERE x.parent IS NOT NULL
    UNION SELECT x.id FROM decisions x JOIN family f ON f.id=x.parent
    UNION SELECT v.prior FROM decision_revisions v JOIN family f ON f.id=v.revision
    UNION SELECT v.revision FROM decision_revisions v JOIN family f ON f.id=v.prior
)
"""


def manual_only(db, key, enabled):
    """One explicit owner action, no quote rewriting, indexing or model calls."""
    if not db.execute(
        "SELECT 1 FROM documents WHERE id=? AND speaker='owner'", (key,)
    ).fetchone():
        return tx("No matching owner record.", "未找到本人的该条原话。")
    db.execute(
        FAMILY
        + (
            "INSERT OR IGNORE INTO archive_manual SELECT id FROM family"
            if enabled
            else "DELETE FROM archive_manual WHERE id IN (SELECT id FROM family)"
        ),
        (key,),
    )
    count = db.execute("SELECT changes()").fetchone()[0]
    if count:
        invalidate(db)
    if enabled:
        return (
            tx(
                f"d{key} and linked records are manual only. {count} changed. "
                "Manual search and earlier conversations remain available.",
                f"d{key} 和关联记录已设为仅手动查找。本次更改 {count} 条。仍可手动查找，不影响旧会话。",
            )
            + f" /memo source d{key} restore"
        )
    return tx(
        f"d{key} and linked records follow the existing memory settings again. {count} changed.",
        f"d{key} 和关联记录已恢复遵循现有记忆设置。本次更改 {count} 条。",
    )


def withdraw(db, ref, key):
    table = {"a": "collections", "d": "documents"}[ref]
    if db.execute(f"DELETE FROM {table} WHERE id=?", (key,)).rowcount:
        discard_recorded(db)
        invalidate(db)
        return tx(
            "Withdrawn from recall and indexes. Existing conversations and older backups are separate.",
            "档案已撤回，来源摘录和索引不再可查。原会话及旧备份另行管理。",
        )
    return tx("No matching record.", "未找到记录。")


def vector_checksum(key, fingerprint, blob):
    """Bind an E5 vector to its author-approved document. Also checked by the isolated worker."""
    return hashlib.sha256(key.to_bytes(8, "little") + fingerprint + blob).digest()


def index(store, *, rebuild=False, limit=None, only=None):
    """No transaction during inference. A deleted revision can never be reinserted."""
    if not store.encoder or store.member is not None:
        raise Unavailable("仅本人已配置的离线模型可以建立档案向量")
    if limit is not None and limit < 1:
        raise ValueError("无效批次")
    last = only - 1 if only is not None else 0
    count = 0
    while limit is None or count < limit:
        size = min(64, limit - count) if limit is not None else 64
        with store.connect(maintenance=only is None) as db:
            rows = db.execute(
                """
              SELECT d.id,d.excerpt,d.fingerprint FROM documents d
              LEFT JOIN archive_vectors v ON d.id=v.id
              WHERE d.id>? AND d.id<=? AND (? OR v.id IS NULL OR v.engine!=?)
              ORDER BY d.id LIMIT ?""",
                (last, only if only is not None else 2**63 - 1, rebuild, ENGINE, size),
            ).fetchall()
        if not rows:
            break
        last = rows[-1]["id"]
        blobs = []
        for offset in range(0, len(rows), 16):
            blobs.extend(
                store.encoder.passages(
                    [r["excerpt"] for r in rows[offset : offset + 16]]
                )
            )
        with store.connect(write=True, maintenance=only is None) as db:
            # A normal save can extend the exact in-memory matrix. Only append
            # if all earlier vector IDs are untouched, under the same write lock.
            extend = (
                only is not None
                and not rebuild
                and not db.execute(
                    "SELECT 1 FROM archive_vectors WHERE id>=? LIMIT 1", (only,)
                ).fetchone()
            )
            modified = 0
            for r, blob in zip(rows, blobs, strict=True):
                if unpack(blob) is None:
                    raise Unavailable("无效档案向量")
                sig = vector_checksum(r["id"], r["fingerprint"], blob)
                modified += db.execute(
                    """INSERT OR REPLACE INTO archive_vectors
                    SELECT id,?,?,? FROM documents WHERE id=? AND fingerprint=?""",
                    (ENGINE, blob, sig, r["id"], r["fingerprint"]),
                ).rowcount
            count += modified
            if modified and extend:
                db.execute(
                    """UPDATE archive_state SET
                       stamp=substr(stamp,-32)||':'||hex(randomblob(16))"""
                )
            elif modified:
                db.execute("UPDATE archive_state SET stamp=hex(randomblob(16))")
        if only is not None:
            break
    return count
