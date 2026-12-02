"""Signature verification/signing command lines, and the `trust` CLI.

Signing tools are never installed in CI, so these tests pin the exact argv
handed to minisign/cosign (no shell, the right key flag, the signature file
next to the blob) and every way verification must fail closed.
"""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from promptgenie.cli import cli
from promptgenie.core import pack_signing, trust

OK = SimpleNamespace(returncode=0, stdout="", stderr="")
BAD = SimpleNamespace(returncode=1, stdout="", stderr="signature mismatch")


@pytest.fixture
def pack(tmp_path):
    p = tmp_path / "pack.yaml"
    p.write_text("id: demo\n", encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# verify_pack_signature
# ---------------------------------------------------------------------------


class TestVerify:
    def test_minisign_argv(self, pack):
        (pack.parent / "pack.yaml.minisig").write_text("sig")
        with patch.object(pack_signing.subprocess, "run", return_value=OK) as run:
            assert pack_signing.verify_pack_signature(pack, "key.pub") is True
        argv = run.call_args.args[0]
        assert argv == ["minisign", "-V", "-p", "key.pub", "-m", str(pack)]
        assert not run.call_args.kwargs.get("shell")

    def test_cosign_argv(self, pack):
        sig = pack.parent / "pack.yaml.cosig"
        sig.write_text("sig")
        with patch.object(pack_signing.subprocess, "run", return_value=OK) as run:
            assert pack_signing.verify_pack_signature(pack, "cosign.pub", method="cosign")
        argv = run.call_args.args[0]
        assert argv == [
            "cosign",
            "verify-blob",
            "--key",
            "cosign.pub",
            "--signature",
            str(sig),
            str(pack),
        ]

    @pytest.mark.parametrize("method,ext", [("minisign", ".minisig"), ("cosign", ".cosig")])
    def test_bad_signature_is_false(self, pack, method, ext):
        (pack.parent / f"pack.yaml{ext}").write_text("sig")
        with patch.object(pack_signing.subprocess, "run", return_value=BAD):
            assert pack_signing.verify_pack_signature(pack, "k", method=method) is False

    @pytest.mark.parametrize("method", ["minisign", "cosign"])
    def test_missing_signature_file(self, pack, method):
        with (
            patch.object(pack_signing.subprocess, "run") as run,
            pytest.raises(FileNotFoundError),
        ):
            pack_signing.verify_pack_signature(pack, "k", method=method)
        run.assert_not_called()

    @pytest.mark.parametrize("method,ext", [("minisign", ".minisig"), ("cosign", ".cosig")])
    def test_tool_missing(self, pack, method, ext):
        (pack.parent / f"pack.yaml{ext}").write_text("sig")
        with (
            patch.object(pack_signing.subprocess, "run", side_effect=FileNotFoundError),
            pytest.raises(RuntimeError, match="not found in PATH"),
        ):
            pack_signing.verify_pack_signature(pack, "k", method=method)

    def test_unknown_method(self, pack):
        with pytest.raises(ValueError, match="Unknown signing method"):
            pack_signing.verify_pack_signature(pack, "k", method="gpg")


# ---------------------------------------------------------------------------
# sign_blob_file
# ---------------------------------------------------------------------------


class TestSign:
    def test_minisign(self, pack):
        with patch.object(pack_signing.subprocess, "run", return_value=OK) as run:
            sig = pack_signing.sign_blob_file(pack, "pg.key")
        assert sig == pack.parent / "pack.yaml.minisig"
        assert run.call_args.args[0] == ["minisign", "-S", "-s", "pg.key", "-m", str(pack)]

    def test_cosign(self, pack):
        with patch.object(pack_signing.subprocess, "run", return_value=OK) as run:
            sig = pack_signing.sign_blob_file(pack, "cosign.key", method="cosign")
        assert sig == pack.parent / "pack.yaml.cosig"
        argv = run.call_args.args[0]
        assert argv[:5] == ["cosign", "sign-blob", "--yes", "--key", "cosign.key"]
        assert argv[-3:] == ["--output-signature", str(sig), str(pack)]

    @pytest.mark.parametrize("method", ["minisign", "cosign"])
    def test_signing_failure_raises(self, pack, method):
        with (
            patch.object(pack_signing.subprocess, "run", return_value=BAD),
            pytest.raises(RuntimeError, match="signature mismatch"),
        ):
            pack_signing.sign_blob_file(pack, "k", method=method)

    @pytest.mark.parametrize("method", ["minisign", "cosign"])
    def test_tool_missing(self, pack, method):
        with (
            patch.object(pack_signing.subprocess, "run", side_effect=FileNotFoundError),
            pytest.raises(RuntimeError, match="not found in PATH"),
        ):
            pack_signing.sign_blob_file(pack, "k", method=method)

    def test_unknown_method(self, pack):
        with pytest.raises(ValueError):
            pack_signing.sign_blob_file(pack, "k", method="gpg")


# ---------------------------------------------------------------------------
# pack verify CLI
# ---------------------------------------------------------------------------


class TestPackVerifyCli:
    def test_valid(self, pack):
        (pack.parent / "pack.yaml.minisig").write_text("sig")
        with patch.object(pack_signing.subprocess, "run", return_value=OK):
            result = CliRunner().invoke(cli, ["pack", "verify", str(pack), "--pubkey", "k"])
        assert result.exit_code == 0
        assert "valid" in result.output

    def test_invalid_exits_1(self, pack):
        (pack.parent / "pack.yaml.minisig").write_text("sig")
        with patch.object(pack_signing.subprocess, "run", return_value=BAD):
            result = CliRunner().invoke(cli, ["pack", "verify", str(pack), "--pubkey", "k"])
        assert result.exit_code == 1
        assert "INVALID" in result.output

    def test_missing_signature_exits_1(self, pack):
        result = CliRunner().invoke(cli, ["pack", "verify", str(pack), "--pubkey", "k"])
        assert result.exit_code == 1
        assert "not found" in result.output


# ---------------------------------------------------------------------------
# Timeouts must not pass verification
# ---------------------------------------------------------------------------


def test_verify_timeout_is_not_success(pack):
    (pack.parent / "pack.yaml.minisig").write_text("sig")
    with (
        patch.object(
            pack_signing.subprocess, "run", side_effect=subprocess.TimeoutExpired("minisign", 15)
        ),
        pytest.raises(subprocess.TimeoutExpired),
    ):
        pack_signing.verify_pack_signature(pack, "k")


# ---------------------------------------------------------------------------
# trust store + CLI
# ---------------------------------------------------------------------------


@pytest.fixture
def trust_file(tmp_path, monkeypatch):
    path = tmp_path / "trust.json"
    monkeypatch.setattr(trust, "_TRUST_FILE", path)
    return path


@pytest.fixture
def spec(tmp_path):
    p = tmp_path / "spec.prompt.yaml"
    p.write_text("version: 1\nname: demo\n", encoding="utf-8")
    return p


class TestTrust:
    def test_editing_a_trusted_spec_revokes_trust(self, trust_file, spec):
        trust.add_trust(spec)
        assert trust.is_trusted(spec)
        spec.write_text("version: 1\nname: demo\ncontext: [{type: cmd, cmd: id}]\n")
        assert not trust.is_trusted(spec)

    def test_trust_file_is_private(self, trust_file, spec):
        trust.add_trust(spec)
        assert trust_file.stat().st_mode & 0o077 == 0

    def test_cli_add_list_revoke(self, trust_file, spec):
        runner = CliRunner()
        assert runner.invoke(cli, ["trust", "list"]).output.startswith("No trusted specs")

        added = runner.invoke(cli, ["trust", "add", str(spec)])
        assert added.exit_code == 0 and "Trusted spec" in added.output
        record = next(iter(json.loads(trust_file.read_text())["trusted"].values()))
        assert record["path"] == str(spec.resolve())

        listed = runner.invoke(cli, ["trust", "list"], env={"COLUMNS": "200"})
        assert spec.name in listed.output

        revoked = runner.invoke(cli, ["trust", "revoke", str(spec)])
        assert revoked.exit_code == 0 and "Revoked" in revoked.output
        assert not trust.is_trusted(spec)

    def test_cli_revoke_untrusted_exits_usage(self, trust_file, spec):
        result = CliRunner().invoke(cli, ["trust", "revoke", str(spec)])
        assert result.exit_code == 2

    def test_cli_add_missing_file(self, trust_file, tmp_path):
        result = CliRunner().invoke(cli, ["trust", "add", str(tmp_path / "nope.yaml")])
        assert result.exit_code == 2
