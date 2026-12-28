"""
Checks the clock layout without X11 and renders preview PNGs.

    python tests/test_layout.py [output_dir]

Runs anywhere (no Steam Deck needed): it uses the same layout code the
overlay uses, and paints the rectangles into an image.
"""

import json
import os
import struct
import sys
import tempfile
import types
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py_modules"))

import decky_time_overlay as o  # noqa: E402


def inside(pts, x, y):
    """Point in convex polygon (either winding), edges included."""
    sign = 0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        cross = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
        if cross:
            if sign and (cross > 0) != (sign > 0):
                return False
            sign = cross
    return True


def fill_poly(img, pts, rgb, alpha):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    for y in range(max(0, min(ys)), min(len(img), max(ys))):
        row = img[y]
        for x in range(max(0, min(xs)), min(len(row), max(xs))):
            if inside(pts, x + 0.5, y + 0.5):
                r, g, b = row[x]
                row[x] = (round(r + (rgb[0] - r) * alpha), round(g + (rgb[1] - g) * alpha),
                          round(b + (rgb[2] - b) * alpha))


def render_png(path, settings, text, suffix, screen=(1280, 800), battery=None, fps=None):
    sw, sh = screen
    bw, bh, polys = o.layout(settings, text, suffix, battery=battery, fps=fps)
    ox, oy = o.place(settings, bw, bh, sw, sh)
    # Subtle checkerboard "game" background so transparency is visible.
    img = [[(46, 52, 62) if ((x // 16 + y // 16) % 2) else (54, 60, 72) for x in range(sw)]
           for y in range(sh)]

    def blend(rgb, alpha, x0, y0, w, h):
        for y in range(max(0, y0), min(sh, y0 + h)):
            row = img[y]
            for x in range(max(0, x0), min(sw, x0 + w)):
                r, g, b = row[x]
                row[x] = (round(r + (rgb[0] - r) * alpha), round(g + (rgb[1] - g) * alpha),
                          round(b + (rgb[2] - b) * alpha))

    if settings["bg_opacity"] > 0:
        blend(o.parse_color(settings["bg_color"], "#000"), settings["bg_opacity"] / 100, ox, oy, bw, bh)
    fg = o.parse_color(settings["color"], "#fff")
    for poly in polys:
        fill_poly(img, [(ox + round(px), oy + round(py)) for px, py in poly], fg,
                  settings["opacity"] / 100)

    raw = b"".join(b"\x00" + bytes(c for px in row for c in px) for row in img)

    def chunk(kind, data):
        c = struct.pack(">I", len(data)) + kind + data
        return c + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", sw, sh, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(raw, 6)))
        f.write(chunk(b"IEND", b""))


def simulate(settings, seconds, events=(), game=lambda t: 0):
    """Run the real overlay loop on a fake clock. Returns (wakes, draws).

    events: (second, action) pairs, where action is a function called with
    the settings path, or "expose".
    """
    class Done(Exception):
        pass

    now = [1_700_000_000 - 1_700_000_000 % 60 + 0.5]
    start = now[0]
    draws, wakes, pending = [], [], []
    events = list(events)

    class FakeMeter:
        def measure(self, app):
            now[0] += 0.33  # a burst of 20 frames at 60 FPS
            return app

        def close(self):
            pass

    class FakeOverlay:
        def check_resize(self):
            return False

        def draw(self, s, text, suffix, colon, battery=None, fps=None):
            draws.append((now[0] - start, text, s["size"], fps))

        def focused_game(self):
            return game(now[0] - start)

        def drain_events(self):
            got = bool(pending)
            pending.clear()
            return got, got

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "settings.json")

        def save(values, stamp=[1000]):
            with open(path, "w") as f:
                json.dump(values, f)
            stamp[0] += 1
            os.utime(path, (stamp[0], stamp[0]))

        def wait(timeout):
            assert timeout > 0
            target = now[0] + timeout
            if events and start + events[0][0] <= target:
                at, action = events.pop(0)
                target = start + at
                if action == "expose":
                    pending.append(1)
                else:
                    save(action)
            now[0] = target
            wakes.append(now[0] - start)
            if now[0] - start >= seconds:
                raise Done

        save(settings)
        real = o.time
        o.time = types.SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0],
                                       localtime=real.gmtime)
        try:
            o.run(FakeOverlay(), path, wait, FakeMeter())
        except Done:
            pass
        finally:
            o.time = real
    return wakes, draws


