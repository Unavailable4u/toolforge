"""Cut text to a length limit."""

from __future__ import annotations


def run(args: dict) -> dict:
    text = args["text"]
    limit = args["limit"]
    cut = text[:limit]
    return {"text": cut, "truncated": len(text) > limit}
