"""
Frame rate of the running game, as presented by gamescope.

Speaks just enough of the Wayland wire protocol, over gamescope's own socket,
to use the "request_app_performance_stats" request of gamescope_control
(version 6, July 2025). Gamescope answers each request when the game presents
its next frame, with the time since the previous one, so a short burst of
requests gives the average frame rate. No libraries and no root needed.
"""

import glob
import os
import socket
import struct
import time

BURST_FRAMES = 20    # frames averaged per measurement...
BURST_SECONDS = 0.5  # ...but never measure for longer than this
RETRY = 30           # seconds between attempts when gamescope can't be reached

CONTROL = "gamescope_control"
CONTROL_VERSION = 6

# Object ids chosen by us (1 is always wl_display)
DISPLAY, REGISTRY, CALLBACK, CONTROL_ID = 1, 2, 3, 4
# Opcodes, i.e. positions in the protocol files
DISPLAY_SYNC, DISPLAY_GET_REGISTRY, REGISTRY_BIND, REQUEST_STATS = 0, 1, 0, 6
EV_ERROR, EV_GLOBAL, EV_DONE, EV_STATS = 0, 0, 0, 3


class Unsupported(Exception):
    """This gamescope version can't report frame times."""


def _string(text):
    data = text.encode() + b"\0"
    return struct.pack("=I", len(data)) + data + b"\0" * (-len(data) % 4)


def _read_string(body, at):
    size, = struct.unpack_from("=I", body, at)
    text = body[at + 4:at + 4 + size].rstrip(b"\0").decode(errors="replace")
    return text, at + 4 + size + (-size % 4)


def open_socket():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid()
    error = OSError("no gamescope socket in %s" % runtime)
    for path in sorted(glob.glob(os.path.join(runtime, "gamescope-*"))):
        if path.endswith(".lock"):
            continue
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(1)
        try:
            sock.connect(path)
            return sock
        except OSError as e:  # e.g. left over by a previous session
            sock.close()
            error = e
    raise error


class Connection:
    def __init__(self, sock):
        self.sock = sock
        self.buffer = b""
        self.pending_app = None  # app we asked about, not answered yet
        try:
            self._handshake()
        except BaseException:
            sock.close()
            raise

    def _send(self, obj, opcode, body=b""):
        self.sock.settimeout(1)
        self.sock.sendall(struct.pack("=II", obj, (8 + len(body)) << 16 | opcode) + body)

    def _next_event(self, timeout):
        """(object, opcode, body) of the next event, or None after timeout."""
        deadline = time.monotonic() + timeout
        while True:
            if len(self.buffer) >= 8:
                obj, word = struct.unpack_from("=II", self.buffer)
                size = word >> 16
                if size < 8:
                    raise OSError("malformed message from gamescope")
                if len(self.buffer) >= size:
                    body, self.buffer = self.buffer[8:size], self.buffer[size:]
                    if obj == DISPLAY and word & 0xFFFF == EV_ERROR:
                        raise OSError("gamescope error: %s" % _read_string(body, 8)[0])
                    return obj, word & 0xFFFF, body
            # Even with no time left, pick up what has already arrived.
            self.sock.settimeout(max(0.001, deadline - time.monotonic()))
            try:
                data = self.sock.recv(4096)
            except (socket.timeout, BlockingIOError):
                return None
            if not data:
                raise OSError("gamescope closed the connection")
            self.buffer += data

    def _handshake(self):
        self._send(DISPLAY, DISPLAY_GET_REGISTRY, struct.pack("=I", REGISTRY))
        self._send(DISPLAY, DISPLAY_SYNC, struct.pack("=I", CALLBACK))
        found = None
        while True:
            event = self._next_event(2)
            if event is None:
                raise OSError("gamescope does not answer")
            obj, opcode, body = event
            if obj == CALLBACK and opcode == EV_DONE:
                break
            if obj == REGISTRY and opcode == EV_GLOBAL:
                interface, at = _read_string(body, 4)
                if interface == CONTROL:
                    found = struct.unpack_from("=I", body)[0], struct.unpack_from("=I", body, at)[0]
        if not found or found[1] < CONTROL_VERSION:
            raise Unsupported("this SteamOS version can't report the FPS (gamescope_control %s, needs %d)"
                              % (found[1] if found else "missing", CONTROL_VERSION))
        self._send(REGISTRY, REGISTRY_BIND, struct.pack("=I", found[0]) + _string(CONTROL)
                   + struct.pack("=II", CONTROL_VERSION, CONTROL_ID))

    def _next_frame_time(self, app, timeout):
        """Nanoseconds between the last two frames of app, None on timeout."""
        deadline = time.monotonic() + timeout
        while True:
            event = self._next_event(max(0.0, deadline - time.monotonic()))
            if event is None:
                return None
            obj, opcode, body = event
            if obj == CONTROL_ID and opcode == EV_STATS:
                got_app, low, high = struct.unpack_from("=III", body)
                if got_app == app:
                    self.pending_app = None
                    return high << 32 | low

    def measure(self, app):
        """Average FPS over a short burst of frames; 0 if nothing is presented."""
        # An answer left over from last time says nothing about now.
        if self.pending_app is not None:
            self._next_frame_time(self.pending_app, 0)
        deadline = time.monotonic() + BURST_SECONDS
        frames = total = 0
        while frames < BURST_FRAMES:
            if self.pending_app != app:
                self._send(CONTROL_ID, REQUEST_STATS, struct.pack("=I", app))
                self.pending_app = app
            left = deadline - time.monotonic()
            frame_time = self._next_frame_time(app, left) if left > 0 else None
            if frame_time is None:
                break
            # Longer gaps are loading screens or a resume from sleep.
            if 0 < frame_time < 1_000_000_000:
                frames += 1
                total += frame_time
        return min(999, round(frames * 1e9 / total)) if total else 0

    def close(self):
        self.sock.close()


class FpsMeter:
    """Connection that opens on demand and survives failures."""

    def __init__(self, connect=lambda: Connection(open_socket())):
        self.connect = connect
        self.connection = None
        self.retry_at = 0.0
        self.status = None

    def _report(self, status):
        # main.py looks for these lines in the log to inform the panel.
        if status != self.status:
            self.status = status
            print("fps: %s" % status, flush=True)

    def measure(self, app):
        """FPS of the app, or None if they can't be measured."""
        try:
            if self.connection is None:
                if time.monotonic() < self.retry_at:
                    return None
                self.connection = self.connect()
            fps = self.connection.measure(app)
            self._report("ok")
            return fps
        except Unsupported as e:
            self.retry_at = float("inf")  # until the option is toggled
            self._report("unavailable: %s" % e)
        except (OSError, struct.error) as e:
            self.close()
            self.retry_at = time.monotonic() + RETRY
            self._report("unavailable: %s" % e)
        return None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        self.retry_at = 0.0
        self.status = None
