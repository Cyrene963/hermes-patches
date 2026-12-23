"""Static V1 footprint. Never run an installer or apply a historical patch."""

import json
import re
from collections import defaultdict
from itertools import combinations

from .check_legacy import BASE, ROOT, git


def blob(name):
    return git(ROOT, "show", f"{BASE}:{name}").stdout.decode("utf-8", errors="replace")


def additions(source):
    files = defaultdict(set)
    path = None
    for line in source.splitlines():
        if line.startswith("diff --git "):
            path = line.partition(" b/")[2]
            if path:
                files[path] = set()
        elif path and line.startswith("+") and not line.startswith("+++ "):
            body = line[1:].strip()
            if len(body) >= 12 and not body.startswith("#"):
                files[path].add(body)
    return files


def copies(installer, tree):
    # Deliberately count only unambiguous default copy steps. Optional stale
    # gateway overlays, web bundles, profiles and patch rewriters are excluded.
    result = {
        "plugins/image_gen/openai/__init__.py",
        "gateway/telegram_sticker_library.py",
        "plugins/memory/hindsight/__init__.py",
    }
    for var, prefix in (
        ("module", "agent"),
        ("tool_file", "tools"),
        ("cron_file", "cron"),
    ):
        group = re.search(rf"^\s*for {var} in ([^;]+); do", installer, re.MULTILINE)
        if not group:
            raise ValueError(var)
        result.update(f"{prefix}/{p}" for p in group[1].split())
    result.update(
        p
        for p in tree
        if p.startswith(
            ("agent/memory_graph/", "plugins/memory/memory_tencentdb/", "tests/")
        )
    )
    return tree & result


def audit():
    tree = set(
        git(ROOT, "ls-tree", "-r", "--name-only", BASE).stdout.decode().splitlines()
    )
    overlay = copies(blob("install.sh"), tree)
    owners = defaultdict(dict)
    patches = sorted(
        p
        for p in tree
        if p.startswith(("patches/", "individual/")) and p.endswith(".patch")
    )
    for patch in patches:
        files = additions(blob(patch))
        if not files:
            raise ValueError(patch)
        for name, lines in files.items():
            owners[name][patch] = lines
    collisions, overwritten, overlap = {}, {}, []
    for path, writers in sorted(owners.items()):
        if len(writers) > 1:
            collisions[path] = sorted(writers)
            for first, second in combinations(writers, 2):
                count = len(writers[first] & writers[second])
                if count >= 3:
                    overlap.append(
                        {
                            "path": path,
                            "same_additions": count,
                            "patches": [first, second],
                        }
                    )
        if path in overlay:
            final = {line.strip() for line in blob(path).splitlines()}
            overwritten[path] = {
                name: {
                    "substantial_additions": len(lines),
                    "absent_from_copy": len(lines - final),
                }
                for name, lines in sorted(writers.items())
            }
    return {
        "commit": BASE,
        "method": "Static diff headers, including malformed patches. Matching added lines are trimmed non-comment lines >=12 characters. No execution or semantic equivalence inferred.",
        "patches": len(patches),
        "target_files": len(owners),
        "shared_target_files": len(collisions),
        "later_copies": len(overwritten),
        "shared": collisions,
        "similar_changes": overlap,
        "copied_after_patch_step": overwritten,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
