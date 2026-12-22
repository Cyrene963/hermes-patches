"""One-time import of a reviewed UTF-8 source into the owner's dedicated profile."""

import argparse
import hashlib
import json
import sqlite3
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from install import check
from memory_lite import archive, decisions
from memory_lite.encoder import LocalEncoder
from memory_lite.i18n import default_language, use
from memory_lite.i18n import text as tx
from memory_lite.store import Store

MAX_FILE = 768 * 1024 * 1024
MAX_LINE = 64 * 1024


def _object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError(tx("Duplicate field.", "字段重复"))
    return data


@dataclass(frozen=True)
class Annotation:
    kind: str
    link: str | None = None


class AnnotationError(ValueError):
    """Safe to display. Never include file content, locators or existing IDs."""


def _jsonl(line):
    obj = json.loads(line, object_pairs_hook=_object)
    expected = {"locator", "speaker", "dated", "excerpt", "original"}
    if (
        not isinstance(obj, dict)
        or not expected <= obj.keys()
        or obj.keys() - expected - {"kind", "link"}
    ):
        raise ValueError(tx("Check the JSONL fields.", "请核对 JSONL 字段"))
    info = None
    if "kind" in obj or "link" in obj:
        kind = obj.pop("kind", None)
        if (
            obj["speaker"] != "owner"
            or not decisions.valid_day(obj["dated"])
            or kind not in decisions.KINDS
            or kind == "correction"
            or "link" in obj
            and not isinstance(obj["link"], str)
        ):
            raise AnnotationError(
                tx(
                    "A decision record needs owner authorship, a date and a supported kind.",
                    "带有类别的记录需要本人身份、日期和受支持的类别。",
                )
            )
        info = Annotation(kind, obj.pop("link", None))
    return archive.Document(**obj), info


def _check_link(doc, info, anchors):
    """Only an earlier choice or criterion in this same stream can be a parent."""
    if info.link is not None:
        role, dated = anchors.get(info.link, (None, None))
        if role not in decisions.PARENTS.get(info.kind, ()) or dated > doc.dated:
            raise AnnotationError(
                tx(
                    "Check the parent locator, kind and dates within this file.",
                    "请核对本文件中较早记录的编号、类别和日期。",
                )
            )
    elif info.kind == "outcome":
        raise AnnotationError(
            tx("An outcome must link to a choice.", "结果必须指向一次选择。")
        )
    if info.kind in ("choice", "criterion"):
        anchors[doc.locator] = (info.kind, doc.dated)


def _text(line, n, speaker):
    sample = line.replace("\t", " ").strip()
    # Scan the entire line first. A credential must never escape across a split.
    if not archive.displayable(sample) or not archive.public_text(sample):
        raise ValueError(tx("Invalid source format.", "档案格式无效"))
    for part, excerpt in enumerate(_spans(sample), 1):
        locator = f"L{n}" + (f".{part}" if part > 1 else "")
        yield archive.Document(locator, speaker, "", excerpt, excerpt)


def _spans(text):
    """Nonoverlapping exact spans for plain text. Never expand an approved JSONL quote."""
    start = 0
    while start < len(text):
        size = end = boundary = 0
        for pos in range(start, len(text)):
            char = text[pos]
            size += len(char.encode())
            if size > archive.MAX_EXCERPT:
                break
            if pos + 1 < len(text) and (
                char in archive.JOINERS
                or text[pos + 1] in archive.JOINERS
                or unicodedata.category(text[pos + 1]).startswith("M")
                or unicodedata.combining(char) == 9
            ):
                continue
            end = pos + 1
            if size >= archive.MAX_EXCERPT // 2 and (
                char.isspace() or unicodedata.category(char) == "Po"
            ):
                boundary = end
        if not end:
            raise ValueError(
                tx("A single text segment exceeds the limit.", "单个文本片段过长")
            )
        stop = end if end == len(text) else (boundary or end)
        excerpt = text[start:stop].strip()
        if excerpt:
            yield excerpt
        start = stop


