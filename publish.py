#!/usr/bin/env python3
"""pyfilebrowser-sdk 一键发布脚本.

用法:
    python publish.py              # 自动把 patch 版本号 +1 后发布 (如 1.1.0 -> 1.1.1)
    python publish.py 1.2.0        # 发布指定版本
    python publish.py --dry-run 1.2.0   # 只升版本+构建+校验, 不上传

凭据从本机 ~/.pypirc 的 [pypi] 段读取 (username/password), 本脚本与项目代码
均不包含任何 token。首次使用请确保 ~/.pypirc 已配置:
    [distutils]
    index-servers = pypi
    [pypi]
    username = __token__
    password = pypi-xxxxx
"""

from __future__ import annotations

import configparser
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYPROJECT = ROOT / "pyproject.toml"
INIT_FILE = ROOT / "pyfilebrowser" / "__init__.py"
README = ROOT / "README.md"
DIST = ROOT / "dist"
PYPIRC = Path.home() / ".pypirc"
PACKAGE = "pyfilebrowser-sdk"
VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def current_version() -> str:
    text = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    if not match:
        raise RuntimeError("cannot find version in pyproject.toml")
    return match.group(1)


def next_patch_version(version: str) -> str:
    match = VERSION_RE.match(version)
    if not match:
        raise RuntimeError(f"unexpected version format: {version}")
    major, minor, patch = match.groups()
    return f"{major}.{minor}.{int(patch) + 1}"


def update_version(new: str) -> None:
    if not VERSION_RE.match(new):
        raise RuntimeError(f"invalid version: {new} (expected X.Y.Z)")

    # pyproject.toml
    text = PYPROJECT.read_text(encoding="utf-8")
    text, n = re.subn(
        r'(?m)^(version\s*=\s*)"[^"]+"',
        lambda m: m.group(1) + f'"{new}"',
        text,
        count=1,
    )
    if n != 1:
        raise RuntimeError("failed to update pyproject.toml version")
    PYPROJECT.write_text(text, encoding="utf-8")

    # __init__.py
    text = INIT_FILE.read_text(encoding="utf-8")
    text, n = re.subn(
        r'(?m)^(__version__\s*=\s*)"[^"]+"',
        lambda m: m.group(1) + f'"{new}"',
        text,
        count=1,
    )
    if n != 1:
        raise RuntimeError("failed to update __init__.py version")
    INIT_FILE.write_text(text, encoding="utf-8")

    # README install example wheel/tar file names
    if README.exists():
        text = README.read_text(encoding="utf-8")
        text = re.sub(
            r"pyfilebrowser_sdk-\d+\.\d+\.\d+-(py3-none-any\.whl|tar\.gz)",
            lambda m: f"pyfilebrowser_sdk-{new}-{m.group(1)}",
            text,
        )
        README.write_text(text, encoding="utf-8")

    print(f"[version] {current_version()} -> {new}")


def read_credentials() -> tuple[str, str]:
    if not PYPIRC.exists():
        raise RuntimeError(f"credentials file not found: {PYPIRC}")
    cfg = configparser.ConfigParser()
    cfg.read(PYPIRC, encoding="utf-8")
    if not cfg.has_section("pypi"):
        raise RuntimeError("[pypi] section missing in ~/.pypirc")
    username = cfg.get("pypi", "username", fallback="").strip()
    password = cfg.get("pypi", "password", fallback="").strip()
    if not username or not password:
        raise RuntimeError("username/password missing in ~/.pypirc [pypi]")
    return username, password


def run(cmd: list[str], env: dict[str, str] | None = None) -> None:
    print("[run]", " ".join(cmd))
    merged = os.environ.copy()
    if env:
        merged.update(env)
    subprocess.run(cmd, cwd=ROOT, env=merged, check=True)


def build() -> list[Path]:
    if DIST.exists():
        for old in DIST.glob("pyfilebrowser_sdk-*"):
            old.unlink()
    run([sys.executable, "-m", "build", "--wheel", "--sdist"])
    files = sorted(DIST.glob("pyfilebrowser_sdk-*"))
    if len(files) != 2:
        raise RuntimeError(f"expected wheel+sdist, found: {[f.name for f in files]}")
    return files


def check(files: list[Path]) -> None:
    run([sys.executable, "-m", "twine", "check", *[str(f) for f in files]])


def upload(files: list[Path], username: str, password: str) -> None:
    # Pass credentials via env so no token appears on the command line / logs.
    run(
        [sys.executable, "-m", "twine", "upload", "--repository", "pypi",
         "--disable-progress-bar", *[str(f) for f in files]],
        env={"TWINE_USERNAME": username, "TWINE_PASSWORD": password},
    )


def verify_on_pypi(version: str, timeout: int = 30) -> None:
    url = f"https://pypi.org/pypi/{PACKAGE}/{version}/json"
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=10) as response:
                data = json.load(response)
            files = [f["filename"] for f in data.get("urls", [])]
            print(f"[verify] PyPI {PACKAGE}=={version} files: {files}")
            if len(files) >= 2:
                return
            last_error = RuntimeError(f"only {len(files)} file(s) on PyPI yet")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(2)
    raise RuntimeError(f"PyPI verification failed: {last_error}")


def main() -> int:
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    args = [a for a in args if not a.startswith("--")]

    old = current_version()
    new = args[0] if args else next_patch_version(old)
    update_version(new)
    files = build()
    check(files)

    if dry_run:
        print("[dry-run] skip upload. Built:", [f.name for f in files])
        return 0

    username, password = read_credentials()
    upload(files, username, password)
    verify_on_pypi(new)
    print(f"[done] published https://pypi.org/project/{PACKAGE}/{new}/")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        print(f"[error] command failed with exit code {exc.returncode}", file=sys.stderr)
        raise SystemExit(exc.returncode)
    except Exception as exc:  # noqa: BLE001
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)
