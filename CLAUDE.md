# Decky Time: notes to resume work (private, delete before making the repo public)

Context for Claude Code: this is the state of the work as of 2026-12-16, when this note was written on another PC.
The user writes in Italian, so reply in Italian.

## What this is
A Decky Loader plugin that shows the current time (`hh:mm`) on top of games on the Steam Deck,
with adjustable size, position, style, colours and format. See `README.md` for features and architecture.

- `src/index.tsx` is the Quick Access panel (React, `@decky/ui`). It debounces changes and sends them to the backend.
  It polls `Router.MainRunningApp` every 2 s and calls `set_in_game` for the "only while a game is running" option.
- `main.py` is the Decky backend. It keeps the settings in `DECKY_PLUGIN_SETTINGS_DIR/settings.json` (atomic writes),
  starts `/usr/bin/python3 py_modules/decky_time_overlay.py <settings.json>` with `DISPLAY=:0`,
  and runs a watchdog every 2 s (restarts the overlay, gives up after 5 quick failures, shows the error in the panel).
  Overlay log: `DECKY_PLUGIN_LOG_DIR/overlay.log`.
- `py_modules/decky_time_overlay.py` is the overlay process. It uses X11 through ctypes (libX11, libXext for click-through)
  and opens a full-screen 32-bit ARGB window with `GAMESCOPE_EXTERNAL_OVERLAY=1`, the same technique as
  TheLogicMaster/OverLaid, which uses a C++ binary for it. The digits are convex polygons: 7-segment, or a 5x7 dot matrix.
  It redraws when the time or the settings file changes.
  The layout code (`layout`, `place`, `time_text`) is pure Python and can be tested anywhere.

## Commands
- `pnpm i` (pnpm v9: `npx -y pnpm@9 ...` if it isn't installed), `pnpm run build` → `dist/index.js`
- `pnpm run test` → `tests/test_layout.py` (layout checks; `python tests/test_layout.py <dir>` also writes PNG previews)
- `pnpm run package` → `out/decky-time-v<version>.zip` (`out/` is gitignored)
- Type check: `node node_modules/typescript/bin/tsc --noEmit --skipLibCheck -p .`
  (without `--skipLibCheck`, conflicts between the two @decky/ui versions inside node_modules make it fail; this is not our code)

## Status
- v1.0.0 is pushed to `main`. GitHub release `v1.0.0` has the zip attached.
- Verified on PC: frontend build, type check, layout tests, visual previews.
- **Not yet tested on a real Steam Deck.** The user was going to test it on the evening of 2026-12-16.
  The overlay part (X11/gamescope, `DISPLAY=:0`, system python3, premultiplied alpha) is the one most at risk.
- In this repo the git email is the GitHub noreply address (`git config user.email`), because a push with the private email is rejected.
  Set it the same way on a new PC:
  `git config user.email "$(gh api user --jq '"\(.id)+\(.login)@users.noreply.github.com"')"`

## Decisions made
- **Distribution: GitHub release only**, not the official Decky store. The store's PR template requires
  declaring that "Generative AI was NOT used to write a majority of the code", and this code was mostly written by Claude.
  Users install it from Decky → Developer → "Install plugin from URL" with the release asset link.
- **Note:** the repo is currently PRIVATE, so the release URL doesn't work from the Deck without authentication.
  To test before making it public: copy the zip to the Deck and use "Install plugin from ZIP file".
  For public distribution the repo has to become public, and this file has to be deleted first.

## Possible next steps
- Fix whatever comes up in the Deck test (ask the user for the error shown in the panel and for `overlay.log`).
- Handle a change of screen resolution (external monitor): the overlay reads the size only at startup.
- For each new version: bump `package.json`, `pnpm run build && pnpm run package`, and create a new GitHub release with the zip.