def read(path, label, *, speaker="unknown", on_item=None, annotations=None):
    """Validate every record in the same stream that contributes to the preview ID."""
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > MAX_FILE
        or path.suffix.lower() not in (".jsonl", ".txt", ".md")
    ):
        raise ValueError(
            tx(
                "Use one regular JSONL, TXT or Markdown file.",
                "只处理指定的普通 JSONL、TXT 或 Markdown 文件",
            )
        )
    if (
        not archive.valid_name(label)
        or label.casefold() in {"verbatim", "本人口述"}
        or not archive.public_text(label)
    ):
        raise ValueError(tx("Invalid collection name.", "来源名称无效"))
    is_json = path.suffix.lower() == ".jsonl"
    if speaker not in archive.ROLES or (is_json and speaker != "unknown"):
        raise ValueError(
            tx(
                "JSONL records supply their own speaker. For plain text, choose a single role.",
                "JSONL 逐条指定作者，普通文本请指定一种来源角色",
            )
        )
    digest = hashlib.sha256(f"archive-v3\0{label}\0{speaker}\0{is_json}\0".encode())
    seen = set()
    anchors = {}
    roles = Counter()
    counts = dict.fromkeys(archive.ROLES, 0)
    total = n = 0
    with path.open("rb") as f:
        while data := f.readline(MAX_LINE + 1):
            total += len(data)
            n += 1
            if len(data) > MAX_LINE or total > MAX_FILE:
                raise ValueError(
                    tx("File or line exceeds the size limit.", "文件或单行过长")
                )
            digest.update(data)
            try:
                line = data.decode("utf-8-sig" if n == 1 else "utf-8").strip()
                if not line:
                    continue
                if is_json:
                    record, info = _jsonl(line)
                    docs = (record,)
                else:
                    docs, info = _text(line, n, speaker), None
                for doc in docs:
                    if doc.locator in seen:
                        raise ValueError(
                            tx("Duplicate source locator.", "定位编号重复")
                        )
                    seen.add(doc.locator)
                    if len(seen) > archive.CAPACITY:
                        raise ValueError(tx("Too many records.", "资料过多"))
                    if info is not None:
                        _check_link(doc, info, anchors)
                        roles[info.kind] += 1
                        if info.link is not None:
                            roles["links"] += 1
                    if on_item:
                        on_item(doc, info)
                    else:
                        doc.validate()
                    counts[doc.speaker] += 1
            except AnnotationError as exc:
                raise ValueError(
                    tx(f"Line {n} · ", f"第 {n} 行 · ") + str(exc)
                ) from None
            except (ValueError, TypeError, RecursionError) as exc:
                raise ValueError(
                    tx(
                        f"Line {n} failed content, format or privacy checks.",
                        f"第 {n} 行内容、格式或隐私检查未通过。",
                    )
                ) from exc
    if not seen:
        raise ValueError(tx("No usable records.", "没有有效资料"))
    if annotations is not None:
        annotations.update(roles)
    return digest.hexdigest(), counts


