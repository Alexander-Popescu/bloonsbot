"""macOS capture and input through CoreGraphics (ctypes, no extra packages).  [IO]

Nothing here runs at import time, and the test suite only exercises the pure helpers. Live use needs the macOS
permissions (System Settings > Privacy & Security): **Screen Recording** for capture and **Accessibility** for
posting mouse / keyboard events, granted to the terminal (or Python) that runs the bot. See
docs/io/LIVE_CALIBRATION.md.

* ``find_game_window`` -- ``CGWindowListCopyWindowInfo``: on-screen windows, matched by the launched pid or by the
  owner (app) name, never by the title (2026-10-26: a terminal window titled after this project matched).
* ``QuartzCapture`` -- ``CGWindowListCreateImage`` of one window (BGRA -> RGB numpy). Apple deprecated this call in
  macOS 14/15 in favour of ScreenCaptureKit (Objective-C blocks, not reachable through ctypes); whether it still
  works on the user's macOS is an open question, so ``ScreencaptureCapture`` (the ``screencapture`` CLI, slower)
  is the fallback.
* ``QuartzBackend`` -- ``CGEventCreateMouseEvent`` / ``CGEventCreateKeyboardEvent`` + ``CGEventPost``. It refuses
  to post unless constructed with ``armed=True`` (the CLI arms it only with ``--live``). These are global events:
  they reach whatever window is on top at the point, so the Battles TV auto-recorder does not use this backend at
  all (it delivers input inside the game process, ``bloonsim.btv.inproc``, design 1g).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from bloonsim.screen.geometry import WindowInfo

#: US-ANSI virtual key codes (HIToolbox Events.h, ``kVK_ANSI_*``) for the keys the actuator uses, plus the 26
#: letters, ``-`` (``minus``) and ``period`` for typing a player name into the Battles TV search field
#: (``bloonsim.btv.navigator.type_text``; ``key`` lower-cases, so a letter is always typed unshifted).
KEYCODES: dict[str, int] = {
    "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
    ",": 43, ".": 47, "backspace": 51, "delete": 51, "tab": 48, "escape": 53, "return": 36, "space": 49,
    "q": 12, "shift": 56,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "-": 27, "minus": 27, "period": 47,
}

GAME_OWNER_HINTS = ("BTDB", "Bloons TD Battles", "BloonsTDBattles", "Battles")


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def bgra_to_rgb(buf: bytes | memoryview, width: int, height: int, bytes_per_row: int) -> np.ndarray:
    """A CGImage's 32-bit little-endian BGRA rows (with row padding) -> HxWx3 RGB."""
    a = np.frombuffer(buf, dtype=np.uint8, count=height * bytes_per_row).reshape(height, bytes_per_row)
    px = a[:, : width * 4].reshape(height, width, 4)
    return np.ascontiguousarray(px[:, :, [2, 1, 0]])


def is_game_window(w: dict[str, Any] | None, hints=GAME_OWNER_HINTS, pid: int | None = None) -> bool:
    """A normal-layer window of the game: of process ``pid`` when given, else whose **owner** (the app name)
    contains a hint. The title never counts (2026-10-26: a terminal window titled after this project matched)."""
    if w is None or int(w.get("layer", 0)) != 0:
        return False
    if pid is not None:
        return w.get("pid") == pid
    return any(h.lower() in str(w.get("owner", "")).lower() for h in hints)


def pick_window(windows: list[dict[str, Any]], hints=GAME_OWNER_HINTS, pid: int | None = None
                ) -> dict[str, Any] | None:
    """The largest normal-layer window of the game. With ``pid`` (the launched process) only that process's windows
    count; otherwise the window's **owner** (the app name) must contain a hint. The title never counts: on
    2026-10-26 a terminal window titled after this project matched by title (user: "stop looking at any non btdb
    window")."""
    cands = [w for w in windows if is_game_window(w, hints, pid)]
    if not cands:
        return None
    return max(cands, key=lambda w: w["w"] * w["h"])


