"""A duration in seconds."""

from __future__ import annotations


def run(args: dict) -> dict:
    total = args.get("seconds", 0)
    total += args.get("minutes", 0) * 60
    total += args.get("hours", 0) * 3600
    total += args.get("days", 0) * 86400
    return {"total_seconds": total}
