"""Check that sharing a Unigram vocabulary preserves both vendor tokenizers.

Run this with the fixed encoder runtime's Python from the repository. No
profile, conversation, network, prompt history or model endpoint is needed.
"""

import argparse
import hashlib
import json
from pathlib import Path

from memory_lite.encoder import manifest_for, verify_assets
from memory_lite.encoder_worker import tokenizer
from regression import probe_languages

SPECIAL = (
    ("", ""),
    ("  <mask>  token", "a  b   "),
    ("x ＜ｍａｓｋ＞y", "🪺\n𠮷"),
    ("v1\u00a0v2", "e\u0301\t👩\u200d💻"),
    ("نیم\u200cفاصله", "खिड़की"),
    ("▁ A</s>", "<s> B <unk>"),
    (" abc " * 670, "春夏秋冬" * 350),
)


def pairs():
    yield from SPECIAL
    for group in (
        probe_languages.EXAMPLES,
        probe_languages.ADDITIONAL,
        probe_languages.TRANSFER,
    ):
        for _, line, *questions in group:
            for q in questions:
                yield q, line


def configure(t):
    t.enable_padding(pad_id=1, pad_token="<pad>")
    t.enable_truncation(512)
    return t


def digest(t):
    # Check the full serialized model (all tokens, scores and special IDs)
    # as well as actual output on real script changes and edge cases.
    signature = hashlib.sha256(t.to_str().encode())
    n = 0
    for q, text in pairs():
        for row in (
            t.encode(q, text),
            t.encode("query: " + q),
            t.encode("passage: " + text),
        ):
            payload = [
                row.ids,
                row.offsets,
                row.attention_mask,
                row.type_ids,
                row.special_tokens_mask,
            ]
            signature.update(json.dumps(payload).encode())
            n += 1
    return signature.hexdigest(), n


def verify(root):
    folder = root / "assets"
    both = (folder / "multi-tokenizer.json").is_file()
    specs = manifest_for(both)
    names = ["tokenizer.json", ("multi-" if both else "rank-") + "tokenizer.json"]
    verify_assets(folder, {name: specs[name] for name in names})
    native = {}
    shared = {}
    for first, second in (names, names[::-1]):
        from tokenizers import Tokenizer

        # Compare against the library's original file loader, including every
        # serialized score. A fallback that skipped sharing is not a pass.
        reference = configure(Tokenizer.from_file(str(folder / first)))
        native[first] = digest(reference)
        del reference
        initial = tokenizer(folder / first)
        assert (
            initial.shareable and digest(configure(initial.tokenizer)) == native[first]
        )
        other = tokenizer(folder / second, initial)
        assert other.shareable
        shared[second] = digest(configure(other.tokenizer))
        assert digest(initial.tokenizer) == native[first]
        del initial, other
    assert native == shared
    return {
        "configs_and_encodings_equal": True,
        "directions": len(shared),
        "encodings_each": shared[names[0]][1],
        "multilingual": both,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable Python assertions")
    print(json.dumps(verify(args.encoder)))
