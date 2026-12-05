"""Named operators (S04): a few people, each with a token that can be revoked, and a name in the history.

This is a small step up from one shared token, not a login system. There are no passwords, no single sign-on and no tenants; there is
still one registry. `$TOOLFORGE_HOME/operators.json` holds, for each operator, a name, a role (`admin` or `viewer`), the SHA-256 of the
token, when it was created and when it was revoked. A token is made by `secrets` when the operator is added, shown once, and never stored
in clear. SHA-256 without a salt is enough here because a token is 256 random bits, not a password a person chose: there is nothing to
guess and no table to precompute.

Security properties, each proved in `tests/test_operators.py` and `tests/test_dashboard_operators.py`:

* A token is compared by its hash, with `hmac.compare_digest`, against **every** row (revoked ones included) before anything is decided, so
  the time taken does not say which row matched or whether one did.
* A revoked token is refused on the next request: the store is re-read when the file changes.
* The store never decides to be open by accident. A dashboard with no operators and no legacy token is open only on a loopback address.
  Once the file has held any operator (even if every one is revoked) or cannot be read, a token is required; a damaged file accepts nothing.
* The agent's token (`TOOLFORGE_SERVER_TOKEN`) never opens the dashboard, even when somebody configured the same value as an operator
  or as the legacy token, and an operator token has no route to the MCP server, which compares only its own token and does not import
  this module.
* A token is never logged, never put in an error message and never shown by `repr`.

The name written into the history. A dashboard request is made by a token, so its `by` is the operator's name and `claimed` is false: the
token was proved. A command-line action carries no token, so its `by` is the operating system user and `claimed` is true. That is a
label the process read from its environment, not proof of who typed it, and the documents say so. The `legacy` operator (the old
`TOOLFORGE_DASHBOARD_TOKEN`) is one shared token: its name proves possession of that token and nothing more.

What this does not do. It does not hash-chain the store: anyone who can write `$TOOLFORGE_HOME` can add an admin, exactly as they could
edit the registry. It does not encrypt, rate-limit or expire tokens. It is not part of a registry backup (`docs/dashboard.md`).
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from toolforge.errors import ConfigError, RegistryError, brief
from toolforge.netguard import bearer_value, token_text

log = logging.getLogger(__name__)

STORE_FILE = "operators.json"
SCHEMA = 1
ADMIN = "admin"
VIEWER = "viewer"
ROLES: tuple[str, ...] = (ADMIN, VIEWER)
# Lets a person (and a secret scanner) recognise a token; it carries no meaning for the check.
TOKEN_PREFIX = "tfo_"  # noqa: S105 (a prefix that marks a token, not a password)
TOKEN_BYTES = 32
MAX_OPERATORS = 64
MAX_STORE_BYTES = 256_000
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")

LEGACY = "legacy"  # the old TOOLFORGE_DASHBOARD_TOKEN
LOCAL = "local"  # a loopback dashboard with no credentials at all
# Names that must never belong to a person: they are what the history already uses for processes, or what this module assigns itself.
RESERVED_NAMES = frozenset(
    {LEGACY, LOCAL, "operator", "forge", "pipeline", "agent", "system", "admin", "viewer", "root", "unknown"}
)

_OS_NAME_CHARS = 64
_lock = threading.Lock()


# --- who an action is recorded as ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Identity:
    """Who did something, and how sure that is. `claimed` is true when the name is a label that nothing proved."""

    name: str
    role: str
    claimed: bool

    @property
    def is_admin(self) -> bool:
        return self.role == ADMIN

    def event_fields(self) -> dict[str, object]:
        """What an `operator.jsonl` event gains: `by` and `claimed`."""
        return {"by": self.name, "claimed": self.claimed}


def cli_identity() -> Identity:
    """The identity of a command-line action: the operating system user, as a claim.

    The process read the name from its environment. Anyone who can run the command can run it as anyone else, so this is a label for the
    history and never proof, which is why `claimed` is true.
    """
    try:
        raw = getpass.getuser()
    except (
        KeyError,
        OSError,
        ImportError,
    ):  # no passwd entry (a container with an arbitrary uid), or no such module
        raw = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    text = " ".join("".join(char if char.isprintable() else " " for char in str(raw)).split())[
        :_OS_NAME_CHARS
    ]
    return Identity(text or "unknown", ADMIN, True)


def local_identity() -> Identity:
    """A request to an open loopback dashboard: nobody was asked for anything, so the name is a label."""
    return Identity(LOCAL, ADMIN, True)


# --- the store --------------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Operator:
    """One row of `operators.json`. `token_sha256` is the hash, never the token."""

    name: str
    role: str
    token_sha256: str
    created: str
    revoked: str | None = None

    @property
    def active(self) -> bool:
        return self.revoked is None

    def as_row(self) -> dict[str, object]:
        return {
            "name": self.name,
            "role": self.role,
            "token_sha256": self.token_sha256,
            "created": self.created,
            "revoked": self.revoked,
        }

    def public(self) -> dict[str, object]:
        """What `operators list --json` shows: everything but the hash."""
        return {"name": self.name, "role": self.role, "created": self.created, "revoked": self.revoked}

    def __repr__(self) -> str:
        return f"Operator(name={self.name!r}, role={self.role!r}, active={self.active})"


@dataclass(frozen=True)
class Loaded:
    """What the store holds right now. `damaged` means the file exists and cannot be trusted; nothing is accepted then."""

    operators: tuple[Operator, ...] = ()
    exists: bool = False
    damaged: bool = False


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_token(token: str) -> str:
    """The SHA-256 (lowercase hex) of a token's UTF-8 bytes. This is what is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def check_name(name: object) -> str:
    """A lower-case name of at most 32 characters that is not reserved. Raises `RegistryError` naming the rule."""
    text = name.strip() if isinstance(name, str) else ""
    if not NAME_PATTERN.fullmatch(text):
        raise RegistryError(
            "an operator name starts with a lower-case letter and has at most 32 letters, digits, '-' or '_'",
            code="bad_operator_name",
            hint="for example: toolforge operators add alice --role viewer",
        )
    if text in RESERVED_NAMES:
        raise RegistryError(
            f"{brief(text, 40)!r} is reserved: the history already uses it for something that is not a person",
            code="reserved_operator_name",
            hint="choose a name that is yours",
        )
    return text


