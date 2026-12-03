"""A reproducible shuffle."""

from __future__ import annotations

import random


def run(args: dict) -> dict:
    order = list(args["items"])
    generator = random.Random(args["seed"])
    generator.shuffle(order)
    return {"order": order}
