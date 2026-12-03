"""Initials of a name."""

from __future__ import annotations

import re


def run(args: dict) -> dict:
    words = re.findall(r"[A-Za-z0-9]+", args["name"])
    return {"initials": "".join(word[0].upper() for word in words)}
