"""Runs the real harness on the host, for `--dry-run` only.

**This is not a sandbox and gives no isolation.** It exists so that the corpus can be validated with neither Docker nor a model, and it
must only ever run the corpus checked into this repository: code of the same standing as `bench` itself. `validate` is its only user
inside `bench`, the command line has no option that points the dry run at other packages, and a measured run never uses it: that goes
through the real sandbox. See docs/guide/DEVIATIONS.md (P28).
"""

from __future__ import annotations

import gzip
import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from types import TracebackType
from typing import Self

from toolforge.errors import SandboxError, SandboxUnavailable
from toolforge.sandbox.base import AuditSummary, RunOutput, SandboxSpec, normalize_path

_WORKSPACE = "/workspace/"


class CorpusHandle:
    def __init__(self, spec: SandboxSpec) -> None:
        self.spec = spec
        self._directory = tempfile.TemporaryDirectory(prefix="tf-challenger-corpus-")
        self.root = Path(self._directory.name)

    def _real(self, path: str) -> Path:
        normal = normalize_path(path)
        if not normal.startswith(_WORKSPACE):
            raise SandboxError("the dry run only writes inside its own workspace")
        return self.root / normal[len(_WORKSPACE) :]

    def put(self, path: str, data: bytes) -> None:
        target = self._real(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def thaw(self, blob: bytes) -> None:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                source = archive.extractfile(member) if member.isreg() else None
                if source is None:
                    raise SandboxError("the package archive holds something that is not a plain file")
                self.put(_WORKSPACE + member.name.removeprefix("./"), source.read())

    def run(self, argv: list[str], timeout_s: int, max_out: int) -> RunOutput:
        if argv[:2] != ["python", _WORKSPACE + ".tf/harness.py"]:
            raise SandboxError("the dry run only runs the harness")
        try:
            done = subprocess.run(  # noqa: S603 (runs the harness from this corpus with this interpreter, no shell)
                [sys.executable, str(self._real(argv[1])), *argv[2:]],
                capture_output=True,
                timeout=timeout_s,
                env={"PATH": os.environ.get("PATH", "")},  # no key or token of the operator reaches it
                cwd=self.root,
                check=False,
            )
        except subprocess.TimeoutExpired as expired:
            return RunOutput(-9, (expired.stdout or b"")[:max_out], expired.stderr or b"", True, False)
        return RunOutput(
            done.returncode, done.stdout[:max_out], done.stderr, False, len(done.stdout) > max_out
        )

    def freeze(self) -> bytes:
        buffer = io.BytesIO()
        with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, mtime=0) as packed:
            with tarfile.open(fileobj=packed, mode="w", format=tarfile.GNU_FORMAT) as archive:
                for path in sorted(p for p in self.root.rglob("*") if p.is_file()):
                    data = path.read_bytes()
                    info = tarfile.TarInfo("./" + path.relative_to(self.root).as_posix())
                    info.size, info.mtime, info.mode = len(data), 0, 0o644
                    archive.addfile(info, io.BytesIO(data))
        return buffer.getvalue()

    def events(self) -> list[dict]:
        return []

    def close(self) -> AuditSummary:
        self._directory.cleanup()
        return AuditSummary({}, {}, [], [], None, True)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()


class CorpusRunner:
    """Opens `CorpusHandle`s. Refuses on a system the harness cannot run on, and refuses any sandbox that asks for a network."""

    def open(self, spec: SandboxSpec) -> CorpusHandle:
        if os.name != "posix":
            raise SandboxUnavailable(
                "the challenger dry run needs Linux, WSL2 or macOS",
                hint="run it inside WSL2 (docs/guide/06-wsl2-setup.md)",
            )
        if spec.network != "none":
            raise SandboxError("the dry run has no network to give")
        return CorpusHandle(spec)


__all__ = ["CorpusHandle", "CorpusRunner"]
