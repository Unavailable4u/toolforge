"""Find a value in a list."""

from __future__ import annotations


def run(args: dict) -> dict:
    target = args["target"]
    for position, item in enumerate(args["items"]):
        if item == target:
            return {"found": True, "index": position}
    return {"found": False, "index": -1}
