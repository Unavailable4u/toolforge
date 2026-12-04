"""Shared pieces for the screen plan tests (S05): the reference pack as a submission, and a scripted desktop."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from plan_helpers import HARDENED

from toolforge.models.package import ToolPackage
from toolforge.sandbox.base import AuditSummary
from toolforge.sandbox.screen_adapter import ScreenOutcome

PACK = Path(__file__).resolve().parent.parent / "examples" / "toolpacks" / "screen_calculator"
MANIFEST: dict[str, Any] = json.loads((PACK / "manifest.json").read_text(encoding="utf-8"))
PLAN: dict[str, Any] = json.loads((PACK / "plan.json").read_text(encoding="utf-8"))
FIXTURE: dict[str, Any] = json.loads((PACK / "fixtures" / "calculator.json").read_text(encoding="utf-8"))
PROGRAMS = ["calculator"]


def screen_payload(
    *,
    plan: Any = None,
    fixture: Any = None,
    files: Mapping[str, str] | None = None,
    **manifest_changes: Any,
) -> dict[str, Any]:
    """A valid submission of a screen plan, which a test may change in any way."""
    manifest = copy.deepcopy(MANIFEST)
    manifest.update(manifest_changes)
    all_files = {
        "plan.json": json.dumps(PLAN if plan is None else plan),
        "fixtures/calculator.json": json.dumps(FIXTURE if fixture is None else fixture),
    }
    all_files.update(files or {})
    return {"manifest": manifest, "files": all_files}


def screen_package(**changes: Any) -> ToolPackage:
    return ToolPackage.from_submission(screen_payload(**changes))


def clean_audit(**changes: Any) -> AuditSummary:
    """What a desktop sandbox that behaved reports when it closes."""
    measured: dict[str, Any] = {
        "incomplete": [],
        "fs": {"inside": True, "rootfs_changes": 0, "rootfs_changed": [], "host_binds": [], "tmpfs": {}},
        "secrets": {"inside": True, "checked": 3, "found": []},
        "stats": {
            "peak_memory_bytes": 90 * 1024 * 1024,
            "peak_pids": 40,
            "pids_limit": 256,
            "cpu_seconds": 1.5,
            "oom_killed": False,
        },
    }
    values: dict[str, Any] = {
        "hardening": dict(HARDENED),
        "decoy_events": [{"type": "canary.seeded", "payload": {"items": ["aws", "ssh", "env"]}}],
        "egress_attempts": [],
        "measured": measured,
        "ledger_path": None,
        "destroyed": True,
    }
    values.update(changes)
    return AuditSummary(**values)


class ScriptedScreen:
    """A `ScreenRunner`: answers what it is told to and remembers what it was asked."""

    image = "toolforge-desktop:py312"

    def __init__(self, *outcomes: ScreenOutcome, ready: bool = True) -> None:
        self.outcomes = list(outcomes)
        self.ready = ready
        self.calls: list[dict[str, Any]] = []

    def available(self) -> tuple[bool, str]:
        return (True, "") if self.ready else (False, "the desktop image is not built")

    def run(self, steps: Sequence[Mapping[str, Any]], **options: Any) -> ScreenOutcome:
        self.calls.append({"steps": [dict(s) for s in steps], **options})
        if len(self.outcomes) > 1:
            return self.outcomes.pop(0)
        if self.outcomes:
            return self.outcomes[0]
        return ScreenOutcome(
            True, {"result": "42"}, steps_run=len(steps), duration_ms=5, summary=clean_audit()
        )
