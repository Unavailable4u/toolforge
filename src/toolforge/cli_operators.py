"""`toolforge operators add|list|revoke`: the people who may use the dashboard (S04).

`add NAME --role viewer|admin` makes a token, prints it **once** and stores only its SHA-256 (`operators.py`). A viewer can read every
page and decide nothing; an admin can also approve, deny, promote, quarantine, release and roll back. `revoke NAME` ends a token: the
dashboard stops accepting it on its next request, with no restart. `list` shows names, roles and dates, never a token or a hash.

These are commands for whoever owns `$TOOLFORGE_HOME`, on purpose: the file they write is the thing that says who may decide, so no
dashboard route and no MCP tool changes it. Whoever can write that folder can add an admin, as they could edit the registry.
"""

from __future__ import annotations

import argparse
import json
import sys

from toolforge import operators
from toolforge.config import load_settings


def _store() -> operators.OperatorStore:
    return operators.OperatorStore(load_settings().home)


def _cmd_add(args: argparse.Namespace) -> int:
    row, token = _store().add(args.name, args.role)
    print(f"added {row.name} ({row.role}).")
    print()
    print("Token (shown once; only its hash is stored, so it cannot be shown again):")
    print(token)
    print()
    print(
        "Send it as `Authorization: Bearer <token>`; the dashboard page asks for it. Keep it out of shell history, chat and the repository."
    )
    if row.role == operators.VIEWER:
        print(
            "A viewer can read every page and cannot approve, deny, promote, quarantine, release, roll back or close a session."
        )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    rows = _store().operators()
    if args.json:
        print(json.dumps({"operators": [row.public() for row in rows]}, indent=2, sort_keys=True))
        return 0
    if not rows:
        print(
            "no operators. The dashboard uses TOOLFORGE_DASHBOARD_TOKEN if it is set (deprecated), or is open on loopback."
        )
        return 0
    width = max(len(row.name) for row in rows)
    for row in rows:
        state = f"revoked {row.revoked}" if row.revoked else "active"
        print(f"{row.name:<{width}}  {row.role:<6}  created {row.created}  {state}")
    return 0


def _cmd_revoke(args: argparse.Namespace) -> int:
    row = _store().revoke(args.name)
    print(f"revoked {row.name}. The dashboard refuses its token from the next request; the name stays taken.")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    root = subparsers.add_parser(
        "operators",
        help="name the people who may use the dashboard, and revoke their tokens",
        description=(
            "Named operators for the dashboard: each has a token that can be revoked and a role, admin or viewer. This is not a "
            "login system: there are no passwords and one registry. The name goes into the history of what the operator did."
        ),
    )
    sub = root.add_subparsers(dest="operators_command", metavar="<action>", required=True)

    add = sub.add_parser("add", help="add an operator and print their token once")
    add.add_argument(
        "name", help="lower-case letters, digits, '-' and '_', starting with a letter; never reused"
    )
    add.add_argument(
        "--role",
        choices=operators.ROLES,
        default=operators.VIEWER,
        help="viewer (default) reads every page and decides nothing; admin can also approve, deny, promote, quarantine, release and roll back",
    )
    add.set_defaults(handler=_cmd_add)

    listing = sub.add_parser("list", help="list operators (never their tokens)")
    listing.add_argument("--json", action="store_true", help="print JSON")
    listing.set_defaults(handler=_cmd_list)

    revoke = sub.add_parser("revoke", help="revoke an operator's token")
    revoke.add_argument("name", help="the operator to revoke")
    revoke.set_defaults(handler=_cmd_revoke)


__all__ = ["register"]

if __name__ == "__main__":  # pragma: no cover
    sys.exit("run this through the `toolforge` command")
