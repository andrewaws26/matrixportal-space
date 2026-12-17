"""Desktop simulator for code.py.

Runs the real animation code against stand-in CircuitPython modules on a
simulated clock, and renders frames the way the LED panel shows them.
Standard library only (no Pillow). Used by preview.py and snap.py.

The stand-ins are strict where CircuitPython is strict (integer sprite
positions, bitmap bounds, palette values) so bugs show up here first.
"""

import calendar
import contextlib
import io
import os
import random
import struct
import sys
import time as _time
import types
import zlib

W, H = 64, 32
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODES = ["space", "rain", "peru"]   # must match code.py
NVM_MARKER = 0xA7                   # must match code.py


# ======================================================================
# Images: a tiny RGB canvas, 5x7 font, PNG and animated PNG writers
# ======================================================================
_GLYPHS = {
    "A": "0E 11 11 11 1F 11 11", "B": "1E 11 11 1E 11 11 1E", "C": "0E 11 10 10 10 11 0E",
    "D": "1E 11 11 11 11 11 1E", "E": "1F 10 10 1E 10 10 1F", "F": "1F 10 10 1E 10 10 10",
    "G": "0E 11 10 17 11 11 0F", "H": "11 11 11 1F 11 11 11", "I": "0E 04 04 04 04 04 0E",
    "J": "07 02 02 02 02 12 0C", "K": "11 12 14 18 14 12 11", "L": "10 10 10 10 10 10 1F",
    "M": "11 1B 15 15 11 11 11", "N": "11 11 19 15 13 11 11", "O": "0E 11 11 11 11 11 0E",
    "P": "1E 11 11 1E 10 10 10", "Q": "0E 11 11 11 15 12 0D", "R": "1E 11 11 1E 14 12 11",
    "S": "0F 10 10 0E 01 01 1E", "T": "1F 04 04 04 04 04 04", "U": "11 11 11 11 11 11 0E",
    "V": "11 11 11 11 11 0A 04", "W": "11 11 11 15 15 15 0A", "X": "11 11 0A 04 0A 11 11",
    "Y": "11 11 11 0A 04 04 04", "Z": "1F 01 02 04 08 10 1F",
    "0": "0E 11 13 15 19 11 0E", "1": "04 0C 04 04 04 04 0E", "2": "0E 11 01 02 04 08 1F",
    "3": "1F 02 04 02 01 11 0E", "4": "02 06 0A 12 1F 02 02", "5": "1F 10 1E 01 01 11 0E",
    "6": "06 08 10 1E 11 11 0E", "7": "1F 01 02 04 08 08 08", "8": "0E 11 11 0E 11 11 0E",
    "9": "0E 11 11 0F 01 02 0C", ":": "00 0C 0C 00 0C 0C 00", ".": "00 00 00 00 00 0C 0C",
    "/": "00 01 02 04 08 10 00", "-": "00 00 00 1F 00 00 00", " ": "00 00 00 00 00 00 00",
    "%": "18 19 02 04 08 13 03", "=": "00 00 1F 00 1F 00 00", "?": "0E 11 01 02 04 00 04",
}
GLYPHS = {ch: [int(v, 16) for v in rows.split()] for ch, rows in _GLYPHS.items()}


def glyph(ch):
    return GLYPHS.get(ch.upper(), GLYPHS["?"])


