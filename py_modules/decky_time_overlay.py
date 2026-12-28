#!/usr/bin/env python3
"""
Decky Time - clock overlay process.

Runs as a separate process (started by main.py with the system python3) and
draws the current time on a transparent X11 window flagged with the
GAMESCOPE_EXTERNAL_OVERLAY property, so gamescope composites it on top of
whatever is on screen (games included).

It only needs libX11 (always present on SteamOS) through ctypes: the digits
are drawn as filled polygons, so they scale to any size without fonts.

Usage: python3 decky_time_overlay.py /path/to/settings.json

The settings file is re-read whenever it changes, so the plugin can tweak
size, position and colours live without restarting this process. A byte on
stdin makes it look at the file at once; otherwise it sleeps until the time
shown has to change, to use as little power as possible.
"""

import ctypes
import ctypes.util
import json
import math
import os
import select
import sys
import time

from gamescope_fps import FpsMeter

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

DEFAULTS = {
    "size": 48,            # digit height in pixels
    "x": 100,              # horizontal position, 0 = left edge, 100 = right edge
    "y": 0,                # vertical position, 0 = top edge, 100 = bottom edge
    "margin": 12,          # distance from the screen edges, pixels
    "color": "#FFFFFF",
    "opacity": 85,         # clock opacity, percent
    "bg_opacity": 35,      # background box opacity, percent (0 = no box)
    "bg_color": "#000000",
    "style": "segment",    # "segment" or "dots"
    "format24": True,
    "show_seconds": False,
    "show_ampm": True,     # only used with the 12-hour format
    "blink_colon": False,
    "show_battery": False,  # battery percentage next to the time
    "show_fps": False,      # frame rate of the running game
    # Size and margin are meant for the Deck's own 800 px tall screen and
    # are scaled to the current resolution (e.g. x1.35 on a 1080p TV), so
    # the clock keeps the same proportions when docked.
    "scale_with_resolution": True,
}

POWER_SUPPLY_DIR = "/sys/class/power_supply"
BATTERY_POLL = 30  # seconds between battery readings

FPS_POLL = 2       # seconds between frame rate measurements
STEAM_APP_ID = 769  # what gamescope calls the Steam interface itself

# Longest sleep. Settings, screen changes and exposures wake the overlay at
# once; this cap only bounds how long the clock can be stale after the Deck
# resumes from sleep, because timeouts don't advance while it is suspended.
MAX_SLEEP = 5

REFERENCE_HEIGHT = 800  # Steam Deck LCD/OLED: 1280x800


def parse_color(value, fallback):
    try:
        v = str(value).strip().lstrip("#")
        if len(v) == 3:
            v = "".join(c * 2 for c in v)
        if len(v) != 6:
            raise ValueError
        return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    except (ValueError, TypeError):
        return parse_color(fallback, "#FFFFFF") if fallback else (255, 255, 255)


