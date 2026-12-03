"""Share of checks that passed."""

from __future__ import annotations


def run(args: dict) -> dict:
    results = args["results"]
    passed = sum(1 for result in results if result["status"] == "pass")
    failed = sum(1 for result in results if result["status"] == "fail")
    ran = passed + failed
    rate = passed / ran if results else None
    return {"ran": ran, "rate": rate}