class Canvas:
    def __init__(self, w, h, bg=(0, 0, 0)):
        self.w, self.h = w, h
        self.px = bytearray(bytes(bg) * (w * h))

    def put(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i:i + 3] = bytes(c)

    def rect(self, x, y, w, h, c):
        row = bytes(c) * w
        for yy in range(max(0, y), min(self.h, y + h)):
            x0, x1 = max(0, x), min(self.w, x + w)
            if x0 < x1:
                i = (yy * self.w + x0) * 3
                self.px[i:i + (x1 - x0) * 3] = row[:(x1 - x0) * 3]

    def text(self, x, y, s, c, scale=1):
        for n, ch in enumerate(s):
            for gy, bits in enumerate(glyph(ch)):
                for gx in range(5):
                    if bits & (0x10 >> gx):
                        self.rect(x + (n * 6 + gx) * scale, y + gy * scale, scale, scale, c)

    def blit(self, other, x, y):
        for yy in range(other.h):
            if 0 <= y + yy < self.h:
                src = other.px[yy * other.w * 3:(yy + 1) * other.w * 3]
                x0, x1 = max(0, x), min(self.w, x + other.w)
                if x0 < x1:
                    i = ((y + yy) * self.w + x0) * 3
                    self.px[i:i + (x1 - x0) * 3] = src[(x0 - x) * 3:(x1 - x) * 3]

    def _idat(self):
        stride = self.w * 3
        raw = b"".join(b"\x00" + bytes(self.px[r * stride:(r + 1) * stride]) for r in range(self.h))
        return zlib.compress(raw, 6)

    def save(self, path):
        _write_png(path, self.w, self.h, [self._idat()])


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _write_png(path, w, h, frames, delay_ms=100):
    """One frame: a plain PNG. Several: an animated PNG (plays in browsers)."""
    out = [b"\x89PNG\r\n\x1a\n", _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))]
    if len(frames) == 1:
        out.append(_chunk(b"IDAT", frames[0]))
    else:
        out.append(_chunk(b"acTL", struct.pack(">II", len(frames), 0)))
        seq = 0
        for n, data in enumerate(frames):
            out.append(_chunk(b"fcTL", struct.pack(">IIIIIHHBB", seq, w, h, 0, 0, delay_ms, 1000, 0, 0)))
            seq += 1
            if n == 0:
                out.append(_chunk(b"IDAT", data))
            else:
                out.append(_chunk(b"fdAT", struct.pack(">I", seq) + data))
                seq += 1
    out.append(_chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(b"".join(out))


def save_animation(path, canvases, delay_ms=100):
    _write_png(path, canvases[0].w, canvases[0].h, [c._idat() for c in canvases], delay_ms)


# ======================================================================
# LED look: how a frame appears on the panel
# ======================================================================
# The framebuffer is RGB565 and the panel drives LEDs with linear PWM (no
# gamma), so low values look much brighter than the same numbers on a
# monitor. Each level is shown at its perceived brightness.
def _curve(levels):
    return [round(255 * (i / (levels - 1)) ** (1 / 2.2)) for i in range(levels)]

_LUT5, _LUT6 = _curve(32), _curve(64)
OFF_LED = (16, 16, 16)  # unlit LEDs, so the grid stays visible


def rgb565_to_led(v):
    return (_LUT5[(v >> 11) & 0x1F], _LUT6[(v >> 5) & 0x3F], _LUT5[v & 0x1F])


def rgb888_to_565(c):
    return ((c >> 19) & 0x1F) << 11 | ((c >> 10) & 0x3F) << 5 | ((c >> 3) & 0x1F)


def led_canvas(frame565, cell=10):
    """frame565: 2048 RGB565 values (row-major). Returns a Canvas of round LEDs."""
    canvas = Canvas(W * cell, H * cell)
    r = cell * 0.42
    c0 = (cell - 1) / 2
    spans = []
    for dy in range(cell):
        xs = [dx for dx in range(cell) if (dx - c0) ** 2 + (dy - c0) ** 2 <= r * r]
        if xs:
            spans.append((dy, xs[0], xs[-1] - xs[0] + 1))
    for y in range(H):
        for x in range(W):
            v = frame565[y * W + x]
            col = rgb565_to_led(v) if v else OFF_LED
            if v and col == (0, 0, 0):
                col = OFF_LED
            for dy, x0, w in spans:
                canvas.rect(x * cell + x0, y * cell + dy, w, 1, col)
    return canvas


def contact_sheet(frames, captions, cell=6, cols=3):
    """Grid of LED frames with a caption above each."""
    fw, fh, cap = W * cell, H * cell, 22
    rows = (len(frames) + cols - 1) // cols
    sheet = Canvas(cols * (fw + 10) + 10, rows * (fh + cap + 10) + 10, (40, 40, 48))
    for n, (frame, text) in enumerate(zip(frames, captions)):
        x = 10 + (n % cols) * (fw + 10)
        y = 10 + (n // cols) * (fh + cap + 10)
        sheet.text(x, y + 3, text, (230, 230, 230), scale=2)
        sheet.blit(led_canvas(frame, cell), x, y + cap)
    return sheet


# ======================================================================
# Simulation state
# ======================================================================
class SimDone(Exception):
    pass


class Sim:
    def __init__(self, loop_cost=0.012, utc_start=None):
        self.ns = 0
        self.loop_cost = loop_cost          # simulated seconds per main-loop pass
        self.utc_start = int(utc_start if utc_start is not None else _time.time())
        self.rtc_base = None                # (utc seconds, ns when set)
        self.wifi_up = True
        self.ip = "192.168.1.50"
        self.display = None
        self.pins = {}
        self.requests = []                  # pending HTTP paths
        self.responses = []                 # (sim seconds, path, Response)
        self.events = []                    # (seconds, fn(sim))
        self.captures = []                  # seconds to capture a frame at
        self.frames = []                    # (seconds, [rgb565 x 2048])
        self.end = None
        self.loops = 0

    @property
    def t(self):
        return self.ns / 1e9

    def rtc_time(self):
        if self.rtc_base is None:
            return 946684800 + self.ns // 1_000_000_000   # 2000-01-01, like a fresh board
        utc, set_ns = self.rtc_base
        return utc + (self.ns - set_ns) // 1_000_000_000

    def utc_now(self):
        return self.utc_start + self.ns // 1_000_000_000

    def at(self, seconds, fn):
        self.events.append((seconds, fn))
        self.events.sort(key=lambda e: e[0])

    def sleep(self, s):
        self.loops += 1
        self.ns += int(max(s, self.loop_cost) * 1e9)
        while self.events and self.events[0][0] <= self.t:
            self.events.pop(0)[1](self)
        while self.captures and self.captures[0] <= self.t:
            self.frames.append((self.captures.pop(0), self.render565()))
        if self.end is not None and self.t >= self.end and not self.captures:
            raise SimDone

    def advance(self, seconds):
        """Time spent blocked inside a call (e.g. Wi-Fi connect)."""
        self.ns += int(seconds * 1e9)

    # --- rendering what the display shows ---
    def render(self):
        """Composited frame as 2048 0xRRGGBB ints."""
        buf = [0] * (W * H)
        root = self.display.root_group if self.display else None
        if root is not None:
            _draw(root, 0, 0, buf)
        return buf

    def render565(self):
        return [rgb888_to_565(c) for c in self.render()]

    # --- inputs ---
    def press(self, pin, hold=0.2):
        """Press a board button (BUTTON_UP / BUTTON_DOWN) for `hold` seconds."""
        self.pins[pin].value = False
        self.at(self.t + hold, lambda sim: setattr(sim.pins[pin], "value", True))

    def request(self, path):
        self.requests.append(path)

    def drop_wifi(self):
        self.wifi_up = False
        _radio.ipv4_address = None

    def restore_wifi(self):
        self.wifi_up = True


SIM = None  # the running Sim, used by the stand-in modules


# ======================================================================
# Stand-in CircuitPython modules
# ======================================================================
def _need_int(name, v):
    if not isinstance(v, int) or isinstance(v, bool):
        raise TypeError("{} must be int, got {!r} (CircuitPython rejects this)".format(name, v))
    return v


class _Layer:
    _parent = None

    @property
    def x(self):
        return self._x

    @x.setter
    def x(self, v):
        self._x = _need_int("x", v)

    @property
    def y(self):
        return self._y

    @y.setter
    def y(self, v):
        self._y = _need_int("y", v)


class Bitmap:
    def __init__(self, width, height, value_count):
        self.width, self.height = width, height
        self._max = (1 << max(1, (value_count - 1).bit_length())) - 1
        self._d = bytearray(width * height)

    def _i(self, k):
        x, y = k if isinstance(k, tuple) else (k % self.width, k // self.width)
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("pixel coordinates out of bounds: {}".format(k))
        return y * self.width + x

    def __getitem__(self, k):
        return self._d[self._i(k)]

    def __setitem__(self, k, v):
        if not 0 <= v <= self._max:
            raise ValueError("pixel value {} requires too many bits".format(v))
        self._d[self._i(k)] = v


class Palette:
    def __init__(self, color_count, *, dither=False):
        self._c = [0] * color_count
        self._t = [False] * color_count

    def __len__(self):
        return len(self._c)

    def __getitem__(self, i):
        return self._c[i]

    def __setitem__(self, i, v):
        if isinstance(v, (tuple, list)):
            v = (v[0] << 16) | (v[1] << 8) | v[2]
        if not isinstance(v, int) or not 0 <= v <= 0xFFFFFF:
            raise ValueError("color must be 0x000000-0xFFFFFF, got {!r}".format(v))
        if not 0 <= i < len(self._c):
            raise IndexError("palette index {} out of range".format(i))
        self._c[i] = v

    def make_transparent(self, i):
        self._t[i] = True

    def make_opaque(self, i):
        self._t[i] = False

    def is_transparent(self, i):
        return self._t[i]


class TileGrid(_Layer):
    def __init__(self, bitmap, *, pixel_shader, width=1, height=1, tile_width=None,
                 tile_height=None, default_tile=0, x=0, y=0):
        self.bitmap = bitmap
        self.pixel_shader = pixel_shader
        self.x, self.y = x, y
        self.flip_x = self.flip_y = self.hidden = False


class Group(_Layer):
    def __init__(self, *, scale=1, x=0, y=0):
        self._items = []
        self.x, self.y, self.scale, self.hidden = x, y, scale, False

    def append(self, layer):
        if layer._parent is not None:
            raise ValueError("Layer already in a group")
        layer._parent = self
        self._items.append(layer)

    def remove(self, layer):
        self._items.remove(layer)
        layer._parent = None

    def __contains__(self, layer):
        return any(item is layer for item in self._items)

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)


class Label(_Layer):
    """adafruit_display_text Label in terminalio's 6x12 cells, y = vertical center."""
    def __init__(self, font, *, text="", color=0xFFFFFF, x=0, y=0, **kwargs):
        self.font, self.text, self.hidden = font, text, False
        self.x, self.y = x, y
        self.color = color

    @property
    def color(self):
        return self._color

    @color.setter
    def color(self, v):
        if not isinstance(v, int) or not 0 <= v <= 0xFFFFFF:
            raise ValueError("label color must be 0x000000-0xFFFFFF, got {!r}".format(v))
        self._color = v


def _draw(node, ox, oy, buf):
    if node.hidden:
        return
    if isinstance(node, Group):
        for child in node:
            _draw(child, ox + node.x, oy + node.y, buf)
    elif isinstance(node, TileGrid):
        bmp, pal = node.bitmap, node.pixel_shader
        bx0, by0 = ox + node.x, oy + node.y
        for by in range(bmp.height):
            y = by0 + by
            if not 0 <= y < H:
                continue
            for bx in range(bmp.width):
                x = bx0 + (bmp.width - 1 - bx if node.flip_x else bx)
                if 0 <= x < W:
                    v = bmp[bx, by]
                    if not pal.is_transparent(v):
                        buf[y * W + x] = pal[v]
    elif isinstance(node, Label):
        top = oy + node.y - 3
        for n, ch in enumerate(node.text):
            for gy, bits in enumerate(glyph(ch)):
                for gx in range(5):
                    if bits & (0x10 >> gx):
                        x, y = ox + node.x + n * 6 + gx, top + gy
                        if 0 <= x < W and 0 <= y < H:
                            buf[y * W + x] = node.color


class _RGBMatrix:
    def __init__(self, **kwargs):
        self.width, self.height = kwargs.get("width", W), kwargs.get("height", H)

    def __buffer__(self, flags):
        """memoryview(matrix) gives the RGB565 framebuffer, as on the board."""
        return memoryview(struct.pack("<{}H".format(W * H), *SIM.render565()))


class _FramebufferDisplay:
    def __init__(self, framebuffer, *, auto_refresh=True, **kwargs):
        self.root_group = None
        self.brightness = 1.0
        SIM.display = self


class _Radio:
    ipv4_address = None
    hostname = "sim"

    def connect(self, ssid, password="", *, channel=0, bssid=None, timeout=None):
        SIM.advance(2.0)
        if not SIM.wifi_up or ssid != os.environ.get("CIRCUITPY_WIFI_SSID"):
            raise ConnectionError("No network with that ssid")
        self.ipv4_address = SIM.ip


_radio = _Radio()


class _DigitalInOut:
    def __init__(self, pin):
        self.pin, self.value = pin, True
        SIM.pins[pin] = self

    def switch_to_input(self, pull=None):
        pass


class _RTC:
    @property
    def datetime(self):
        return _time.gmtime(SIM.rtc_time())

    @datetime.setter
    def datetime(self, st):
        SIM.rtc_base = (calendar.timegm(tuple(st)), SIM.ns)


class _NTP:
    def __init__(self, pool, *, server="", port=123, tz_offset=0, socket_timeout=10, cache_seconds=0):
        self.tz_offset = tz_offset

    @property
    def datetime(self):
        if not SIM.wifi_up:
            SIM.advance(3)
            raise OSError("ETIMEDOUT")
        return _time.gmtime(SIM.utc_now() + int(self.tz_offset * 3600))


class _Request:
    def __init__(self, path):
        self.path, self.method = path, "GET"


class _Response:
    def __init__(self, request, body="", *, status=(200, "OK"), headers=None, cookies=None,
                 content_type=None):
        self.request, self.body, self.status, self.content_type = request, body, status, content_type


class _Redirect(_Response):
    def __init__(self, request, url, *, permanent=False, preserve_method=False, status=None,
                 headers=None, cookies=None):
        super().__init__(request, "", status=status or (302, "Found"))
        self.location = url


class _ServerStoppedError(Exception):
    pass


class _Server:
    def __init__(self, socket_source, root_path=None, *, debug=False, **kwargs):
        self.routes, self.stopped = [], True

    def route(self, path, methods="GET", **kwargs):
        def deco(fn):
            self.routes.append((path.strip("/").split("/"), fn))
            return fn
        return deco

    def start(self, host="0.0.0.0", port=5000):
        if not SIM.wifi_up:
            raise OSError("ENETUNREACH")
        self.stopped, self.host, self.port = False, host, port

    def stop(self):
        self.stopped = True

    def poll(self):
        if self.stopped:
            raise _ServerStoppedError
        if not SIM.wifi_up:
            raise OSError("ECONNABORTED")
        if not SIM.requests:
            return "no_request"
        path = SIM.requests.pop(0)
        parts = path.strip("/").split("/")
        for pattern, fn in self.routes:
            if len(pattern) == len(parts) and all(
                    p == q or (p.startswith("<") and p.endswith(">")) for p, q in zip(pattern, parts)):
                params = {p[1:-1]: q for p, q in zip(pattern, parts) if p.startswith("<")}
                SIM.responses.append((SIM.t, path, fn(_Request(path), **params)))
                return "handled"
        SIM.responses.append((SIM.t, path, _Response(None, "Not Found", status=(404, "Not Found"))))
        return "handled"


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


def _fake_time():
    return _module(
        "time",
        monotonic_ns=lambda: SIM.ns,
        monotonic=lambda: SIM.ns / 1e9,
        sleep=lambda s: SIM.sleep(s),
        time=lambda: SIM.rtc_time(),
        localtime=lambda secs=None: _time.gmtime(SIM.rtc_time() if secs is None else secs),
        mktime=lambda t: calendar.timegm(tuple(t)),
        struct_time=_time.struct_time,
    )


def _stand_ins(nvm):
    board = _module("board")
    board.__getattr__ = lambda name: name   # every pin is just its name
    return {
        "time": _fake_time(),
        "board": board,
        "displayio": _module("displayio", Bitmap=Bitmap, Palette=Palette, TileGrid=TileGrid,
                             Group=Group, release_displays=lambda: None),
        "framebufferio": _module("framebufferio", FramebufferDisplay=_FramebufferDisplay),
        "rgbmatrix": _module("rgbmatrix", RGBMatrix=_RGBMatrix),
        "terminalio": _module("terminalio", FONT="terminalio.FONT"),
        "wifi": _module("wifi", radio=_radio),
        "socketpool": _module("socketpool", SocketPool=lambda radio: object()),
        "digitalio": _module("digitalio", DigitalInOut=_DigitalInOut,
                             Pull=types.SimpleNamespace(UP="UP", DOWN="DOWN")),
        "rtc": _module("rtc", RTC=_RTC),
        "microcontroller": _module("microcontroller", nvm=nvm),
        "adafruit_ntp": _module("adafruit_ntp", NTP=_NTP),
        "adafruit_display_text": _module("adafruit_display_text"),
        "adafruit_display_text.label": _module("adafruit_display_text.label", Label=Label),
        "adafruit_httpserver": _module("adafruit_httpserver", Server=_Server, Request=_Request,
                                       Response=_Response, Redirect=_Redirect,
                                       ServerStoppedError=_ServerStoppedError),
    }


# ======================================================================
# Running code.py
# ======================================================================
def run(mode="space", brightness=10, *, captures=(), end=None, events=(), utc_start=None,
        loop_cost=0.012, wifi=True, seed=1, nvm=None, verbose=False):
    """Run code.py until `end` seconds (or the last capture) of simulated time.

    mode/brightness are loaded through the saved-settings path (nvm). Returns the
    Sim: .frames, .responses, .ns (the module globals of code.py) and .log.
    """
    global SIM, _radio
    sim = SIM = Sim(loop_cost=loop_cost, utc_start=utc_start)
    _radio.ipv4_address = None
    sim.wifi_up = wifi
    sim.captures = sorted(captures)
    sim.end = end if end is not None else (max(captures) if captures else 10)
    for t, fn in events:
        sim.at(t, fn)
    if nvm is None:
        nvm = bytearray(256)
        if mode is not None:
            nvm[0:3] = bytes((NVM_MARKER, MODES.index(mode), brightness))
    random.seed(seed)

    env = {"CIRCUITPY_WIFI_SSID": "home", "CIRCUITPY_WIFI_PASSWORD": "sim"}
    saved_env = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    modules = _stand_ins(nvm)
    saved_mods = {k: sys.modules.get(k) for k in modules}
    sys.modules.update(modules)
    log = io.StringIO()
    ns = {"__name__": "__main__"}
    try:
        with open(os.path.join(REPO, "code.py")) as f:
            code = compile(f.read(), os.path.join(REPO, "code.py"), "exec")
        out = sys.stdout if verbose else log
        with contextlib.redirect_stdout(out):
            try:
                exec(code, ns)
            except SimDone:
                pass
    finally:
        for k, v in saved_mods.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    sim.ns_globals = ns
    sim.log = log.getvalue()
    sim.nvm = nvm
    return sim
