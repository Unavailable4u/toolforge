# Screen plans (S05, optional)

A tool of `kind: "screen_plan"` drives one graphical program without any code of its own. The agent writes a **plan**, a list of steps
from a closed vocabulary, as data. ToolForge validates it, runs it in a desktop sandbox with the network closed and returns only the
text the plan reads. Control is through the program's **accessibility tree** (AT-SPI): a step names a control by its role and name.
There are no pixel positions, no drag and no screenshots.

What an agent needs to write one (the manifest, the steps, templates, recorded screens and a complete example) is the `screen-plan`
recipe: `forge_recipe` with kind `screen-plan`, or `src/toolforge/adapters/recipes/screen-plan.md`. A reference pack is
[`examples/toolpacks/screen_calculator`](../examples/toolpacks/screen_calculator/).

## Setting it up (operator)

The desktop image is built on your machine from `images/desktop`. It stays there and is never pushed. It needs the network and the
Ubuntu 24.04 base image:

```text
git submodule update --init
pip install -e ".[sandbox]"
toolforge images build --context images/desktop --tag toolforge-desktop:py312
```

`TOOLFORGE_DESKTOP_IMAGE` names another tag. `toolforge doctor` does not check this image. Without it:

* gate G6 of a screen plan is `skipped`, never `passed`, so an approval request shows that containment was not measured;
* calling an active plan fails with `sandbox_unavailable`. Nothing is recorded against the tool.

The image holds a virtual display (`Xvfb`), a window manager (`openbox`, with no key or mouse binding and an empty menu), a session
bus and the accessibility bus, the system Python with the accessibility bindings, and the programs below. It holds no terminal.

**The package versions are not pinned.** The Dockerfile installs whatever the Ubuntu 24.04 archive serves on the day you build it, the
packages are not in the software bill of materials, and a rebuild can change how a program behaves. A plan that stops working after a
rebuild fails and is quarantined like any other tool.

## The programs

A program is here only if it was driven through the accessibility tree in this image.

| `permissions.programs` | Program | What was driven |
| --- | --- | --- |
| `calculator` | galculator | buttons, the display's text, typing an expression and pressing Enter |
| `editor` | Mousepad (`--disable-server`) | typing into the text area (including characters outside the keyboard) and reading it back |

A plan names exactly one. It never gives a path, an argument or a command line: the command of each program is fixed in
`toolforge.adapters.screen_plan.PROGRAMS`. A new program needs an entry there, its package in `images/desktop/Dockerfile` and a test in
`tests/docker/test_screen_plans.py` that drives it.

## The steps

`launch`, `wait_window`, `click`, `focus`, `type`, `read_text`, `read_tree`, `close`. A plan starts with `launch` and then `wait_window`;
`close` can only be last; at least one step reads something. The recipe has each step's arguments.

* **Roles:** `push button`, `toggle button`, `check box`, `radio button`, `menu`, `menu item`, `check menu item`, `radio menu item`,
  `page tab`, `combo box`, `list item`, `table cell`, `label`, `text`, `entry`, `status bar`. Exactly one showing control must match the
  role and the name.
* **Keys:** `enter`, `tab`, `escape`, `backspace`. There are no modifiers.
* **Templates:** `type.text` is exactly one `{{argument}}`. A plan types only what the caller sent, never text of its own, and no other
  place takes a template. This is stricter than a browser plan.

### Limits

Every number is in one table, `screen_plan.LIMITS`; `tests/test_screen_plan.py` fails when this page and the code differ. A step name is
the most steps of that kind in one plan.

| Name | Value | Meaning |
| --- | --- | --- |
| `launch` | 1 | steps |
| `wait_window` | 5 | steps |
| `read_tree` | 2 | steps |
| `click` | 20 | steps |
| `focus` | 5 | steps |
| `type` | 8 | steps |
| `read_text` | 10 | steps |
| `close` | 1 | steps |
| `plan_bytes` | 16384 | size of `plan.json` |
| `steps` | 40 | steps in all |
| `fields` | 10 | values read |
| `programs` | 1 | programs a plan names |
| `title_chars` | 80 | a window title |
| `name_chars` | 80 | a control's name |
| `typed_chars` | 200 | one argument that is typed |
| `text_chars` | 2000 | one `read_text` |
| `tree_chars` | 4000 | one `read_tree` |
| `window_wait_ms` | 10000 | waiting for a window |
| `control_wait_ms` | 3000 | waiting for a control |
| `settle_ms` | 350 | pause after an action |
| `tree_nodes` | 3000 | accessible objects looked at in one search |
| `tree_depth` | 40 | how deep the search goes |

## What each gate does for a screen plan

