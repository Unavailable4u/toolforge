"""Runs inside a desktop sandbox (S05). The host copies this file and `screen_plan.py` in; neither is part of the image.

It starts a virtual display (Xvfb), a session bus, the accessibility bus and a window manager, then runs the rendered steps of one
screen plan against the program's accessibility tree, and prints one line `<nonce> <json>`. No pixel is read and no pointer is
moved: a control is found by its role and name among the **showing** controls of the launched program, and exactly one must match.

Usage inside the sandbox: `python3 screen_driver.py <nonce>` with `request.json` beside this file.

The programs write to /dev/null, so they cannot put lines on this process's output; the host still treats the line as untrusted
(`sandbox/screen_adapter.py`). Standard library at module level; `gi` is imported when the desktop starts, so the host's tests can
import this file without it. Proven by `tests/test_screen_adapter.py` (the pure parts) and `tests/docker/test_screen_plans.py`.
"""

from __future__ import annotations

import ctypes
import json
import os
import select
import signal
import subprocess
import sys
import time
import warnings
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import screen_plan  # copied beside this file inside the sandbox
except ImportError:  # imported by the host's tests
    from toolforge.adapters import screen_plan

DISPLAY = ":99"
OPENBOX_CONFIG = "/etc/toolforge-desktop/openbox.xml"
AT_SPI_LAUNCHER = "/usr/libexec/at-spi-bus-launcher"
START_WAIT_S = 10.0  # one attempt; starting normally takes one or two seconds
START_ATTEMPTS = 2
STOP_WAIT_S = 3.0
POLL_S = 0.05
KEY_PAUSE_S = 0.02
# A GTK button that was activated by a key ignores the same key for about a quarter of a second, so a calculator would read "100" as
# "10". The same character or key is therefore never sent again sooner than this.
REPEAT_GAP_S = 0.35
MAX_CHILDREN = 500
CLICK_ACTIONS = ("click", "press", "activate", "toggle")
# Newer accessibility libraries renamed this role; plans use the long form.
ROLE_ALIASES = {"button": "push button"}
_PR_SET_CHILD_SUBREAPER = 36


def role_of(name: str) -> str:
    return ROLE_ALIASES.get(name, name)


def descendants(root: int, parents: dict[int, int]) -> list[int]:
    """Every process under `root`, from a `{pid: parent pid}` table."""
    found: list[int] = []
    frontier = {root}
    while frontier:
        frontier = {pid for pid, parent in parents.items() if parent in frontier and pid not in found}
        found.extend(sorted(frontier))
    return found


def _process_table() -> dict[int, int]:
    table: dict[int, int] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            table[int(entry.name)] = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    return table


