"""The checks every ToolForge network listener makes before it answers anything: the MCP server over HTTP (P07) and the dashboard (P17).

Nothing here knows about MCP. It is one pure ASGI wrapper (`NetGuard`) and the small functions it is made of, so both listeners use
exactly the same code.

Security properties, each proved in `tests/test_netguard.py` (and, through a real server app, in `tests/test_server_http.py`):

* A listener bound to anything but a loopback address must have a bearer token, or it refuses to start (`require_token`). An empty or
  blank token counts as no token, so a `TOOLFORGE_SERVER_TOKEN=` line left in `.env` cannot switch the check off.
* With a token, every request must carry `Authorization: Bearer <token>`, compared in constant time. Anything else is a bare 401.
* A listener may ask for the token on some paths only (`token_paths`): the dashboard serves its own page without one, because a browser
  cannot attach a bearer header to a page load, and asks for it on everything under `/api`. `Host` and `Origin` are checked on every path.
  A request whose path is not known is treated as needing the token (fail closed), and `/api` does not cover `/apiary`.
* The `Host` header must be one the listener expects (its own bound address, a loopback name, or an operator-configured value) and an
  `Origin` header, when present, must be a loopback origin or a configured one. This is what stops a web page from reaching a
  loopback listener through DNS rebinding. Anything else is a bare 403. A request with two `Host` or two `Origin` headers is refused.
* The token is never logged, never put in a message and never shown by `repr`. A request header that contains it is redacted if it
  is ever logged.
* A listener may be given `credentials` instead of one token (S04: the dashboard's named operators). The guard then asks the object
  whether a token is required (`required`) and whether the one presented is good (`accepts`), and everything above holds the same:
  without one a listener beyond loopback refuses to start, and if the credentials later run out it answers 401 to everything on the
  token paths rather than opening (fail closed). The MCP listener still passes one token and no credentials.

What this does not do: it does not encrypt (use a TLS-terminating proxy for anything but a trusted network), it does not rate-limit,
and "loopback" means the address, not the user: any local process can connect to a loopback listener.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
from collections.abc import Iterable, Sequence
from typing import Any, Protocol
from urllib.parse import urlsplit

from toolforge.errors import ConfigError

log = logging.getLogger(__name__)

LOOPBACK_HOST_HEADERS = ("127.0.0.1", "localhost", "[::1]")  # the spellings a local client puts in `Host`
WILDCARD_ADDRESSES = ("", "0.0.0.0", "::")  # noqa: S104 (every spelling of "listen on every interface", compared and never bound)
_LOG_CHARS = 100

Headers = Sequence[tuple[bytes, bytes]]


def _bare(host: str) -> str:
    """The host without brackets, a trailing dot, or case: `[::1]` -> `::1`, `LocalHost.` -> `localhost`."""
    text = str(host).strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return text.rstrip(".") if not _is_ip(text) else text


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def is_loopback(host: str) -> bool:
    """True for `localhost` and for a loopback IP address (127.0.0.0/8, ::1, ::ffff:127.0.0.1).

    Any other name is not loopback, even if it resolves to 127.0.0.1 today: a name can be pointed anywhere, which is exactly what a
    DNS rebinding attack does.
    """
    text = _bare(host)
    if text == "localhost":
        return True
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return bool((mapped or address).is_loopback)


def token_text(token: object) -> str | None:
    """The token as text, or None when there is none (unset, empty or blank). Accepts a `SecretStr` or a plain string."""
    value = token.get_secret_value() if hasattr(token, "get_secret_value") else token
    if not isinstance(value, str):
        return None
    return value.strip() or None


def require_token(
    host: str, token: object, *, env_var: str = "TOOLFORGE_SERVER_TOKEN", what: str = "the server"
) -> None:
    """Refuse to listen beyond loopback without a token. Raises `ConfigError` whose message names the variable, never a value."""
    if is_loopback(host) or token_text(token) is not None:
        return
    shown = host if host.strip() else "(all interfaces)"
    raise ConfigError(
        f"{what} would listen on {shown}, which is not a loopback address, and no token is set",
        hint=f"set {env_var} to a long random value (clients send it as `Authorization: Bearer <token>`), or bind to 127.0.0.1",
    )


def bearer_matches(authorization: str | None, token: str) -> bool:
    """Is `authorization` exactly `Bearer <token>`? The comparison takes the same time wherever the first difference is."""
    if not authorization or not token:
        return False
    scheme, _, presented = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(presented.strip().encode("utf-8"), token.encode("utf-8"))


def bearer_value(authorization: str | None) -> str | None:
    """The token in `Authorization: Bearer <token>`, or None when the header is not a bearer one or holds nothing."""
    if not authorization:
        return None
    scheme, _, presented = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    return presented.strip() or None


class Credentials(Protocol):
    """What a listener with more than one valid token asks of its owner (S04). Implemented by `operators.Authenticator`."""

    def required(self) -> bool:
        """Is a token required right now? False only when nothing is configured (a loopback listener is then open)."""
        ...

    def accepts(self, presented: str) -> bool:
        """Is this bearer token one of the valid ones? Must compare in constant time and never raise for odd input."""
        ...

    def contains(self, text: str) -> bool:
        """Does this text hold a credential? Used only to redact a header value before it is logged."""
        ...


def require_credentials(
    host: str, credentials: Credentials, *, env_var: str, what: str = "the server", alternative: str = ""
) -> None:
    """`require_token` for a listener with `credentials`: beyond loopback, something must be configured. Names the variable, never a value."""
    if is_loopback(host) or credentials.required():
        return
    shown = host if host.strip() else "(all interfaces)"
    raise ConfigError(
        f"{what} would listen on {shown}, which is not a loopback address, and no token is set",
        hint=f"set {env_var} to a long random value{alternative} (clients send it as `Authorization: Bearer <token>`), or bind to 127.0.0.1",
    )


def host_header_values(bind_host: str, port: int, extra: Iterable[str] = ()) -> frozenset[str]:
    """Every `Host` header value a legitimate client of a listener on `bind_host:port` can send.

    A loopback or all-interfaces listener is reached by the loopback names. A listener on one specific address is reached by that
    address. `extra` is what the operator configured: a value is accepted as written and, when it has no port, with this port.
    """
    bound = _bare(bind_host)
    names: set[str] = set()
    if is_loopback(bound) or bound in WILDCARD_ADDRESSES:
        names.update(LOOPBACK_HOST_HEADERS)
    if bound not in WILDCARD_ADDRESSES and not is_loopback(bound):
        names.add(f"[{bound}]" if ":" in bound else bound)
    values = {f"{name}:{port}" for name in names}
    for raw in extra:
        entry = str(raw).strip().lower()
        if not entry:
            continue
        values.add(entry)
        if not _has_port(entry):
            values.add(f"{entry}:{port}")
    return frozenset(values)


def _has_port(host_value: str) -> bool:
    if host_value.startswith("["):
        return host_value.rfind("]:") != -1
    return host_value.count(":") == 1


def origin_allowed(origin: str | None, extra: Iterable[str] = ()) -> bool:
    """May a request with this `Origin` header proceed? No header at all is fine (a command line client sends none).

    A present header must be a loopback origin (`http://localhost:3000` and the like, any port) or one the operator configured. The
    value `null` (a sandboxed frame or a file) and anything that is not a plain `scheme://host[:port]` is refused.
    """
    if origin is None:
        return True
    text = origin.strip().lower()
    if text in {str(item).strip().lower().rstrip("/") for item in extra}:
        return True
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return False
    if (
        parts.scheme not in ("http", "https")
        or not host
        or parts.path
        or parts.query
        or parts.fragment
        or parts.username
    ):
        return False
    return is_loopback(host)


def _values(headers: Headers, name: bytes) -> list[str]:
    return [value.decode("latin-1") for key, value in headers if key.lower() == name]


class NetGuard:
    """Wrap an ASGI app so that only requests that pass `evaluate` reach it. Lifespan events pass straight through."""

    def __init__(
        self,
        app: Any,
        *,
        bind_host: str,
        port: int,
        token: object = None,
        allowed_hosts: Iterable[str] = (),
        allowed_origins: Iterable[str] = (),
        token_paths: Iterable[str] | None = None,
        env_var: str = "TOOLFORGE_SERVER_TOKEN",
        what: str = "the server",
        credentials: Credentials | None = None,
        credentials_hint: str = "",
    ) -> None:
        self._app = app
        self._credentials = credentials
        self._loopback = is_loopback(bind_host)
        self._token = token_text(token) if credentials is None else None
        # An empty list, or one holding only "/", names no path: that must not switch the check off, so it means every path.
        self._token_paths = (
            tuple(str(p).rstrip("/") for p in token_paths if str(p).strip("/"))
            if token_paths is not None
            else ()
        ) or None
        self._hosts = host_header_values(bind_host, port, allowed_hosts)
        self._origins = tuple(
            str(origin).strip().lower() for origin in allowed_origins if str(origin).strip()
        )
        # `TOOLFORGE_DASHBOARD_TOKEN` -> `TOOLFORGE_DASHBOARD_ALLOWED_*`: the log line names the settings of the listener that refused.
        self._allowed_setting = env_var.removesuffix("_TOKEN") + "_ALLOWED_*"
        if credentials is None:
            require_token(bind_host, self._token, env_var=env_var, what=what)
        else:
            require_credentials(
                bind_host, credentials, env_var=env_var, what=what, alternative=credentials_hint
            )

    def __repr__(self) -> str:
        if self._credentials is not None:
            return f"NetGuard(hosts={sorted(self._hosts)!r}, credentials={'required' if self._credentials.required() else 'none'})"
        return f"NetGuard(hosts={sorted(self._hosts)!r}, token={'set' if self._token else 'none'})"

    def _token_wanted(self) -> bool:
        """Is a token asked for at all? With `credentials`, yes whenever any exist, and always off loopback (so an emptied store fails closed)."""
        if self._credentials is not None:
            return self._credentials.required() or not self._loopback
        return self._token is not None

    def _bearer_ok(self, authorization: str) -> bool:
        if self._credentials is not None:
            presented = bearer_value(authorization)
            return presented is not None and self._credentials.accepts(presented)
        return bearer_matches(authorization, self._token or "")

    def _needs_token(self, path: str | None) -> bool:
        if not self._token_wanted():
            return False
        if self._token_paths is None or path is None:
            return True
        return any(path == prefix or path.startswith(prefix + "/") for prefix in self._token_paths)

    def evaluate(self, headers: Headers, path: str | None = None) -> int | None:
        """None when the request may proceed, else the status code to answer with: 403 for `Host` or `Origin`, 401 for the token.

        `path` matters only when the guard was given `token_paths`; without it the token is asked for on every path.
        """
        hosts, origins = _values(headers, b"host"), _values(headers, b"origin")
        if len(hosts) != 1 or hosts[0].strip().lower() not in self._hosts:
            self._refuse("Host", hosts)
            return 403
        if len(origins) > 1 or (origins and not origin_allowed(origins[0], self._origins)):
            self._refuse("Origin", origins)
            return 403
        if self._needs_token(path):
            authorization = _values(headers, b"authorization")
            if len(authorization) != 1 or not self._bearer_ok(authorization[0]):
                log.warning("refused a request: missing or wrong bearer token")
                return 401
        return None

    def _refuse(self, which: str, values: list[str]) -> None:
        shown = [self._shown(value) for value in values[:2]]
        log.warning(
            "refused a request: the %s header %s is not allowed (see %s)",
            which,
            shown,
            self._allowed_setting,
        )

    def _shown(self, value: str) -> str:
        if (self._token and self._token in value) or (
            self._credentials is not None and self._credentials.contains(value)
        ):
            return "[redacted]"
        return repr(value[:_LOG_CHARS])

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        kind = scope.get("type")
        if kind == "lifespan":
            await self._app(scope, receive, send)
            return
        if kind != "http":  # no WebSocket or other protocol is part of MCP over HTTP
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        status = self.evaluate(scope.get("headers") or [], scope.get("path"))
        if status is None:
            await self._app(scope, receive, send)
            return
        headers = [(b"content-length", b"0")]
        if status == 401:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


__all__ = [
    "LOOPBACK_HOST_HEADERS",
    "Credentials",
    "NetGuard",
    "bearer_matches",
    "bearer_value",
    "host_header_values",
    "is_loopback",
    "origin_allowed",
    "require_credentials",
    "require_token",
    "token_text",
]