def check_power():
    minutes = 10
    for name, extra, max_wakes, max_draws in (
            ("default", {}, 14, 1.1),
            ("battery", {"show_battery": True}, 14, 1.1),
            ("seconds", {"show_seconds": True}, 61, 60.1),
            ("blinking colon", {"blink_colon": True}, 61, 60.1)):
        wakes, draws = simulate(dict(o.DEFAULTS, **extra), minutes * 60)
        w, d = len(wakes) / minutes, len(draws) / minutes
        print("%-15s %5.1f wake-ups/min %5.1f draws/min" % (name, w, d))
        assert w <= max_wakes and d <= max_draws, (name, w, d)
        # Never late: each new minute is drawn within 0.1 s
        if name == "default":
            late = [(t + 0.5) % 60 for t, *_ in draws[1:]]
            assert len(late) >= minutes - 1 and max(late) < 0.1, late

    # A poke applies new settings at once, an exposure redraws at once
    _, draws = simulate(dict(o.DEFAULTS), 30, [(11, dict(o.DEFAULTS, size=99)), (22, "expose")])
    assert [(round(t), size) for t, _, size, _ in draws] == [(0, 48), (11, 99), (22, 99)], draws

    # FPS: shown only while a game is on screen, gone when switched off
    on = dict(o.DEFAULTS, show_fps=True)
    wakes, draws = simulate(on, 60, [(40, dict(o.DEFAULTS))], game=lambda t: 60 if 10 <= t < 30 else 0)
    shown = [(t, fps) for t, _, _, fps in draws]
    print("fps draws:", [(round(t, 1), fps) for t, fps in shown])
    assert shown[0][1] is None and shown[1][1] == 60 and 10 <= shown[1][0] <= 15.5, shown
    assert shown[2][1] is None and 30 <= shown[2][0] <= 32.5, shown
    # A changing frame rate costs one draw per measurement, about 2 s apart
    wakes, draws = simulate(on, 600, game=lambda t: 30 + int(t) % 31)
    print("%-15s %5.1f wake-ups/min %5.1f draws/min" % ("fps", len(wakes) / 10, len(draws) / 10))
    # 300 measurements + 10 new minutes + the first draw
    assert len(draws) <= 311 and len(wakes) <= 311, (len(wakes), len(draws))
    # Measuring must not delay the seconds
    _, draws = simulate(dict(on, show_seconds=True), 60, game=lambda t: 60)
    ticks = {}
    for t, text, _, _ in draws:
        ticks.setdefault(text, (t + 0.5) % 1)
    assert len(ticks) >= 60 and max(list(ticks.values())[1:]) < 0.1, ticks
    print("power checks OK")


