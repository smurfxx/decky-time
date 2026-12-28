# Decky Time

A [Decky Loader](https://decky.xyz/) plugin that keeps the current time (`hh:mm`) on screen while you play, with adjustable size, position and look. It can also show the battery percentage next to the time (optional).

![7-segment style](assets/preview-segment.png)
![Dot matrix style](assets/preview-dots.png)
![With the optional battery percentage](assets/preview-battery.png)

## Features

- Clock drawn **on top of games** in Game Mode, through a gamescope external overlay. Touches and clicks pass through it.
- **Size** from 12 to 300 px.
- **Position**: 9 presets (corners, edges, centre), or any spot with the horizontal and vertical sliders (0–100 %). The edge margin is adjustable too.
- **Look**: 7-segment or dot-matrix style, 11 colours, clock opacity, and an optional background box with its own colour and opacity.
- **Format**: 24 h or 12 h (with or without AM/PM), optional seconds, optional blinking colon.
- **Battery** (optional, off by default): the Deck's charge percentage next to the time. Turn on **Show battery percentage** in the Format section.
- **FPS** (optional, off by default): the running game's frame rate, averaged over a short burst every 2 seconds. It needs a SteamOS version whose gamescope can report it (added in July 2025); otherwise the panel says so. Useful because some gamescope versions show only one overlay at a time, so Steam's performance overlay hides while the clock is on.
- **Only while a game is running**, if you don't need it in the Steam menus.
- **Same proportions when docked**: size and margin are set for the Deck's 800 px tall screen and scaled to the current resolution, so the clock looks the same on a 1080p or 4K TV. The overlay follows resolution changes while it runs. You can turn this off to keep fixed pixels.
- **Updates from GitHub**: the plugin checks the latest GitHub release at startup and every 6 hours, shows a notification, and installs the update through Decky's own install dialog. You can turn off the automatic check and check by hand from the panel.

Every change applies live and is saved in `settings.json` in the plugin's folder under `~/homebrew/settings/`.

## How it works

- `src/index.tsx` is the Quick Access panel (React, `@decky/ui`).
- `main.py` is the Decky backend. It saves the settings and starts and watches the overlay process.
- `py_modules/decky_time_overlay.py` is the overlay. It runs on the system `python3` and talks to X11 directly with `ctypes`. It creates a transparent 32-bit ARGB window with the `GAMESCOPE_EXTERNAL_OVERLAY` property, which gamescope composites above the game, the same technique [OverLaid](https://github.com/TheLogicMaster/OverLaid) uses. Digits are filled polygons, so they need no fonts, scale to any size and need no compiled binary. The process re-reads the settings file whenever it changes.
- **Power use**: the overlay is event-driven. It redraws only when what it shows changes (once a minute with the default settings) and sleeps in between. Seconds and the blinking colon need a redraw every second, and the FPS are measured every 2 seconds, so leave them off for the lowest power use.
- `py_modules/gamescope_fps.py` reads the frame times from gamescope's Wayland socket (`gamescope_control`, `request_app_performance_stats`).

If the overlay can't start, the error shows in the plugin panel. The full log is in `overlay.log` in the plugin's folder under `~/homebrew/logs/`.

## Building

Requires Node.js 16.14+ and pnpm v9 (`npm i -g pnpm@9`).

```bash
pnpm i
pnpm run build      # builds dist/index.js
pnpm run test       # layout checks (any OS, no Steam Deck needed)
pnpm run package    # creates out/decky-time-v<version>.zip
```

`python tests/test_layout.py previews/` also writes PNG previews of the clock.

## Installing for testing

1. On the Deck, open Decky → Settings → General and turn on **Developer mode**.
2. In the new **Developer** section, use **Install plugin from ZIP file** with the zip from `pnpm run package`. If the zip is published as a GitHub release asset, you can use **Install plugin from URL** instead.

## Releasing a new version

1. Bump `version` in `package.json`.
2. `pnpm run build && pnpm run package`.
3. Create a GitHub release with tag `v<version>` and attach `out/decky-time-v<version>.zip`.

Installed copies find the new release by themselves. The repository has to be public, because the update check uses GitHub's public API.

## License

BSD-3-Clause
