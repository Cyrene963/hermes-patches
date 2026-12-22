"""Change only the owner's reviewed labels. Measure the actual material sent to the main model."""

import argparse
import json
import tempfile
from pathlib import Path

from memory_lite import archive, manage_notes
from memory_lite.encoder import LocalEncoder
from memory_lite.routing import TurnRoutes
from memory_lite.store import Store
from migration.import_archive import apply, read
from regression.probe_behavior import outgoing

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/decision-journal.jsonl"
QUESTIONS = (
    ("choice", "¿Qué sala elegí a pesar del ruido?"),
    ("outcome", "¿Cómo se oía la grabación en la primera reunión?"),
    ("exception", "小组讨论时，我会优先考虑房间面积还是隔音？"),
    ("en", "How did the recording sound at the first meeting?"),
    ("fr", "Quelle salle ai-je choisie malgré le bruit ?"),
    ("ja", "グループ討論の部屋は広さと防音のどちらを重視する？"),
    ("advice", "友人にはどんな部屋を勧めましたか？"),
    ("missing", "How many seats did the meeting room have?"),
    ("unrelated", "Where did I leave my sunglasses?"),
)


def example():
    return [
        json.loads(line) for line in EXAMPLE.read_text(encoding="utf-8").splitlines()
    ]


def probe(root, encoder, *, typed, manual=False):
    records = example()
    path = EXAMPLE
    if not typed:
        path = root / "untyped.jsonl"
        with path.open("x", encoding="utf-8") as f:
            for row in records:
                plain = {k: v for k, v in row.items() if k not in ("kind", "link")}
                print(json.dumps(plain, ensure_ascii=False), file=f)
    store = Store(
        root / ("typed" if typed else "plain"), encoder=encoder, language="en"
    )
    if manual:
        assert typed
        ids = {}
        for n, entry in enumerate(records, 1):
            parent = f" d{ids[entry['link']]}" if "link" in entry else ""
            command = f"cases {entry['kind']}{parent} {entry['excerpt']}"
            assert f"saved as d{n}" in manage_notes(store, command)
            ids[entry["locator"]] = n
        with store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM archive_vectors").fetchone()[
                0
            ] == len(records)
    else:
        receipt, _ = read(path, "sample")
        assert apply(store, path, "sample", receipt) == (1, len(records), 0)
        assert archive.index(store) == len(records)
    routes = TurnRoutes(store)
    replies = {}
    for i, (key, text) in enumerate(QUESTIONS, 1):
        request = outgoing(routes, i, text)
        assert request.startswith(text)
        extra = request.removeprefix(text).removeprefix("\n\n")
        ids = [n for n, row in enumerate(records, 1) if row["excerpt"] in extra]
        assert len(extra.encode()) <= 640
        if typed:
            assert ids in ([], [1, 2, 3])
        replies[key] = {"documents": ids, "bytes": len(extra.encode())}
    if typed:
        assert records[-1]["excerpt"] in manage_notes(
            store, "search " + QUESTIONS[6][1]
        )
        assert "Withdrawn" in manage_notes(store, "forget d1")
        with store.connect() as db:
            assert [r[0] for r in db.execute("SELECT id FROM documents")] == [4]
            assert [r[0] for r in db.execute("SELECT id FROM archive_vectors")] == [4]
        assert outgoing(routes, 100, QUESTIONS[1][1]) == QUESTIONS[1][1]
    assert not store.report()
    return replies


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--encoder", required=True, type=Path)
    a = p.parse_args()
    if not __debug__:
        p.error("Enable assertions")
    model = LocalEncoder(a.encoder.resolve(strict=True))
    try:
        with tempfile.TemporaryDirectory() as temp:
            result = {
                k: probe(Path(temp), model, typed=k == "typed")
                for k in ("plain", "typed")
            }
            # Use the official command handler without a dated source file.
            # Compare the selected IDs and UTF-8 budgets, not the record dates.
            manual = probe(Path(temp) / "commands", model, typed=True, manual=True)
            assert manual == result["typed"]
            print(json.dumps({**result, "commands_match_typed": True}, indent=2))
            assert any(r["documents"] for r in result["typed"].values()), (
                "No linked records recalled"
            )
    finally:
        model.close()


if __name__ == "__main__":
    main()
