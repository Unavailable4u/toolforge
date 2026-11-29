"""The hygiene check itself (P21, work item 6), with a fake Docker client: it counts only what ToolForge's runs create, only what is new,
and fails the session that left it. The real check runs at the end of every `pytest -m docker` and `pytest -m attacks` session
(`tests/conftest.py::pytest_sessionfinish`).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import hygiene


class FakeList:
    def __init__(self, by_label: dict[str, list[str]]) -> None:
        self.by_label = by_label

    def list(self, all: bool = False, filters: dict[str, str] | None = None) -> list[Any]:  # noqa: A002
        label = (filters or {}).get("label", "")
        return [SimpleNamespace(name=n) for n in self.by_label.get(label, [])]


def client(
    containers: dict[str, list[str]] | None = None, networks: dict[str, list[str]] | None = None
) -> Any:
    return SimpleNamespace(containers=FakeList(containers or {}), networks=FakeList(networks or {}))


def test_an_empty_machine_has_an_empty_snapshot(tmp_path: Path) -> None:
    assert not hygiene.snapshot(client(), tmp_path)


def test_only_labelled_containers_and_networks_and_prefixed_directories_count(tmp_path: Path) -> None:
    (tmp_path / "toolforge-attack-canary-x").mkdir()
    (tmp_path / "somebody-elses").mkdir()
    (tmp_path / "toolforge-attack-a-file").write_text("not a directory")
    snap = hygiene.snapshot(
        client(
            {"minilocker=sandbox": ["minilocker-aaa"], "minilocker=proxy": ["minilocker-proxy-b"]},
            {"minilocker=net": ["minilocker-net-c"]},
        ),
        tmp_path,
    )
    assert snap.containers == {"minilocker-aaa", "minilocker-proxy-b"}
    assert snap.networks == {"minilocker-net-c"}
    assert snap.temp_dirs == {"toolforge-attack-canary-x"}


def test_what_was_there_before_the_run_is_not_blamed_on_it(tmp_path: Path) -> None:
    before = hygiene.snapshot(client({"minilocker=sandbox": ["old"]}), tmp_path)
    after = hygiene.snapshot(client({"minilocker=sandbox": ["old"]}), tmp_path)
    assert hygiene.leftovers(before, after) is None


def test_a_new_container_network_or_directory_is_reported_with_how_to_remove_it(tmp_path: Path) -> None:
    before = hygiene.snapshot(client(), tmp_path)
    (tmp_path / "toolforge-attack-scratch-1").mkdir()
    after = hygiene.snapshot(
        client({"minilocker=sandbox": ["minilocker-x"]}, {"minilocker=net": ["minilocker-net-y"]}), tmp_path
    )

    left = hygiene.leftovers(before, after)

    assert left is not None
    text = left.describe()
    assert "minilocker-x" in text and "minilocker-net-y" in text and "toolforge-attack-scratch-1" in text
    assert "docker rm -f" in text and "docker network rm" in text


class FakeReporter:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write_sep(self, sep: str, title: str, **kwargs: Any) -> None:
        self.lines.append(title)

    def write_line(self, line: str) -> None:
        self.lines.append(line)


def session_with(reporter: FakeReporter) -> Any:
    plugins = SimpleNamespace(get_plugin=lambda name: reporter if name == "terminalreporter" else None)
    return SimpleNamespace(exitstatus=0, config=SimpleNamespace(pluginmanager=plugins))


class ClosingClient(SimpleNamespace):
    closed = False

    def close(self) -> None:
        self.closed = True


def test_a_session_that_leaves_a_container_behind_fails_and_says_what(tmp_path: Path) -> None:
    before = hygiene.snapshot(client(), tmp_path)
    leaking = ClosingClient(
        containers=FakeList({"minilocker=sandbox": ["minilocker-leaked"]}), networks=FakeList({})
    )
    reporter = FakeReporter()
    session = session_with(reporter)

    clean = hygiene.finish_session(session, leaking, before, tmp_path)

    assert clean is False and session.exitstatus == 1 and leaking.closed
    assert any("minilocker-leaked" in line for line in reporter.lines)
    assert any("left things behind" in line for line in reporter.lines)


def test_a_clean_session_is_left_alone(tmp_path: Path) -> None:
    before = hygiene.snapshot(client(), tmp_path)
    tidy = ClosingClient(containers=FakeList({}), networks=FakeList({}))
    session = session_with(FakeReporter())

    assert hygiene.finish_session(session, tidy, before, tmp_path) is True
    assert session.exitstatus == 0 and tidy.closed


def test_the_conftest_hook_is_wired_to_the_helper() -> None:
    source = (Path(__file__).parent / "conftest.py").read_text(encoding="utf-8")
    assert "hygiene.finish_session(" in source and "def pytest_collection_finish" in source
