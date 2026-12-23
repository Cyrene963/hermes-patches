"""Only the independently checked files may share an immutable Unigram."""

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from memory_lite import encoder_worker as worker
from memory_lite.encoder import BASE, EMBEDDING, MULTILINGUAL


def test_only_the_three_tested_tokenizers_are_certified():
    assert worker.SHARED_UNIGRAM == {
        entry[-1]
        for filename, entry in (BASE | EMBEDDING | MULTILINGUAL).items()
        if filename.endswith("tokenizer.json")
    }


CONFIG = {
    "normalizer": {"type": "Strip", "strip_right": True},
    "added_tokens": [
        {"content": "<unk>", "id": 0},
        {"content": "<mask>", "id": 250001, "lstrip": True},
    ],
    "model": {"type": "Unigram", "unk_id": 0, "vocab": [["<unk>", 0], ["a", -0.3]]},
}
RAW = json.dumps(CONFIG).encode()


def setup(monkeypatch, version):
    fake = SimpleNamespace(
        from_buffer=lambda raw: SimpleNamespace(model=object(), raw=raw),
        from_str=lambda data: SimpleNamespace(config=json.loads(data)),
    )
    monkeypatch.setitem(
        sys.modules, "tokenizers", SimpleNamespace(Tokenizer=fake, __version__=version)
    )
    monkeypatch.setattr(worker, "SHARED_UNIGRAM", {hashlib.sha256(RAW).hexdigest()})


@pytest.mark.parametrize(
    "change",
    [
        RAW.replace(b"-0.3", b"-0.300000000000001"),
        RAW.replace(b'"a"', b'"b"'),
        RAW.replace(b'"id": 0', b'"id": 3'),
        RAW.replace(b'"unk_id": 0', b'"unk_id": 1'),
        RAW.replace(b"Unigram", b"WordPiece"),
        RAW.replace(b"Strip", b"Lowercase"),
        RAW + b" ",
    ],
)
@pytest.mark.parametrize("first", (True, False))
def test_change_in_either_file_forces_independent_loading(
    tmp_path, monkeypatch, change, first
):
    setup(monkeypatch, "0.22.2")
    path = tmp_path / "tokenizer.json"
    path.write_bytes(change if first else RAW)
    one = worker.tokenizer(path)
    path.write_bytes(RAW if first else change)
    two = worker.tokenizer(path, one)
    assert one.tokenizer.model is not two.tokenizer.model
    assert (one.shareable, two.shareable) == (not first, first)
    assert two.tokenizer.raw == path.read_bytes()


def test_no_sharing_on_a_different_runtime(tmp_path, monkeypatch):
    setup(monkeypatch, "0.23.0")
    path = tmp_path / "tokenizer.json"
    path.write_bytes(RAW)
    initial = worker.tokenizer(path)
    other = worker.tokenizer(path, initial)
    assert not initial.shareable and not other.shareable
    assert initial.tokenizer.model is not other.tokenizer.model


def test_share_keeps_special_tokens_and_model_local_settings(tmp_path, monkeypatch):
    setup(monkeypatch, "0.22.2")
    path = tmp_path / "tokenizer.json"
    path.write_bytes(RAW)
    initial = worker.tokenizer(path)
    second, known = worker.tokenizer(path, initial)
    assert initial.shareable and known
    assert second is not initial.tokenizer
    assert second.model is initial.tokenizer.model
    assert second.config["model"]["vocab"] == {"<unk>": 0, "<mask>": 250001}
    assert second.config["added_tokens"] == CONFIG["added_tokens"]
    assert second.config["normalizer"] == CONFIG["normalizer"]
