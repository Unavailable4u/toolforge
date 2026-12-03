"""Cut text to a length limit."""

from __future__ import annotations


def run(args: dict) -> dict:
    text = args["text"]
    limit = args["limit"]
    cut = text.encode("utf-8")[:limit].decode("utf-8", "ignore")
    return {"text": cut, "truncated": len(text) > limit}
