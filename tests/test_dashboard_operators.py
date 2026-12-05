"""The dashboard with named operators (S04): roles, revocation, the name in the history, and the separation of tokens."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from dashboard_helpers import BASE, NETWORK, make_dashboard, make_settings, submit
from fastapi import FastAPI
from fastapi.testclient import TestClient
from operators_helpers import (
    fill,
    mutating_routes,
    unauthenticated_api_routes,
    unguarded_mutating,
)

from toolforge import operators
from toolforge.dashboard.app import build_dashboard
from toolforge.errors import ConfigError
from toolforge.netguard import NetGuard
from toolforge.operators import OperatorStore
from toolforge.registry import Registry, lifecycle

AGENT = "agent-token-for-tests-0123456789"
LEGACY = "legacy-token-for-tests-0123456789"
ALL_INTERFACES = "0.0.0.0"  # noqa: S104 (the tests are that a listener on every interface needs a token)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def registry(tmp_path: Path):
    with Registry(tmp_path / "home") as reg:
        yield reg


@pytest.fixture
def settings(tmp_path: Path):
    return make_settings(tmp_path)


@pytest.fixture
def store(tmp_path: Path) -> OperatorStore:
    return OperatorStore(tmp_path / "home")


def status_of(registry: Registry, ref: str) -> str:
    name, version = ref.split("@")
    return registry.find_version(name, version).status


# --- who may read, who may change ---------------------------------------------------------------------------------------------------


def test_an_operator_token_opens_the_api_and_the_page_learns_who_it_is(tmp_path, registry, store) -> None:
    _, token = store.add("alice", "viewer")
    _, client, _ = make_dashboard(tmp_path, registry)
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/meta", headers=bearer("tfo_wrong")).status_code == 401
    body = client.get("/api/meta", headers=bearer(token)).json()
    assert body["token_required"] is True
    assert body["operator"] == {"name": "alice", "role": "viewer", "claimed": False}


def test_a_viewer_can_read_every_page_including_metrics(tmp_path, registry, settings, store) -> None:
    submit(settings, registry)
    _, token = store.add("alice", "viewer")
    _, client, _ = make_dashboard(tmp_path, registry)
    for path in ("/api/meta", "/api/tools", "/api/approvals", "/api/sessions", "/metrics"):
        assert client.get(path, headers=bearer(token)).status_code == 200, path


def test_every_route_that_changes_anything_demands_an_admin_and_a_viewer_is_refused_on_each(
    tmp_path, registry, settings, store
) -> None:
    submit(settings, registry)
    submit(settings, registry, name="net_tool", permissions=NETWORK)
    dash, client, ledgers = make_dashboard(tmp_path, registry)
    _, viewer = store.add("alice", "viewer")
    _, admin = store.add("bob", "admin")
    assert unguarded_mutating(dash.app) == [], "a route that changes state has no admin check"
    assert unauthenticated_api_routes(dash.app) == [], "a route under /api asks nobody who they are"
    routes = mutating_routes(dash.app)
    paths = {r.path for r in routes}
    assert (
        len(routes) >= 6
        and any(p.endswith("/promote") for p in paths)
        and any(p.startswith("/api/approvals") for p in paths)
    )
    for route in routes:
        for method in sorted(set(route.methods) - {"HEAD", "OPTIONS"}):
            url = fill(route.path)
            body = {"reason": "trying", "decision": "approve"}
            denied = client.request(method, url, json=body, headers=bearer(viewer))
            assert denied.status_code == 403, (method, url, denied.status_code)
            assert denied.json()["error"]["code"] == "read_only_role"
            assert "alice" in denied.json()["error"]["message"]
            assert client.request(method, url, json=body).status_code == 401
            assert client.request(method, url, json=body, headers=bearer(admin)).status_code not in (
                401,
                403,
            ), url
    assert ledgers.events == [] or all(e[3]["by"] == "bob" for e in ledgers.events)  # a viewer wrote nothing
    assert all(e[3]["by"] != "alice" for e in ledgers.events)


def test_a_viewer_changes_nothing_in_the_registry(tmp_path, registry, settings, store) -> None:
    submit(settings, registry)
    _, viewer = store.add("alice", "viewer")
    _, client, ledgers = make_dashboard(tmp_path, registry)
    res = client.post(
        "/api/versions/my_tool/0.1.0/promote", json={"reason": "let me"}, headers=bearer(viewer)
    )
    assert res.status_code == 403
    assert status_of(registry, "my_tool@0.1.0") == lifecycle.VERIFIED_BASIC and ledgers.events == []


def test_the_check_finds_a_mutating_route_that_has_no_role_check() -> None:
    app = FastAPI()

    @app.post("/open")
    def open_route() -> dict:  # pragma: no cover - never called
        return {}

    assert unguarded_mutating(app) == ["['POST'] /open"]


# --- revocation, and the file changing under a running dashboard --------------------------------------------------------------------


def test_a_revoked_token_is_refused_on_the_next_request_without_a_restart(tmp_path, registry, store) -> None:
    _, token = store.add("alice", "admin")
    _, client, _ = make_dashboard(tmp_path, registry)
    assert client.get("/api/meta", headers=bearer(token)).status_code == 200
    store.revoke("alice")
    assert client.get("/api/meta", headers=bearer(token)).status_code == 401


def test_an_operator_added_while_the_dashboard_runs_can_use_it(tmp_path, registry, store) -> None:
    _, first = store.add("alice", "admin")
    _, client, _ = make_dashboard(tmp_path, registry)
    _, second = store.add("bob", "viewer")
    assert client.get("/api/meta", headers=bearer(first)).status_code == 200
    assert client.get("/api/meta", headers=bearer(second)).status_code == 200


def test_revoking_the_last_operator_does_not_open_the_dashboard(tmp_path, registry, store) -> None:
    _, token = store.add("alice", "admin")
    _, client, _ = make_dashboard(tmp_path, registry)
    store.revoke("alice")
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/meta", headers=bearer(token)).status_code == 401


def test_a_damaged_operators_file_accepts_nothing_and_does_not_open(tmp_path, registry, store) -> None:
    _, token = store.add("alice", "admin")
    _, client, _ = make_dashboard(tmp_path, registry)
    store.path.write_text("{ not json", encoding="utf-8")
    assert client.get("/api/meta", headers=bearer(token)).status_code == 401
    assert client.get("/api/meta").status_code == 401


# --- the name in the history --------------------------------------------------------------------------------------------------------


def test_the_operators_name_is_written_to_the_ledger_for_every_action(
    tmp_path, registry, settings, store
) -> None:
    submit(settings, registry)
    submit(settings, registry, version="0.2.0", parent_version="0.1.0")
    submit(settings, registry, name="net_tool", permissions=NETWORK)
    submit(settings, registry, name="other_net", permissions=NETWORK)
    _, alice = store.add("alice", "admin")
    _, bob = store.add("bob", "admin")
    _, client, ledgers = make_dashboard(tmp_path, registry)
    post = client.post
    assert (
        post(
            "/api/versions/my_tool/0.1.0/promote", json={"reason": "first"}, headers=bearer(alice)
        ).status_code
        == 200
    )
    assert (
        post(
            "/api/versions/my_tool/0.2.0/promote", json={"reason": "better"}, headers=bearer(bob)
        ).status_code
        == 200
    )
    assert (
        post("/api/tools/my_tool/quarantine", json={"reason": "odd"}, headers=bearer(alice)).status_code
        == 200
    )
    assert (
        post(
            "/api/tools/my_tool/release", json={"version": "0.2.0", "reason": "ok"}, headers=bearer(bob)
        ).status_code
        == 200
    )
    assert (
        post(
            "/api/tools/my_tool/rollback", json={"version": "0.1.0", "reason": "back"}, headers=bearer(alice)
        ).status_code
        == 200
    )
    assert (
        post("/api/approvals/1", json={"decision": "deny", "reason": "no"}, headers=bearer(bob)).status_code
        == 200
    )
    assert (
        post(
            "/api/approvals/2", json={"decision": "approve", "reason": "yes"}, headers=bearer(alice)
        ).status_code
        == 200
    )
    by_type = {}
    for _, actor, kind, payload in ledgers.events:
        assert actor == "operator" and payload["claimed"] is False and payload["by"] in {"alice", "bob"}
        by_type.setdefault(kind, set()).add(payload["by"])
    assert by_type["forge.promoted"] == {"alice", "bob"}
    assert by_type["forge.quarantined"] == {"alice"} and by_type["forge.released"] == {"bob"}
    assert by_type["forge.rolled_back"] == {"alice"}
    assert by_type["forge.approval.denied"] == {"bob"}


def test_an_open_loopback_dashboard_records_local_as_a_claim(tmp_path, registry, settings) -> None:
    submit(settings, registry)
    _, client, ledgers = make_dashboard(tmp_path, registry)
    assert client.get("/api/meta").json()["token_required"] is False
    assert client.post("/api/versions/my_tool/0.1.0/promote", json={"reason": "first"}).status_code == 200
    assert {(p["by"], p["claimed"]) for *_, p in ledgers.events} == {("local", True)}


# --- the legacy token ---------------------------------------------------------------------------------------------------------------


def test_the_legacy_token_still_works_as_an_admin_named_legacy(tmp_path, registry, settings, store) -> None:
    submit(settings, registry)
    _, token = store.add("alice", "viewer")
    _, client, ledgers = make_dashboard(tmp_path, registry, dashboard_token=LEGACY)
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/meta", headers=bearer(LEGACY)).json()["operator"]["name"] == "legacy"
    assert client.get("/api/meta", headers=bearer(token)).json()["operator"]["name"] == "alice"
    assert (
        client.post(
            "/api/versions/my_tool/0.1.0/promote", json={"reason": "go"}, headers=bearer(LEGACY)
        ).status_code
        == 200
    )
    assert {(p["by"], p["claimed"]) for *_, p in ledgers.events} == {("legacy", False)}


# --- tokens do not cross ------------------------------------------------------------------------------------------------------------


def test_the_agents_token_never_opens_the_dashboard(tmp_path, registry, store) -> None:
    _, good = store.add("alice", "admin")
    _, client, _ = make_dashboard(tmp_path, registry, server_token=AGENT)
    assert client.get("/api/meta", headers=bearer(AGENT)).status_code == 401
    assert client.get("/metrics", headers=bearer(AGENT)).status_code == 401
    assert client.get("/api/meta", headers=bearer(good)).status_code == 200


def test_the_agents_token_opens_nothing_even_when_it_is_also_the_legacy_token(tmp_path, registry) -> None:
    _, client, _ = make_dashboard(tmp_path, registry, server_token=AGENT, dashboard_token=AGENT)
    assert client.get("/api/meta", headers=bearer(AGENT)).status_code == 401


def test_the_agents_token_opens_nothing_even_when_somebody_registered_it_as_an_operator(
    tmp_path, registry, store
) -> None:
    row = operators.Operator("mallory", "admin", operators.hash_token(AGENT), "t", None)
    store.path.write_text(json.dumps({"schema": 1, "operators": [row.as_row()]}), encoding="utf-8")
    _, client, _ = make_dashboard(tmp_path, registry, server_token=AGENT)
    assert client.get("/api/meta", headers=bearer(AGENT)).status_code == 401


def test_an_operator_token_has_no_route_to_the_mcp_port(tmp_path, store) -> None:
    _, op_token = store.add("alice", "admin")
    app_calls: list[str] = []

    async def inner(scope, receive, send):  # pragma: no cover - must never run for a refused request
        app_calls.append(scope["path"])

    guard = NetGuard(inner, bind_host="127.0.0.1", port=8765, token=AGENT, token_paths=("/mcp",))
    host = (b"host", b"127.0.0.1:8765")
    for token in (op_token, LEGACY, "tfo_wrong"):
        assert guard.evaluate([host, (b"authorization", f"Bearer {token}".encode())], "/mcp") is not None
    assert guard.evaluate([host, (b"authorization", f"Bearer {AGENT}".encode())], "/mcp") is None
    assert app_calls == []


# --- the listener -------------------------------------------------------------------------------------------------------------------


def test_beyond_loopback_the_dashboard_needs_an_operator_or_the_legacy_token(
    tmp_path, registry, store
) -> None:
    with pytest.raises(ConfigError) as caught:
        build_dashboard(
            make_settings(tmp_path, dashboard_host=ALL_INTERFACES), registry=registry, runs_dir=tmp_path / "r"
        )
    text = str(caught.value) + (caught.value.hint or "")
    assert "TOOLFORGE_DASHBOARD_TOKEN" in text and "toolforge operators add" in text
    store.add("alice", "admin")
    build_dashboard(
        make_settings(tmp_path, dashboard_host=ALL_INTERFACES), registry=registry, runs_dir=tmp_path / "r"
    )


def test_an_emptied_store_fails_closed_beyond_loopback(tmp_path, registry, store) -> None:
    _, token = store.add("alice", "admin")
    settings = make_settings(tmp_path, dashboard_host=ALL_INTERFACES)
    dash = build_dashboard(settings, registry=registry, runs_dir=tmp_path / "r")
    client = TestClient(dash.guarded, base_url=BASE, raise_server_exceptions=False)
    assert client.get("/api/meta", headers=bearer(token)).status_code == 200
    store.path.unlink()
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/meta", headers=bearer(token)).status_code == 401


def test_no_token_appears_in_a_response_or_a_log(tmp_path, registry, store, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    _, token = store.add("alice", "viewer")
    _, client, _ = make_dashboard(tmp_path, registry, dashboard_token=LEGACY, server_token=AGENT)
    seen = [
        client.get("/api/meta", headers=bearer(AGENT)),
        client.post("/api/tools/x/quarantine", json={"reason": "r"}, headers=bearer(token)),
    ]
    store.revoke("alice")
    seen.append(client.get("/api/meta", headers=bearer(token)))
    host = client.get("/api/meta", headers={**bearer(LEGACY), "Origin": f"http://evil.example/{token}"})
    seen.append(host)
    blob = caplog.text + "".join(r.text + str(dict(r.headers)) for r in seen)
    for secret in (token, LEGACY, AGENT):
        assert secret not in blob
