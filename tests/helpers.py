"""Shared test helpers."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def in_tmp_dir(base: str | Path | None = None) -> Iterator[str]:
    """Run the block inside a fresh temporary directory, then restore the cwd.

    Replaces Click's ``CliRunner.isolated_filesystem``, deprecated in Click 8.3
    and removed in Click 9.
    """
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        previous = os.getcwd()
        os.chdir(tmp)
        try:
            yield tmp
        finally:
            os.chdir(previous)
