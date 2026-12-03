"""Rank tags by frequency."""

from __future__ import annotations

from collections import Counter


def run(args: dict) -> dict:
    counts = Counter(args["tags"])
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return {"ranking": [tag for tag, _ in ranked], "counts": [count for _, count in ranked]}
