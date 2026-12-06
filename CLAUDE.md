# animus_interactive

The engine for Finbar's interactive decks (README.md has the layout and API). The workspace rules in
`~/Documents/git_projects/CLAUDE.md` apply; this file adds this repo's specifics.

- **Branches:** base branch `main` (PRs to it; Finbar merges). Local `devel` holds every feature, merged when its PR
  opens. Work in `.claude/worktrees/<name>`.
- **Public repo, Apache-2.0.** Decks pin it as a git submodule; a change here must keep every deck that pins it
  building. Check a change against the template and against every deck that pins it: frozen screenshots before and
  after must match (README, "A refactor that must not change the slides").
- **PowerPoint:** a deck that is also needed as a .pptx is still written once, in HTML: convert the build with
  `python -m animus.export_pptx` (README, "PowerPoint"). Fix the converter, not the .pptx, when it gets a slide wrong.
- **Checks:** `python3 template/build_deck.py --check`, then the checks in `animus/checks/` with a Python that has
  Playwright + Chromium (one is at `~/.cache/claude-tmp/ci-fix-pypi-venv/bin/python`).

## Finbar's conventions for slides

- **No conclusions he hasn't made** (Finbar, 2026-12-04): never write a conclusion, claim or takeaway on a slide or in
  the notes unless Finbar stated it (in his request, his earlier slides or his notes). Present the data and the method;
  leave the interpretation to him, or ask him through LOOP. An earlier deck put conclusions in his mouth that he had
  not said and might not agree with.
- Figure-led slides with little text; explanations go in the speaker notes.
- Every plot has x and y axis titles; the y title runs along the axis.
- He drives mode/rank sliders himself: no click steps on slides whose figure is a slider over modes.
- Real data in figures, never empty placeholder matrices.
- Numbers on slides come from the data through `data-num`, never typed in (a deck can enforce it with a check hook).
- A page or slide set that shows a result opens with a provenance diagram of how it was produced (workspace
  CLAUDE.md, "Result pages").
- His slide numbers often lag the deck by one: confirm which slide he means by its content.

## Traps (each cost time in the first talk)

- Reveal hides `.reveal .controls`: control rows use class `ctl`.
- MathJax can't take HTML inside `\[ \]`: put `data-num` spans outside the maths.
- Hidden slides measure zero: size anything that needs a bounding box on `slidechanged` (core's `sizeHits` does this
  for term hit boxes).
- Drags select text: `preventDefault` on pointerdown (`onDrag` does) and `user-select: none` on plots.
- A hover readout that changes length moves the layout: give it a fixed height.
- Rounding exported data below 7 significant figures made traces jagged.
- `-(x)**2` is a JS syntax error (write `-((x)**2)`), and one syntax error stops the whole deck: build with `--check`.
- A grid that overflows needs `minmax(0, 1fr)` tracks and `min-height: 0` on the children.
- Dark mode needs both the `prefers-color-scheme` media query (guarded by `:not([data-theme="light"])`) and
  `[data-theme="dark"]`, so D works whatever the laptop's setting.
- CSS rule order matters when two rules of equal specificity collide: a deck's style.css loads after the base.
- Figures that time themselves in the browser differ on every load: compare screenshots only with `--frozen`.

## Recording app screencasts for slides

Learnt recording PhLynx and CUFLynx for a talk. Record with `animus.screencast` (README, "Screencasts").

- **One continuous take.** Finbar dislikes cuts and fades: show the step between views (clicking to the plotting
  view, loading a parameter file) rather than joining clips. Set up what isn't worth showing off camera, before the
  recording starts, and say so in the speaker notes.
- **Zoom to the action.** The camera sits on the area being edited (about 2x: `fit_box` is at least 820 CSS px
  wide), goes to the full view while a dialog opens and after a save so the whole result shows, and goes out and back
  in between distant areas (`camera` does this). Hold each result for 2 to 4 s.
- **Sharp zoom needs device pixels.** Playwright's `record_video_dir` records at CSS pixels whatever
  `device_scale_factor` is (with a 2x record size the page lands small in one corner), so a crop of it blurs. Use a
  `device_scale_factor=2` context and `Recorder`, which takes Chrome's screencast at device pixels.
- **A visible, human pace.** Headless Chromium draws no cursor: inject a cursor overlay with `add_init_script`. Move
  the mouse in steps (`mouse.move(..., steps=25)`), type with a delay (about 110 ms a key), pause 300 to 600 ms
  around clicks.
- **Check the numbers before recording.** A coarse output step makes spikes peak at different heights and look
  jagged: set the output interval and the solver's maximum step fine enough (0.1 to 0.2 ms for action potentials)
  and look at the plot first. Say which model and parameters ran in the notes; a hand-moved slider is a
  demonstration, not a fit.
- **Canvas views (Vue Flow).** The wheel zooms about the cursor and stops at the view's maximum zoom (1.5 in PhLynx);
  to bring a target to the centre while zooming, anchor each wheel step at `P = (T - k*c) / (1 - k)` (target T, its
  current centre c, k the step's zoom ratio). Pan by dragging empty canvas, never a node. Past the maximum zoom, crop
  with the camera instead.
- **Apps that quit with their last tab** (CUFLynx's `--browser` desktop server) need restarting before each run.
- **Look at every take** before it goes in a deck: a contact sheet (`ffmpeg -vf "fps=0.5,scale=400:-1,tile=6x6"`)
  and the last frame. Keep the recording script somewhere durable, beside the take, not in a job's temp folder.