class _Quartz:
    """Lazily bound CoreGraphics / CoreFoundation / ApplicationServices symbols."""

    _inst: "_Quartz | None" = None

    def __init__(self) -> None:
        self.cg = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics")
                                          or "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        self.cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation")
                                          or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg, cf = self.cg, self.cf
        vp = ctypes.c_void_p
        cg.CGWindowListCopyWindowInfo.restype = vp
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cg.CGWindowListCreateImage.restype = vp
        cg.CGWindowListCreateImage.argtypes = [_CGRect, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        for fn in ("CGImageGetWidth", "CGImageGetHeight", "CGImageGetBytesPerRow", "CGImageGetBitsPerPixel"):
            getattr(cg, fn).restype = ctypes.c_size_t
            getattr(cg, fn).argtypes = [vp]
        cg.CGImageGetDataProvider.restype = vp
        cg.CGImageGetDataProvider.argtypes = [vp]
        cg.CGDataProviderCopyData.restype = vp
        cg.CGDataProviderCopyData.argtypes = [vp]
        cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
        cg.CGRectMakeWithDictionaryRepresentation.argtypes = [vp, ctypes.POINTER(_CGRect)]
        cg.CGEventCreateMouseEvent.restype = vp
        cg.CGEventCreateMouseEvent.argtypes = [vp, ctypes.c_uint32, _CGPoint, ctypes.c_uint32]
        cg.CGEventCreateKeyboardEvent.restype = vp
        cg.CGEventCreateKeyboardEvent.argtypes = [vp, ctypes.c_uint16, ctypes.c_bool]
        cg.CGEventPost.restype = None
        cg.CGEventPost.argtypes = [ctypes.c_uint32, vp]
        cg.CGEventSetIntegerValueField.restype = None
        cg.CGEventSetIntegerValueField.argtypes = [vp, ctypes.c_uint32, ctypes.c_int64]
        try:
            cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        except AttributeError:
            pass
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [vp]
        cf.CFArrayGetValueAtIndex.restype = vp
        cf.CFArrayGetValueAtIndex.argtypes = [vp, ctypes.c_long]
        cf.CFDictionaryGetValue.restype = vp
        cf.CFDictionaryGetValue.argtypes = [vp, vp]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFNumberGetValue.restype = ctypes.c_bool
        cf.CFNumberGetValue.argtypes = [vp, ctypes.c_int, ctypes.c_void_p]
        cf.CFDataGetBytePtr.restype = vp
        cf.CFDataGetBytePtr.argtypes = [vp]
        cf.CFDataGetLength.restype = ctypes.c_long
        cf.CFDataGetLength.argtypes = [vp]
        cf.CFRelease.restype = None
        cf.CFRelease.argtypes = [vp]
        self.keys = {k: vp.in_dll(cg, k) for k in ("kCGWindowNumber", "kCGWindowOwnerName", "kCGWindowName",
                                                    "kCGWindowBounds", "kCGWindowLayer", "kCGWindowOwnerPID")}

    @classmethod
    def get(cls) -> "_Quartz":
        if cls._inst is None:
            cls._inst = _Quartz()
        return cls._inst

    def _str(self, ref: Any) -> str:
        if not ref:
            return ""
        buf = ctypes.create_string_buffer(1024)
        return buf.value.decode("utf-8", "replace") if self.cf.CFStringGetCString(ref, buf, 1024, 0x08000100) else ""

    def _int(self, ref: Any) -> int:
        if not ref:
            return 0
        v = ctypes.c_int64(0)
        self.cf.CFNumberGetValue(ref, 4, ctypes.byref(v))  # kCFNumberSInt64Type
        return int(v.value)

    def windows(self, onscreen_only: bool = True) -> list[dict[str, Any]]:
        # on screen only (1) or every window (0: other Spaces, off-screen positions, minimised); exclude desktop
        # elements (16)
        arr = self.cg.CGWindowListCopyWindowInfo((1 if onscreen_only else 0) | 16, 0)
        if not arr:
            return []
        out = []
        try:
            for i in range(self.cf.CFArrayGetCount(arr)):
                d = self.cf.CFArrayGetValueAtIndex(arr, i)
                g = lambda k: self.cf.CFDictionaryGetValue(d, self.keys[k])  # noqa: E731
                r = _CGRect()
                b = g("kCGWindowBounds")
                if b:
                    self.cg.CGRectMakeWithDictionaryRepresentation(b, ctypes.byref(r))
                out.append({"id": self._int(g("kCGWindowNumber")), "owner": self._str(g("kCGWindowOwnerName")),
                            "title": self._str(g("kCGWindowName")), "layer": self._int(g("kCGWindowLayer")),
                            "pid": self._int(g("kCGWindowOwnerPID")), "x": r.origin.x, "y": r.origin.y,
                            "w": r.size.width, "h": r.size.height})
        finally:
            self.cf.CFRelease(arr)
        return out


def list_windows(onscreen_only: bool = True) -> list[dict[str, Any]]:
    return _Quartz.get().windows(onscreen_only)


def find_game_window(hints=GAME_OWNER_HINTS, pid: int | None = None, onscreen_only: bool = True
                     ) -> dict[str, Any] | None:
    """The game window among the on-screen windows; ``onscreen_only=False`` also finds it on another Space, at an
    off-screen position (a disconnected display's coordinates) or minimised."""
    return pick_window(list_windows(onscreen_only), hints, pid)


def screen_capture_allowed() -> bool | None:
    try:
        return bool(_Quartz.get().cg.CGPreflightScreenCaptureAccess())
    except AttributeError:
        return None


def accessibility_allowed() -> bool | None:
    try:
        ax = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrusted())
    except (OSError, AttributeError):
        return None


