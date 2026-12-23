"""Revision-bound dense retrieval. Only score a caller's already authorized rows."""

import hashlib
import logging
import re
import sqlite3
from functools import wraps
from itertools import islice

from .encoder import ENGINE, Unavailable, unpack
from .facts import GLOBAL, SECRET, TOPICS, normalize
from .graph import _direct, _topic_hit, scoped_text
from .i18n import text as tx

LOG = logging.getLogger(__name__)
SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (
 revision INTEGER PRIMARY KEY, engine TEXT NOT NULL, digest BLOB NOT NULL, vector BLOB NOT NULL
);
CREATE TRIGGER IF NOT EXISTS expire_vector AFTER DELETE ON notes
 BEGIN DELETE FROM vectors WHERE revision=OLD.id; END;
"""
BATCH = 12
TOP_K = 6
# Some facts have context or consent constraints stronger than similarity.
RESTRICTED = GLOBAL | {
    "写作示例",
    "写作风格",
    "发送边界",
    "下一步",
    "进度",
    "别名",
    "决策偏好",
    "纠错要求",
}
GENERIC = re.compile(
    r"^(?:(?:好|哦|嗯|继续|接着|收到|算了|可以|不用|行|知道了|谢谢|再来|重试|好的)+|"
    r"yes|no|ok|thank you|thanks|continue|go on|retry)[。,.!？? ]*$"
)
PERSONAL_QUERY = re.compile(
    r"我|平常|平时|以前|之前|习惯|通常|上次|\b(?:i|me|my|mine|our|we|usually|previously)\b"
)


def _digest(body, blob):
    return hashlib.sha256(body.encode() + b"\0" + blob).digest()


def _valid(row):
    blob = row["vector"]
    if (
        row["engine"] == ENGINE
        and isinstance(blob, bytes)
        and row["digest"] == _digest(row["body"], blob)
    ):
        return unpack(blob)
    return None


def index(store, rows, *, rebuild=False):
    """Never hold a DB lock across inference. A concurrent delete cannot be undone."""
    if store.encoder is None:
        raise Unavailable("没有安装本地检索模型")
    existing, missing = {}, []
    for row in rows:
        vector = None if rebuild else _valid(row)
        if vector is not None:
            existing[row["id"]] = vector
        else:
            missing.append(row)
    it = iter(missing)
    while batch := list(islice(it, BATCH)):
        results = store.encoder.passages([r["body"] for r in batch])
        with store.connect(write=True) as db:
            for r, blob in zip(batch, results, strict=True):
                key, body = r["id"], r["body"]
                vector = unpack(blob)
                if vector is None:
                    raise Unavailable("无效向量")
                # Negative IDs are authorized publisher revisions. Never put
                # them or their embeddings in the reader's notebook.
                if (
                    key < 0
                    or db.execute(
                        "INSERT OR REPLACE INTO vectors SELECT id,?,?,? FROM notes WHERE id=? AND body=?",
                        (ENGINE, _digest(body, blob), blob, key, body),
                    ).rowcount
                ):
                    existing[key] = vector
    return existing


def indexed(write):
    """Index committed changes outside the transaction. Availability never gates a write."""

    @wraps(write)
    def commit(self, *args, **kwargs):
        revision = write(self, *args, **kwargs)
        if revision and self.encoder:
            try:
                self.sync_index()
            except (Unavailable, sqlite3.Error, OSError, ValueError):
                LOG.warning("memory_lite: deferred indexing after commit")
        return revision

    return commit


def _eligible(rows, links, labels, direct, excluded, within, children):
    # Imported URI subtrees need an explicit path. A high score never escapes a namespace.
    hidden = {child for _, child in links} | {
        key for key, _, scoped in labels if scoped
    }
    for row in rows:
        if within and row["id"] not in within:
            continue
        if direct and not within and row["subject"] in (None, "本人"):
            continue
        if (
            row["name"] in excluded
            or (row["name"] in hidden and row["name"] not in children)
            or (row["field"] or "").partition("·")[0] in RESTRICTED
        ):
            continue
        if (
            row["subject"]
            and row["subject"] != "本人"
            and normalize(row["subject"]) not in direct
        ):
            continue
        yield row


def _multilingual_winner(pool, logits):
    """Use the pair model to decide. Dense similarity only supplies candidates."""
    winners = sorted(((score, i) for i, score in enumerate(logits)), reverse=True)
    score, idx = winners[0]
    if score < -2.25:
        return []
    if len(winners) > 1 and score - winners[1][0] < (3 if score < 0 else 0.5):
        return []
    cosine, row = pool[idx]
    return [(score, row, cosine, score)]


def _legacy_winners(pool, logits, text, scoped):
    """Compatibility calibration for BGE-base. Both models return logits."""
    winners = []
    for i, ((cosine, row), logit) in enumerate(zip(pool, logits, strict=True)):
        gap = cosine - pool[1][0] if i == 0 and len(pool) > 1 else 0
        if logit >= -2.25 or (
            not scoped
            and PERSONAL_QUERY.search(text)
            and gap >= 0.015
            and len(text) >= 7
            and logit >= -5.3
            and cosine >= 0.80
        ):
            winners.append((logit + 35 * (cosine - pool[0][0]), row, cosine, logit))
    winners.sort(key=lambda p: -p[0])
    return winners


def search(
    store, rows, links, labels, query, excluded, within=(), children=(), *, vector=None
):
    """Choose at most one semantic-only hint. Relatedness alone is insufficient."""
    if not store.encoder or not rows or not isinstance(query, str):
        return None
    text = normalize(query)
    if not 4 <= len(text) <= 768 or SECRET.search(text) or GENERIC.fullmatch(text):
        return None
    direct, subjects = _direct(rows, text)
    if direct and not within and any(_topic_hit(field, text) for field in TOPICS):
        # The question asks for a known field which the scoped graph could
        # not supply. A different property is not a substitute.
        return None
    candidates = list(
        _eligible(rows, links, labels, direct, excluded, within, children)
    )
    if not candidates:
        return None
    try:
        vectors = index(store, candidates)
        prompt = query.strip()
        q = store.encoder.query(prompt) if vector is None else vector
        pool = []
        for r in candidates:
            if r["id"] not in vectors:
                continue
            cosine = sum(a * b for a, b in zip(q, vectors[r["id"]], strict=True))
            if cosine >= 0.73:
                pool.append((cosine, r))
        pool.sort(key=lambda p: -p[0])
        pool = pool[:TOP_K]
        if not pool:
            return None
        # Removing the project name on both sides prevents the reranker from
        # preferring an arbitrary fact just because the two names match.
        scoped = direct and all(r["subject"] not in (None, "本人") for _, r in pool)
        if scoped:
            question = scoped_text(text, direct, subjects)
            if len(question) < 2:
                return None
            logits = store.encoder.rank(
                question, [f"{r['field']}为{r['value']}。" for _, r in pool]
            )
        else:
            logits = store.encoder.rank(prompt, [r["body"] for _, r in pool])
        winners = (
            _multilingual_winner(pool, logits)
            if getattr(store.encoder, "multilingual", False)
            else _legacy_winners(pool, logits, text, scoped)
        )
        if not winners or (len(winners) > 1 and winners[0][0] - winners[1][0] < 0.35):
            return None
        _, row, cosine, logit = winners[0]
        return {
            **row,
            "evidence": tx(
                f"Semantic candidate E5 {cosine:.3f}, BGE {logit:.2f}",
                f"语义候选 E5 {cosine:.3f}，BGE {logit:.2f}",
            ),
        }
    except (Unavailable, sqlite3.Error, OSError, ValueError):
        LOG.warning("memory_lite: dense recall unavailable, using graph and triggers")
        return None
