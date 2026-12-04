# screen_calculator

A reference screen plan (`kind: "screen_plan"`, see [docs/screen-plans.md](../../../docs/screen-plans.md)). It starts galculator in the
desktop sandbox, presses AC, types the caller's expression, presses Enter and reads the display.

The screens in `fixtures/` are written by hand from what galculator showed; gate G3 replays them and runs no program. The real program
runs only in the desktop image (`toolforge images build --context images/desktop --tag toolforge-desktop:py312`), in gate G6 and in a
call. The result is whatever galculator displays, as text. It is a template, not a better calculator than a code tool.