def _row(raw: object) -> Operator | None:
    if not isinstance(raw, dict):
        return None
    name, role, digest, created, revoked = (
        raw.get("name"),
        raw.get("role"),
        raw.get("token_sha256"),
        raw.get("created"),
        raw.get("revoked"),
    )
    if not (isinstance(name, str) and NAME_PATTERN.fullmatch(name) and role in ROLES):
        return None
    if not (isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
        return None
    if not isinstance(created, str) or not (revoked is None or isinstance(revoked, str)):
        return None
    return Operator(name, str(role), digest, created, revoked)


def parse_store(text: str) -> Loaded:
    """The rows of a store file. Anything that is not exactly the documented shape is `damaged`, never partly accepted."""
    try:
        data = json.loads(text)
    except ValueError:
        return Loaded(exists=True, damaged=True)
    rows = data.get("operators") if isinstance(data, dict) and data.get("schema") == SCHEMA else None
    if not isinstance(rows, list) or len(rows) > MAX_OPERATORS:
        return Loaded(exists=True, damaged=True)
    parsed = [_row(raw) for raw in rows]
    if any(item is None for item in parsed):
        return Loaded(exists=True, damaged=True)
    found = tuple(item for item in parsed if item is not None)
    if len({item.name for item in found}) != len(found):
        return Loaded(exists=True, damaged=True)
    return Loaded(found, exists=True)


class OperatorStore:
    """`$TOOLFORGE_HOME/operators.json`. Reads are cached until the file changes; writes replace the file in one step (mode 0600)."""

    def __init__(self, home: str | os.PathLike[str]) -> None:
        self.path = Path(home).expanduser() / STORE_FILE
        self._cache: tuple[tuple[int, int, int], Loaded] | None = None

    def __repr__(self) -> str:
        return "OperatorStore()"

    def _stamp(self) -> tuple[int, int, int] | None:
        try:
            info = self.path.stat()
        except OSError:
            return None
        return info.st_mtime_ns, info.st_size, info.st_ino

    def load(self) -> Loaded:
        """The store as it is now. A missing file is empty; one that is too large, unreadable or malformed is `damaged`."""
        stamp = self._stamp()
        if stamp is None:
            self._cache = None
            return Loaded()
        cached = self._cache
        if cached is not None and cached[0] == stamp:
            return cached[1]
        try:
            if stamp[1] > MAX_STORE_BYTES:
                loaded = Loaded(exists=True, damaged=True)
            else:
                loaded = parse_store(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            loaded = Loaded(exists=True, damaged=True)
        self._cache = (stamp, loaded)
        return loaded

    def has_credentials(self) -> bool:
        """Does a request have to carry a token? Yes once the file has held an operator, even a revoked one, and when it is damaged."""
        loaded = self.load()
        return loaded.damaged or bool(loaded.operators)

    def operators(self) -> tuple[Operator, ...]:
        """Every row, revoked ones included. Raises `ConfigError` when the file is damaged."""
        loaded = self.load()
        if loaded.damaged:
            raise ConfigError(
                "the operators file cannot be read as the documented shape, so no token is accepted until it is fixed",
                code="operators_damaged",
                hint="restore it from a copy, or move it aside and add the operators again with `toolforge operators add`",
            )
        return loaded.operators

    def _write(self, rows: Sequence[Operator]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(
            {"schema": SCHEMA, "operators": [row.as_row() for row in rows]}, indent=2, sort_keys=True
        )
        handle, temp = tempfile.mkstemp(dir=self.path.parent, prefix=".operators-", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
                out.write(body + "\n")
                out.flush()
                os.fsync(out.fileno())
            os.chmod(temp, 0o600)
            os.replace(temp, self.path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise
        self._cache = None

    def add(self, name: str, role: str, *, created: str | None = None) -> tuple[Operator, str]:
        """Add an operator. Returns the row and the token, which is the only time the token exists in clear.

        A name is never reused, revoked or not, so a name in the history always means one person.
        """
        clean = check_name(name)
        if role not in ROLES:
            raise RegistryError(
                f"a role is {' or '.join(ROLES)}",
                code="bad_operator_role",
                hint="a viewer can read every page and decide nothing; an admin can also approve, deny, promote, quarantine, release and roll back",
            )
        with _lock:
            rows = list(self.operators())
            if any(row.name == clean for row in rows):
                raise RegistryError(
                    f"there is already an operator named {clean}",
                    code="operator_exists",
                    hint="names are not reused, even after a revocation; choose another, or `toolforge operators list` to see them",
                )
            if len(rows) >= MAX_OPERATORS:
                raise RegistryError(
                    f"the operators file already holds {MAX_OPERATORS} operators",
                    code="too_many_operators",
                    hint="this is a small step up from one token, not a directory of people",
                )
            token = new_token()
            row = Operator(clean, role, hash_token(token), created or now_iso(), None)
            self._write([*rows, row])
        return row, token

    def revoke(self, name: str, *, when: str | None = None) -> Operator:
        """Mark an operator revoked. The row stays, so the name stays taken; the token stops working on the next request."""
        text = name.strip() if isinstance(name, str) else ""
        with _lock:
            rows = list(self.operators())
            for index, row in enumerate(rows):
                if row.name != text:
                    continue
                if not row.active:
                    raise RegistryError(
                        f"{brief(text, 40)} was revoked already",
                        code="operator_revoked",
                        hint="a revoked token cannot be restored; add a new operator under a new name",
                    )
                revoked = Operator(row.name, row.role, row.token_sha256, row.created, when or now_iso())
                rows[index] = revoked
                self._write(rows)
                return revoked
        raise RegistryError(
            f"no operator named {brief(text, 40)}",
            code="unknown_operator",
            hint="list them with `toolforge operators list`",
        )

    def lookup(self, token: str) -> Operator | None:
        """The active operator whose token this is, or None.

        Every row is compared, in constant time, before the answer is decided: a revoked or unknown token takes as long as a good one.
        A damaged file matches nothing.
        """
        loaded = self.load()
        if loaded.damaged or not token:
            return None
        digest = hash_token(token).encode("ascii")
        match: Operator | None = None
        for row in loaded.operators:
            same = hmac.compare_digest(digest, row.token_sha256.encode("ascii"))
            if same and match is None:
                match = row
        return match if match is not None and match.active else None


# --- the check a listener makes -----------------------------------------------------------------------------------------------------


class Authenticator:
    """Turn an `Authorization` header into an `Identity`, for the dashboard. It also implements `netguard.Credentials`.

    Three kinds of token open the dashboard: an operator's, and the legacy one (`TOOLFORGE_DASHBOARD_TOKEN`, an admin named `legacy`,
    deprecated). The agent's token (`TOOLFORGE_SERVER_TOKEN`) opens nothing here, whatever else it equals.
    """

    def __init__(
        self,
        store: OperatorStore,
        *,
        legacy_token: object = None,
        agent_token: object = None,
        loopback: bool = True,
    ) -> None:
        self._store = store
        self._legacy = token_text(legacy_token)
        self._agent = token_text(agent_token)
        self._loopback = loopback

    def __repr__(self) -> str:
        return f"Authenticator(legacy={'set' if self._legacy else 'none'}, loopback={self._loopback})"

    def required(self) -> bool:
        """Must a request carry a token? Yes when a legacy token is set or the store has ever held an operator (or cannot be read)."""
        return self._legacy is not None or self._store.has_credentials()

    def token_identity(self, presented: str) -> Identity | None:
        """The identity a token proves, or None. Both kinds are always compared, so one is not faster than the other."""
        if not presented:
            return None
        encoded = presented.encode("utf-8")
        agent = self._agent is not None and hmac.compare_digest(encoded, self._agent.encode("utf-8"))
        legacy = self._legacy is not None and hmac.compare_digest(encoded, self._legacy.encode("utf-8"))
        found = self._store.lookup(presented)
        if agent:  # the agent's token never opens the dashboard, even if it is also somebody's
            return None
        if found is not None:
            return Identity(found.name, found.role, False)
        if legacy:
            return Identity(LEGACY, ADMIN, False)
        return None

    def accepts(self, presented: str) -> bool:
        return self.token_identity(presented) is not None

    def contains(self, text: str) -> bool:
        """Does this text hold something that looks like a credential (for redacting a header before it is logged)?"""
        if TOKEN_PREFIX in text:
            return True
        return any(secret and secret in text for secret in (self._legacy, self._agent))

    def identify(self, authorization: Sequence[str]) -> Identity | None:
        """The identity for a request's `Authorization` header values, or None (answer 401).

        With nothing configured, a loopback dashboard is open and the identity is `local`, a claim. A listener that is not on loopback
        never gets here without a credential (it refuses to start), and if the store is emptied later it answers 401 to everything.
        """
        if not self.required():
            return local_identity() if self._loopback else None
        if len(authorization) != 1:
            return None
        presented = bearer_value(authorization[0])
        return self.token_identity(presented) if presented else None


__all__ = [
    "ADMIN",
    "LEGACY",
    "LOCAL",
    "RESERVED_NAMES",
    "ROLES",
    "STORE_FILE",
    "VIEWER",
    "Authenticator",
    "Identity",
    "Loaded",
    "Operator",
    "OperatorStore",
    "check_name",
    "cli_identity",
    "hash_token",
    "local_identity",
    "new_token",
]
