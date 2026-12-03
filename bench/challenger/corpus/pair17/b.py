"""Total a basket against a price table."""

from __future__ import annotations

try:  # inside the sandbox the SDK provides ToolError; the fallback lets the tests run anywhere
    from toolforge_sdk import ToolError
except ImportError:

    class ToolError(Exception):
        """Stand-in for toolforge_sdk.ToolError: an expected, handled failure."""


def run(args: dict) -> dict:
    prices = args["prices"]
    total = 0
    for name in args["items"]:
        if not name:
            raise ToolError("an item name is empty")
        if name not in prices:
            raise ToolError(f"no price for {name!r}")
        total += prices[name]
    return {"total": total}
