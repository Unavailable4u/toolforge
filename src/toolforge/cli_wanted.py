"""`toolforge wanted`: the tools agents searched for and did not find (P30).

Read-only. Each row is one need (two phrasings of one need share a row), how often agents asked for it, when first and last, and the best
confidence any match reached (`none` or `low`). The last column is the command that would start a build for it; nothing is built from here,
and a build still goes through every gate and approval. The query is agent text: it was cleaned when it was stored and is cleaned again here,
and the command is shell-quoted. Not reachable over MCP (`services/demand.py`).
"""

from __future__ import annotations

import argparse
import json

from toolforge.config import load_settings
from toolforge.registry import Registry
from toolforge.services.demand import MAX_LIST, Wanted, list_wanted


def wanted_text(rows: list[Wanted], *, retention_days: int, min_count: int) -> str:
    """The rows as plain text for a terminal. One need per block, so a long query never breaks a table."""
    if retention_days <= 0:
        return "demand signals are off (TOOLFORGE_DEMAND_RETENTION_DAYS=0): nothing is recorded"
    if not rows:
        more = f" asked for at least {min_count} times" if min_count > 1 else ""
        return f"no unmet searches{more} in the last {retention_days} days"
    lines = [
        f"tools agents searched for and did not find (last {retention_days} days, most asked first; the queries are agent text):"
    ]
    for row in rows:
        lines.append(
            f"  {row.count}x  {row.query}\n"
            f"      best match: {row.best_confidence}; first {row.first_seen}, last {row.last_seen}\n"
            f"      build it: {row.build_command}"
        )
    return "\n".join(lines)


def _cmd_wanted(args: argparse.Namespace) -> int:
    settings = load_settings()
    with Registry.from_settings(settings) as registry:
        rows = list_wanted(registry.db, settings, min_count=args.min_count, limit=args.limit)
    if args.json:
        doc = {
            "wanted": [row.as_dict() for row in rows],
            "count": len(rows),
            "min_count": args.min_count,
            "retention_days": settings.demand_retention_days,
            "max_rows": settings.demand_max_rows,
        }
        print(json.dumps(doc, indent=2, ensure_ascii=False))
    else:
        print(wanted_text(rows, retention_days=settings.demand_retention_days, min_count=args.min_count))
    return 0


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def register(subparsers: argparse._SubParsersAction) -> None:
    wanted = subparsers.add_parser(
        "wanted",
        help="tools agents searched for and did not find (read-only)",
        description="List forge_find searches that found nothing, or only low-confidence matches, most asked first.",
    )
    wanted.add_argument(
        "--min-count", type=_positive, default=1, help="only needs asked for at least this many times"
    )
    wanted.add_argument(
        "--limit", type=_positive, default=100, help=f"show at most this many rows (at most {MAX_LIST})"
    )
    wanted.add_argument("--json", action="store_true", help="print the rows as JSON")
    wanted.set_defaults(handler=_cmd_wanted)
