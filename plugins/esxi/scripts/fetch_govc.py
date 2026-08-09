#!/usr/bin/env python3
"""Fetch the pinned govc release into ``src/esxi_plugin/bin/govc``.

Idempotent: a binary that already matches the pinned sha256 is left in place.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

# This script runs inside the manylinux build container before pip
# installs anything, so it must use stdlib only. Override the version
# and target arch via the GOVC_VERSION and GOVC_ARCH environment vars.

GOVC_VERSION = os.environ.get("GOVC_VERSION", "v0.54.0")
GOVC_SHA256 = {
    "x86_64": "429a6b90f042390d4a34e2c8d26afd26b4183944421f91cf6e780f7151fb9c34",
}

ARCH_MAP = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "aarch64": "arm64",
    "arm64": "arm64",
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, *, attempts: int = 5) -> None:
    """Fetch ``url`` to ``dest`` with retries (stdlib only: this runs in the
    manylinux build container before pip installs anything, so it can't import a
    shared helper). A dropped connection on a flaky link retries instead of
    aborting the build; a partial file is removed before the next attempt.
    """
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url) as resp, dest.open("wb") as fh:  # noqa: S310
                shutil.copyfileobj(resp, fh)
            return
        except OSError as exc:
            last = exc
            dest.unlink(missing_ok=True)
            if attempt < attempts:
                print(f"  download attempt {attempt} failed ({exc}); retrying ...", file=sys.stderr)
                time.sleep(attempt * 3)
    raise OSError(f"failed to download {url} after {attempts} attempts: {last}")


def main() -> int:
    """Fetch the pinned govc release into ``src/esxi_plugin/bin/govc``."""
    arch = os.environ.get("GOVC_ARCH") or ARCH_MAP.get(os.uname().machine, os.uname().machine)
    if arch not in ("x86_64", "arm64"):
        print(f"unsupported arch: {arch}", file=sys.stderr)
        return 2

    repo_dir = Path(__file__).resolve().parent.parent
    bin_dir = repo_dir / "src" / "esxi_plugin" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    bin_path = bin_dir / "govc"

    expected_sha = GOVC_SHA256.get(arch)
    if bin_path.exists() and expected_sha and sha256_of(bin_path) == expected_sha:
        print(f"govc {GOVC_VERSION} ({arch}) already present at {bin_path}")
        return 0

    tarball_name = f"govc_Linux_{arch}.tar.gz"
    url = f"https://github.com/vmware/govmomi/releases/download/{GOVC_VERSION}/{tarball_name}"

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        tarball = tmp / tarball_name
        print(f"fetching {url}")
        _download(url, tarball)

        if expected_sha:
            actual = sha256_of(tarball)
            if actual != expected_sha:
                print(
                    f"sha256 mismatch for {tarball_name}:\n"
                    f"  expected: {expected_sha}\n"
                    f"  actual:   {actual}",
                    file=sys.stderr,
                )
                return 3
        else:
            print(
                f"sha256 not pinned for {arch}; skipping integrity check.",
                file=sys.stderr,
            )

        with tarfile.open(tarball, "r:gz") as tf:
            tf.extract(tf.getmember("govc"), path=tmp)
        extracted = tmp / "govc"
        extracted.chmod(extracted.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        shutil.copy2(extracted, bin_path)

    bin_path.chmod(bin_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    out = subprocess.run([str(bin_path), "version"], capture_output=True, text=True, check=False)
    print(out.stdout.strip() or out.stderr.strip())
    print(f"govc installed at {bin_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
