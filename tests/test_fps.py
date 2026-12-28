"""
Checks the FPS reader against a fake gamescope (any OS).

    python tests/test_fps.py
"""

import contextlib
import io
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py_modules"))

import gamescope_fps as g  # noqa: E402


def message(obj, opcode, body=b""):
    return struct.pack("=II", obj, (8 + len(body)) << 16 | opcode) + body


class FakeGamescope(threading.Thread):
    """Answers requests like gamescope: when the app presents its next frame."""

    def __init__(self, frame_times, version=7, app=1234):
        super().__init__(daemon=True)
        self.client, self.sock = socket.socketpair()
        self.client.settimeout(1)
        self.frame_times, self.version, self.app = list(frame_times), version, app
        self.requests, self.bound = 0, None
        self.start()

    def read(self, size):
        data = b""
        while len(data) < size:
            part = self.sock.recv(size - len(data))
            if not part:
                raise OSError
            data += part
        return data

    def send(self, data):
        # In two pieces, so the client has to reassemble messages.
        self.sock.sendall(data[:5])
        time.sleep(0.001)
        self.sock.sendall(data[5:])

    def run(self):
        with contextlib.suppress(OSError):
            while True:
                obj, word = struct.unpack("=II", self.read(8))
                body = self.read((word >> 16) - 8)
                self.handle(obj, word & 0xFFFF, body)

    def handle(self, obj, opcode, body):
        if (obj, opcode) == (1, 1):  # get_registry
            out = b""
            for name, interface, version in ((1, "wl_compositor", 5),
                                             (9, "gamescope_control", self.version)):
                out += message(2, 0, struct.pack("=I", name) + g._string(interface)
                               + struct.pack("=I", version))
            self.send(out)
        elif (obj, opcode) == (1, 0):  # sync: done, then delete_id
            self.send(message(3, 0, struct.pack("=I", 0)) + message(1, 1, struct.pack("=I", 3)))
        elif (obj, opcode) == (2, 0):  # bind
            name, = struct.unpack_from("=I", body)
            interface, at = g._read_string(body, 4)
            self.bound = (name, interface) + struct.unpack_from("=II", body, at)
            self.send(message(4, 0, struct.pack("=III", 7, 1, 0)))  # feature_support
        elif (obj, opcode) == (4, 6):  # request_app_performance_stats
            self.requests += 1
            app, = struct.unpack("=I", body)
            if app == self.app and self.frame_times:
                ns = self.frame_times.pop(0)
                self.send(message(4, 3, struct.pack("=III", app, ns & 0xFFFFFFFF, ns >> 32)))
        else:
            raise AssertionError((obj, opcode))


def main():
    ms = 1_000_000

    # Steady 60 FPS, one burst, protocol bound correctly
    fake = FakeGamescope([16_666_667] * 100)
    c = g.Connection(fake.client)
    assert c.measure(1234) == 60
    assert fake.bound == (9, "gamescope_control", 6, 4), fake.bound
    assert fake.requests == g.BURST_FRAMES
    c.close()

    # The average is over time, not over instantaneous rates (45 FPS at 60 Hz)
    fake = FakeGamescope([16_666_667, 16_666_667, 33_333_333] * 10)
    assert 44 <= g.Connection(fake.client).measure(1234) <= 47

    # A loading pause is not a frame time (also needs the high 32 bits)
    fake = FakeGamescope([9_000 * ms] + [20 * ms] * 30)
    assert g.Connection(fake.client).measure(1234) == 50

    # Nothing presented: 0, and it doesn't hang or pile up requests
    fake = FakeGamescope([])
    c = g.Connection(fake.client)
    start = time.monotonic()
    assert c.measure(1234) == 0 and c.measure(1234) == 0
    assert time.monotonic() - start < 2.5 * g.BURST_SECONDS
    time.sleep(0.05)
    assert fake.requests == 1, fake.requests
    # Another game takes over: ask about that one
    fake.app, fake.frame_times = 55, [25 * ms] * 30
    assert c.measure(55) == 40

    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        # Too old: explained once, not retried
        attempts = []

        def old():
            attempts.append(1)
            return g.Connection(FakeGamescope([], version=5).client)

        meter = g.FpsMeter(old)
        assert [meter.measure(1234) for _ in range(3)] == [None] * 3 and len(attempts) == 1

        # Gamescope goes away: no crash, waits before trying again
        fakes = []

        def connect():
            fakes.append(FakeGamescope([10 * ms] * 100))
            return g.Connection(fakes[-1].client)

        meter = g.FpsMeter(connect)
        assert meter.measure(1234) == 100
        fakes[-1].sock.shutdown(socket.SHUT_RDWR)
        assert meter.measure(1234) is None and meter.measure(1234) is None and len(fakes) == 1
        meter.retry_at = 0
        assert meter.measure(1234) == 100 and len(fakes) == 2

        def missing():
            raise FileNotFoundError("no gamescope socket")

        assert g.FpsMeter(missing).measure(1) is None
    lines = log.getvalue().splitlines()
    assert "SteamOS version" in lines[0] and lines[1] == "fps: ok", lines
    assert all(line.startswith(("fps: ok", "fps: unavailable: ")) for line in lines), lines
    print("fps checks OK")


if __name__ == "__main__":
    main()
