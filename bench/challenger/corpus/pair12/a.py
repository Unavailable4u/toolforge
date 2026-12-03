"""Size and maximum of a list."""

from __future__ import annotations


def run(args: dict) -> dict:
    numbers = args["numbers"]
    largest = max(numbers) if numbers else ""
    return {"count": len(numbers), "max": largest}
