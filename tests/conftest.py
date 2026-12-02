# conftest.py — project-wide pytest configuration.
# The `integration` marker is declared in pyproject.toml [tool.pytest.ini_options].
"""Keep the test suite hermetic.

Several modules resolve user-level paths at import time (``~/.config/promptgenie``
for providers and trust, ``~/.local/share/promptgenie`` for the audit log and
history, ``~/.cache/promptgenie``). Without isolation, running the tests wrote
hundreds of rows into the developer's real audit log and rewrote their real
``providers.yaml``. This module runs before any test module imports
``promptgenie``, so pointing ``HOME`` at a throwaway directory here redirects
every one of those paths.

The keyring is forced to the null backend so no test reads or writes the
developer's real OS keychain.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_REAL_HOME = os.environ.get("HOME", "")
_TEST_HOME = Path(tempfile.mkdtemp(prefix="promptgenie-test-home-"))

os.environ["HOME"] = str(_TEST_HOME)
os.environ["USERPROFILE"] = str(_TEST_HOME)  # Windows equivalent of HOME
for _xdg in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
    os.environ.pop(_xdg, None)
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"

# git refuses to commit without an identity, and the real ~/.gitconfig is no
# longer visible. Tests that create repositories get a fixed one.
os.environ.setdefault("GIT_AUTHOR_NAME", "promptgenie-tests")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "tests@example.invalid")
os.environ.setdefault("GIT_COMMITTER_NAME", "promptgenie-tests")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "tests@example.invalid")
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"


def pytest_sessionstart(session):  # noqa: ARG001
    import promptgenie.core.audit as audit

    # Fail loudly if anything resolved the real home before this ran.
    if _REAL_HOME:
        assert not str(audit._AUDIT_DB).startswith(_REAL_HOME + os.sep), (
            "promptgenie was imported before tests/conftest.py isolated HOME"
        )


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    shutil.rmtree(_TEST_HOME, ignore_errors=True)
