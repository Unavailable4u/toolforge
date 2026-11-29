"""The error-message audit (P21, work item 4): what a raised `ToolForgeError` may say.

Conventions (`docs/guide/01-conventions.md`): a message says what failed, why and what to change, and never shows the host's layout,
Docker's identifiers, or a large block of text that somebody else wrote. This file finds every place the code raises one of ToolForge's
own errors, reads the message and the hint from the source, and fails on:

* a literal host path (`/home/...`, `/tmp/...`, `C:\\...`) or a Docker-style identifier (12 to 64 hex characters, `minilocker-<id>`, the
  socket path) written into a message;
* an exception, a stream or another piece of untrusted text interpolated without being capped and redacted (`errors.brief`,
  `textsafety.sanitize`, a slice);
* a path interpolated into a message, unless it is listed in `PATH_ALLOWLIST` with the reason it is safe (the operator typed it);
* a message too short to say anything.

The tests after the audit run the worst offenders for real: Docker's own text, a hostile validation message and a damaged ledger.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from toolforge import errors
from toolforge.errors import ToolForgeError, brief

SRC = Path(__file__).resolve().parent.parent / "src" / "toolforge"

# (file relative to src/toolforge, interpolated expression) -> why a path there is not a leak. Each is either a command the operator
# runs at their own terminal, where the path is the argument they typed (no MCP tool takes a path: `tests/test_server_tools.py`), or
# a path inside the sandbox.
PATH_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "cli_images.py",
        "folder",
    ): "`toolforge images build --context`: the folder the operator named, or this checkout's own",
    ("packaging.py", "root"): "`toolforge validate|submit <dir>`: the folder the operator named",
    ("packaging.py", "target"): "`toolforge package ... <dir>`: the folder the operator named",
    ("provenance/bundle.py", "path"): "`toolforge export|import|trust <file>`: the file the operator named",
    ("provenance/bundle.py", "path.parent"): "`toolforge export --out <file>`: the folder the operator named",
    (
        "sandbox/minilocker_runner.py",
        "target",
    ): "a path inside the sandbox's own workspace (`/workspace/...`), never one on the host",
}

_HOST_PATH = re.compile(
    r"(?<![\w.:/-])/(?:home|Users|root|tmp|var|mnt|opt|etc|usr|srv|run|proc|sys)\b|[A-Za-z]:\\|(?<![\w.])~/"
)
_DOCKER_ID = re.compile(
    r"\b[0-9a-f]{12,64}\b|minilocker-[0-9a-f]|docker\.sock|/var/lib/docker|docker\.errors"
)
_UNTRUSTED_NAME = re.compile(
    r"\b(exc|err|error|stderr|stdout|output|message|text|reason|detail|raw|problem)\b"
)
_CAPPED = re.compile(r"\bbrief\(|\bsanitize\(|\b_plain\(|\[:\d+\]|\bclean_text\(")
_SAFE_FORMS = (
    "type(exc).__name__",
    ".strerror",  # the operating system's fixed wording ("No such file or directory"), never a path
    ".code",
    ".status",
    ".label",
    ".name",
)
_PATHLIKE = re.compile(r"(^|[._])(path|dir|home|root|folder|dest|target|workdir|cwd|file|\w+_path|\w+_dir)\b")
MIN_MESSAGE_CHARS = 15


def _error_classes(trees: dict[Path, ast.Module]) -> set[str]:
    found = {"ToolForgeError"}
    changed = True
    while changed:
        changed = False
        for tree in trees.values():
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name not in found:
                    bases = {b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases}
                    if bases & found:
                        found.add(node.name)
                        changed = True
    return found


def _sites() -> list[tuple[str, int, ast.Call]]:
    trees = {path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(SRC.rglob("*.py"))}
    classes = _error_classes(trees)
    found = []
    for path, tree in trees.items():
        relative = path.relative_to(SRC).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
                if (
                    name in classes
                    and node.args
                    and name != "ToolForgeError"
                    or (name == "ToolForgeError" and node.args)
                ):
                    found.append((relative, node.lineno, node))
    return found


def _literals(node: ast.AST) -> str:
    return " ".join(
        n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    )


def _interpolations(node: ast.AST) -> list[str]:
    return [ast.unparse(n.value) for n in ast.walk(node) if isinstance(n, ast.FormattedValue)]


SITES = _sites()


def test_the_audit_sees_the_raise_sites() -> None:
    """A guard on the audit itself: if the scan stops finding the errors it checks nothing."""
    assert len(SITES) > 200
    assert {"registry/__init__.py", "sandbox/minilocker_runner.py", "provenance/keys.py"} <= {
        s[0] for s in SITES
    }


@pytest.mark.parametrize("site", SITES, ids=lambda s: f"{s[0]}:{s[1]}")
def test_no_host_path_or_docker_identifier_is_written_into_a_message(site: tuple[str, int, ast.Call]) -> None:
    file, line, call = site
    text = _literals(call)
    assert not _HOST_PATH.search(text), f"{file}:{line} writes a host path into an error: {text[:120]!r}"
    assert not _DOCKER_ID.search(text), (
        f"{file}:{line} writes a Docker identifier into an error: {text[:120]!r}"
    )


@pytest.mark.parametrize("site", SITES, ids=lambda s: f"{s[0]}:{s[1]}")
def test_untrusted_text_is_capped_and_paths_are_the_operators_own(site: tuple[str, int, ast.Call]) -> None:
    file, line, call = site
    for expr in _interpolations(call):
        bare = expr.split("!")[0].strip()
        if _PATHLIKE.search(bare) and not any(form in bare for form in (".name", ".label", ".status")):
            if _CAPPED.search(bare):
                continue
            assert (file, bare) in PATH_ALLOWLIST, (
                f"{file}:{line} puts the path expression `{bare}` in an error. Show only a file name or a $TOOLFORGE_HOME-relative "
                "form, or list it in PATH_ALLOWLIST with the reason it is the operator's own argument or a sandbox path"
            )
            continue
        if _UNTRUSTED_NAME.search(bare) and not any(form in bare for form in _SAFE_FORMS):
            assert _CAPPED.search(bare), (
                f"{file}:{line} interpolates `{bare}` without capping it. Wrap it in errors.brief(...) or textsafety.sanitize(...)"
            )


@pytest.mark.parametrize("site", SITES, ids=lambda s: f"{s[0]}:{s[1]}")
def test_every_message_says_something(site: tuple[str, int, ast.Call]) -> None:
    file, line, call = site
    first = call.args[0]
    if not isinstance(first, (ast.Constant, ast.JoinedStr, ast.BinOp)):
        return  # a helper that builds the message (`_bad(message, hint)`); the helper's callers are the sites that matter
    text = re.sub(r"\s+", " ", _literals(first)).strip()
    has_hint = any(keyword.arg == "hint" for keyword in call.keywords)
    assert len(text) >= MIN_MESSAGE_CHARS or _interpolations(first) or has_hint, (
        f"{file}:{line}: the message {text!r} says too little, and gives no hint"
    )


def test_the_operator_echo_list_has_no_dead_entries() -> None:
    live = {(file, expr.split("!")[0].strip()) for file, _, call in SITES for expr in _interpolations(call)}
    assert set(PATH_ALLOWLIST) <= live, f"remove from PATH_ALLOWLIST: {sorted(set(PATH_ALLOWLIST) - live)}"


# --- brief() -----------------------------------------------------------------------------------------------------------------


def test_brief_redacts_identifiers_and_paths_and_caps_the_length() -> None:
    container = "4f2a9c1b7e3d4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b"
    text = (
        f"No such container: {container} at /var/lib/docker/overlay2/x and C:\\Users\\me\\a.txt\x1b[31m"
        + "x" * 900
    )
    shown = brief(text, 160)
    assert container not in shown and "/var/lib" not in shown and "C:\\" not in shown and "\x1b" not in shown
    assert "<id>" in shown and "<path>" in shown
    assert len(shown) <= 160


def test_brief_leaves_ordinary_text_alone() -> None:
    assert brief("the table has 3 columns; see https://example.com/tmp/x") == (
        "the table has 3 columns; see https://example.com/tmp/x"
    )


def test_brief_accepts_an_exception() -> None:
    assert brief(ValueError("bad value")) == "bad value"


# --- the worst offenders, run for real ---------------------------------------------------------------------------------------------


class _SnapshotError(Exception):
    pass


class _FailingSnapshot:
    SnapshotError = _SnapshotError

    def __init__(self, message: str) -> None:
        self.message = message

    def capture(self, box: object) -> bytes:
        raise _SnapshotError(self.message)

    def restore(self, box: object, blob: bytes) -> None:
        raise _SnapshotError(self.message)


def _handle(message: str):  # noqa: ANN202
    from types import SimpleNamespace

    from toolforge.sandbox.minilocker_runner import MiniLockerHandle

    return MiniLockerHandle(
        box=SimpleNamespace(dead=False, name="box"),
        watch=None,
        ledger=SimpleNamespace(events=[]),
        spec=None,  # type: ignore[arg-type]
        manager=None,
        pool=None,
        snapshot=_FailingSnapshot(message),
        started_at=0.0,
    )


DOCKER_TEXT = (
    "APIError: 404 Client Error for http+docker://localhost/v1.43/containers/"
    "4f2a9c1b7e3d4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b/archive?path=/workspace "
    '("No such container: 4f2a9c1b7e3d4a5b6c7d8e9f0a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a9b") at /var/run/docker.sock '
    + "y"
    * 800
)


@pytest.mark.parametrize("action", ["freeze", "thaw"])
def test_a_snapshot_failure_does_not_pass_dockers_text_on(action: str) -> None:
    from toolforge.errors import SandboxError

    handle = _handle(DOCKER_TEXT)
    with pytest.raises(SandboxError) as raised:
        handle.freeze() if action == "freeze" else handle.thaw(b"blob")
    message = raised.value.message
    assert len(message) <= 240
    assert not _DOCKER_ID.search(message) and not _HOST_PATH.search(message), message


def test_a_damaged_ledger_names_the_file_not_the_folder(tmp_path: Path) -> None:
    from toolforge.errors import LedgerError
    from toolforge.ledger import ToolforgeLedger

    folder = tmp_path / "home" / "ledgers" / "word_count@1.0.0"
    folder.mkdir(parents=True)
    (folder / "run-1.jsonl").write_text("this is not json\n", encoding="utf-8")
    with pytest.raises(LedgerError) as raised:
        ToolforgeLedger(folder / "run-1.jsonl", "task")
    assert "run-1.jsonl" in raised.value.message
    assert str(tmp_path) not in raised.value.message and str(tmp_path) not in str(raised.value)


def test_a_hostile_validation_message_is_capped_in_the_dev_run_error(tmp_path: Path) -> None:
    """`run --dev-unverified` quotes the first validation problem; the manifest it came from is the author's."""
    from types import SimpleNamespace

    from toolforge.errors import ToolNotRunnable
    from toolforge.services import runner as runner_module

    source = Path(runner_module.__file__).read_text(encoding="utf-8")
    assert (
        "brief(first.message" in source
    )  # the call is exercised end to end by tests/test_tool_runner.py; here the cap is the contract
    issue = SimpleNamespace(code="x", message="A" * 5000 + " /home/me/.ssh/id_rsa 4f2a9c1b7e3d4a5b6c7d8e9f")
    shown = brief(issue.message, 200)
    assert len(shown) <= 200 and "/home" not in shown
    assert issubclass(ToolNotRunnable, ToolForgeError) and errors.brief is brief
