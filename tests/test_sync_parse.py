"""ReWii Sync's parsers for what ReWii writes on the drive (sync/source/parse.c), built and
run on this computer with AddressSanitizer and UBSan: they read files anyone can edit."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SYNC = Path(__file__).resolve().parent.parent / "sync"


def compiler() -> str | None:
    return shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


@pytest.mark.skipif(compiler() is None, reason="no C compiler")
def test_sync_parsers(tmp_path):
    exe = tmp_path / ("parse_test.exe" if sys.platform == "win32" else "parse_test")
    cc = compiler()
    assert cc is not None
    flags = ["-std=gnu11", "-g", "-O1", "-Wall", "-Wextra", "-Werror"]
    sanitize = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    sources = [str(SYNC / "source" / "parse.c"), str(SYNC / "tests" / "parse_test.c")]
    build = subprocess.run([cc, *flags, *sanitize, *sources, "-o", str(exe)], capture_output=True, text=True)
    if build.returncode != 0:  # a compiler without the sanitizers (MinGW on Windows): test without
        build = subprocess.run([cc, *flags, *sources, "-o", str(exe)], capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "all passed" in run.stdout
