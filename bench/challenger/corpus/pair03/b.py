"""Add up comma-separated whole numbers."""

from __future__ import annotations

try:  # inside the sandbox the SDK provides ToolError; the fallback lets the tests run anywhere
    from toolforge_sdk import ToolError
except ImportError:

    class ToolError(Exception):
        """Stand-in for toolforge_sdk.ToolError: an expected, handled failure."""


def run(args: dict) -> dict:
    values = []
    for part in args["text"].split(","):
        part = part.strip()
        if not part:
            continue
        try:
            values.append(int(part))
        except ValueError:
            raise ToolError(f"not a whole number: {part[:40]!r}") from None
    if len(values) > 100:
        raise ToolError("at most 100 numbers are accepted")
    return {"sum": sum(values), "count": len(values)}
