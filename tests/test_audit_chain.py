"""Audit log hash chain: tamper detection, fail-closed verification, concurrency.

The audit log is only worth having if `audit verify` notices when it has been
edited. These tests tamper with the SQLite file directly, the way an attacker
with local file access would, and assert that verification catches it.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest
from click.testing import CliRunner

import promptgenie.core.audit as audit
from promptgenie.cli import cli


@pytest.fixture(autouse=True)
def audit_db(tmp_path, monkeypatch):
    db = tmp_path / "audit.db"
    monkeypatch.setattr(audit, "_AUDIT_DB", db)
    return db


def _write(n: int) -> list[int]:
    return [
        audit.write_audit_event(command=f"cmd-{i}", provider="p", status="ok") for i in range(n)
    ]


def _raw(db, sql: str, *params) -> None:
    conn = sqlite3.connect(db)
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Intact chains
# ---------------------------------------------------------------------------


def test_no_log_yet_is_valid(audit_db):
    assert not audit_db.exists()
    assert audit.verify_chain() == (True, None)


def test_intact_chain_verifies():
    _write(5)
    assert audit.verify_chain() == (True, None)


def test_rows_chain_off_each_other(audit_db):
    _write(3)
    conn = sqlite3.connect(audit_db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()
    conn.close()
    prev = audit._GENESIS_HASH
    for row in rows:
        fields = {k: row[k] for k in audit._CHAIN_FIELDS}
        assert row["row_hash"] == audit._compute_row_hash(prev, audit._row_content(fields))
        prev = row["row_hash"]


# ---------------------------------------------------------------------------
# Tampering
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "column,value",
    [
        ("command", "harmless"),
        ("provider", "ollama"),
        ("external_send", 1),  # flip a recorded "no external send"
        ("status", "ok-edited"),
        ("policy_decision", "allow"),
        ("timestamp", "2020-01-01T00:00:00+00:00"),
        ("extra_json", '{"edited": true}'),
    ],
)
def test_edited_field_is_detected(audit_db, column, value):
    ids = _write(4)
    _raw(audit_db, f"UPDATE audit_log SET {column}=? WHERE id=?", value, ids[2])
    assert audit.verify_chain() == (False, ids[2])


def test_deleted_middle_row_is_detected(audit_db):
    ids = _write(4)
    _raw(audit_db, "DELETE FROM audit_log WHERE id=?", ids[1])
    assert audit.verify_chain() == (False, ids[2])


def test_deleted_first_row_is_detected(audit_db):
    ids = _write(3)
    _raw(audit_db, "DELETE FROM audit_log WHERE id=?", ids[0])
    assert audit.verify_chain() == (False, ids[1])


def test_rehashed_row_breaks_the_next_link(audit_db):
    """Recomputing one row's hash after editing it still breaks the next row."""
    ids = _write(3)
    conn = sqlite3.connect(audit_db)
    conn.row_factory = sqlite3.Row
    first = conn.execute("SELECT * FROM audit_log WHERE id=?", (ids[0],)).fetchone()
    fields = {k: first[k] for k in audit._CHAIN_FIELDS}
    fields["command"] = "forged"
    forged_hash = audit._compute_row_hash(audit._GENESIS_HASH, audit._row_content(fields))
    conn.execute(
        "UPDATE audit_log SET command=?, row_hash=? WHERE id=?", ("forged", forged_hash, ids[0])
    )
    conn.commit()
    conn.close()
    assert audit.verify_chain() == (False, ids[1])


def test_tail_truncation_is_not_detectable(audit_db):
    """Documented limitation: dropping the newest rows leaves a valid shorter chain."""
    ids = _write(4)
    _raw(audit_db, "DELETE FROM audit_log WHERE id=?", ids[-1])
    assert audit.verify_chain() == (True, None)


# ---------------------------------------------------------------------------
# Fail closed on an unreadable log
# ---------------------------------------------------------------------------


def test_corrupt_file_fails_closed(audit_db):
    audit_db.write_bytes(b"this is not a sqlite database" * 100)
    assert audit.verify_chain() == (False, None)


def test_table_missing_chain_columns_fails_closed(audit_db):
    conn = sqlite3.connect(audit_db)
    conn.execute("CREATE TABLE audit_log (id INTEGER PRIMARY KEY, row_hash TEXT)")
    conn.execute("INSERT INTO audit_log (row_hash) VALUES ('x')")
    conn.commit()
    conn.close()
    assert audit.verify_chain() == (False, None)


# ---------------------------------------------------------------------------
# Resource handling and concurrency
# ---------------------------------------------------------------------------


def test_connections_are_closed(monkeypatch):
    opened: list[_TrackedConnection] = []
    real_connect = sqlite3.connect

    def tracking_connect(*args, **kwargs):
        conn = real_connect(*args, factory=_TrackedConnection, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(audit.sqlite3, "connect", tracking_connect)
    _write(3)
    audit.list_audit_events()
    audit.load_audit_event(1)
    audit.verify_chain()
    assert opened, "audit did not open any connections"
    assert all(c.closed for c in opened), f"{sum(not c.closed for c in opened)} left open"


class _TrackedConnection(sqlite3.Connection):
    closed = False

    def close(self) -> None:
        self.closed = True
        super().close()


def test_concurrent_writers_keep_a_valid_chain(monkeypatch):
    """Two writers must not chain off the same previous row.

    A short sleep after reading the previous hash widens the race window so the
    test fails reliably without the write lock.
    """
    real_prev_hash = audit._prev_hash

    def slow_prev_hash(conn):
        value = real_prev_hash(conn)
        time.sleep(0.02)
        return value

    monkeypatch.setattr(audit, "_prev_hash", slow_prev_hash)
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(5):
                audit.write_audit_event(command=f"t{n}-{i}")
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(audit.list_audit_events(limit=100)) == 15
    assert audit.verify_chain() == (True, None)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_verify_intact():
    _write(2)
    result = CliRunner().invoke(cli, ["audit", "verify"])
    assert result.exit_code == 0
    assert "intact" in result.output


def test_cli_verify_reports_broken_row(audit_db):
    ids = _write(3)
    _raw(audit_db, "UPDATE audit_log SET command='x' WHERE id=?", ids[1])
    result = CliRunner().invoke(cli, ["audit", "verify", "--format", "json"])
    assert result.exit_code == 1
    assert json.loads(result.output) == {"valid": False, "first_broken_id": ids[1]}


def test_cli_verify_unreadable_log(audit_db):
    audit_db.write_bytes(b"garbage" * 200)
    result = CliRunner().invoke(cli, ["audit", "verify"])
    assert result.exit_code == 1
    assert "could not be read" in result.output