class Desktop:
    """The virtual display and the buses. `stop` kills every process this one started, directly or not."""

    def __init__(self, workdir: Path) -> None:
        self.workdir = workdir
        self.env = dict(os.environ)

    def _spawn(self, command: tuple[str, ...], **kwargs: Any) -> subprocess.Popen:
        kwargs.setdefault("stdout", subprocess.DEVNULL)
        return subprocess.Popen(  # noqa: S603 (fixed command lines from this file and screen_plan.PROGRAMS, no shell)
            list(command), env=self.env, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
        )

    def _wait_for(self, ready: Callable[[], bool], what: str, deadline: float) -> None:
        while not ready():
            if time.monotonic() > deadline:
                raise screen_plan.PlanFailure("desktop", f"{what} did not start in time")
            time.sleep(POLL_S)

    def _spawn_ready(self, command: Callable[[int], tuple[str, ...]], what: str, deadline: float) -> None:
        """Start a server that writes a line to a file descriptor once it accepts connections, and wait for that line.

        Waiting for its socket file is not enough: the file appears before the server listens, and a program started in that gap
        exits with "cannot open display".
        """
        read_end, write_end = os.pipe()
        try:
            try:
                self._spawn(command(write_end), pass_fds=(write_end,))
            finally:
                os.close(write_end)
            line = b""
            while b"\n" not in line:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([read_end], [], [], left)[0]:
                    raise screen_plan.PlanFailure("desktop", f"{what} did not start in time")
                chunk = os.read(read_end, 256)
                if not chunk:
                    raise screen_plan.PlanFailure("desktop", f"{what} stopped while starting")
                line += chunk
        finally:
            os.close(read_end)

    def start(self) -> None:
        # Orphans are re-parented to this process, so `stop` can find them all.
        ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
        runtime = self.workdir / "run"
        runtime.mkdir(mode=0o700, exist_ok=True)
        bus = runtime / "bus"
        managing = runtime / "window-manager-ready"
        for left_over in (bus, managing):  # from an attempt that was stopped
            left_over.unlink(missing_ok=True)
        self.env.update(
            DISPLAY=DISPLAY,
            XDG_RUNTIME_DIR=str(runtime),
            DBUS_SESSION_BUS_ADDRESS=f"unix:path={bus}",
            GDK_BACKEND="x11",
            NO_AT_BRIDGE="0",
            GSETTINGS_BACKEND="memory",
            LANG="C.UTF-8",
            LC_ALL="C.UTF-8",
        )
        deadline = time.monotonic() + START_WAIT_S
        screen = ("-screen", "0", "1024x768x24", "-nolisten", "tcp")
        self._spawn_ready(
            lambda fd: ("/usr/bin/Xvfb", DISPLAY, *screen, "-displayfd", str(fd)),
            "the virtual display",
            deadline,
        )
        session = ("--session", "--nofork", "--nopidfile", f"--address=unix:path={bus}")
        self._spawn_ready(
            lambda fd: ("/usr/bin/dbus-daemon", *session, f"--print-address={fd}"),
            "the session bus",
            deadline,
        )
        os.environ.update(self.env)  # before gi reads it
        self._spawn((AT_SPI_LAUNCHER, "--launch-immediately"))
        self._wait_for(_accessibility_bus_ready, "the accessibility bus", deadline)
        # The program starts only once the window manager runs, so its window is placed and given the focus like any other.
        startup = f"/usr/bin/touch {managing}"
        self._spawn(
            ("/usr/bin/openbox", "--sm-disable", "--config-file", OPENBOX_CONFIG, "--startup", startup)
        )
        self._wait_for(managing.exists, "the window manager", deadline)

    def launch(self, program: str) -> subprocess.Popen:
        return self._spawn(screen_plan.PROGRAMS[program].command)

    def stop(self) -> None:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in descendants(os.getpid(), _process_table()):
                try:
                    os.kill(pid, sig)
                except OSError:
                    continue
            deadline = time.monotonic() + STOP_WAIT_S
            while time.monotonic() < deadline:
                try:
                    if os.waitpid(-1, os.WNOHANG)[0] == 0:
                        time.sleep(POLL_S)
                except ChildProcessError:
                    return


def _accessibility_bus_ready() -> bool:
    from gi.repository import Gio, GLib

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "NameHasOwner",
            GLib.Variant("(s)", ("org.a11y.Bus",)),
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
    except GLib.Error:
        return False
    return bool(reply.unpack()[0])


