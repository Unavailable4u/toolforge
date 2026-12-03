#!/usr/bin/env python3
"""Smoke run for the compose stack (P21, work item 3): is what `docker compose up` started actually answering, and guarded?

    python scripts/compose_smoke.py --server-token T1 --dashboard-token T2 [--server-url U] [--dashboard-url U] [--wait SECONDS]

It checks, over HTTP only, that
  * the MCP server refuses a request with no token (401) and a wrong token (401), and answers `initialize` with the right one (200);
  * the dashboard serves its page, refuses its API without the token (401), and reports the ToolForge version with it.
It does not run a tool: a sandbox run through the stack needs the runtime image and is covered by `pytest -m docker`. Exit code 0 when
every check passes, 1 when one fails, 2 when the stack did not come up in time. Tokens come from the command line or the environment
(`TOOLFORGE_SERVER_TOKEN`, `TOOLFORGE_DASHBOARD_TOKEN`) and are never printed. Tested by `tests/test_compose_smoke.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "compose-smoke", "version": "1"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def request(
    url: str, *, method: str = "GET", headers: dict[str, str] | None = None, body: Any = None
) -> tuple[int, bytes]:
    """One HTTP request; the status and body, with an HTTP error status returned rather than raised."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})  # noqa: S310 (the address is the operator's own, http only)
    try:
        with urllib.request.urlopen(req, timeout=10) as reply:  # noqa: S310 (the address is the operator's own, http only)
            return reply.status, reply.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def wait_until_up(
    url: str,
    seconds: float,
    *,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> bool:
    """True once something answers at `url` (any HTTP status counts: a 401 means the server is up)."""
    deadline = now() + seconds
    while True:
        try:
            request(url)
            return True
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            if now() >= deadline:
                return False
            sleep(1.0)


def check(
    server_url: str, dashboard_url: str, server_token: str, dashboard_token: str, version: str | None = None
) -> list[str]:
    """Every failure found, as sentences; an empty list means the stack is up and guarded."""
    failures: list[str] = []
    mcp = server_url.rstrip("/")
    status, _ = request(mcp, method="POST", headers=MCP_HEADERS, body=INITIALIZE)
    if status != 401:
        failures.append(f"the MCP server answered {status} to a request with no token; it must answer 401")
    status, _ = request(
        mcp, method="POST", headers={**MCP_HEADERS, "Authorization": "Bearer not-the-token"}, body=INITIALIZE
    )
    if status != 401:
        failures.append(f"the MCP server answered {status} to a wrong token; it must answer 401")
    status, _ = request(
        mcp,
        method="POST",
        headers={**MCP_HEADERS, "Authorization": f"Bearer {server_token}"},
        body=INITIALIZE,
    )
    if status != 200:
        failures.append(
            f"the MCP server answered {status} to `initialize` with the right token; it must answer 200"
        )

    board = dashboard_url.rstrip("/")
    status, page = request(board + "/")
    if status != 200 or b"<html" not in page.lower():
        failures.append(f"the dashboard page answered {status}; it must serve its page without a token")
    status, _ = request(board + "/api/meta")
    if status != 401:
        failures.append(f"the dashboard API answered {status} with no token; it must answer 401")
    status, body = request(board + "/api/meta", headers={"Authorization": f"Bearer {dashboard_token}"})
    if status != 200:
        failures.append(f"the dashboard API answered {status} with the right token; it must answer 200")
    elif version is not None:
        try:
            reported = json.loads(body).get("toolforge_version")
        except ValueError:
            reported = None
        if reported != version:
            failures.append(f"the dashboard reports version {reported!r}; this checkout is {version!r}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke run for the compose stack: answering, and guarded.")
    parser.add_argument("--server-url", default="http://127.0.0.1:8765/mcp")
    parser.add_argument("--dashboard-url", default="http://127.0.0.1:8787")
    parser.add_argument("--server-token", default=os.environ.get("TOOLFORGE_SERVER_TOKEN", ""))
    parser.add_argument("--dashboard-token", default=os.environ.get("TOOLFORGE_DASHBOARD_TOKEN", ""))
    parser.add_argument(
        "--wait", type=float, default=90.0, help="seconds to wait for the stack to answer (default 90)"
    )
    args = parser.parse_args(argv)
    if not args.server_token or not args.dashboard_token:
        print(
            "both tokens are needed: --server-token and --dashboard-token (or the TOOLFORGE_*_TOKEN variables)",
            file=sys.stderr,
        )
        return 2
    for name, url in (("MCP server", args.server_url), ("dashboard", args.dashboard_url)):
        if not wait_until_up(url, args.wait):
            print(
                f"{name} did not answer at {url} within {args.wait:.0f} seconds; try `docker compose logs`",
                file=sys.stderr,
            )
            return 2
    try:
        from toolforge import __version__ as version
    except ImportError:
        version = None
    failures = check(args.server_url, args.dashboard_url, args.server_token, args.dashboard_token, version)
    for failure in failures:
        print(f"FAIL: {failure}")
    if not failures:
        print("ok: the MCP server and the dashboard are up and refuse requests without their tokens")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
