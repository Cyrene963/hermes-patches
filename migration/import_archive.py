"""One-time import of a reviewed UTF-8 source into the owner's dedicated profile."""

import argparse
import hashlib
import json
import sqlite3
import sys
import unicodedata
from pathlib import Path

from install import check
from memory_lite import archive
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


def _jsonl(line):
    obj = json.loads(line, object_pairs_hook=_object)
    expected = {"locator", "speaker", "dated", "excerpt", "original"}
    if not isinstance(obj, dict) or set(obj) != expected:
        raise ValueError(tx("Check the JSONL fields.", "请核对 JSONL 字段"))
    return archive.Document(**obj)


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


def read(path, label, *, speaker="unknown", on_item=None):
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
                docs = (_jsonl(line),) if is_json else _text(line, n, speaker)
                for doc in docs:
                    if doc.locator in seen:
                        raise ValueError(
                            tx("Duplicate source locator.", "定位编号重复")
                        )
                    seen.add(doc.locator)
                    if len(seen) > archive.CAPACITY:
                        raise ValueError(tx("Too many records.", "资料过多"))
                    if on_item:
                        on_item(doc)
                    else:
                        doc.validate()
                    counts[doc.speaker] += 1
            except (ValueError, TypeError, RecursionError) as exc:
                raise ValueError(
                    tx(
                        f"Line {n} failed content, format or privacy checks.",
                        f"第 {n} 行内容、格式或隐私检查未通过。",
                    )
                ) from exc
    if not seen:
        raise ValueError(tx("No usable records.", "没有有效资料"))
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
        receipt, counts = read(
            path,
            label,
            speaker=speaker,
            on_item=lambda doc: archive.append(db, source, doc),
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
        receipt, counts = read(args.file, args.source, speaker=args.speaker)
        print(tx("Preview only. Nothing saved.", "只预览，未写入。"), counts)
        print(
            tx(
                "Check authorship and permissions. Excerpts may be sent to the model. Originals stay local. Repeated or withdrawn originals and excerpts are skipped. Choose a distinct quote for each source.",
                "请核对作者与授权。摘录可能发给回答模型，原件保存在本机。原文或摘录重复或曾被撤回时会跳过整条。请为不同资料选取可区分的摘录。",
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
