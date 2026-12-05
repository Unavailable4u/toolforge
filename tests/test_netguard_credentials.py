"""`NetGuard` with `credentials` (S04): many valid tokens, the same guarantees as with one."""

from __future__ import annotations

import logging

import pytest

from toolforge.errors import ConfigError
from toolforge.netguard import NetGuard, bearer_value

GOOD = "good-token-for-tests-0123456789"
ALL_INTERFACES = "0.0.0.0"  # noqa: S104 (the tests are that a listener on every interface needs credentials)


class Fake:
    """A `Credentials`: tokens come and go while the guard runs."""

    def __init__(self, tokens: set[str] | None = None) -> None:
        self.tokens = tokens or set()

    def required(self) -> bool:
        return bool(self.tokens)

    def accepts(self, presented: str) -> bool:
        return presented in self.tokens

    def contains(self, text: str) -> bool:
        return any(token in text for token in self.tokens)


async def _app(scope, receive, send):  # pragma: no cover - never reached by these tests
    return None


def guard(creds: Fake, host: str = "127.0.0.1") -> NetGuard:
    return NetGuard(
        _app, bind_host=host, port=8765, credentials=creds, token_paths=("/api",), what="the dashboard"
    )


def hdr(token: str | None = None) -> list[tuple[bytes, bytes]]:
    out = [(b"host", b"127.0.0.1:8765")]
    if token is not None:
        out.append((b"authorization", f"Bearer {token}".encode()))
    return out


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Bearer abc", "abc"),
        ("bearer  abc ", "abc"),
        ("Basic abc", None),
        ("Bearer", None),
        ("", None),
        (None, None),
    ],
)
def test_the_bearer_value(value, expected) -> None:
    assert bearer_value(value) == expected


def test_nothing_configured_is_open_on_loopback() -> None:
    assert guard(Fake()).evaluate(hdr(), "/api/x") is None


def test_beyond_loopback_nothing_configured_refuses_to_start_and_names_the_variable() -> None:
    with pytest.raises(ConfigError) as caught:
        NetGuard(
            _app,
            bind_host=ALL_INTERFACES,
            port=1,
            credentials=Fake(),
            env_var="TOOLFORGE_DASHBOARD_TOKEN",
            what="the dashboard",
        )
    assert "TOOLFORGE_DASHBOARD_TOKEN" in str(caught.value) + (caught.value.hint or "")


def test_a_token_is_demanded_once_any_exists_and_only_on_the_token_paths() -> None:
    g = guard(Fake({GOOD}))
    assert g.evaluate(hdr(), "/api/x") is not None
    assert g.evaluate(hdr("wrong"), "/api/x") is not None
    assert g.evaluate(hdr(GOOD), "/api/x") is None
    assert g.evaluate(hdr(), "/static/app.js") is None


def test_tokens_coming_and_going_are_followed_on_the_next_request() -> None:
    creds = Fake({GOOD})
    g = guard(creds)
    assert g.evaluate(hdr(GOOD), "/api/x") is None
    creds.tokens.clear()
    assert (
        g.evaluate(hdr(GOOD), "/api/x") is None
    )  # loopback with nothing configured is open, as at the start
    creds.tokens.add("later-token")
    assert g.evaluate(hdr(GOOD), "/api/x") is not None and g.evaluate(hdr("later-token"), "/api/x") is None


def test_an_emptied_store_fails_closed_beyond_loopback() -> None:
    creds = Fake({GOOD})
    g = NetGuard(_app, bind_host=ALL_INTERFACES, port=8765, credentials=creds, token_paths=("/api",))
    assert g.evaluate(hdr(GOOD), "/api/x") is None
    creds.tokens.clear()
    assert g.evaluate(hdr(GOOD), "/api/x") is not None and g.evaluate(hdr(), "/api/x") is not None


def test_the_host_and_origin_checks_still_apply() -> None:
    g = guard(Fake({GOOD}))
    assert (
        g.evaluate([(b"host", b"evil.example"), (b"authorization", f"Bearer {GOOD}".encode())], "/api/x")
        is not None
    )
    assert g.evaluate([*hdr(GOOD), (b"origin", b"http://evil.example")], "/api/x") is not None


def test_a_header_holding_a_credential_is_redacted_and_repr_shows_none(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    creds = Fake({GOOD})
    g = guard(creds)
    g.evaluate([(b"host", f"evil.example/{GOOD}".encode())], "/static/x")
    assert GOOD not in caplog.text and GOOD not in repr(g)
