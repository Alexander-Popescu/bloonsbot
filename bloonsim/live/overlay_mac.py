"""The overlay's window on macOS: AppKit through ctypes and the Objective-C runtime (no PyObjC).  [IO]

A borderless ``NSWindow``, transparent (not opaque, clear background, no shadow), at the floating window level,
**on the one Space it is created on** (collection behaviour managed + full-screen auxiliary: never "join all
Spaces"; start the overlay while the game's Space is the active one), **click-through** (``setIgnoresMouseEvents: YES``: every mouse event goes
to the window below, i.e. the game, as if the overlay were not there). The app is an *accessory* (no Dock icon, no
menu bar) and never activates itself, so the game keeps the keyboard focus. The frame is drawn as a ``CGImage`` set
on the content view's layer (``CALayer.contents``, actions disabled), at the window's backing scale.

Why the game cannot see it: the window is composited by the WindowServer above the game's window; the game's own
OpenGL view never contains its pixels (``CGWindowListCreateImage`` with the game's window id, the bot's capture, does
not either), it receives no event from it, and this process never touches the game process (no input, no memory, no
activation). The game binary imports no window-list API (``nm -u game_data/bin/BTDB-Steam``: no
``CGWindowList*``); a window list would show a window owned by ``Python``.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import Any

_vp = ctypes.c_void_p
_objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
_appkit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")
_qc = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/QuartzCore.framework/QuartzCore")
_cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
_cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_objc.objc_getClass.restype = _vp
_objc.objc_getClass.argtypes = [ctypes.c_char_p]
_objc.sel_registerName.restype = _vp
_objc.sel_registerName.argtypes = [ctypes.c_char_p]
_MSG = ctypes.cast(_objc.objc_msgSend, _vp).value


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


_cg.CGMainDisplayID.restype = ctypes.c_uint32
_cg.CGDisplayBounds.restype = CGRect
_cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
_cg.CGColorSpaceCreateDeviceRGB.restype = _vp
_cg.CGDataProviderCreateWithCFData.restype = _vp
_cg.CGDataProviderCreateWithCFData.argtypes = [_vp]
_cg.CGImageCreate.restype = _vp
_cg.CGImageCreate.argtypes = [ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                              _vp, ctypes.c_uint32, _vp, _vp, ctypes.c_bool, ctypes.c_int32]
_cg.CGImageRelease.argtypes = [_vp]
_cg.CGDataProviderRelease.argtypes = [_vp]
_cf.CFDataCreate.restype = _vp
_cf.CFDataCreate.argtypes = [_vp, ctypes.c_char_p, ctypes.c_long]
_cf.CFRelease.argtypes = [_vp]

_PROTOS: dict[tuple, Any] = {}


def _cls(name: str) -> int:
    return _objc.objc_getClass(name.encode())


def _sel(name: str) -> int:
    return _objc.sel_registerName(name.encode())


def msg(obj: Any, sel: str, *args: Any, restype: Any = _vp, argtypes: tuple = ()) -> Any:
    """``objc_msgSend(obj, sel, *args)`` with an exact prototype (arm64 needs it)."""
    key = (restype, argtypes)
    f = _PROTOS.get(key)
    if f is None:
        f = _PROTOS[key] = ctypes.CFUNCTYPE(restype, _vp, _vp, *argtypes)(_MSG)
    return f(obj, _sel(sel), *args)


#: NSWindow constants
BORDERLESS = 0
BUFFERED = 2
#: NSFloatingWindowLevel: above the game's normal window (not a status / utility level, which macOS shows on every
#: Space)
FLOATING_LEVEL = 3
#: NSWindowCollectionBehavior bits
CAN_JOIN_ALL_SPACES, MOVE_TO_ACTIVE_SPACE, MANAGED, FULL_SCREEN_AUXILIARY = 1 << 0, 1 << 1, 1 << 2, 1 << 8
#: managed (the window stays on the ONE Space it was created on: the game's; owner 2026-11-02, the first build joined
#: every Space) + full-screen auxiliary (it may sit over a full-screen game); never canJoinAllSpaces / moveToActiveSpace
COLLECTION = MANAGED | FULL_SCREEN_AUXILIARY
ACCESSORY = 1
ALPHA_PREMULTIPLIED_LAST = 1
EVENT_MASK_ANY = 0xFFFFFFFFFFFFFFFF


def primary_height() -> float:
    """The height of the display whose top-left is the global origin (CG and AppKit share it)."""
    return float(_cg.CGDisplayBounds(_cg.CGMainDisplayID()).size.height)


class OverlayWindow:
    """The overlay's window (module docstring). :meth:`show` places it on a CG global rectangle, :meth:`draw` sets an
    RGBA PIL image (premultiplied on the way), :meth:`pump` handles AppKit's events (call it every frame)."""

    def __init__(self) -> None:
        self.pool = msg(msg(_cls("NSAutoreleasePool"), "alloc"), "init")
        self.app = msg(_cls("NSApplication"), "sharedApplication")
        msg(self.app, "setActivationPolicy:", ACCESSORY, restype=ctypes.c_bool, argtypes=(ctypes.c_long,))
        msg(self.app, "finishLaunching", restype=None)
        rect = CGRect(CGPoint(0, 0), CGSize(100, 100))
        w = msg(_cls("NSWindow"), "alloc")
        self.win = msg(w, "initWithContentRect:styleMask:backing:defer:", rect, BORDERLESS, BUFFERED, False,
                       argtypes=(CGRect, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool))
        void = dict(restype=None)
        msg(self.win, "setReleasedWhenClosed:", False, argtypes=(ctypes.c_bool,), **void)
        msg(self.win, "setOpaque:", False, argtypes=(ctypes.c_bool,), **void)
        msg(self.win, "setBackgroundColor:", msg(_cls("NSColor"), "clearColor"), argtypes=(_vp,), **void)
        msg(self.win, "setHasShadow:", False, argtypes=(ctypes.c_bool,), **void)
        msg(self.win, "setIgnoresMouseEvents:", True, argtypes=(ctypes.c_bool,), **void)
        msg(self.win, "setLevel:", FLOATING_LEVEL, argtypes=(ctypes.c_long,), **void)
        msg(self.win, "setMovable:", False, argtypes=(ctypes.c_bool,), **void)
        msg(self.win, "setCollectionBehavior:", COLLECTION, argtypes=(ctypes.c_ulong,), **void)
        msg(self.win, "setTitle:", _nsstring("bloonsBot overlay"), argtypes=(_vp,), **void)
        view = msg(self.win, "contentView")
        msg(view, "setWantsLayer:", True, argtypes=(ctypes.c_bool,), **void)
        self.layer = msg(view, "layer")
        msg(self.layer, "setContentsGravity:", _vp.in_dll(_qc, "kCAGravityResize"), argtypes=(_vp,), **void)
        self.cs = _cg.CGColorSpaceCreateDeviceRGB()
        self.visible = False
        self.rect: tuple[float, float, float, float] | None = None
        self.mode = _vp.in_dll(_appkit, "NSDefaultRunLoopMode")
        self.past = msg(_cls("NSDate"), "distantPast")

    @property
    def click_through(self) -> bool:
        return bool(msg(self.win, "ignoresMouseEvents", restype=ctypes.c_bool))

    @property
    def collection_behavior(self) -> int:
        return int(msg(self.win, "collectionBehavior", restype=ctypes.c_ulong))

    @property
    def level(self) -> int:
        return int(msg(self.win, "level", restype=ctypes.c_long))

    @property
    def active(self) -> bool:
        """This app is the active one (it must never be: the game keeps the focus)."""
        return bool(msg(self.app, "isActive", restype=ctypes.c_bool))

    @staticmethod
    def frontmost_pid() -> int:
        ws = msg(_cls("NSWorkspace"), "sharedWorkspace")
        app = msg(ws, "frontmostApplication")
        return int(msg(app, "processIdentifier", restype=ctypes.c_int)) if app else -1

    @property
    def backing_scale(self) -> float:
        return float(msg(self.win, "backingScaleFactor", restype=ctypes.c_double))

    def window_number(self) -> int:
        return int(msg(self.win, "windowNumber", restype=ctypes.c_long))

    def screen_rect(self) -> tuple[float, float, float, float]:
        r = _cg.CGDisplayBounds(_cg.CGMainDisplayID())
        return r.origin.x, r.origin.y, r.size.width, r.size.height

    def show(self, rect: tuple[float, float, float, float]) -> None:
        """Place the window on ``rect`` (CG global points, top-left origin) and order it front without activating."""
        from bloonsim.live.overlay import appkit_frame

        x, y, w, h = appkit_frame(rect, primary_height())
        cur = msg(self.win, "frame", restype=CGRect)
        if rect != self.rect or max(abs(cur.origin.x - x), abs(cur.origin.y - y), abs(cur.size.width - w),
                                    abs(cur.size.height - h)) > 0.5:
            # (also when something else moved it: a window manager; the overlay must sit exactly on the game)
            msg(self.win, "setFrame:display:", CGRect(CGPoint(x, y), CGSize(w, h)), False,
                argtypes=(CGRect, ctypes.c_bool), restype=None)
            self.rect = rect
        if not self.visible:
            msg(self.win, "orderFrontRegardless", restype=None)
            self.visible = True

    def hide(self) -> None:
        if self.visible:
            msg(self.win, "orderOut:", None, argtypes=(_vp,), restype=None)
            self.visible = False

    def draw(self, img: Any) -> None:
        """Set an RGBA PIL image as the window's content (scaled to the window; its pixel size should be the window's
        points x the backing scale)."""
        im = img.convert("RGBa")  # premultiplied alpha
        w, h = im.size
        raw = im.tobytes()
        data = _cf.CFDataCreate(None, raw, len(raw))
        prov = _cg.CGDataProviderCreateWithCFData(data)
        cgimg = _cg.CGImageCreate(w, h, 8, 32, 4 * w, self.cs, ALPHA_PREMULTIPLIED_LAST, prov, None, False, 0)
        try:
            ca = _cls("CATransaction")
            msg(ca, "begin", restype=None)
            msg(ca, "setDisableActions:", True, argtypes=(ctypes.c_bool,), restype=None)
            msg(self.layer, "setContents:", cgimg, argtypes=(_vp,), restype=None)
            msg(ca, "commit", restype=None)
        finally:
            _cg.CGImageRelease(cgimg)
            _cg.CGDataProviderRelease(prov)
            _cf.CFRelease(data)

    def pump(self) -> None:
        """Handle the pending AppKit events (none is ours to act on: the window ignores the mouse), then drain the
        autorelease pool."""
        while True:
            ev = msg(self.app, "nextEventMatchingMask:untilDate:inMode:dequeue:", EVENT_MASK_ANY, self.past,
                     self.mode, True, argtypes=(ctypes.c_ulonglong, _vp, _vp, ctypes.c_bool))
            if not ev:
                break
            msg(self.app, "sendEvent:", ev, argtypes=(_vp,), restype=None)
        msg(self.pool, "drain", restype=None)
        self.pool = msg(msg(_cls("NSAutoreleasePool"), "alloc"), "init")

    def close(self) -> None:
        self.hide()
        msg(self.win, "close", restype=None)
        self.pump()


def _nsstring(s: str) -> int:
    return msg(_cls("NSString"), "stringWithUTF8String:", s.encode(), argtypes=(ctypes.c_char_p,))
