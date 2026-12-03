"""Letter grades for scores."""

from __future__ import annotations

BANDS = ((90, "A"), (80, "B"), (70, "C"), (60, "D"))


def _grade(score: int) -> str:
    for floor, letter in BANDS:
        if score >= floor:
            return letter
    return "F"


def run(args: dict) -> dict:
    scores = args["scores"]
    passed = sum(1 for score in scores if score >= 60)
    return {"grades": [_grade(score) for score in scores], "passed": passed}
