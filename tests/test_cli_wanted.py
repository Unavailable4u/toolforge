"""`toolforge wanted` (P30): read-only, honest when empty or switched off, and the build command it prints is shell-quoted."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from toolforge.cli import main
from toolforge.config import Settings
from toolforge.registry import Registry
from toolforge.services.demand import DemandRecorder


def _seed(home: Path, searches: list[str]) -> None:
    with Registry(home) as registry:
        recorder = DemandRecorder(registry.db, Settings(home=home))
        for query in searches:
            assert recorder.record(query, [])


def test_wanted_on_an_empty_home(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["wanted", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc == {"wanted": [], "count": 0, "min_count": 1, "retention_days": 90, "max_rows": 2000}
    assert main(["wanted"]) == 0
    assert "no unmet searches" in capsys.readouterr().out


def test_wanted_lists_needs_most_asked_first(tmp_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _seed(tmp_home, ["convert heic to png", "parse ics", "png to heic, convert", "it's $(id) time"])
    assert main(["wanted", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["wanted"]
    assert [(r["query"], r["count"]) for r in rows][0] == ("convert heic to png", 2)
    assert {r["best_confidence"] for r in rows} == {"none"}
    hostile = next(r for r in rows if r["query"] == "it's $(id) time")
    assert shlex.split(hostile["build_command"]) == ["toolforge", "build", "it's $(id) time"]

    assert main(["wanted", "--min-count", "2"]) == 0
    text = capsys.readouterr().out
    assert "2x  convert heic to png" in text and "parse ics" not in text
    assert "build it: toolforge build 'convert heic to png'" in text


def test_wanted_when_switched_off(
    tmp_home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(tmp_home, ["convert heic to png"])
    monkeypatch.setenv("TOOLFORGE_DEMAND_RETENTION_DAYS", "0")
    assert main(["wanted"]) == 0
    assert "demand signals are off" in capsys.readouterr().out
    assert main(["wanted", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["wanted"] == []


@pytest.mark.parametrize("bad", ["0", "-1", "many"])
def test_wanted_refuses_a_bad_min_count(tmp_home: Path, bad: str) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["wanted", "--min-count", bad])
    assert caught.value.code == 2
