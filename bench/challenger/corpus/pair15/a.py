"""The layout of a text."""

from __future__ import annotations


def run(args: dict) -> dict:
    text = args["text"]
    lines = text.splitlines()
    return {
        "lines": len(lines),
        "longest": max((len(line) for line in lines), default=0),
        "has_tabs": "\t" in text,
    }
