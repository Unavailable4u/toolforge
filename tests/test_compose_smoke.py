"""`scripts/compose_smoke.py` (P21): the checks it makes against a stack, tried on stand-in servers that behave right and wrong."""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "compose_smoke", Path(__file__).resolve().parent.parent / "scripts" / "compose_smoke.py"
)
assert SPEC and SPEC.loader
smoke = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(smoke)

SERVER_TOKEN, DASHBOARD_TOKEN = "s" * 32, "d" * 32


def stand_in(*, guarded: bool = True, version: str = "0.1.0") -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _send(self, status: int, body: bytes = b"{}") -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _auth(self, token: str) -> bool:
            return not guarded or self.headers.get("Authorization") == f"Bearer {token}"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self._send(200 if self._auth(SERVER_TOKEN) else 401)

        def do_GET(self) -> None:
            if self.path == "/":
                self._send(200, b"<!doctype html><html><body>dashboard</body></html>")
            elif self.path == "/api/meta":
                self._send(
                    200 if self._auth(DASHBOARD_TOKEN) else 401,
                    json.dumps({"toolforge_version": version}).encode(),
                )
            else:
                self._send(404)

    return Handler


class Stack:
    def __init__(self, handler: type[BaseHTTPRequestHandler]) -> None:
        self.http = HTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_port}"


@pytest.fixture
def stack_factory() -> Iterator:
    made: list[Stack] = []

    def make(**kwargs: object) -> Stack:
        stack = Stack(stand_in(**kwargs))  # type: ignore[arg-type]
        stack.thread.start()
        made.append(stack)
        return stack

    yield make
    for stack in made:
        stack.http.shutdown()
        stack.http.server_close()


def test_a_guarded_stack_passes(stack_factory) -> None:  # noqa: ANN001
    stack = stack_factory()
    assert smoke.check(stack.url + "/mcp", stack.url, SERVER_TOKEN, DASHBOARD_TOKEN, "0.1.0") == []


def test_a_stack_that_answers_without_a_token_fails_on_both_listeners(stack_factory) -> None:  # noqa: ANN001
    stack = stack_factory(guarded=False)
    failures = smoke.check(stack.url + "/mcp", stack.url, SERVER_TOKEN, DASHBOARD_TOKEN)
    assert any("no token" in f and "MCP" in f for f in failures)
    assert any("wrong token" in f for f in failures)
    assert any("dashboard API answered 200 with no token" in f for f in failures)


def test_the_wrong_token_is_a_failure_not_a_pass(stack_factory) -> None:  # noqa: ANN001
    stack = stack_factory()
    failures = smoke.check(stack.url + "/mcp", stack.url, "wrong", DASHBOARD_TOKEN)
    assert failures and "right token" in failures[0]


def test_a_dashboard_of_another_version_is_reported(stack_factory) -> None:  # noqa: ANN001
    stack = stack_factory(version="0.0.1")
    failures = smoke.check(stack.url + "/mcp", stack.url, SERVER_TOKEN, DASHBOARD_TOKEN, "0.1.0")
    assert failures == ["the dashboard reports version '0.0.1'; this checkout is '0.1.0'"]


def test_waiting_gives_up_when_nothing_answers() -> None:
    clock = iter(range(0, 1000))
    slept: list[float] = []
    up = smoke.wait_until_up("http://127.0.0.1:9/", 3, sleep=slept.append, now=lambda: float(next(clock)))
    assert up is False and slept


def test_the_command_needs_both_tokens(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TOOLFORGE_SERVER_TOKEN", raising=False)
    monkeypatch.delenv("TOOLFORGE_DASHBOARD_TOKEN", raising=False)
    assert smoke.main([]) == 2
    assert "both tokens are needed" in capsys.readouterr().err


def test_the_command_exits_zero_on_a_good_stack_and_never_prints_a_token(
    stack_factory,
    capsys: pytest.CaptureFixture[str],  # noqa: ANN001
) -> None:
    stack = stack_factory(version=__import__("toolforge").__version__)
    code = smoke.main(
        [
            "--server-url",
            stack.url + "/mcp",
            "--dashboard-url",
            stack.url,
            "--server-token",
            SERVER_TOKEN,
            "--dashboard-token",
            DASHBOARD_TOKEN,
            "--wait",
            "5",
        ]
    )
    out = capsys.readouterr()
    assert code == 0 and SERVER_TOKEN not in out.out + out.err and DASHBOARD_TOKEN not in out.out + out.err
