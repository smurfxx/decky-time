import asyncio
import json
import os
import shutil
import subprocess
import time

# The decky plugin module is provided by Decky Loader at runtime.
import decky

SETTINGS_PATH = os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json")
OVERLAY_LOG = os.path.join(decky.DECKY_PLUGIN_LOG_DIR, "overlay.log")
OVERLAY_SCRIPT = os.path.join(decky.DECKY_PLUGIN_DIR, "py_modules", "decky_time_overlay.py")

DEFAULT_SETTINGS = {
    "enabled": True,
    "only_in_game": False,
    "size": 48,
    "x": 100,
    "y": 0,
    "margin": 12,
    "color": "#FFFFFF",
    "opacity": 85,
    "bg_opacity": 35,
    "bg_color": "#000000",
    "style": "segment",
    "format24": True,
    "show_seconds": False,
    "show_ampm": True,
    "blink_colon": False,
    "show_battery": False,
    "show_fps": False,
    "scale_with_resolution": True,
    "check_updates": True,
}

# If the overlay dies this many times in a row shortly after starting,
# report the error in the plugin panel and only retry every SLOW_RETRY
# seconds (the display can vanish for a moment while docking).
MAX_QUICK_FAILURES = 5
SLOW_RETRY = 30
WATCHDOG_INTERVAL = 5


def find_python():
    for candidate in ("/usr/bin/python3", "/usr/bin/python"):
        if os.path.exists(candidate):
            return candidate
    return shutil.which("python3") or "python3"


class Plugin:
    settings: dict = {}
    proc = None
    in_game = False
    started_at = 0.0
    quick_failures = 0
    last_error = ""

    # ------------------------------------------------------------------ helpers

    def _load(self):
        self.settings = dict(DEFAULT_SETTINGS)
        try:
            with open(SETTINGS_PATH) as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.settings.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        except FileNotFoundError:
            self._save()
        except Exception as e:
            decky.logger.error(f"Cannot read settings, using defaults: {e}")

    def _save(self):
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.settings, f, indent=2)
        os.replace(tmp, SETTINGS_PATH)  # atomic: the overlay never reads half a file

    def _should_run(self):
        if not self.settings.get("enabled"):
            return False
        if self.settings.get("only_in_game") and not self.in_game:
            return False
        return True

    def _running(self):
        return self.proc is not None and self.proc.poll() is None

    def _start(self):
        if self._running():
            return
        os.makedirs(os.path.dirname(OVERLAY_LOG), exist_ok=True)
        log = open(OVERLAY_LOG, "a")
        log.write(f"--- starting overlay {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        log.flush()
        env = {
            # Same display OverLaid uses for gamescope external overlays.
            "DISPLAY": os.environ.get("DECKY_TIME_DISPLAY", ":0"),
            "PATH": "/usr/bin:/bin",
            "HOME": decky.DECKY_USER_HOME,
            "LANG": "C.UTF-8",
        }
        # Keep the user's timezone if Decky passes one through.
        if "TZ" in os.environ:
            env["TZ"] = os.environ["TZ"]
        try:
            self.proc = subprocess.Popen(
                [find_python(), "-u", OVERLAY_SCRIPT, SETTINGS_PATH],
                env=env, stdout=log, stderr=subprocess.STDOUT,
                stdin=subprocess.PIPE, bufsize=0, close_fds=True)
            self.started_at = time.time()
            decky.logger.info(f"Overlay started (pid {self.proc.pid})")
        except Exception as e:
            self.proc = None
            self.last_error = f"Cannot start overlay: {e}"
            decky.logger.error(self.last_error)
        finally:
            log.close()

    def _wake_overlay(self):
        """Make the overlay read the new settings now instead of on its next wake-up."""
        if self._running():
            try:
                self.proc.stdin.write(b"\n")
            except OSError:
                pass  # it just exited: the watchdog takes care of it

    def _stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        decky.logger.info("Overlay stopped")
        self.proc = None

    def _tail_log(self, lines=3):
        try:
            with open(OVERLAY_LOG) as f:
                content = [l.strip() for l in f.readlines() if l.strip()]
            return " | ".join(content[-lines:])
        except OSError:
            return ""

    def _fps_error(self):
        """Why the running overlay can't show the FPS, "" if it can."""
        if not (self.settings.get("show_fps") and self._running()):
            return ""
        try:
            with open(OVERLAY_LOG, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4096))
                lines = f.read().decode(errors="replace").splitlines()
        except OSError:
            return ""
        for line in reversed(lines):
            if line.startswith("--- starting overlay"):
                break
            if line.startswith("fps: "):
                return line[len("fps: "):] if line.startswith("fps: unavailable") else ""
        return ""

    def _apply(self):
        if self._should_run():
            self.quick_failures = 0
            self.last_error = ""
            self._start()
            self._wake_overlay()
        else:
            self._stop()

    async def _watchdog(self):
        while True:
            await asyncio.sleep(WATCHDOG_INTERVAL)
            try:
                if self.proc is not None and self.proc.poll() is not None:
                    code = self.proc.returncode
                    lived = time.time() - self.started_at
                    self.proc = None
                    self.quick_failures = self.quick_failures + 1 if lived < 10 else 1
                    self.last_error = f"Overlay exited (code {code}): {self._tail_log()}"
                    decky.logger.warning(self.last_error)
                if self._should_run() and not self._running():
                    if (self.quick_failures < MAX_QUICK_FAILURES
                            or time.time() - self.started_at > SLOW_RETRY):
                        self._start()
                elif not self._should_run() and self._running():
                    self._stop()
            except Exception as e:
                decky.logger.error(f"Watchdog error: {e}")

    # -------------------------------------------------------------- frontend API

    async def get_settings(self) -> dict:
        return self.settings

    async def set_settings(self, changes: dict) -> dict:
        if isinstance(changes, dict):
            self.settings.update({k: v for k, v in changes.items() if k in DEFAULT_SETTINGS})
            self._save()
            self._apply()
        return self.settings

    async def reset_settings(self) -> dict:
        self.settings = dict(DEFAULT_SETTINGS)
        self._save()
        self._apply()
        return self.settings

    async def set_in_game(self, in_game: bool):
        in_game = bool(in_game)
        if in_game != self.in_game:
            self.in_game = in_game
            self._apply()

    async def get_status(self) -> dict:
        return {
            "running": self._running(),
            "error": "" if self._running() else self.last_error,
            "fps_error": self._fps_error(),
            "version": getattr(decky, "DECKY_PLUGIN_VERSION", ""),
        }

    # ------------------------------------------------------------------ lifecycle

    async def _main(self):
        self._load()
        self._apply()
        self.watchdog = asyncio.get_event_loop().create_task(self._watchdog())
        decky.logger.info("Decky Time loaded")

    async def _unload(self):
        task = getattr(self, "watchdog", None)
        if task:
            task.cancel()
        self._stop()
        decky.logger.info("Decky Time unloaded")

    async def _uninstall(self):
        self._stop()
