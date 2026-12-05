"""Shared by the S04 tests: find the routes of an application that change state, and what role check each one carries."""

from __future__ import annotations

from typing import Any

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def role_checks(route: Any) -> set[str]:
    """The `role_check` marks (`any`, `admin`) of every dependency a route runs, found by walking its dependency tree."""
    found: set[str] = set()

    def walk(dependant: Any) -> None:
        mark = getattr(dependant.call, "role_check", None)
        if mark:
            found.add(mark)
        for sub in dependant.dependencies:
            walk(sub)

    dependant = getattr(route, "dependant", None)
    if dependant is not None:
        walk(dependant)
    return found


def flat_routes(app: Any) -> list[Any]:
    """Every route of an application, looking inside included routers (this FastAPI keeps those as wrapper objects)."""
    found: list[Any] = []

    def walk(routes: Any) -> None:
        for route in routes:
            inner = getattr(route, "original_router", None)
            if inner is not None:
                walk(inner.routes)
            else:
                found.append(route)

    walk(app.routes)
    return found


def mutating_routes(app: Any) -> list[Any]:
    """Every route that answers a method other than GET, HEAD or OPTIONS. A route with no `methods` (a mount) is returned too."""
    return [r for r in flat_routes(app) if not getattr(r, "methods", None) or set(r.methods) - SAFE_METHODS]


def unguarded_mutating(app: Any) -> list[str]:
    """`METHOD path` of each mutating route with no admin check. The test fails when this is not empty."""
    bad = []
    for route in mutating_routes(app):
        if "admin" not in role_checks(route):
            bad.append(
                f"{sorted(getattr(route, 'methods', None) or ['MOUNT'])} {getattr(route, 'path', route)}"
            )
    return bad


def unauthenticated_api_routes(app: Any) -> list[str]:
    """Each route under /api that runs no identity check at all."""
    return [r.path for r in app.routes if getattr(r, "path", "").startswith("/api") and not role_checks(r)]


def fill(path: str) -> str:
    """A concrete URL for a route path: `/versions/{name}/{version}/promote` -> `/versions/x/1/promote`."""
    out = path
    while "{" in out:
        start, end = out.index("{"), out.index("}")
        param = out[start + 1 : end]
        out = out[:start] + ("1" if param.endswith("id") or param == "version" else "x") + out[end + 1 :]
    return out