class AccessibleScreen:
    """The `Screen` of `screen_plan.run_steps`, on a real program through AT-SPI."""

    def __init__(self, desktop: Desktop, deadline_s: float) -> None:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi, GLib

        self.atspi, self.glib = Atspi, GLib
        Atspi.init()
        Atspi.set_timeout(2000, 5000)  # a program that stops answering fails the call instead of hanging it
        self.desktop = desktop
        self.deadline = time.monotonic() + deadline_s
        self.process: subprocess.Popen | None = None
        self._sent: dict[int | str, float] = {}  # when each character or key was last sent

    # -- the tree ---------------------------------------------------------------------------------------------------------

    def _check(self) -> None:
        if time.monotonic() > self.deadline:
            raise screen_plan.PlanFailure("timeout", "the plan ran out of time")
        if self.process is not None and self.process.poll() is not None:
            raise screen_plan.PlanFailure("program", "the program stopped")

    def _pump(self) -> None:
        context = self.glib.MainContext.default()
        for _ in range(200):
            if not context.iteration(False):
                break

    def _app(self) -> Any:
        if self.process is None:
            return None
        self._pump()
        root = self.atspi.get_desktop(0)
        root.clear_cache()
        for index in range(root.get_child_count()):
            app = root.get_child_at_index(index)
            try:
                if app is not None and app.get_process_id() == self.process.pid:
                    app.clear_cache()
                    return app
            except self.glib.Error:
                continue
        return None

    def _walk(self, app: Any) -> Iterator[tuple[int, Any]]:
        """`(depth, node)` for the program's tree, depth first, within the node and depth limits."""
        stack: list[tuple[int, Any]] = [(0, app)]
        seen = 0
        while stack and seen < screen_plan.LIMITS["tree_nodes"]:
            depth, node = stack.pop()
            seen += 1
            yield depth, node
            if depth >= screen_plan.LIMITS["tree_depth"]:
                continue
            try:
                count = min(node.get_child_count(), MAX_CHILDREN)
                children = [node.get_child_at_index(i) for i in range(count)]
            except self.glib.Error:
                continue
            stack.extend((depth + 1, child) for child in reversed(children) if child is not None)

    def _has(self, node: Any, state: str) -> bool:
        return bool(node.get_state_set().contains(getattr(self.atspi.StateType, state)))

    def _matches(self, role: str, name: str) -> list[Any]:
        app = self._app()
        if app is None:
            return []
        found = []
        for _, node in self._walk(app):
            try:
                if (
                    role_of(node.get_role_name()) == role
                    and (node.get_name() or "").strip() == name
                    and self._has(node, "SHOWING")
                ):
                    found.append(node)
            except self.glib.Error:
                continue
        return found

    def _find(self, params: dict[str, Any]) -> Any:
        role, name = params["role"], params["name"]
        until = time.monotonic() + screen_plan.LIMITS["control_wait_ms"] / 1000
        while True:
            self._check()
            found = self._matches(role, name)
            if len(found) == 1:
                return found[0]
            if time.monotonic() > until:
                what = "no showing control is" if not found else "more than one showing control is"
                raise screen_plan.PlanFailure("screen", f"{what} a {role} named {name!r}")
            time.sleep(POLL_S)

    def _text_of(self, node: Any, limit: int) -> str:
        try:
            if "Text" in node.get_interfaces():
                length = min(self.atspi.Text.get_character_count(node), limit)
                return str(self.atspi.Text.get_text(node, 0, length))
        except self.glib.Error:
            return ""
        return ""

    def _settle(self) -> None:
        time.sleep(screen_plan.LIMITS["settle_ms"] / 1000)
        self._pump()

    # -- actions ------------------------------------------------------------------------------------------------------------

    def call(self, action: str, params: dict[str, Any]) -> dict[str, Any]:
        """One step's action. A failure is a reply, not an exception, so that `run_steps` can say which step it was."""
        try:
            self._check()
            handler = getattr(self, f"_do_{action}", None)
            if handler is None:
                return {"ok": False, "error": f"unknown action {action[:20]!r}"}
            try:
                reply = handler(params)
            except self.glib.Error:
                self._check()
                return {"ok": False, "error": "the program did not answer"}
        except screen_plan.PlanFailure as failure:
            return {"ok": False, "kind": failure.kind, "error": failure.message}
        return {"ok": True, **(reply or {})}

    def _do_launch(self, params: dict[str, Any]) -> None:
        try:
            self.process = self.desktop.launch(params["program"])
        except OSError:
            raise screen_plan.PlanFailure("desktop", "the program is not in this image") from None

    def _do_wait_window(self, params: dict[str, Any]) -> None:
        until = time.monotonic() + screen_plan.LIMITS["window_wait_ms"] / 1000
        while True:
            self._check()
            app = self._app()
            for index in range(app.get_child_count() if app is not None else 0):
                window = app.get_child_at_index(index)
                if (
                    window is not None
                    and params["title"] in (window.get_name() or "")
                    and self._has(window, "SHOWING")
                ):
                    self._settle()
                    return
            if time.monotonic() > until:
                raise screen_plan.PlanFailure("screen", f"no window titled {params['title']!r} appeared")
            time.sleep(POLL_S)

    def _do_tree(self, params: dict[str, Any]) -> dict[str, Any]:
        app = self._app()
        lines: list[str] = []
        size = 0
        for depth, node in self._walk(app) if app is not None else ():
            try:
                if depth == 0 or not self._has(node, "SHOWING"):
                    continue
                role = role_of(node.get_role_name())
                if role == "password text":
                    continue
                line = screen_plan.tree_line(
                    depth - 1, role, (node.get_name() or "").strip(), self._text_of(node, 200)
                )
            except self.glib.Error:
                continue
            lines.append(line)
            size += len(line) + 1
            if size >= params["max_chars"]:
                break
        return {"text": "\n".join(lines)[: params["max_chars"]]}

    def _do_click(self, params: dict[str, Any]) -> None:
        node = self._find(params)
        if not self._has(node, "SENSITIVE"):
            raise screen_plan.PlanFailure("screen", "that control is switched off")
        action = self.atspi.Action
        read_name = getattr(action, "get_name", None) or action.get_action_name
        count = action.get_n_actions(node) if "Action" in node.get_interfaces() else 0
        for index in range(count):
            # The older spelling is deprecated and the newer one is not everywhere.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                found = read_name(node, index)
            if found in CLICK_ACTIONS:
                if not action.do_action(node, index):
                    raise screen_plan.PlanFailure("screen", "the control refused the click")
                self._settle()
                return
        raise screen_plan.PlanFailure("screen", "that control cannot be clicked")

    def _do_focus(self, params: dict[str, Any]) -> Any:
        node = self._find(params)
        if "Component" not in node.get_interfaces() or not self.atspi.Component.grab_focus(node):
            raise screen_plan.PlanFailure("screen", "that control cannot take the focus")
        self._settle()
        node.clear_cache()
        if not self._has(node, "FOCUSED"):
            # Keys go to whatever has the focus, so nothing is typed unless it is the named control.
            raise screen_plan.PlanFailure("screen", "that control did not get the focus")
        return None

    def _press(self, keysym: int, string: str | None, kind: Any) -> None:
        which = string if string is not None else keysym
        wait = self._sent.get(which, 0.0) + REPEAT_GAP_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._sent[which] = time.monotonic()
        if not self.atspi.generate_keyboard_event(keysym, string, kind):
            raise screen_plan.PlanFailure("screen", "a key could not be sent")
        time.sleep(KEY_PAUSE_S)

    def _do_type(self, params: dict[str, Any]) -> None:
        self._do_focus(params)
        for char in params.get("text", ""):
            self._check()
            self._press(0, char, self.atspi.KeySynthType.STRING)
        if "key" in params:
            self._settle()
            self._press(screen_plan.KEYS[params["key"]], None, self.atspi.KeySynthType.SYM)
        self._settle()

    def _do_text(self, params: dict[str, Any]) -> dict[str, Any]:
        node = self._find(params)
        text = self._text_of(node, screen_plan.LIMITS["text_chars"])
        return {"text": text or (node.get_name() or "")}

    def _do_close(self, params: dict[str, Any]) -> None:
        process, self.process = self.process, None
        if process is not None:
            process.terminate()
            try:
                process.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                process.kill()


