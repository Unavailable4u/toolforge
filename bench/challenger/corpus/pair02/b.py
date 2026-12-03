"""One page of a list."""

from __future__ import annotations


def run(args: dict) -> dict:
    items = args["items"]
    size = args["page_size"]
    start = (args["page"] - 1) * size
    total = (len(items) + size - 1) // size
    return {"items": items[start : start + size], "total_pages": total}
