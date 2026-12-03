"""A formatted total."""

from __future__ import annotations


def run(args: dict) -> dict:
    total = sum(args["amounts"])
    places = 2
    return {"total": f"{total:.{places}f}"}
