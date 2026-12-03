"""The median of some numbers."""

from __future__ import annotations

import statistics


def run(args: dict) -> dict:
    numbers = args["numbers"]
    return {
        "median": statistics.median(numbers),
        "count": len(numbers),
    }