def load_settings(path):
    settings = dict(DEFAULTS)
    try:
        with open(path) as f:
            data = json.load(f)
        if isinstance(data, dict):
            settings.update({k: v for k, v in data.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return settings


def clamp(value, low, high):
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = low
    return max(low, min(high, value))


def read_battery(base=POWER_SUPPLY_DIR):
    """Charge of the system battery in percent, or None if there is none."""
    def read(name, key):
        try:
            with open(os.path.join(base, name, key)) as f:
                return f.read().strip()
        except (OSError, ValueError):
            return ""

    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for name in names:
        # Scope "Device" means a peripheral, e.g. a wireless controller.
        if read(name, "type") != "Battery" or read(name, "scope") == "Device":
            continue
        try:
            return max(0, min(100, int(read(name, "capacity"))))
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------
# Glyph layout (pure Python, no X11: unit-testable anywhere)
# --------------------------------------------------------------------------

# Seven segment encoding: a, b, c, d, e, f, g
SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}

# 5x7 dot matrix font
DOTS = {
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "3": ["11111", "00010", "00100", "00010", "00001", "10001", "01110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
}


def time_text(settings, now=None):
    """Return (main_text, suffix) e.g. ("09:41", "AM")."""
    t = time.localtime(now)
    hour = t.tm_hour
    suffix = ""
    if not settings["format24"]:
        suffix = "AM" if hour < 12 else "PM"
        hour = hour % 12 or 12
        text = "%d:%02d" % (hour, t.tm_min)
    else:
        text = "%02d:%02d" % (hour, t.tm_min)
    if settings["show_seconds"]:
        text += ":%02d" % t.tm_sec
    if settings["format24"] or not settings["show_ampm"]:
        suffix = ""
    return text, suffix


def next_delay(settings, now):
    """Seconds to sleep before the clock can need a redraw."""
    period = 1 if settings["show_seconds"] or settings["blink_colon"] else 60
    # A little past the boundary, so we never wake just before it.
    return min(MAX_SLEEP, period - now % period + 0.02)


def _rect(x, y, w, h):
    return ((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def _hseg(x1, x2, cy, t):
    """Horizontal hexagonal segment between centre points x1..x2 at height cy."""
    k = t / 2.0
    return ((x1, cy), (x1 + k, cy - k), (x2 - k, cy - k), (x2, cy), (x2 - k, cy + k), (x1 + k, cy + k))


def _vseg(cx, y1, y2, t):
    """Vertical hexagonal segment between centre points y1..y2 at column cx."""
    k = t / 2.0
    return ((cx, y1), (cx + k, y1 + k), (cx + k, y2 - k), (cx, y2), (cx - k, y2 - k), (cx - k, y1 + k))


def _segment_glyph(ch, x, y, h, polys):
    """Draw one seven segment glyph at (x, y) with height h, return its width."""
    t = max(2.0, h * 0.13)                 # segment thickness
    w = max(t * 3, h * 0.56)               # digit width
    if ch == ":":
        d = t * 1.1
        polys.append(_rect(x, y + h * 0.30 - d / 2, d, d))
        polys.append(_rect(x, y + h * 0.70 - d / 2, d, d))
        return d
    if ch == " ":
        return t * 2
    g = max(0.8, t * 0.12)                 # gap between segments
    k = t / 2.0
    left, right = x + k, x + w - k
    top, mid, bot = y + k, y + h / 2.0, y + h - k
    seg = {
        "a": _hseg(left + g, right - g, top, t),
        "g": _hseg(left + g, right - g, mid, t),
        "d": _hseg(left + g, right - g, bot, t),
        "f": _vseg(left, top + g, mid - g, t),
        "b": _vseg(right, top + g, mid - g, t),
        "e": _vseg(left, mid + g, bot - g, t),
        "c": _vseg(right, mid + g, bot - g, t),
    }
    for s in SEGMENTS.get(ch, ""):
        polys.append(seg[s])
    return w


def _dots_glyph(ch, x, y, h, polys):
    """Draw one 5x7 dot matrix glyph at (x, y) with height h, return width."""
    p = max(1.0, h / 7.0)                  # cell size
    dot = max(1.0, p * 0.86)               # leave a small gap between dots
    if ch == ":":
        for row in (2, 4):
            polys.append(_rect(x, y + row * p, dot, dot))
        return dot
    if ch == " ":
        return p * 2
    rows = DOTS.get(ch)
    if not rows:
        return p * 5
    for r, line in enumerate(rows):
        for c, bit in enumerate(line):
            if bit == "1":
                polys.append(_rect(x + c * p, y + r * p, dot, dot))
    return p * 4 + dot


def _percent_glyph(x, y, h, polys):
    """Draw a percent sign at (x, y) with height h, return its width."""
    d = max(2.0, h * 0.24)                 # size of the two squares
    s = max(1.5, h * 0.13)                 # thickness of the slash
    w = max(d * 2 + s, h * 0.66)
    polys.append(_rect(x, y, d, d))
    polys.append(_rect(x + w - d, y + h - d, d, d))
    polys.append(((x + w - s, y), (x + w, y), (x + s, y + h), (x, y + h)))
    return w


def layout(settings, text, suffix, colon_visible=True, battery=None, fps=None):
    """
    Compute the clock shapes relative to the clock box origin.

    Returns (box_w, box_h, polys): polys is a list of convex polygons, each
    a tuple of (x, y) float points. The box includes the background padding.
    """
    h = int(round(clamp(settings["size"], 8, 2000)))
    style = settings["style"]
    glyph = _dots_glyph if style == "dots" else _segment_glyph
    pad = round(h * 0.25) if settings["bg_opacity"] > 0 else 0
    spacing = max(1.0, h * (0.12 if style == "dots" else 0.10))

    polys = []
    x = float(pad)
    for i, ch in enumerate(text):
        if i:
            x += spacing
        if ch == ":" and not colon_visible:
            x += glyph(ch, x, pad, h, [])   # keep the width, draw nothing
        else:
            x += glyph(ch, x, pad, h, polys)

    def letters(word, x, y, lh):
        """Small dot matrix letters. Returns the x where they end."""
        for i, ch in enumerate(word):
            if i:
                x += max(1.0, lh * 0.12)
            x += _dots_glyph(ch, x, y, lh, polys)
        return x

    if suffix:
        x = letters(suffix, x + h * 0.18, pad, max(7, round(h * 0.42)))

    # Smaller than the time and centred on it, so they don't mix up.
    small = max(7, round(h * 0.6))
    top = pad + (h - small) / 2.0
    if fps is not None:
        x += h * 0.4
        for ch in str(fps):
            x += glyph(ch, x, top, small, polys) + spacing * 0.6
        lh = min(small, max(7, round(small * 0.5)))
        x = letters("FPS", x, top + small - lh, lh)
    if battery is not None:
        x += h * 0.4
        for ch in str(battery):
            x += glyph(ch, x, top, small, polys) + spacing * 0.6
        x += _percent_glyph(x, top, small, polys)

    return int(math.ceil(x)) + pad, h + 2 * pad, polys


def effective_settings(settings, screen_h):
    """Settings with size and margin scaled to the screen, if enabled."""
    if not settings.get("scale_with_resolution") or screen_h <= 0:
        return settings
    scale = screen_h / float(REFERENCE_HEIGHT)
    eff = dict(settings)
    eff["size"] = clamp(settings["size"], 8, 600) * scale
    eff["margin"] = clamp(settings["margin"], 0, 400) * scale
    return eff


def place(settings, box_w, box_h, screen_w, screen_h):
    """Top-left corner of the clock box on screen."""
    margin = int(round(clamp(settings["margin"], 0, 1200)))
    free_w = max(0, screen_w - box_w - 2 * margin)
    free_h = max(0, screen_h - box_h - 2 * margin)
    x = margin + round(free_w * clamp(settings["x"], 0, 100) / 100.0)
    y = margin + round(free_h * clamp(settings["y"], 0, 100) / 100.0)
    return x, y


def argb(rgb, opacity_percent):
    """Premultiplied ARGB pixel value for a 32-bit TrueColor visual."""
    a = clamp(opacity_percent, 0, 100) / 100.0
    r, g, b = (round(c * a) for c in rgb)
    return (round(a * 255) << 24) | (r << 16) | (g << 8) | b


# --------------------------------------------------------------------------
# X11 via ctypes
# --------------------------------------------------------------------------

class XVisualInfo(ctypes.Structure):
    _fields_ = [
        ("visual", ctypes.c_void_p),
        ("visualid", ctypes.c_ulong),
        ("screen", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("c_class", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
        ("colormap_size", ctypes.c_int),
        ("bits_per_rgb", ctypes.c_int),
    ]


class XSetWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class XPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_short), ("y", ctypes.c_short)]


TRUE_COLOR = 4
ALLOC_NONE = 0
INPUT_OUTPUT = 1
CW_BACK_PIXEL = 1 << 1
CW_BORDER_PIXEL = 1 << 3
CW_COLORMAP = 1 << 13
XA_CARDINAL = 6
PROP_MODE_REPLACE = 0
SHAPE_SET = 0
SHAPE_INPUT = 2
UNSORTED = 0
EXPOSURE_MASK = 1 << 15
STRUCTURE_NOTIFY_MASK = 1 << 17
EXPOSE = 12
CONVEX = 2
COORD_MODE_ORIGIN = 0


def load_lib(name, soname):
    path = ctypes.util.find_library(name) or soname
    return ctypes.CDLL(path)


class Overlay:
    def __init__(self):
        x = load_lib("X11", "libX11.so.6")
        self.x = x
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x.XRootWindow.restype = ctypes.c_ulong
        x.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XMatchVisualInfo.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.POINTER(XVisualInfo)]
        x.XCreateColormap.restype = ctypes.c_ulong
        x.XCreateColormap.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_int]
        x.XCreateWindow.restype = ctypes.c_ulong
        x.XCreateWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_int,
                                    ctypes.c_uint, ctypes.c_void_p, ctypes.c_ulong,
                                    ctypes.POINTER(XSetWindowAttributes)]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        x.XStoreName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_char_p]
        x.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XCreateGC.restype = ctypes.c_void_p
        x.XCreateGC.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
        x.XCreatePixmap.restype = ctypes.c_ulong
        x.XCreatePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        x.XFreePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XSetForeground.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        x.XFillRectangle.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        x.XFillPolygon.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                                   ctypes.POINTER(XPoint), ctypes.c_int, ctypes.c_int, ctypes.c_int]
        x.XCopyArea.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
                                ctypes.c_int, ctypes.c_int]
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XPending.argtypes = [ctypes.c_void_p]
        x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x.XGetGeometry.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                   ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
                                   ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
                                   ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        x.XMoveResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_uint, ctypes.c_uint]

        x.XGetWindowProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                         ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
                                         ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                                         ctypes.POINTER(ctypes.c_void_p)]
        x.XFree.argtypes = [ctypes.c_void_p]
        x.XConnectionNumber.argtypes = [ctypes.c_void_p]
        x.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
        x.XSetGraphicsExposures.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]

        self.dpy = x.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("cannot open X display %r" % os.environ.get("DISPLAY"))
        screen = x.XDefaultScreen(self.dpy)
        root = x.XRootWindow(self.dpy, screen)
        self.root = root
        self.width = x.XDisplayWidth(self.dpy, screen)
        self.height = x.XDisplayHeight(self.dpy, screen)
        self.width, self.height = self.root_size() or (self.width, self.height)

        vinfo = XVisualInfo()
        if not x.XMatchVisualInfo(self.dpy, screen, 32, TRUE_COLOR, ctypes.byref(vinfo)):
            raise RuntimeError("no 32-bit ARGB visual available")

        attrs = XSetWindowAttributes()
        attrs.colormap = x.XCreateColormap(self.dpy, root, vinfo.visual, ALLOC_NONE)
        attrs.background_pixel = 0
        attrs.border_pixel = 0
        self.win = x.XCreateWindow(
            self.dpy, root, 0, 0, self.width, self.height, 0, 32, INPUT_OUTPUT,
            vinfo.visual, CW_BACK_PIXEL | CW_BORDER_PIXEL | CW_COLORMAP, ctypes.byref(attrs))
        x.XStoreName(self.dpy, self.win, b"Decky Time clock overlay")

        # Ask gamescope to composite this window as an external overlay.
        atom = x.XInternAtom(self.dpy, b"GAMESCOPE_EXTERNAL_OVERLAY", 0)
        one = ctypes.c_long(1)
        x.XChangeProperty(self.dpy, self.win, atom, XA_CARDINAL, 32, PROP_MODE_REPLACE,
                          ctypes.byref(one), 1)

        self.focused_app_atom = x.XInternAtom(self.dpy, b"GAMESCOPE_FOCUSED_APP_GFX", 0)

        self._make_click_through()

        # Be told when the screen is resized or our contents are lost,
        # instead of polling and redrawing just in case.
        x.XSelectInput(self.dpy, root, STRUCTURE_NOTIFY_MASK)
        x.XSelectInput(self.dpy, self.win, EXPOSURE_MASK)

        x.XMapWindow(self.dpy, self.win)
        self.gc = x.XCreateGC(self.dpy, self.win, 0, None)
        # Otherwise every XCopyArea sends back an event that wakes us up.
        x.XSetGraphicsExposures(self.dpy, self.gc, 0)
        self.pixmap = x.XCreatePixmap(self.dpy, self.win, self.width, self.height, 32)
        x.XFlush(self.dpy)
        self.last_box = None

    def root_size(self):
        """Current size of the root window (follows resolution changes)."""
        r = ctypes.c_ulong()
        xx, yy = ctypes.c_int(), ctypes.c_int()
        w, h, b, d = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
        if not self.x.XGetGeometry(self.dpy, self.root, ctypes.byref(r), ctypes.byref(xx),
                                   ctypes.byref(yy), ctypes.byref(w), ctypes.byref(h),
                                   ctypes.byref(b), ctypes.byref(d)):
            return None
        return w.value, h.value

    def focused_game(self):
        """App id of the game on screen, 0 if there is none."""
        kind, size, left = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        fmt = ctypes.c_int()
        data = ctypes.c_void_p()
        failed = self.x.XGetWindowProperty(
            self.dpy, self.root, self.focused_app_atom, 0, 1, 0, XA_CARDINAL, ctypes.byref(kind),
            ctypes.byref(fmt), ctypes.byref(size), ctypes.byref(left), ctypes.byref(data))
        app = 0
        if not failed and data.value:
            if fmt.value == 32 and size.value:
                # Xlib hands out 32-bit items as C longs.
                app = ctypes.cast(data, ctypes.POINTER(ctypes.c_ulong))[0] & 0xFFFFFFFF
            self.x.XFree(data)
        return 0 if app == STEAM_APP_ID else app

    def check_resize(self):
        """Follow the screen size, e.g. when docking to an external display."""
        size = self.root_size()
        if not size or size == (self.width, self.height) or 0 in size:
            return False
        self.width, self.height = size
        x = self.x
        x.XMoveResizeWindow(self.dpy, self.win, 0, 0, self.width, self.height)
        x.XFreePixmap(self.dpy, self.pixmap)
        self.pixmap = x.XCreatePixmap(self.dpy, self.win, self.width, self.height, 32)
        self.last_box = None  # full clear and copy on the next draw
        print("screen resized to %dx%d" % size, flush=True)
        return True

    def _make_click_through(self):
        """Empty input shape: touches and clicks pass through the overlay."""
        try:
            xext = load_lib("Xext", "libXext.so.6")
            xext.XShapeCombineRectangles.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            xext.XShapeCombineRectangles(self.dpy, self.win, SHAPE_INPUT, 0, 0, None, 0,
                                         SHAPE_SET, UNSORTED)
        except OSError as e:
            print("click-through not available: %s" % e, flush=True)

    def draw(self, settings, text, suffix, colon_visible, battery=None, fps=None):
        x = self.x
        settings = effective_settings(settings, self.height)
        box_w, box_h, polys = layout(settings, text, suffix, colon_visible, battery, fps)
        ox, oy = place(settings, box_w, box_h, self.width, self.height)

        # Clear only what the previous frame used, then draw into the pixmap.
        x.XSetForeground(self.dpy, self.gc, 0)
        if self.last_box:
            lx, ly, lw, lh = self.last_box
            x.XFillRectangle(self.dpy, self.pixmap, self.gc, lx, ly, lw, lh)
        else:
            x.XFillRectangle(self.dpy, self.pixmap, self.gc, 0, 0, self.width, self.height)

        if settings["bg_opacity"] > 0:
            bg = argb(parse_color(settings["bg_color"], "#000000"), settings["bg_opacity"])
            x.XSetForeground(self.dpy, self.gc, bg)
            x.XFillRectangle(self.dpy, self.pixmap, self.gc, ox, oy, box_w, box_h)

        fg = argb(parse_color(settings["color"], "#FFFFFF"), settings["opacity"])
        x.XSetForeground(self.dpy, self.gc, fg)
        for poly in polys:
            pts = (XPoint * len(poly))(*[XPoint(ox + round(px), oy + round(py)) for px, py in poly])
            x.XFillPolygon(self.dpy, self.pixmap, self.gc, pts, len(poly), CONVEX, COORD_MODE_ORIGIN)

        # Copy the union of the old and new boxes to the window.
        nx, ny, nw, nh = ox, oy, box_w, box_h
        if self.last_box:
            lx, ly, lw, lh = self.last_box
            ux, uy = min(lx, nx), min(ly, ny)
            uw = max(lx + lw, nx + nw) - ux
            uh = max(ly + lh, ny + nh) - uy
        else:
            ux, uy, uw, uh = 0, 0, self.width, self.height
        x.XCopyArea(self.dpy, self.pixmap, self.win, self.gc, ux, uy, uw, uh, ux, uy)
        x.XFlush(self.dpy)
        self.last_box = (nx, ny, nw, nh)

    def drain_events(self):
        """Empty the X queue. Returns (any event, contents lost)."""
        got = exposed = False
        ev = ctypes.create_string_buffer(192)
        while self.x.XPending(self.dpy):
            self.x.XNextEvent(self.dpy, ev)
            got = True
            if ctypes.c_int.from_buffer(ev).value == EXPOSE:
                exposed = True
        return got, exposed

    def fileno(self):
        return self.x.XConnectionNumber(self.dpy)

    def close(self):
        try:
            self.x.XCloseDisplay(self.dpy)
        except Exception:
            pass