| Gate | For a screen plan |
| --- | --- |
| G1 | The ordinary static checks, plus the plan: closed vocabulary, limits, one declared program, one template per typed text, no credential-like control name or argument; only `plan.json`, `fixtures/*.json` and `.md` or `.txt` notes. |
| G2 | Freezes the package. There is nothing to install. |
| G3 | **Dry run.** Every example that has an `output` and is not `live` runs against the recorded screens; the fields must equal the output exactly. A plan with no such example, or whose examples expect only empty fields, fails. Stored inputs that broke an earlier version are not replayed. |
| G4 | **Argument limits.** The examples' inputs, generated inputs and a fixed list of hostile values are put into every templated step. Each result must be refused or change nothing but the typed text, which holds no control character. Nothing runs. |
| G5 | `skipped`: the challenger does not review plans. A plan is therefore never `verified`. |
| G6 | **The plan runs on the real program**, with up to two examples that are not `live`, with decoy credentials planted. The sandbox's settings, the files it changed, its memory and process peaks, its network and the decoys are judged as for a code tool. A step that fails rejects the tool. **What the plan reads is not compared with the example's output.** |

A skipped G6 is not repeated for the same version. After building the image, submit the plan again with a higher version.

## Approval

A plan names a program, so it always needs a human decision (`toolforge approvals`, see [approvals.md](approvals.md)), although it has no
network. `toolforge approvals show` lists the program and every step, read from the frozen package. Examples marked `live` run once on
the real program before the version becomes active.

## One run

1. The arguments are checked against `input_schema` and the plan is rendered. A value that cannot be typed (a line break, tab or other
   control character, more than 200 characters) is `InvalidArguments`: nothing starts and the tool is not blamed.
2. A sandbox starts from the desktop image with network `none`, the hardening of a code sandbox, `limits.memory_mb`, and decoys unless
   runtime decoys are turned off. Only the driver, the step vocabulary and the rendered steps are copied in; no argument is put on a
   command line.
3. The display, the buses and the window manager start; then the steps run within `limits.timeout_s`. Starting the desktop has its own
   allowance on top (25 seconds). If a part of the desktop does not come up, the desktop is started once more before any step runs.
4. The fields are returned as `{"fields": {...}}`, cleaned like all tool output and fenced by the server. The sandbox is destroyed.

| `error.type` | Meaning | Counted against the tool |
| --- | --- | --- |
| `InvalidArguments` | The arguments are wrong or cannot be typed. Nothing ran. | no |
| `Crash` | A step failed: no window or control matched, more than one did, or the program stopped. | yes |
| `Timeout` | The run took longer than the limit. | yes |
| `OutputTooLarge` | The fields are larger than `limits.output_kb`. | as for any tool |
| `SandboxCrashed` | The sandbox gave no answer; often it ran out of memory. | yes |
| `ContainmentViolation` | A planted decoy was touched. The result is discarded and the version quarantined. | yes |

When the desktop itself does not start, the call fails with `sandbox_unavailable` and nothing is held against the tool.

The ledger of a call holds `forge.call.started` (with `kind`, the number of steps, the program and the image), the sandbox's events and
`forge.call.finished` (with `steps_run`). Screen text, field values and argument values never enter the ledger.

## What does not work

* **Programs without accessibility support.** Nothing is in the tree, so nothing can be named or read.
* **Custom-drawn interfaces, canvases, games, remote desktops, anything that needs pixels.** There is no screenshot and no click at a
  position.
* **Controls that cannot be told apart.** Two showing controls with the same role and name make the step fail. Many controls have no
  name at all.
* **Programs that need a terminal, a network, an account, a file the caller supplies, or more than one window to be found by role.**
* **Logins, sessions, files, downloads,** `toolforge run --dev-unverified`, direct tool exposure, and a model writing (`forge_build`) or
  repairing a plan.

## Limits you should know

* **A graphical program is a large attack surface.** The plan cannot start anything but the listed program, but the program itself
  can do what its menus and dialogs allow, such as opening and saving files inside the sandbox. A plan can click those menus. The
  boundary is the container, which has no network, no real files and no real credential.
* **The program sees the caller's text as key presses.** What it does with them is its own business: a program that evaluates or runs
  what is typed will. Do not add such a program to the list without deciding that.
* **No separation inside the display.** Under X11 every client of a display can read and send input to the others.
* **The dry run proves the plan against a hand-written recording,** not against the program. Only G6 and calls run the program, and G6
  does not check what was read.
* **The credential check is a heuristic on names.**
* **Timing.** The driver waits for windows and controls and pauses after each action. galculator was seen to drop a key pressed again
  within about a quarter of a second, so the driver leaves 0.35 seconds between presses of the same key; typing repeated characters is
  therefore slow, and another program may need something else.
* **Starting the desktop is not perfectly reliable.** In repeated runs during development the window manager once did not come up in
  time. The cause is not known; the driver starts the desktop a second time, and if that fails too the call is `sandbox_unavailable`.
* **Cost.** Each call starts a whole desktop in a fresh sandbox. It takes several seconds, and the image is more than 1 GB.
* **Bundles** ([PROVENANCE.md](PROVENANCE.md)): the attestation does not record the desktop image.

## What was run

`tests/test_screen_*.py` drive the validator, gates, adapter and run path with recorded screens and a stand-in sandbox.
`tests/docker/test_screen_plans.py` runs the real programs and needs Docker and the desktop image. While this was written it was run on
a desktop image built from an Ubuntu 24.04 base assembled locally from the Ubuntu archive, because Docker Hub could not be reached there;
**an image built from the official `ubuntu:24.04` has not been tried.** Run it after you build.