def start_desktop(desktop: Desktop) -> None:
    """Start the display, the buses and the window manager, trying once more if one of them did not come up.

    Rarely one of them hangs while starting. No program of the plan has run yet, so starting over changes nothing the plan can see.
    """
    for attempt in range(1, START_ATTEMPTS + 1):
        try:
            desktop.start()
            return
        except screen_plan.PlanFailure:
            if attempt == START_ATTEMPTS:
                raise
            desktop.stop()


def run_request(request: dict[str, Any], workdir: Path) -> dict[str, Any]:
    """Start the desktop, run the plan, stop everything. The answer is always a small JSON object, never an exception."""
    desktop = Desktop(workdir)
    try:
        try:
            start_desktop(desktop)
            screen = AccessibleScreen(desktop, float(request["deadline_s"]))
        except screen_plan.PlanFailure:
            raise
        except Exception as exc:  # noqa: BLE001 (sandbox boundary: any start failure is one typed answer)
            raise screen_plan.PlanFailure(
                "desktop", f"the desktop could not start ({type(exc).__name__})"
            ) from None
        result = screen_plan.run_steps(request["steps"], screen, cleaner=screen_plan.clip)
        return {"ok": True, "fields": result.fields, "steps_run": result.steps_run}
    except screen_plan.PlanFailure as failure:
        return {"ok": False, "kind": failure.kind, "message": failure.message[:300]}
    except Exception as exc:  # noqa: BLE001 (sandbox boundary: only the type is reported)
        return {"ok": False, "kind": "screen", "message": f"the driver failed ({type(exc).__name__})"}
    finally:
        desktop.stop()


def main() -> None:
    nonce = sys.argv[1]
    here = Path(__file__).resolve().parent
    request = json.loads((here / "request.json").read_text(encoding="utf-8"))
    answer = run_request(request, here)
    sys.stdout.write(f"\n{nonce} {json.dumps(answer)}\n")
    sys.stdout.flush()
    os._exit(0)  # the accessibility library's own teardown can hang once its bus is gone


if __name__ == "__main__":
    main()
