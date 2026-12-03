"""The phases of one call, in the order they happen, and what a record of them may hold (P27).

This module imports nothing else from ToolForge, so the sandbox seam, the runner, the registry and the dashboard can all share
the one list without importing each other.

* `open`: the sandbox is created (everything `SandboxRunner.open` does except planting decoys).
* `seed`: the decoy credentials are planted. Only a sandbox that was asked for decoys and says how long they took has this phase.
* `restore`: the package, the harness, the request and the attached files are copied in.
* `harness`: the run itself. This is exactly what `duration_ms` measures.
* `audit`: the sandbox is read for what it did (egress, decoys, hardening) before it is removed.
* `destroy`: the container is removed and its proxy slot given back.

A phase that did not happen is **absent** from a record, never zero. `total_ms` is the sandbox's life as the runner saw it, from
just before `open` to just after the close; the host's work before it (argument check, unpacking the package) and after it
(reading the result) is not in it. A record's phases may add up to less than `total_ms` (a sandbox that cannot split its close, the
runner's own bookkeeping). They add up to more than it only by rounding, a few milliseconds at most. Proven by
`tests/test_call_phases.py`.
"""

from __future__ import annotations

from collections.abc import Mapping

PHASES = ("open", "seed", "restore", "harness", "audit", "destroy")
# What only the sandbox itself can see: the runner cannot tell where inside `open` or `close` the time went.
SEAM_PHASES = ("seed", "audit", "destroy")
MAX_MS = 10**9  # about eleven days: more than that is not a call, it is a broken clock


def _whole_ms(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > MAX_MS:
        raise ValueError(
            f"{what} must be a whole number of milliseconds between 0 and {MAX_MS}, got {value!r}"
        )
    return value


def check_total_ms(value: object) -> int:
    """`value` as a total, or ValueError."""
    return _whole_ms(value, "total_ms")


def check_phase_ms(value: object) -> dict[str, int]:
    """The record in canonical (chronological) order, or ValueError: only the known phase names, whole non-negative milliseconds."""
    if not isinstance(value, Mapping):
        raise ValueError("phase_ms must be a mapping of phase names to milliseconds")
    unknown = [str(k)[:20] for k in value if k not in PHASES]
    if unknown:
        raise ValueError(f"phase_ms has names that are not phases: {', '.join(unknown[:3])}")
    return {name: _whole_ms(value[name], f"phase_ms[{name}]") for name in PHASES if name in value}


def seam_phase_ms(handle: object) -> dict[str, int]:
    """What a sandbox handle timed itself (`handle.phase_ms`), cut to `SEAM_PHASES`; empty when it timed nothing.

    A handle is untrusted for this purpose only in the sense that a stand-in or a fake may not have the attribute or may hold nonsense:
    anything that is not a whole non-negative number is dropped, so a garbled value can only make a phase go missing.
    """
    raw = getattr(handle, "phase_ms", None)
    if not isinstance(raw, Mapping):
        return {}
    kept: dict[str, int] = {}
    for name in SEAM_PHASES:
        value = raw.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_MS:
            kept[name] = value
    return kept
