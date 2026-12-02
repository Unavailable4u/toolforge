# S05: Optional: screen plans for graphical programs

Depends on: P13, P14b. Not required. High risk; the honest outcome may be to stop after the validator.

## Goal

Let a forged tool drive a graphical program the way a browser plan drives a page: a closed list of steps, checked before anything runs,
inside a sandbox with the network closed. `docs/gui-kit.md` is documentation only today and `docs/KNOWN_LIMITATIONS.md` says there is no
pixel-level control. This patch adds **accessibility-based** control (reading the program's accessible tree and acting on named controls),
and still no pixel clicking, no drag and no screenshots returned to the model.

If the work is too big for one patch, split it (`AGENTS.md`): the validator and fixture runner first, the image and runner second.

## Scope

`src/toolforge/adapters/screen_plan.py` and `screen_fixture.py` (new, modelled on `browser_plan.py` and `browser_fixture.py`),
`src/toolforge/sandbox/screen_adapter.py`, `src/toolforge/verify/plan_gates.py`, `images/desktop/` (a second image), the recipe `screen-plan`,
`docs/screen-plans.md`, `docs/gui-kit.md`, `docs/KNOWN_LIMITATIONS.md`, attacks, tests.

## Design

* **Vocabulary (closed).** `launch` (a program from a list in the image, named in the manifest's `permissions.programs`, never a path from
  the plan), `wait_window` (a title matched against a fixed shape), `read_tree` (the accessible tree as capped text), `click` and `focus` (by
  accessible role and name), `type` (text from the plan's arguments only, capped, with a closed list of keys), `read_text` (a named
  control's text), `close`. Every number, length and count has a limit in one table, as `browser_plan.LIMITS` does.
* **Templates.** A value comes only from the caller's arguments; an argument never becomes a program name, a key chord outside the list or a
  step.
* **Image.** A virtual display, a minimal window manager and an accessibility bus, built on your machine like the runtime image, with a few
  programs that expose accessibility information. Name them in `docs/screen-plans.md`; do not add a program that cannot be driven reliably.
* **Verification.** The plan is a kind of package, like `browser_plan`: G1 validates it, G2 and G3 run it on a fixture, G5 is skipped for plans
  (as for browser plans), G6 measures it with the network closed. Approval shows the plan's steps.

## Work items

1. Validator, templates and limits, with the fixture runner so unit tests need no display.
2. The `desktop` image, the adapter and the runner path (needs Docker).
3. A reference pack that drives one included program.
4. Attacks: a plan naming a program outside the list; a template that tries to inject a step; text typed into a control that launches a
   shell; a program that opens a network connection.
5. Documents, including what does not work: programs without accessibility support, custom-drawn interfaces, games and anything that needs
   pixels.

## Tests

The validator accepts and rejects (unknown step, program path, oversized text, key outside the list, template misuse); the fixture runner;
the plan gates; the approval view lists the steps; the attack drivers; a Docker test against the included program.

## Acceptance

```
pytest -m "not docker and not llm and not attacks"
toolforge images build --context images/desktop --tag toolforge-desktop:py312
pytest -m docker tests/docker/test_screen_plans.py
```

## Pitfalls

A graphical program is a large attack surface. If no program can be driven this way with the limits above, say so in the docs and stop at the
validator; a claim about something that is not built is a bug.
