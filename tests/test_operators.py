"""Named operators (S04): the store, the hash, the constant-time compare, revocation, and who an action is recorded as."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat

import pytest

from toolforge import operators
from toolforge.errors import ConfigError, RegistryError
from toolforge.operators import Authenticator, OperatorStore

AGENT = "agent-token-for-tests-0123456789"


@pytest.fixture
def store(tmp_path) -> OperatorStore:
    return OperatorStore(tmp_path / "home")


def test_a_token_is_long_random_and_only_its_sha256_is_stored(store) -> None:
    row, token = store.add("alice", "viewer")
    assert token.startswith(operators.TOKEN_PREFIX) and len(token) >= 40
    assert operators.hash_token(token) == hashlib.sha256(token.encode()).hexdigest() == row.token_sha256
    text = store.path.read_text(encoding="utf-8")
    assert token not in text and row.token_sha256 in text
    assert json.loads(text)["operators"][0].keys() == {"name", "role", "token_sha256", "created", "revoked"}
    assert store.add("bob", "admin")[1] != token


@pytest.mark.skipif(os.name == "nt", reason="file modes are a POSIX notion")
def test_the_file_is_private(store) -> None:
    store.add("alice", "viewer")
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_every_row_is_compared_in_constant_time_whatever_the_answer(store, monkeypatch) -> None:
    _, good = store.add("alice", "admin")
    store.add("bob", "viewer")
    _, carol = store.add("carol", "viewer")
    store.revoke("carol")
    calls: list[int] = []
    real = operators.hmac.compare_digest

    def spy(a, b):
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(operators.hmac, "compare_digest", spy)
    for presented in (good, carol, "tfo_unknown", "x"):
        calls.clear()
        store.lookup(presented)
        assert len(calls) == 3  # no early exit on the first match, a revoked row or a miss


def test_a_revoked_token_is_refused_and_the_name_stays_taken(store) -> None:
    row, token = store.add("alice", "admin")
    assert store.lookup(token).name == "alice"
    revoked = store.revoke("alice", when="2026-12-05T00:00:00Z")
    assert revoked.revoked == "2026-12-05T00:00:00Z" and store.lookup(token) is None
    with pytest.raises(RegistryError) as again:
        store.revoke("alice")
    assert again.value.code == "operator_revoked"
    with pytest.raises(RegistryError) as reuse:
        store.add("alice", "viewer")
    assert reuse.value.code == "operator_exists"
    with pytest.raises(RegistryError) as unknown:
        store.revoke("nobody")
    assert unknown.value.code == "unknown_operator"
    assert row.token_sha256 == store.operators()[0].token_sha256  # the row stays


@pytest.mark.parametrize("name", ["", "Alice", "1bob", "a b", "a/b", "x" * 33, "../etc", "al\u00efce"])
def test_a_bad_name_is_refused(store, name) -> None:
    with pytest.raises(RegistryError) as caught:
        store.add(name, "viewer")
    assert caught.value.code == "bad_operator_name"


@pytest.mark.parametrize("name", sorted(operators.RESERVED_NAMES))
def test_a_reserved_name_is_refused(store, name) -> None:
    with pytest.raises(RegistryError) as caught:
        store.add(name, "viewer")
    assert caught.value.code in {"reserved_operator_name", "bad_operator_name"}


def test_a_role_is_admin_or_viewer(store) -> None:
    with pytest.raises(RegistryError) as caught:
        store.add("alice", "root")
    assert caught.value.code == "bad_operator_role"


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps({"schema": 2, "operators": []}),
        json.dumps({"schema": 1, "operators": "x"}),
        json.dumps({"schema": 1, "operators": [{"name": "alice"}]}),
        json.dumps(
            {
                "schema": 1,
                "operators": [
                    {
                        "name": "alice",
                        "role": "root",
                        "token_sha256": "0" * 64,
                        "created": "t",
                        "revoked": None,
                    }
                ],
            }
        ),
        json.dumps(
            {
                "schema": 1,
                "operators": [
                    {"name": "alice", "role": "admin", "token_sha256": "XYZ", "created": "t", "revoked": None}
                ],
            }
        ),
    ],
)
def test_a_damaged_file_accepts_nothing_and_is_never_open(store, text) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text(text, encoding="utf-8")
    assert store.load().damaged and store.has_credentials() and store.lookup("anything") is None
    with pytest.raises(ConfigError):
        store.operators()


def test_duplicate_names_in_the_file_are_damage(store) -> None:
    row = {"name": "alice", "role": "admin", "token_sha256": "0" * 64, "created": "t", "revoked": None}
    store.path.parent.mkdir(parents=True)
    store.path.write_text(json.dumps({"schema": 1, "operators": [row, row]}), encoding="utf-8")
    assert store.load().damaged


def test_credentials_are_required_once_the_file_has_held_an_operator(store) -> None:
    assert not store.has_credentials()
    store.add("alice", "viewer")
    assert store.has_credentials()
    store.revoke("alice")
    assert store.has_credentials()  # revoking the last one must not open the dashboard


def test_another_process_changing_the_file_is_seen(store, tmp_path) -> None:
    other = OperatorStore(tmp_path / "home")
    assert store.lookup("tfo_x") is None
    _, token = other.add("alice", "admin")
    assert store.lookup(token).name == "alice"
    other.revoke("alice")
    assert store.lookup(token) is None


def test_the_command_line_identity_is_a_claim(monkeypatch) -> None:
    monkeypatch.setattr(operators.getpass, "getuser", lambda: "ci\x07 user")
    who = operators.cli_identity()
    assert who.name == "ci user" and who.claimed is True
    assert who.event_fields() == {"by": "ci user", "claimed": True}

    def broken() -> str:
        raise KeyError("no passwd entry")

    monkeypatch.setattr(operators.getpass, "getuser", broken)
    monkeypatch.delenv("USER", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    assert operators.cli_identity().name == "unknown"
    monkeypatch.setenv("USER", "fallback")
    assert operators.cli_identity().name == "fallback"


def _auth(store, **kw) -> Authenticator:
    return Authenticator(store, **kw)


def test_the_authenticator_reads_one_bearer_header(store) -> None:
    _, token = store.add("alice", "viewer")
    auth = _auth(store)
    who = auth.identify([f"Bearer {token}"])
    assert (who.name, who.role, who.claimed) == ("alice", "viewer", False)
    assert auth.identify([]) is None and auth.identify([f"Basic {token}"]) is None
    assert auth.identify([f"Bearer {token}", f"Bearer {token}"]) is None
    assert auth.identify(["Bearer"]) is None


def test_nothing_configured_is_open_on_loopback_only(store) -> None:
    assert _auth(store, loopback=True).identify([]).name == operators.LOCAL
    assert _auth(store, loopback=True).identify([]).claimed is True
    assert _auth(store, loopback=False).identify([]) is None


def test_the_legacy_token_is_an_admin_named_legacy(store) -> None:
    auth = _auth(store, legacy_token="legacy-token-for-tests")
    who = auth.identify(["Bearer legacy-token-for-tests"])
    assert (who.name, who.role) == (operators.LEGACY, "admin")
    assert auth.required() and auth.identify([]) is None


def test_the_agents_token_opens_nothing_even_if_it_is_also_an_operators_or_the_legacy_token(store) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    row = operators.Operator("mallory", "admin", operators.hash_token(AGENT), "t", None)
    store.path.write_text(json.dumps({"schema": 1, "operators": [row.as_row()]}), encoding="utf-8")
    assert _auth(store, agent_token=AGENT).identify([f"Bearer {AGENT}"]) is None
    assert _auth(store, agent_token=AGENT, legacy_token=AGENT).identify([f"Bearer {AGENT}"]) is None


def test_no_token_or_hash_is_ever_shown_or_logged(store, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    row, token = store.add("alice", "admin")
    auth = _auth(store, legacy_token="legacy-secret-value", agent_token=AGENT)
    auth.identify(["Bearer wrong"])
    store.revoke("alice")
    auth.identify([f"Bearer {token}"])
    shown = " ".join([repr(row), repr(store), repr(auth), caplog.text])
    for secret in (token, row.token_sha256, "legacy-secret-value", AGENT):
        assert secret not in shown
    assert auth.contains(f"x {token}") and auth.contains("legacy-secret-value")