def request_permissions() -> dict[str, bool | None]:
    """Ask macOS for both permissions (``CGRequestScreenCaptureAccess``, ``AXIsProcessTrustedWithOptions`` with the
    prompt option). Each call shows the system dialog once and lists the host app (the terminal / IDE that runs
    Python) under Privacy & Security, where the user flips the toggle; neither grants anything by itself. Returns
    the state after the calls (``None`` when a symbol is missing)."""
    out: dict[str, bool | None] = {}
    try:
        q = _Quartz.get()
        q.cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        out["screen_recording"] = bool(q.cg.CGRequestScreenCaptureAccess())
    except (OSError, AttributeError):
        out["screen_recording"] = None
    try:
        cf = _Quartz.get().cf
        ax = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        vp = ctypes.c_void_p
        cf.CFStringCreateWithCString.restype = vp
        cf.CFStringCreateWithCString.argtypes = [vp, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFDictionaryCreate.restype = vp
        cf.CFDictionaryCreate.argtypes = [vp, ctypes.POINTER(vp), ctypes.POINTER(vp), ctypes.c_long, vp, vp]
        key = cf.CFStringCreateWithCString(None, b"AXTrustedCheckOptionPrompt", 0x08000100)
        yes = vp.in_dll(cf, "kCFBooleanTrue")
        keys = (vp * 1)(key)
        vals = (vp * 1)(yes.value)
        # the callback tables are structs exported by name: pass their addresses, not their first word
        kcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        vcb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        opts = cf.CFDictionaryCreate(None, keys, vals, 1, kcb, vcb)
        ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
        ax.AXIsProcessTrustedWithOptions.argtypes = [vp]
        out["accessibility"] = bool(ax.AXIsProcessTrustedWithOptions(opts))
    except (OSError, AttributeError, ValueError):
        out["accessibility"] = None
    return out


@dataclass
class QuartzCapture:
    """Captures one window (``CGWindowListCreateImage``). ``grab()`` -> (RGB frame, WindowInfo)."""

    window_id: int
    best_resolution: bool = True

    def grab(self) -> tuple[np.ndarray, WindowInfo]:
        q = _Quartz.get()
        win = next((w for w in q.windows() if w["id"] == self.window_id), None)
        offscreen = False
        if win is None:  # not on screen: on another Space, off-screen or minimised; the capture may still work
            win = next((w for w in q.windows(onscreen_only=False) if w["id"] == self.window_id), None)
            offscreen = True
            if win is None:
                raise RuntimeError(f"window {self.window_id} does not exist any more")
        null = _CGRect(_CGPoint(float("inf"), float("inf")), _CGSize(0.0, 0.0))
        opts = 1 | (8 if self.best_resolution else 16)  # ignore framing | best (or nominal) resolution
        img = q.cg.CGWindowListCreateImage(null, 8, self.window_id, opts)  # including window
        if not img:
            where = (f" (window not on screen: at ({win['x']:.0f}, {win['y']:.0f}) {win['w']:.0f}x{win['h']:.0f}, "
                     "another Space / off-screen / minimised)" if offscreen else "")
            raise RuntimeError("CGWindowListCreateImage returned NULL (Screen Recording permission? API removed?)"
                               + where)
        try:
            w, h = q.cg.CGImageGetWidth(img), q.cg.CGImageGetHeight(img)
            bpr = q.cg.CGImageGetBytesPerRow(img)
            if q.cg.CGImageGetBitsPerPixel(img) != 32:
                raise RuntimeError("unexpected pixel format")
            data = q.cg.CGDataProviderCopyData(q.cg.CGImageGetDataProvider(img))
            try:
                n = q.cf.CFDataGetLength(data)
                buf = ctypes.string_at(q.cf.CFDataGetBytePtr(data), n)
            finally:
                q.cf.CFRelease(data)
        finally:
            q.cf.CFRelease(img)
        frame = bgra_to_rgb(buf, w, h, bpr)
        scale = w / win["w"] if win["w"] else 1.0
        return frame, WindowInfo(win["x"], win["y"], win["w"], win["h"], scale, self.window_id, win["owner"],
                                 win["title"])


@dataclass
class ScreencaptureCapture:
    """Fallback: the ``screencapture`` CLI (``-l <window id>``); slow (about 0.1-0.3 s per frame)."""

    window_id: int

    def grab(self) -> tuple[np.ndarray, WindowInfo]:
        from bloonsim.screen.imaging import load_png

        win = next((w for w in list_windows() if w["id"] == self.window_id), None)
        if win is None:
            raise RuntimeError(f"window {self.window_id} is not on screen")
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            subprocess.run(["screencapture", "-x", "-o", "-l", str(self.window_id), path], check=True,
                           timeout=10)
            frame = load_png(path)
        finally:
            os.unlink(path)
        scale = frame.shape[1] / win["w"] if win["w"] else 1.0
        return frame, WindowInfo(win["x"], win["y"], win["w"], win["h"], scale, self.window_id, win["owner"],
                                 win["title"])


class NotArmed(RuntimeError):
    pass


@dataclass
class QuartzBackend:
    """Posts real mouse / keyboard events (HID event tap). ``armed=False`` refuses every event."""

    armed: bool = False
    hold: float = 0.02  # seconds between down and up

    def _q(self) -> _Quartz:
        if not self.armed:
            raise NotArmed("QuartzBackend is not armed (use the dry-run backend, or --live)")
        return _Quartz.get()

    def _mouse(self, kind: int, x: float, y: float, button: int = 0) -> None:
        q = self._q()
        ev = q.cg.CGEventCreateMouseEvent(None, kind, _CGPoint(float(x), float(y)), button)
        if not ev:
            raise RuntimeError("CGEventCreateMouseEvent failed")
        if kind in (1, 2, 3, 4):
            q.cg.CGEventSetIntegerValueField(ev, 1, 1)  # kCGMouseEventClickState
        q.cg.CGEventPost(0, ev)  # kCGHIDEventTap
        q.cf.CFRelease(ev)

    def move(self, x: float, y: float) -> None:
        self._mouse(5, x, y)  # kCGEventMouseMoved

    def down(self, x: float, y: float) -> None:
        self._mouse(1, x, y)

    def up(self, x: float, y: float) -> None:
        self._mouse(2, x, y)

    def click(self, x: float, y: float, button: str = "left") -> None:
        dn, upk, b = (1, 2, 0) if button == "left" else (3, 4, 1)
        self._mouse(5, x, y)
        self._mouse(dn, x, y, b)
        time.sleep(self.hold)
        self._mouse(upk, x, y, b)

    def key(self, name: str) -> None:
        q = self._q()
        code = KEYCODES.get(name.lower())
        if code is None:
            raise ValueError(f"no key code for {name!r}")
        for down in (True, False):
            ev = q.cg.CGEventCreateKeyboardEvent(None, code, down)
            q.cg.CGEventPost(0, ev)
            q.cf.CFRelease(ev)
            if down:
                time.sleep(self.hold)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)
