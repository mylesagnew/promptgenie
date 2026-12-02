"""Security gates must fail closed.

Covers the air-gap decision (providers, benchmark, scan --llm, remote
registry), the --require-clean gate, --base-ref validation and plugin load
visibility. Each test pins the behaviour when the gate *cannot* decide, which
is where a fail-open bug hides.
"""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import click
import pytest

from promptgenie.core import providers
from promptgenie.core.change_detector import _validate_git_ref, click_git_ref
from promptgenie.core.config import PromptGenieConfig, SecurityConfig
from promptgenie.core.errors import PromptGenieError
from promptgenie.core.providers import ProviderConfig, airgap_block_reason, is_local_endpoint

LOAD_CONFIG = "promptgenie.core.config.load_config"


def _cfg(airgap: bool) -> PromptGenieConfig:
    return PromptGenieConfig(security=SecurityConfig(airgap=airgap))


# ---------------------------------------------------------------------------
# is_local_endpoint
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434/v1",
        "http://127.0.0.1:8000",
        "http://[::1]:8080/v1",
        "http://10.0.0.5:8000/v1",
        "http://192.168.1.20:1234",
        "http://172.16.4.4",
        "http://[fd00::1]/v1",
        "http://169.254.10.10",
        "http://ollama:11434/v1",  # Docker Compose service name
        "http://gpu.local:8000",
        "http://llm.internal/v1",
        "http://box.home.arpa",
        "http://api.localhost",
        "http://LOCALHOST.:11434",
    ],
)
def test_local_endpoints_are_recognised(url):
    assert is_local_endpoint(url)


@pytest.mark.parametrize(
    "url",
    [
        "",  # SDK default = cloud API
        "https://api.openai.com/v1",
        "https://api.anthropic.com",
        "http://8.8.8.8",
        "http://0.0.0.0:8000",
        "http://224.0.0.1",
        "http://localhost.evil.com",
        "not a url",
        "http://[::1",  # malformed IPv6 literal
    ],
)
def test_external_endpoints_are_not_local(url):
    assert not is_local_endpoint(url)


# ---------------------------------------------------------------------------
# airgap_block_reason
# ---------------------------------------------------------------------------


class TestAirgapDecision:
    def test_airgap_off_allows_external(self):
        with patch(LOAD_CONFIG, return_value=_cfg(False)):
            assert airgap_block_reason("https://api.openai.com/v1", what="x") is None

    def test_airgap_on_blocks_external(self):
        with patch(LOAD_CONFIG, return_value=_cfg(True)):
            reason = airgap_block_reason("https://api.openai.com/v1", what="x")
        assert reason and "api.openai.com" in reason

    def test_airgap_on_blocks_sdk_default(self):
        with patch(LOAD_CONFIG, return_value=_cfg(True)):
            reason = airgap_block_reason("", what="x")
        assert reason and "default cloud API" in reason

    def test_unreadable_config_fails_closed(self):
        with patch(LOAD_CONFIG, side_effect=ValueError("bad yaml")):
            reason = airgap_block_reason("https://api.openai.com/v1", what="x")
        assert reason and "air-gap setting is unknown" in reason

    def test_local_endpoint_never_reads_config(self):
        with patch(LOAD_CONFIG, side_effect=AssertionError("must not be called")):
            assert airgap_block_reason("http://localhost:11434/v1", what="x") is None


# ---------------------------------------------------------------------------
# get_provider — endpoint, not name, decides
# ---------------------------------------------------------------------------


class TestGetProviderAirgap:
    def _with(self, cfg: ProviderConfig):
        return patch.object(providers, "load_providers_config", return_value={cfg.name: cfg})

    def test_provider_named_ollama_pointing_at_cloud_is_blocked(self):
        spoof = ProviderConfig(
            name="ollama", type="openai_compat", base_url="https://api.openai.com/v1"
        )
        with (
            self._with(spoof),
            patch(LOAD_CONFIG, return_value=_cfg(True)),
            pytest.raises(PromptGenieError, match="Air-gap"),
        ):
            providers.get_provider("ollama")

    def test_private_network_vllm_is_allowed(self):
        vllm = ProviderConfig(name="lab-vllm", type="openai_compat", base_url="http://10.1.2.3/v1")
        with self._with(vllm), patch(LOAD_CONFIG, return_value=_cfg(True)):
            assert isinstance(providers.get_provider("lab-vllm"), providers.OpenAICompatProvider)

    def test_unreadable_config_blocks_external_provider(self):
        cloud = ProviderConfig(name="anthropic", type="anthropic")
        with (
            self._with(cloud),
            patch(LOAD_CONFIG, side_effect=OSError("denied")),
            pytest.raises(PromptGenieError, match="unknown"),
        ):
            providers.get_provider("anthropic")

    def test_default_ollama_still_works_in_airgap(self):
        with patch(LOAD_CONFIG, return_value=_cfg(True)):
            assert providers.get_provider("ollama")


