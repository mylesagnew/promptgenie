"""Credential resolution: lookup order, ref: backends, and failure handling.

Every backend is exercised against a fake SDK module injected into
``sys.modules``, so these tests never touch a real keychain or cloud account.
"""

from __future__ import annotations

import subprocess
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from promptgenie.core import credentials
from promptgenie.core.errors import PromptGenieError
from promptgenie.core.providers import ProviderConfig


class FakeKeyring:
    def __init__(self, store: dict[tuple[str, str], str] | None = None, broken: bool = False):
        self.store = dict(store or {})
        self.broken = broken

    def _check(self):
        if self.broken:
            raise RuntimeError("keyring backend locked")

    def get_keyring(self):
        self._check()
        return "fake"

    def get_password(self, service, name):
        self._check()
        return self.store.get((service, name))

    def set_password(self, service, name, value):
        self._check()
        self.store[(service, name)] = value

    def delete_password(self, service, name):
        self._check()
        del self.store[(service, name)]


@pytest.fixture
def keyring_mod(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setitem(sys.modules, "keyring", fake)
    return fake


@pytest.fixture
def providers(monkeypatch):
    configs: dict[str, ProviderConfig] = {}
    saved: list[dict[str, ProviderConfig]] = []
    monkeypatch.setattr("promptgenie.core.providers.load_providers_config", lambda: dict(configs))
    monkeypatch.setattr(
        "promptgenie.core.providers.save_providers_config", lambda p: saved.append(p)
    )
    return SimpleNamespace(configs=configs, saved=saved)


# ---------------------------------------------------------------------------
# get_credential lookup order
# ---------------------------------------------------------------------------


class TestLookupOrder:
    def test_env_beats_keyring_and_config(self, providers, keyring_mod, monkeypatch):
        providers.configs["p"] = ProviderConfig(
            name="p", type="openai_compat", api_key_env="P_KEY", api_key="plain"
        )
        keyring_mod.store[("promptgenie", "p")] = "from-keyring"
        monkeypatch.setenv("P_KEY", "from-env")
        assert credentials.get_credential("p") == "from-env"

    def test_keyring_beats_config(self, providers, keyring_mod, monkeypatch):
        providers.configs["p"] = ProviderConfig(
            name="p", type="openai_compat", api_key_env="P_KEY", api_key="plain"
        )
        monkeypatch.delenv("P_KEY", raising=False)
        keyring_mod.store[("promptgenie", "p")] = "from-keyring"
        assert credentials.get_credential("p") == "from-keyring"

    def test_empty_env_var_falls_through(self, providers, keyring_mod, monkeypatch):
        providers.configs["p"] = ProviderConfig(name="p", type="openai_compat", api_key_env="P_KEY")
        monkeypatch.setenv("P_KEY", "")
        keyring_mod.store[("promptgenie", "p")] = "from-keyring"
        assert credentials.get_credential("p") == "from-keyring"

    def test_plaintext_key_is_returned_with_warning(self, providers, keyring_mod):
        providers.configs["p"] = ProviderConfig(name="p", type="openai_compat", api_key="plain")
        with pytest.warns(UserWarning, match="plaintext"):
            assert credentials.get_credential("p") == "plain"

    def test_ref_key_resolves_without_plaintext_warning(self, providers, keyring_mod, recwarn):
        providers.configs["p"] = ProviderConfig(
            name="p", type="openai_compat", api_key="ref:1password:v/item/field"
        )
        with patch.object(credentials, "_resolve_1password", return_value="from-op") as op:
            assert credentials.get_credential("p") == "from-op"
        op.assert_called_once_with("v/item/field")
        assert not [w for w in recwarn if "plaintext" in str(w.message)]

    def test_broken_keyring_does_not_block_lookup(self, providers, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", FakeKeyring(broken=True))
        providers.configs["p"] = ProviderConfig(
            name="p", type="openai_compat", api_key="ref:1password:v/i/f"
        )
        with patch.object(credentials, "_resolve_1password", return_value="ok"):
            assert credentials.get_credential("p") == "ok"

    def test_unknown_provider_returns_none(self, providers, keyring_mod):
        assert credentials.get_credential("nope") is None


# ---------------------------------------------------------------------------
# keyring helpers
# ---------------------------------------------------------------------------


class TestKeyringHelpers:
    def test_store_and_delete(self, keyring_mod):
        credentials.store_credential("p", "secret")
        assert keyring_mod.store[("promptgenie", "p")] == "secret"
        assert credentials.delete_credential("p") is True
        assert credentials.delete_credential("p") is False

    def test_store_without_keyring_raises(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", None)
        with pytest.raises(ImportError, match="keyring is not installed"):
            credentials.store_credential("p", "secret")

    def test_availability(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", FakeKeyring())
        assert credentials.is_keyring_available()
        monkeypatch.setitem(sys.modules, "keyring", FakeKeyring(broken=True))
        assert not credentials.is_keyring_available()

    def test_list_stored(self, providers, keyring_mod):
        providers.configs.update(
            {n: ProviderConfig(name=n, type="openai_compat") for n in ("a", "b", "c")}
        )
        keyring_mod.store[("promptgenie", "b")] = "x"
        assert credentials.list_stored_credentials() == ["b"]

    def test_list_stored_tolerates_broken_keyring(self, providers, monkeypatch):
        monkeypatch.setitem(sys.modules, "keyring", FakeKeyring(broken=True))
        providers.configs["a"] = ProviderConfig(name="a", type="openai_compat")
        assert credentials.list_stored_credentials() == []


# ---------------------------------------------------------------------------
# ref: dispatch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ref,backend,arg",
    [
        ("ref:aws-ssm:/pg/key", "_resolve_aws_ssm", "/pg/key"),
        ("ref:gcp-secret:proj/name", "_resolve_gcp_secret", "proj/name"),
        ("ref:azure-kv:vault/name", "_resolve_azure_kv", "vault/name"),
        ("ref:1password:v/i/f", "_resolve_1password", "v/i/f"),
    ],
)
def test_ref_dispatch(ref, backend, arg):
    with patch.object(credentials, backend, return_value="s") as fn:
        assert credentials.resolve_credential_ref(ref) == "s"
    fn.assert_called_once_with(arg)


def test_unknown_ref_scheme_returns_none():
    assert credentials.resolve_credential_ref("ref:vault:secret/x") is None


def test_non_ref_value_is_returned_literally():
    assert credentials.resolve_credential_ref("literal") == "literal"


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------


def _install(monkeypatch, name: str, module: object) -> None:
    monkeypatch.setitem(sys.modules, name, module)


class TestAwsSsm:
    def test_fetches_with_decryption(self, monkeypatch):
        client = MagicMock()
        client.get_parameter.return_value = {"Parameter": {"Value": "s3cret"}}
        _install(monkeypatch, "boto3", SimpleNamespace(client=lambda svc: client))
        assert credentials._resolve_aws_ssm("/pg/key") == "s3cret"
        client.get_parameter.assert_called_once_with(Name="/pg/key", WithDecryption=True)

    def test_sdk_error_is_wrapped(self, monkeypatch):
        client = MagicMock()
        client.get_parameter.side_effect = Exception("AccessDenied")
        _install(monkeypatch, "boto3", SimpleNamespace(client=lambda svc: client))
        with pytest.raises(RuntimeError, match="AWS SSM fetch failed.*AccessDenied"):
            credentials._resolve_aws_ssm("/pg/key")

    def test_missing_sdk(self, monkeypatch):
        _install(monkeypatch, "boto3", None)
        with pytest.raises(ImportError, match="boto3"):
            credentials._resolve_aws_ssm("/pg/key")


class TestGcpSecret:
    def _fake(self, monkeypatch):
        client = MagicMock()
        client.access_secret_version.return_value = SimpleNamespace(
            payload=SimpleNamespace(data=b"  gcp-secret\n")
        )
        secretmanager = SimpleNamespace(SecretManagerServiceClient=lambda: client)
        google = types.ModuleType("google")
        cloud = types.ModuleType("google.cloud")
        cloud.secretmanager = secretmanager  # type: ignore[attr-defined]
        google.cloud = cloud  # type: ignore[attr-defined]
        _install(monkeypatch, "google", google)
        _install(monkeypatch, "google.cloud", cloud)
        _install(monkeypatch, "google.cloud.secretmanager", secretmanager)
        return client

    @pytest.mark.parametrize(
        "resource,name",
        [
            ("proj/name", "projects/proj/secrets/name/versions/latest"),
            ("projects/p/secrets/n", "projects/p/secrets/n/versions/latest"),
            ("projects/p/secrets/n/versions/latest", "projects/p/secrets/n/versions/latest"),
        ],
    )
    def test_resource_names(self, monkeypatch, resource, name):
        client = self._fake(monkeypatch)
        assert credentials._resolve_gcp_secret(resource) == "gcp-secret"
        client.access_secret_version.assert_called_once_with(request={"name": name})

    def test_invalid_resource(self, monkeypatch):
        self._fake(monkeypatch)
        with pytest.raises(RuntimeError, match="Invalid GCP secret resource"):
            credentials._resolve_gcp_secret("just-a-name")


class TestAzureKeyVault:
    def _fake(self, monkeypatch, value="az-secret"):
        made: dict[str, object] = {}

        class SecretClient:
            def __init__(self, vault_url, credential):
                made["vault_url"] = vault_url

            def get_secret(self, name):
                made["name"] = name
                return SimpleNamespace(value=value)

        identity = SimpleNamespace(DefaultAzureCredential=lambda: object())
        secrets = SimpleNamespace(SecretClient=SecretClient)
        azure = types.ModuleType("azure")
        keyvault = types.ModuleType("azure.keyvault")
        _install(monkeypatch, "azure", azure)
        _install(monkeypatch, "azure.identity", identity)
        _install(monkeypatch, "azure.keyvault", keyvault)
        _install(monkeypatch, "azure.keyvault.secrets", secrets)
        return made

    def test_fetch(self, monkeypatch):
        made = self._fake(monkeypatch)
        assert credentials._resolve_azure_kv("myvault/api-key") == "az-secret"
        assert made == {"vault_url": "https://myvault.vault.azure.net", "name": "api-key"}

    def test_invalid_path(self, monkeypatch):
        self._fake(monkeypatch)
        with pytest.raises(RuntimeError, match="Invalid Azure Key Vault path"):
            credentials._resolve_azure_kv("no-slash")


class TestOnePassword:
    def test_runs_op_without_a_shell(self):
        done = SimpleNamespace(returncode=0, stdout="op-secret\n", stderr="")
        with patch("subprocess.run", return_value=done) as run:
            assert credentials._resolve_1password("Vault/Item/field/sub") == "op-secret"
        args, kwargs = run.call_args
        assert args[0] == ["op", "read", "op://Vault/Item/field/sub"]
        assert not kwargs.get("shell")
        assert kwargs["timeout"] == 15

    def test_short_path_rejected(self):
        with pytest.raises(ValueError, match="vault/item/field"):
            credentials._resolve_1password("vault/item")

    def test_op_failure_surfaces_stderr(self):
        done = SimpleNamespace(returncode=1, stdout="", stderr="not signed in")
        with (
            patch("subprocess.run", return_value=done),
            pytest.raises(RuntimeError, match="not signed in"),
        ):
            credentials._resolve_1password("v/i/f")

    def test_op_missing(self):
        with (
            patch("subprocess.run", side_effect=FileNotFoundError),
            pytest.raises(ImportError, match="1Password CLI"),
        ):
            credentials._resolve_1password("v/i/f")

    def test_op_timeout(self):
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("op", 15)),
            pytest.raises(RuntimeError, match="1Password fetch failed"),
        ):
            credentials._resolve_1password("v/i/f")


# ---------------------------------------------------------------------------
# store_credential_ref
# ---------------------------------------------------------------------------


def test_store_ref_updates_provider(providers):
    providers.configs["p"] = ProviderConfig(name="p", type="openai_compat")
    credentials.store_credential_ref("p", "ref:aws-ssm:/x")
    assert providers.saved[-1]["p"].api_key == "ref:aws-ssm:/x"


def test_store_ref_unknown_provider(providers):
    with pytest.raises(PromptGenieError, match="not configured"):
        credentials.store_credential_ref("missing", "ref:aws-ssm:/x")
