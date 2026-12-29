"""Compare the historical patches against a clean upstream Git index. Never apply them."""

import argparse
import csv
import os
import subprocess
import sys
from pathlib import Path

BASE = "9e6c10898f06ba404b80002167d0206278ffd4b0"
ROOT = Path(__file__).resolve().parents[1]


def git(root, *args, data=None, check=True):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        env={**os.environ, "LC_ALL": "C"},
        input=data,
        capture_output=True,
        check=check,
    )


def check_patch(upstream, patch, reverse):
    flags = ["--reverse"] if reverse else []
    result = git(
        upstream,
        "apply",
        "--check",
        "--cached",
        *flags,
        data=patch,
        check=False,
    )
    if not result.returncode:
        return "通过"
    errors = result.stderr.decode("utf-8", errors="replace").splitlines()
    if errors and errors[0].startswith("error: corrupt patch at line "):
        return errors[0]
    if result.returncode != 1 or not any(line.startswith("error:") for line in errors):
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return next(line for line in errors if line.startswith("error:"))


def inventory(upstream):
    git(upstream, "diff", "--cached", "--quiet", "HEAD", "--")
    sha = git(upstream, "rev-parse", "HEAD").stdout.decode().strip()
    names = git(ROOT, "ls-tree", "-r", "--name-only", BASE).stdout.decode().splitlines()
    for name in names:
        if name.endswith(".patch"):
            patch = git(ROOT, "show", f"{BASE}:{name}").stdout
            yield (
                name,
                sha,
                check_patch(upstream, patch, False),
                check_patch(upstream, patch, True),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path, help="clean Hermes checkout")
    args = parser.parse_args()
    rows = list(inventory(args.upstream))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["补丁路径", "Hermes 提交", "正向检查", "反向检查"])
    writer.writerows(rows)