def apply(store, path, label, approval, *, speaker="unknown"):
    if store.member is not None:
        raise ValueError(tx("Only the owner can import an archive.", "只支持本人档案"))
    with store.connect(write=True, maintenance=True) as db:
        if db.execute(
            "SELECT 1 FROM collections WHERE name=? OR receipt=?", (label, approval)
        ).fetchone():
            raise ValueError(
                tx(
                    "Source already registered. No records were replaced.",
                    "该来源已登记，未覆盖",
                )
            )
        archive.prepare(db)
        source = archive.collection(db, label, approval)
        before = db.execute("SELECT count(*) FROM documents").fetchone()[0]
        parents = {}

        def save(doc, info):
            key = archive.append(db, source, doc)
            if info is None:
                return
            if not key:
                # Never drop the negative half of a linked case or bind to an
                # unrelated record already present in a different collection.
                raise AnnotationError(
                    tx(
                        "An annotated entry is duplicated or withdrawn. Nothing imported.",
                        "带有类别的资料重复或已撤回，整批未写入。",
                    )
                )
            parent = parents[info.link] if info.link is not None else None
            decisions.annotate(db, key, info.kind, parent)
            if info.kind in ("choice", "criterion"):
                parents[doc.locator] = key

        receipt, counts = read(
            path,
            label,
            speaker=speaker,
            on_item=save,
        )
        if receipt != approval:
            raise ValueError(
                tx(
                    "The source differs from the preview. All changes rolled back.",
                    "预览和写入不一致，全部回滚",
                )
            )
        added = db.execute(
            "SELECT count(*) FROM documents WHERE collection=?", (source,)
        ).fetchone()[0]
        if before + added > archive.CAPACITY:
            raise ValueError(
                tx(
                    "Archive capacity exceeded. All changes rolled back.",
                    "档案容量不足，全部回滚",
                )
            )
        if not added:
            raise ValueError(
                tx(
                    "Every record was already stored or withdrawn. No changes.",
                    "全部已存在或已撤回，未写入",
                )
            )
        archive.discard_recorded(db)
        archive.invalidate(db)
        return source, added, sum(counts.values()) - added


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--home", type=Path, required=True)
    p.add_argument("--file", type=Path)
    p.add_argument("--source")
    p.add_argument("--speaker", choices=archive.ROLES, default="unknown")
    actions = p.add_mutually_exclusive_group()
    actions.add_argument("--apply", metavar="PREVIEW_ID")
    actions.add_argument("--index", action="store_true")
    args = p.parse_args()
    home = args.home.expanduser().absolute()
    check(home)
    if args.index:
        if args.file or args.source or args.speaker != "unknown":
            p.error(tx("Run --index separately.", "--index 单独运行"))
        runtime = home / "plugin-data/memory_lite/encoder"
        if not runtime.is_dir():
            raise ValueError(tx("Install the local encoder first.", "未安装向量模型"))
        encoder = LocalEncoder(runtime)
        try:
            n = archive.index(Store(home, encoder=encoder))
            print(tx(f"Indexed {n} new excerpts.", f"本次补齐 {n} 条向量。"))
        finally:
            encoder.close()
        return
    if not args.file or not args.source:
        p.error(tx("Specify --file and --source.", "请指定 --file 和 --source"))
    if args.apply is None:
        annotations = Counter()
        receipt, counts = read(
            args.file, args.source, speaker=args.speaker, annotations=annotations
        )
        print(tx("Preview only. Nothing saved.", "只预览，未写入。"), counts)
        if annotations:
            print(
                tx("Review these classifications and links.", "请同时核对分类和关联。"),
                dict(annotations),
            )
            print(
                tx(
                    "A repeated or withdrawn annotated entry cancels the entire import.",
                    "已分类记录重复或曾被撤回时，整批取消导入。",
                )
            )
        print(
            tx(
                "Check authorship and permissions. Excerpts may be sent to the model. Originals stay local. Plain duplicates or withdrawals are skipped. Choose a distinct quote for each source.",
                "请核对作者与授权。摘录可能发给回答模型，原件保存在本机。普通记录的原文或摘录重复或曾被撤回时会跳过整条。请为不同资料选取可区分的摘录。",
            )
        )
        print(tx("To approve this snapshot use --apply", "确认后使用 --apply"), receipt)
        return
    source, n, skipped = apply(
        Store(home), args.file, args.source, args.apply, speaker=args.speaker
    )
    print(
        tx(
            f"Collection a{source} added {n} records and skipped {skipped} duplicates or withdrawals. Run --index to embed the new excerpts.",
            f"档案 a{source} 已导入 {n} 条，跳过重复或已撤回 {skipped} 条。可用 --index 补齐向量。",
        )
    )


if __name__ == "__main__":
    with use(default_language()):
        try:
            main()
        except ValueError as error:
            sys.exit(str(error))
        except (OSError, sqlite3.Error, RuntimeError):
            sys.exit(
                tx(
                    "Import status uncertain. Inspect the archive.",
                    "操作未确认，请查看导入状态。",
                )
            )
