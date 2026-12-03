"""Average readings, skipping the missing ones."""

from __future__ import annotations

import math

try:  # inside the sandbox the SDK provides ToolError; the fallback lets the tests run anywhere
    from toolforge_sdk import ToolError
except ImportError:

    class ToolError(Exception):
        """Stand-in for toolforge_sdk.ToolError: an expected, handled failure."""


def run(args: dict) -> dict:
    entries = [part.strip() for part in args["readings"].split(";") if part.strip()]
    values = []
    for entry in entries:
        if entry == "n/a":
            continue
        try:
            value = float(entry)
        except ValueError:
            raise ToolError(f"not a number: {entry[:40]!r}") from None
        if not math.isfinite(value) or abs(value) > 1e12:
            raise ToolError("readings must be finite and at most 1e12 in size")
        values.append(value)
    mean = sum(values) / len(values) if entries else None
    return {"count": len(values), "mean": mean}
