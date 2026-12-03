"""Bytes in binary units."""

from __future__ import annotations


def run(args: dict) -> dict:
    size = args["bytes"]
    kib = round(size / 1024, 3)
    mib = round(size / (1024 * 1024), 3)
    return {"kib": kib, "mib": mib}