def check():
    s = dict(o.DEFAULTS)

    # 24h text
    s["format24"] = True
    assert o.time_text(s, 0)[1] == ""
    text, _ = o.time_text(s)
    assert len(text) == 5 and text[2] == ":"

    # 12h text has a suffix only when asked
    s["format24"] = False
    _, suffix = o.time_text(s)
    assert suffix in ("AM", "PM")
    s["show_ampm"] = False
    assert o.time_text(s)[1] == ""

    # Every glyph stays inside its box, for every size and style
    for style in ("segment", "dots"):
        for size in (12, 24, 48, 100, 300):
            s = dict(o.DEFAULTS, style=style, size=size)
            for bg in (0, 35):
                s["bg_opacity"] = bg
                for battery, fps in ((None, None), (0, 0), (85, 60), (100, 999), (None, 60)):
                    bw, bh, polys = o.layout(s, "88:88:88", "PM", battery=battery, fps=fps)
                    assert polys
                    for poly in polys:
                        assert len(poly) >= 4
                        for px, py in poly:
                            assert 0 <= px <= bw and 0 <= py <= bh, (style, size, px, py, bw, bh)

    # Battery: skip chargers and peripherals, cope with missing or bad data
    with tempfile.TemporaryDirectory() as base:
        def supply(name, **files):
            os.makedirs(os.path.join(base, name), exist_ok=True)
            for key, value in files.items():
                with open(os.path.join(base, name, key), "w") as f:
                    f.write(value + "\n")

        assert o.read_battery(os.path.join(base, "missing")) is None
        supply("ACAD", type="Mains", online="1")
        supply("A_controller", type="Battery", scope="Device", capacity="12")
        assert o.read_battery(base) is None
        supply("BAT1", type="Battery", capacity="oops")
        assert o.read_battery(base) is None
        supply("BAT1", capacity="85")
        assert o.read_battery(base) == 85

    # Placement keeps the box on screen at the extremes
    for x in (0, 50, 100):
        for y in (0, 50, 100):
            s = dict(o.DEFAULTS, x=x, y=y, size=48, margin=10)
            bw, bh, _ = o.layout(s, "12:34", "")
            px, py = o.place(s, bw, bh, 1280, 800)
            assert 10 <= px and px + bw <= 1270
            assert 10 <= py and py + bh <= 790

    # Same proportions on the Deck screen and on a 1080p / 4K display
    base = dict(o.DEFAULTS, size=48, margin=12, x=100, y=0)
    ref = None
    for sw, sh in ((1280, 800), (1920, 1080), (3840, 2160)):
        eff = o.effective_settings(base, sh)
        bw, bh, _ = o.layout(eff, "12:34", "")
        px, py = o.place(eff, bw, bh, sw, sh)
        rel = (bh / sh, (px + bw) / sw, py / sh)
        if ref is None:
            ref = rel
        else:
            for got, want in zip(rel, ref):
                assert abs(got - want) < 0.01, (sw, sh, rel, ref)
    # ...and fixed pixels when the option is off
    off = dict(base, scale_with_resolution=False)
    assert o.effective_settings(off, 2160)["size"] == 48

    # Colour parsing
    assert o.parse_color("#ff8000", None) == (255, 128, 0)
    assert o.parse_color("abc", None) == (170, 187, 204)
    assert o.parse_color("nope", "#000000") == (0, 0, 0)
    assert o.argb((255, 255, 255), 100) == 0xFFFFFFFF
    assert o.argb((255, 255, 255), 0) == 0
    print("layout checks OK")


if __name__ == "__main__":
    check()
    check_power()
    if len(sys.argv) > 1:
        out = sys.argv[1]
        os.makedirs(out, exist_ok=True)
        D = o.DEFAULTS
        render_png(os.path.join(out, "segment_top_right.png"), dict(D), "21:47", "")
        render_png(os.path.join(out, "dots_bottom_left_12h.png"),
                   dict(D, style="dots", x=0, y=100, format24=False, color="#3FE0FF", size=40),
                   "9:47", "PM")
        render_png(os.path.join(out, "segment_big_center_seconds.png"),
                   dict(D, size=160, x=50, y=50, color="#FFE14D", bg_opacity=0, show_seconds=True),
                   "21:47:05", "")
        render_png(os.path.join(out, "segment_tiny_top_left.png"),
                   dict(D, size=16, x=0, y=0, margin=4), "21:47", "")
        for style in ("segment", "dots"):
            render_png(os.path.join(out, "battery_%s.png" % style),
                       dict(D, style=style, size=90, x=50, y=50, format24=False),
                       "10:39", "PM", screen=(800, 300), battery=85)
            render_png(os.path.join(out, "battery_%s_small.png" % style),
                       dict(D, style=style, size=24), "21:47", "", screen=(300, 100), battery=100)
        for style in ("segment", "dots"):
            render_png(os.path.join(out, "fps_%s.png" % style),
                       dict(D, style=style, size=80, x=50, y=50), "21:47", "",
                       screen=(800, 300), battery=85, fps=60)
        render_png(os.path.join(out, "fps_small.png"), dict(D, size=24), "21:47", "",
                   screen=(300, 100), fps=60)
        print("previews written to", out)