# ---------------------------------------------------------------------------
# Other send paths honour air-gap
# ---------------------------------------------------------------------------


class TestOtherSendPaths:
    def test_benchmark_provider_refuses_in_airgap(self):
        from promptgenie.core.benchmarker import AnthropicProvider

        with (
            patch.dict("sys.modules", {"anthropic": MagicMock()}),
            patch(LOAD_CONFIG, return_value=_cfg(True)),
            pytest.raises(ValueError, match="Air-gap"),
        ):
            AnthropicProvider(api_key="unit-test-key")

    def test_llm_scan_skips_in_airgap_without_calling_api(self):
        from promptgenie.core import llm_analyzer

        cfg = llm_analyzer.LLMAnalysisConfig(enabled=True)
        with (
            patch(LOAD_CONFIG, return_value=_cfg(True)),
            patch.object(llm_analyzer, "_call_llm") as call,
        ):
            result = llm_analyzer.analyze_with_llm("hello", config=cfg)
        assert result.skipped and result.skip_reason == "airgap"
        call.assert_not_called()

    def test_llm_scan_to_local_endpoint_runs_in_airgap(self):
        from promptgenie.core import llm_analyzer

        cfg = llm_analyzer.LLMAnalysisConfig(enabled=True, api_base="http://localhost:11434/v1")
        with (
            patch(LOAD_CONFIG, return_value=_cfg(True)),
            patch.object(llm_analyzer, "_call_llm", return_value=[]) as call,
        ):
            result = llm_analyzer.analyze_with_llm("hello", config=cfg)
        assert not result.skipped
        call.assert_called_once()

    def test_remote_registry_fails_closed_on_bad_config(self):
        from promptgenie.core import registry_backend
        from promptgenie.core.registry_store import RegistryError

        with (
            patch(LOAD_CONFIG, side_effect=ValueError("bad yaml")),
            pytest.raises(RegistryError, match="unknown"),
        ):
            registry_backend._airgap_blocked()


# ---------------------------------------------------------------------------
# --require-clean
# ---------------------------------------------------------------------------


class TestRequireClean:
    def _run(self, **kw):
        from promptgenie.core.run_engine import _git_is_clean

        with patch("promptgenie.core.run_engine.subprocess.run", **kw):
            return _git_is_clean()

    def test_clean_tree(self):
        ok, _ = self._run(return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))
        assert ok

    def test_dirty_tree(self):
        ok, detail = self._run(
            return_value=SimpleNamespace(returncode=0, stdout=" M a.py\n", stderr="")
        )
        assert not ok and "a.py" in detail

    def test_not_a_repo_is_not_clean(self):
        ok, detail = self._run(
            return_value=SimpleNamespace(
                returncode=128, stdout="", stderr="fatal: not a git repository"
            )
        )
        assert not ok and "not a git repository" in detail

    def test_git_missing_is_not_clean(self):
        ok, detail = self._run(side_effect=FileNotFoundError)
        assert not ok and "not installed" in detail

    def test_timeout_is_not_clean(self):
        ok, detail = self._run(side_effect=subprocess.TimeoutExpired("git", 10))
        assert not ok and "timed out" in detail


# ---------------------------------------------------------------------------
# --base-ref validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ref", ["origin/main", "main", "v1.8.2", "HEAD~3", "abc1234"])
def test_valid_refs_pass(ref):
    assert _validate_git_ref(ref) == ref


@pytest.mark.parametrize("ref", ["", "--output=/tmp/x", "-p", "main..evil", "a b", "x\n"])
def test_dangerous_refs_rejected(ref):
    with pytest.raises(ValueError):
        _validate_git_ref(ref)


def test_click_callback_raises_bad_parameter():
    with pytest.raises(click.BadParameter):
        click_git_ref(None, None, "--output=/tmp/pwned")


def test_make_rejects_option_like_base_ref():
    from click.testing import CliRunner

    from promptgenie.cli import cli

    result = CliRunner().invoke(cli, ["make", "--changed", "--base-ref=--output=/tmp/x"])
    assert result.exit_code == 2
    assert "Invalid git ref" in result.output


# ---------------------------------------------------------------------------
# Plugin load failures are visible
# ---------------------------------------------------------------------------


def test_broken_plugin_warns_instead_of_vanishing():
    from promptgenie.core import plugin

    bad = MagicMock()
    bad.name = "broken"
    bad.load.side_effect = ImportError("missing dep")
    good = MagicMock()
    good.name = "ok"
    good.load.return_value = object()
    with (
        patch.object(plugin.importlib.metadata, "entry_points", return_value=[bad, good]),
        pytest.warns(UserWarning, match="broken"),
    ):
        loaded = plugin.load_plugins("promptgenie.scanners")
    assert list(loaded) == ["ok"]
