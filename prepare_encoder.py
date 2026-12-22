"""Provision a standalone Linux CPU runtime. Run once, outside the Hermes venv."""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from memory_lite.encoder import LocalEncoder, manifest_for, verify_assets
from memory_lite.i18n import default_language, use
from memory_lite.i18n import text as tx


def fetch(assets, source, *, multilingual=False):
    assets.mkdir()
    manifest = manifest_for(multilingual)
    for name, (repo, sha, upstream, _) in manifest.items():
        if source:
            shutil.copyfile(source / name, assets / name)
            continue
        url = f"https://huggingface.co/{repo}/resolve/{sha}/{upstream}"
        for attempt in range(3):
            try:
                with (
                    urllib.request.urlopen(url, timeout=90) as fp,
                    (assets / name).open("wb") as out,
                ):
                    if not fp.geturl().startswith("https://"):
                        raise ValueError(
                            tx("Downloads require HTTPS.", "需要 HTTPS 下载")
                        )
                    shutil.copyfileobj(fp, out, length=1 << 20)
                break
            except (OSError, urllib.error.URLError):
                if attempt == 2:
                    raise RuntimeError(
                        tx(
                            f"Failed to download {name}. Supply verified model files with --from-assets.",
                            f"下载失败 {name}，可通过 --from-assets 指定已下载的目录",
                        )
                    ) from None
                time.sleep(attempt + 1)
    verify_assets(assets, manifest)


def test_runtime(root):
    local = LocalEncoder(root)
    try:
        docs = ["自行车停在车库。", "苹果和橙子都是水果。"]
        if (
            len(local.query("Where is my bike?")) != 384
            or len(local.passages(docs)) != 2
        ):
            raise RuntimeError(tx("Embedding self-test failed.", "向量自检失败"))
        a, b = local.rank("自行车停在哪里？", docs)
        if a <= b:
            raise RuntimeError(tx("Reranking self-test failed.", "相关性复核自检失败"))
        if local.multilingual:
            a, b = local.rank("¿Dónde aparco la bicicleta?", docs)
            if a <= b:
                raise RuntimeError("Multilingual reranker self-test failed.")
    finally:
        local.close()


def prepare(dest, source=None, *, multilingual=False):
    if sys.platform != "linux" or sys.version_info[:2] != (3, 11):
        raise ValueError(
            tx(
                "Use Python 3.11 on Linux to prepare the isolated runtime.",
                "请使用 Linux 上的 Python 3.11 创建独立推理环境",
            )
        )
    uv = shutil.which("uv")
    if not uv:
        raise ValueError(tx("Install uv first.", "未找到 uv"))
    if dest.exists() or dest.is_symlink():
        raise ValueError(
            tx(
                "Choose a new directory. The destination already exists.",
                "目标已存在，请另选新目录",
            )
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    lock = Path(__file__).with_name("requirements-encoder.txt")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".encoder-") as temp:
        tmp = Path(temp)
        root = tmp / "runtime"
        root.mkdir()
        fetch(root / "assets", source, multilingual=multilingual)
        venv = root / "venv"
        env = {
            "PATH": os.defpath,
            "HOME": str(tmp),
            "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", str(tmp / "cache")),
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_NO_CONFIG": "1",
            "UV_LINK_MODE": "copy",
        }
        subprocess.run(
            [uv, "venv", "--relocatable", "--python", sys.executable, venv],
            check=True,
            env=env,
        )
        subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--require-hashes",
                "--only-binary",
                ":all:",
                "--python",
                venv / "bin/python",
                "-r",
                lock,
            ],
            check=True,
            env=env,
        )
        subprocess.run(
            [uv, "pip", "check", "--python", venv / "bin/python"], check=True, env=env
        )
        test_runtime(root)
        if dest.exists() or dest.is_symlink():
            raise FileExistsError(dest)
        root.rename(dest)


if __name__ == "__main__":
    with use(default_language()):
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--dest", type=Path, required=True)
        parser.add_argument(
            "--from-assets", type=Path, help="Directory of pinned local model files"
        )
        parser.add_argument(
            "--multilingual",
            action="store_true",
            help="Use BGE v2-m3 for multilingual reranking",
        )
        args = parser.parse_args()
        try:
            prepare(
                args.dest.expanduser().absolute(),
                args.from_assets,
                multilingual=args.multilingual,
            )
        except (
            RuntimeError,
            ValueError,
            OSError,
            subprocess.CalledProcessError,
        ) as exc:
            sys.exit(str(exc))
        print(
            tx(
                "Embedding and reranking self-tests passed.",
                "本地向量模型和相关性复核均通过自检。",
            )
        )
