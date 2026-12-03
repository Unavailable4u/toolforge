"""Count occurrences of a term."""

from __future__ import annotations


def run(args: dict) -> dict:
    text = args["text"]
    term = args["term"]
    if args.get("ignore_case", False):
        text = text.lower()
        term = term.lower()
    return {"count": text.count(term)}
