"""Resource hygiene for the Docker and attack suites (P21, work item 6): what a test run may not leave behind.

`snapshot` lists the ToolForge-made containers, networks and temporary directories that exist right now; `leftovers` is what is there now
that was not there at the start. `conftest.py` takes a snapshot when a session that selected Docker or attack tests begins and fails the
session at the end if anything new remains. The lookups are by the labels MiniLocker puts on what it creates (`minilocker=sandbox`,
`minilocker=proxy`, `minilocker=net`), so containers and networks that belong to somebody else are never counted.
"""

from __future__ import annotations

import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONTAINER_LABELS = ("minilocker=sandbox", "minilocker=proxy")
NETWORK_LABELS = ("minilocker=net",)
TEMP_PREFIXES = (
    "toolforge-attack-",
)  # `toolforge.attacks.runner` makes these (scratch, canary and the run home)


@dataclass(frozen=True)
class Snapshot:
    containers: frozenset[str] = frozenset()
    networks: frozenset[str] = frozenset()
    temp_dirs: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.containers or self.networks or self.temp_dirs)


@dataclass
class Leftovers:
    found: Snapshot
    notes: list[str] = field(default_factory=list)

    def describe(self) -> str:
        lines = []
        if self.found.containers:
            lines.append(
                "containers: "
                + ", ".join(sorted(self.found.containers))
                + "  (docker rm -f them, or `toolforge doctor --clean`)"
            )
        if self.found.networks:
            lines.append("networks: " + ", ".join(sorted(self.found.networks)) + "  (docker network rm them)")
        if self.found.temp_dirs:
            lines.append("temporary directories: " + ", ".join(sorted(self.found.temp_dirs)))
        return "\n".join(lines + self.notes)


def snapshot(client: Any, tmp_root: Path | None = None, *, labels: Iterable[str] | None = None) -> Snapshot:
    """Everything ToolForge's runs create that is present now. `client` is a Docker client (or a fake with the same two lists)."""
    containers: set[str] = set()
    for label in CONTAINER_LABELS:
        for container in client.containers.list(all=True, filters={"label": label}):
            containers.add(str(container.name))
    networks: set[str] = set()
    for label in NETWORK_LABELS:
        for network in client.networks.list(filters={"label": label}):
            networks.add(str(network.name))
    root = tmp_root if tmp_root is not None else Path(tempfile.gettempdir())
    temp = (
        {p.name for p in root.iterdir() if p.is_dir() and p.name.startswith(TEMP_PREFIXES)}
        if root.is_dir()
        else set()
    )
    return Snapshot(frozenset(containers), frozenset(networks), frozenset(temp))


def leftovers(before: Snapshot, after: Snapshot) -> Leftovers | None:
    """What is in `after` and was not in `before`; `None` when the run left nothing."""
    extra = Snapshot(
        after.containers - before.containers,
        after.networks - before.networks,
        after.temp_dirs - before.temp_dirs,
    )
    return Leftovers(extra) if extra else None


def finish_session(session: Any, client: Any, before: Snapshot, tmp_root: Path | None = None) -> bool:
    """End of a session that ran Docker or attack tests: report what it left behind and fail the session. True when it was clean."""
    try:
        left = leftovers(before, snapshot(client, tmp_root))
    finally:
        client.close()
    if left is None:
        return True
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_sep("=", "RESOURCE HYGIENE: this run left things behind", red=True)
        reporter.write_line(left.describe())
    session.exitstatus = 1  # pytest.ExitCode.TESTS_FAILED
    return False
