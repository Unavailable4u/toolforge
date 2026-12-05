"""Run `dashboard/static/viz.js` in Node for the P33 tests, with a very small stand-in for the DOM.

The stand-in records what the script builds: tags, attributes, class names, text set through `textContent` and children. It has no way
to parse markup at all, so a string that reached it can only be text. The real browser is covered by `tests/browser/`. A test that needs
this is skipped when Node is not installed.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

VIZ = Path(str(resources.files("toolforge.dashboard") / "static" / "viz.js"))
NODE = shutil.which("node")

HARNESS = r"""
class El {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.children = []; this.words = null; this.className = ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  appendChild(c) { this.children.push(c); return c; }
  set textContent(v) { this.words = String(v); this.children = []; }
  toJSON() { return { tag: this.tag, attrs: this.attrs, cls: this.attrs.class || this.className, text: this.words, children: this.children }; }
}
global.document = { createElement: (t) => new El(t), createElementNS: (_, t) => new El(t) };
const Viz = require(process.argv[1]);
const calls = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = calls.map(([name, args]) => (name === 'constant' ? Viz[args[0]] : Viz[name](...args)));
process.stdout.write(JSON.stringify(out.map((v) => (v === undefined ? null : v))));
"""


def viz(*calls: tuple[str, list[Any]]) -> list[Any]:
    """Call functions of `viz.js`: `viz(("wilson", [1, 5]))` returns `[[low, high]]`. `("constant", ["PLOT"])` reads a value."""
    if NODE is None:
        pytest.skip("Node is not installed")
    done = subprocess.run(  # noqa: S603 (the developer's own node, a fixed script and the repository's own file)
        [NODE, "-e", HARNESS, str(VIZ)],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def walk(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node["children"]:
        yield from walk(child)


def tags(node: dict[str, Any], tag: str) -> list[dict[str, Any]]:
    return [n for n in walk(node) if n["tag"] == tag]


def words(node: dict[str, Any]) -> str:
    return " | ".join(n["text"] for n in walk(node) if n["text"])