class Waiter:
    """Sleeps until a timeout, an X event or a poke from the plugin backend."""

    def __init__(self, overlay, wake_fd):
        self.overlay = overlay
        self.wake_fd = wake_fd

    def __call__(self, timeout):
        fds = [self.overlay]
        if self.wake_fd is not None:
            fds.append(self.wake_fd)
        ready, _, _ = select.select(fds, [], [], timeout)
        # The backend writes a byte to our stdin after saving the settings.
        if self.wake_fd in ready and not os.read(self.wake_fd, 4096):
            self.wake_fd = None  # closed: it would be "ready" forever


def run(overlay, path, wait, fps_meter):
    settings = load_settings(path)
    mtime = None
    last_state = None
    battery = None
    battery_read_at = None
    fps = None
    fps_due = 0.0
    while True:
        try:
            m = os.stat(path).st_mtime
        except OSError:
            m = None
        if m != mtime:
            mtime = m
            settings = load_settings(path)
            last_state = None

        if overlay.check_resize():
            last_state = None

        now = time.time()
        text, suffix = time_text(settings, now)
        colon_visible = not settings["blink_colon"] or int(now) % 2 == 0
        if not settings["show_battery"]:
            battery = battery_read_at = None
        elif battery_read_at is None or time.monotonic() - battery_read_at >= BATTERY_POLL:
            battery = read_battery()
            battery_read_at = time.monotonic()

        if not settings["show_fps"] and (fps is not None or fps_due):
            fps_meter.close()
            fps, fps_due = None, 0.0

        # Every draw makes gamescope compose a new frame: only when needed.
        state = (text, suffix, colon_visible, battery, fps)
        if state != last_state:
            overlay.draw(settings, text, suffix, colon_visible, battery, fps)
            last_state = state

        # Xlib may have queued events while we were talking to the server,
        # and select() would not report those.
        got_events, exposed = overlay.drain_events()
        if exposed:
            last_state = None
        if got_events:
            continue

        delay = next_delay(settings, time.time())
        if settings["show_fps"]:
            # Measured after drawing, because it takes up to half a second
            # and the time must not be late.
            every_second = settings["show_seconds"] or settings["blink_colon"]
            started = time.monotonic()
            # Ticks are not perfectly regular: don't skip one for a hair.
            if started >= fps_due - (0.1 if every_second else 0):
                game = overlay.focused_game()
                fps = fps_meter.measure(game) if game else None
                fps_due = started + (FPS_POLL if game else MAX_SLEEP)
                continue
            # When we wake every second anyway, measure only right after a
            # tick: a burst started later could still be running at the next.
            if not every_second:
                delay = min(delay, max(0.01, fps_due - started))
        wait(delay)


def main():
    if len(sys.argv) < 2:
        print("usage: decky_time_overlay.py SETTINGS.json", file=sys.stderr)
        return 2
    path = sys.argv[1]
    overlay = Overlay()
    print("overlay started on %dx%d" % (overlay.width, overlay.height), flush=True)

    try:
        run(overlay, path, Waiter(overlay, sys.stdin.fileno()), FpsMeter())
    except KeyboardInterrupt:
        pass
    finally:
        overlay.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
