"""Memory route of the Battles TV screen detector (design ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` 1b.3).

The recorder (``tools/trace/recorder.cpp``, branch ``btv-memscreen``) keeps the game's screen tree in a 4 KiB POSIX
shared-memory segment, default ``/btdb_screen`` (``BTDB_TRACE_SCREEN``; ``off`` disables it). It is written from the
recorder's hook on ``CBloonsTD5Game::DrawView`` (the vtable slot ``-[NSGLView drawView]`` calls once per frame; its
base ``CApp::DrawView`` is the only caller of ``CScreenManager::Tick``, which is not virtual), after the original
returned: the ``CScreenManager`` at ``CApp+0x38``, its child list (``CBaseScreen+0xe0`` std::list, size ``+0xf0``),
each screen's name (``CBaseScreen+0x118``) and class (typeinfo name through ``vptr[-1]``). The top screen is the
manager's last child, exactly what ``CScreenManager::GetTopScreenName`` returns. Every offset is a static check of
``tools/trace/gen_layout.py`` (``app.*``, ``sm.*``, ``screen.*``).

Layout (little endian; ``ScrSeg`` in recorder.cpp, its ``static_assert`` offsets are pinned by the tests)::

    0    char[8] magic "BTDBSCR1"   8 u32 version (1)   12 u32 size (4096)
    16   u64 seq            2k+1 while snapshot k is written, 2k+2 when complete
    24   u64 frames         DrawView calls (heartbeat, outside the seqlock)
    32   u64 frame_wall_ns  CLOCK_UPTIME_RAW of the last DrawView (heartbeat)
    40   u64 change_wall_ns, 48 u32 changes          (snapshot from here on)
    52   u32 flags (FLAG_*), 56 u32 n_children, 60 u32 n_entries, 64 u32 top_index (0xffffffff none), 68 pad
    72   u64 top_ptr, 80 char[64] top_name, 144 char[64] top_class, 208 48 reserved bytes
    256  24 entries x 128: u8 depth, u8 flags (ENT_*), u16 n_children, u32 reserved, char[56] name, char[64] class

Entries are the pre-order walk of the manager's tree (depth 0 = its own children in list order; the last depth-0
entry is the top screen). The snapshot is published only when it changes; the heartbeat moves every frame, so a
stale heartbeat means the game is not drawing (frozen, quit, or the hook is gone).

The detector here only *labels*; the navigator clicks on the screen route's verdict: :func:`merge_votes` lets the
screen vote win every conflict and never makes a memory-only label clickable (a wrong click is the risk, a wrong
label is not). The class-to-state table (:data:`CLASS_STATES`) is the design's 1b table; which screen sits on top
in each situation (popups as children or siblings, the transition screen) is confirmed in the first recorded session
(D3), where the session log compares both votes on every transition.
"""

from __future__ import annotations

import mmap
import os
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

DEFAULT_NAME = "btdb_screen"
MAGIC = b"BTDBSCR1"
VERSION = 1
SIZE = 4096
MAX_ENTRIES = 24
MAX_DEPTH = 6
ENTRY_SIZE = 128
NAME_LEN = 56
CLASS_LEN = 64
TOP_LEN = 64
NO_TOP = 0xFFFFFFFF

#: ``flags`` bits (kScrFlag* in recorder.cpp)
FLAG_ACTIVE = 1 << 0
FLAG_DORMANT = 1 << 1
FLAG_NO_MANAGER = 1 << 2
FLAG_TRUNCATED = 1 << 3
#: entry ``flags`` bits (kScrEnt*)
ENT_NAME_CUT = 1 << 0
ENT_CLASS_CUT = 1 << 1
ENT_DEPTH_CUT = 1 << 2

#: byte offsets (``offsetof(ScrSeg, ...)`` in recorder.cpp)
OFF_MAGIC, OFF_VERSION, OFF_SIZE, OFF_SEQ, OFF_FRAMES, OFF_FRAME_WALL_NS = 0, 8, 12, 16, 24, 32
OFF_CHANGE_WALL_NS, OFF_CHANGES, OFF_FLAGS, OFF_N_CHILDREN, OFF_N_ENTRIES, OFF_TOP_INDEX = 40, 48, 52, 56, 60, 64
OFF_TOP_PTR, OFF_TOP_NAME, OFF_TOP_CLASS, OFF_ENTRIES = 72, 80, 144, 256
SNAPSHOT_END = OFF_ENTRIES + MAX_ENTRIES * ENTRY_SIZE  # 3328 = sizeof(ScrSeg)
assert SNAPSHOT_END == 3328 and SNAPSHOT_END <= SIZE

_HEAD = struct.Struct("<8sIIQQQQIIIIII")  # magic .. pad0 (72 bytes)
_ENTRY = struct.Struct(f"<BBHI{NAME_LEN}s{CLASS_LEN}s")
_U64 = struct.Struct("<Q")
_U32 = struct.Struct("<I")
assert _HEAD.size == OFF_TOP_PTR and _ENTRY.size == ENTRY_SIZE

UNKNOWN = "UNKNOWN"

#: navigator states by screen class (design section 1b, memory-route column); class names demangled
CLASS_STATES: dict[str, str] = {
    "CMainMenuScreen": "MAIN_MENU",
    "CLeaderboardScreen": "LEADERBOARD",
    "CPlayerStatsScreen": "PLAYER_STATS",
    "Replays::CReplaySelectScreen": "REPLAY_LIST",
    "CSpectateWaitScreen": "SPECTATE_WAIT",
    "CSpectatorHudScreen": "SPECTATING",
    "CEndGameScreen": "END_GAME",
    "CWinScreen": "END_GAME",
    "CGameOverScreen": "END_GAME",
    "CAlertScreen": "POPUP",
    "CConfirmationScreen": "POPUP",
    "CGenericInfoScreen": "POPUP",
    "CDisconnectScreen": "DISCONNECT",
    "CTransitionScreen": "LOADING",  # (the design's CLoadingScreen has no typeinfo in this build)
    "CLoginScreen": "LOGIN",
    "CAlreadyOnlineScreen": "LOGIN",
    # seen on the real client (tools/take_lobby_shots.py, first autonomous run 2026-11-01): the launch splash, and the
    # news / events panel the client puts on top of the main menu ~4 s after it appears (the main menu itself is
    # CMainMenuScreen with the children CTitleOverlayScreen and CPlayerStatsOverlayScreen)
    "CDGSplashScreen": "LOADING",
    "CEventsPanelPopup": "NEWS",
    # the cross-promotion ad ("Enjoying Bloons TD Battles? ... GET IT / BACK") the client opens after a match's HOME
    # (practice run 2026-11-02 22:02): dismissed like the news panel, with its BACK (never GET IT)
    "CCrossPromoPopup": "NEWS",
    # our own match on the real client (practice / arena runs 2026-11-02): CGameScreen on top with the HUD children
    # below; a CConfirmationScreen (POPUP) or CEndGameScreen (END_GAME) child outranks them, and a Battles TV replay's
    # CSpectatorHudScreen (SPECTATING) does too: GAME is the lowest priority, so the spectating states are unchanged
    "CGameScreen": "GAME",
    "CGameHudScreen_Tablet": "GAME",
    "CTowerSelectionScreen_Tablet": "GAME",
    "CIncomeBoostScreen_Tablet": "GAME",
    "CTowerUpgradeScreen_Tablet": "GAME",
    "CManualTargetScreen": "GAME",
    "CInGameBorders": "GAME",
}
#: which state wins when several screens of the top screen's subtree map to one (an overlay beats its host)
STATE_PRIORITY: tuple[str, ...] = ("DISCONNECT", "LOGIN", "POPUP", "NEWS", "END_GAME", "LOADING", "SPECTATE_WAIT",
                                   "SPECTATING", "REPLAY_LIST", "PLAYER_STATS", "LEADERBOARD", "MAIN_MENU", "GAME")


def demangle_class(name: str) -> str:
    """Itanium typeinfo name of a plain or nested class -> ``A::B`` (``15CMainMenuScreen`` -> ``CMainMenuScreen``,
    ``N7Replays19CReplaySelectScreenE`` -> ``Replays::CReplaySelectScreen``); anything else is returned unchanged."""
    s = name
    nested = s.startswith("N") and s.endswith("E")
    if nested:
        s = s[1:-1]
    parts, i = [], 0
    while i < len(s):
        m = re.match(r"\d+", s[i:])
        if not m:
            return name
        n = int(m.group(0))
        i += len(m.group(0))
        if n <= 0 or i + n > len(s):
            return name
        parts.append(s[i:i + n])
        i += n
    if not parts or (len(parts) > 1 and not nested):
        return name
    return "::".join(parts)


def mangle_class(name: str) -> str:
    """Inverse of :func:`demangle_class` (the typeinfo name the game carries for a class), for fixtures."""
    parts = name.split("::")
    body = "".join(f"{len(p)}{p}" for p in parts)
    return f"N{body}E" if len(parts) > 1 else body


def class_state(cls: str) -> str:
    """Navigator state of one screen class (mangled or not); :data:`UNKNOWN` when the table has none."""
    return CLASS_STATES.get(demangle_class(cls), UNKNOWN)


@dataclass(frozen=True)
class ScreenEntry:
    depth: int
    name: str
    cls: str  # as recorded (mangled typeinfo name)
    n_children: int = 0
    flags: int = 0

    @property
    def class_name(self) -> str:
        return demangle_class(self.cls)

    @property
    def state(self) -> str:
        return class_state(self.cls)


@dataclass(frozen=True)
class ScreenSnapshot:
    """One consistent read of the segment."""

    seq: int
    frames: int
    frame_wall_ns: int
    change_wall_ns: int
    changes: int
    flags: int
    n_children: int
    top_index: int
    top_ptr: int
    top_name: str
    top_class: str
    entries: tuple[ScreenEntry, ...] = field(default_factory=tuple)

    @property
    def active(self) -> bool:
        return bool(self.flags & FLAG_ACTIVE)

    @property
    def dormant(self) -> bool:
        return bool(self.flags & FLAG_DORMANT)

    @property
    def has_manager(self) -> bool:
        return not self.flags & FLAG_NO_MANAGER

    @property
    def truncated(self) -> bool:
        return bool(self.flags & FLAG_TRUNCATED)

    @property
    def top_class_name(self) -> str:
        return demangle_class(self.top_class)

    def top_subtree(self) -> tuple[ScreenEntry, ...]:
        """The top screen's entry and its descendants (pre-order: everything from ``top_index`` on, since the top is
        the manager's last child); only the top when it was not listed."""
        if self.top_index == NO_TOP or self.top_index >= len(self.entries):
            return (ScreenEntry(0, self.top_name, self.top_class),) if self.top_ptr else ()
        return self.entries[self.top_index:]

    def state(self) -> str:
        """The memory route's state label: the highest-priority state among the top screen's subtree (an overlay
        such as a popup over its host wins), :data:`UNKNOWN` when none maps (or there is no top screen)."""
        states = {e.state for e in self.top_subtree()} - {UNKNOWN}
        for s in STATE_PRIORITY:
            if s in states:
                return s
        return UNKNOWN

    def age_s(self, now_ns: int | None = None) -> float:
        """Seconds since the last frame's heartbeat (writer clock ``CLOCK_UPTIME_RAW``); inf before any frame."""
        if not self.frame_wall_ns:
            return float("inf")
        return ((now_ns if now_ns is not None else uptime_ns()) - self.frame_wall_ns) / 1e9


_UPTIME_CLOCK = getattr(time, "CLOCK_UPTIME_RAW", time.CLOCK_MONOTONIC)


def uptime_ns() -> int:
    """The writer's clock (``clock_gettime_nsec_np(CLOCK_UPTIME_RAW)``) in ns."""
    return time.clock_gettime_ns(_UPTIME_CLOCK)


def _cstr(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def _fixed(s: str, n: int) -> tuple[bytes, bool]:
    b = s.encode("utf-8")
    cut = len(b) > n - 1
    return b[: n - 1] + b"\0" * (n - min(len(b), n - 1)), cut


def parse_snapshot(buf: Any, seq: int | None = None) -> ScreenSnapshot:
    """Decode a copy of the segment (no consistency check: :meth:`ScreenReader.read` does that)."""
    (magic, version, size, sq, frames, fwall, cwall, changes, flags, n_children, n_entries, top_index,
     _pad) = _HEAD.unpack_from(buf, 0)
    if magic != MAGIC:
        raise ValueError(f"not a screen segment (magic {magic!r})")
    if version != VERSION:
        raise ValueError(f"screen segment version {version} (reader knows {VERSION})")
    (top_ptr,) = _U64.unpack_from(buf, OFF_TOP_PTR)
    top_name = _cstr(bytes(buf[OFF_TOP_NAME:OFF_TOP_NAME + TOP_LEN]))
    top_class = _cstr(bytes(buf[OFF_TOP_CLASS:OFF_TOP_CLASS + TOP_LEN]))
    ents = []
    for i in range(min(n_entries, MAX_ENTRIES)):
        depth, ef, nch, _r, name, cls = _ENTRY.unpack_from(buf, OFF_ENTRIES + i * ENTRY_SIZE)
        ents.append(ScreenEntry(depth, _cstr(name), _cstr(cls), nch, ef))
    return ScreenSnapshot(seq if seq is not None else sq, frames, fwall, cwall, changes, flags, n_children, top_index,
                          top_ptr, top_name, top_class, tuple(ents))


# ------------------------------------------------------------------------------------------------------------------
# reader
# ------------------------------------------------------------------------------------------------------------------
def _shm_open(name: str, flags: int) -> int:
    import _posixshmem  # CPython's POSIX shm (no resource tracker: attaching never unlinks the game's segment)

    return _posixshmem.shm_open("/" + name.lstrip("/"), flags, mode=0o600)


def unlink(name: str) -> bool:
    import _posixshmem

    try:
        _posixshmem.shm_unlink("/" + name.lstrip("/"))
        return True
    except FileNotFoundError:
        return False


class ScreenReader:
    """Read-only view of the segment. ``ScreenReader.attach(name)`` maps the recorder's segment (raises
    FileNotFoundError when the recorder is not running with the screen segment); ``ScreenReader(buffer)`` reads any
    buffer of the layout (tests, a saved copy)."""

    def __init__(self, buf: Any, *, owner: Any = None) -> None:
        self.buf = buf
        self._owner = owner

    @classmethod
    def attach(cls, name: str = DEFAULT_NAME) -> "ScreenReader":
        fd = _shm_open(name, os.O_RDONLY)
        try:
            m = mmap.mmap(fd, SIZE, prot=mmap.PROT_READ)
        finally:
            os.close(fd)
        return cls(m, owner=m)

    def close(self) -> None:
        if self._owner is not None and not self._owner.closed:
            self._owner.close()

    def __enter__(self) -> "ScreenReader":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def ready(self) -> bool:
        return bytes(self.buf[OFF_MAGIC:OFF_MAGIC + 8]) == MAGIC

    def read(self, retries: int = 50) -> ScreenSnapshot | None:
        """A consistent snapshot (seqlock: even ``seq``, unchanged across the copy), or None when the segment is not
        initialised yet or every one of ``retries`` attempts raced a write. The heartbeat fields are read with the
        copy (they are outside the seqlock: at worst one frame newer or older)."""
        if not self.ready():
            return None
        for _ in range(max(1, retries)):
            (s1,) = _U64.unpack_from(self.buf, OFF_SEQ)
            if s1 & 1:
                continue
            copy = bytes(self.buf[:SNAPSHOT_END])
            (s2,) = _U64.unpack_from(self.buf, OFF_SEQ)
            if s1 == s2:
                return parse_snapshot(copy, seq=s1)
        return None


# ------------------------------------------------------------------------------------------------------------------
# writer (Python mirror of recorder.cpp's screen_publish; tests and replays of recorded sessions)
# ------------------------------------------------------------------------------------------------------------------
class ScreenWriter:
    """Writes the layout exactly as the recorder does. ``ScreenWriter()`` writes into a private bytearray
    (``.buf``); ``ScreenWriter.create(name)`` creates a real segment (a stale one is unlinked first, as the recorder
    does) that :meth:`ScreenReader.attach` can map."""

    def __init__(self, buf: Any | None = None, *, name: str | None = None) -> None:
        self.buf = buf if buf is not None else bytearray(SIZE)
        self.name = name
        self.snapshots = 0
        self._last: bytes | None = None
        _HEAD.pack_into(self.buf, 0, b"\0" * 8, VERSION, SIZE, 0, 0, 0, 0, 0, 0, 0, 0, NO_TOP, 0)
        self.buf[OFF_MAGIC:OFF_MAGIC + 8] = MAGIC  # last: a reader waits for it

    @classmethod
    def create(cls, name: str) -> "ScreenWriter":
        unlink(name)
        fd = _shm_open(name, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        try:
            os.ftruncate(fd, SIZE)
            m = mmap.mmap(fd, SIZE)
        except BaseException:
            os.close(fd)
            unlink(name)
            raise
        os.close(fd)
        return cls(m, name=name)

    def close(self, unlink_segment: bool = True) -> None:
        if isinstance(self.buf, mmap.mmap) and not self.buf.closed:
            self.buf.close()
        if unlink_segment and self.name:
            unlink(self.name)

    def heartbeat(self, wall_ns: int | None = None) -> None:
        (frames,) = _U64.unpack_from(self.buf, OFF_FRAMES)
        _U64.pack_into(self.buf, OFF_FRAME_WALL_NS, uptime_ns() if wall_ns is None else wall_ns)
        _U64.pack_into(self.buf, OFF_FRAMES, frames + 1)

    @staticmethod
    def content(entries: Iterable[tuple[int, str, str] | tuple[int, str, str, int]], *, top: int | None = None,
                n_children: int | None = None, flags: int = FLAG_ACTIVE, top_ptr: int | None = None) -> bytes:
        """The snapshot bytes from ``flags`` to the end (offset 52..3328) for a pre-order tree ``entries`` of
        ``(depth, name, class[, n_children])`` (class mangled or plain: plain names are mangled). ``top``: index of
        the top screen (default: the last depth-0 entry); ``n_children``: the manager's list size (default: the
        number of depth-0 entries)."""
        ents = list(entries)
        if len(ents) > MAX_ENTRIES:
            ents = ents[:MAX_ENTRIES]
            flags |= FLAG_TRUNCATED
        out = bytearray(SNAPSHOT_END)
        roots = [i for i, e in enumerate(ents) if e[0] == 0]
        ti = top if top is not None else (roots[-1] if roots else NO_TOP)
        n_ch = n_children if n_children is not None else len(roots)
        tname = tcls = ""
        if ti != NO_TOP and ti < len(ents):
            tname, tcls = ents[ti][1], _as_mangled(ents[ti][2])
        tptr = top_ptr if top_ptr is not None else (0x1000 + 0x10 * ti if ti != NO_TOP else 0)
        _U32.pack_into(out, OFF_FLAGS, flags)
        _U32.pack_into(out, OFF_N_CHILDREN, n_ch)
        _U32.pack_into(out, OFF_N_ENTRIES, len(ents))
        _U32.pack_into(out, OFF_TOP_INDEX, ti)
        _U64.pack_into(out, OFF_TOP_PTR, tptr)
        out[OFF_TOP_NAME:OFF_TOP_NAME + TOP_LEN] = _fixed(tname, TOP_LEN)[0]
        out[OFF_TOP_CLASS:OFF_TOP_CLASS + TOP_LEN] = _fixed(tcls, TOP_LEN)[0]
        for i, e in enumerate(ents):
            depth, name, cls = e[0], e[1], _as_mangled(e[2])
            nch = e[3] if len(e) > 3 else _direct_children(ents, i)
            nb, ncut = _fixed(name, NAME_LEN)
            cb, ccut = _fixed(cls, CLASS_LEN)
            ef = (ENT_NAME_CUT if ncut else 0) | (ENT_CLASS_CUT if ccut else 0)
            _ENTRY.pack_into(out, OFF_ENTRIES + i * ENTRY_SIZE, depth, ef, min(nch, 0xFFFF), 0, nb, cb)
        return bytes(out[OFF_FLAGS:])

    def publish(self, content: bytes, wall_ns: int | None = None) -> bool:
        """Seqlock-publish ``content`` (offset 52 onward) when it differs from the last one; True when written."""
        if len(content) != SNAPSHOT_END - OFF_FLAGS:
            raise ValueError(f"content is {len(content)} bytes, expected {SNAPSHOT_END - OFF_FLAGS}")
        if self._last == content:
            return False
        k = self.snapshots
        _U64.pack_into(self.buf, OFF_SEQ, 2 * k + 1)
        _U64.pack_into(self.buf, OFF_CHANGE_WALL_NS, uptime_ns() if wall_ns is None else wall_ns)
        _U32.pack_into(self.buf, OFF_CHANGES, k + 1)
        self.buf[OFF_FLAGS:SNAPSHOT_END] = content
        _U64.pack_into(self.buf, OFF_SEQ, 2 * k + 2)
        self.snapshots = k + 1
        self._last = content
        return True

    def frame(self, entries: Iterable[tuple], wall_ns: int | None = None, **kw: Any) -> bool:
        """What one DrawView does: heartbeat, then publish the tree if it changed."""
        self.heartbeat(wall_ns)
        return self.publish(self.content(entries, **kw), wall_ns)


def _as_mangled(cls: str) -> str:
    """A plain class name -> its typeinfo name; an already mangled one unchanged."""
    return cls if not cls or demangle_class(cls) != cls else mangle_class(cls)


def _direct_children(ents: list[tuple], i: int) -> int:
    d, n = ents[i][0], 0
    for e in ents[i + 1:]:
        if e[0] <= d:
            break
        n += e[0] == d + 1
    return n


# ------------------------------------------------------------------------------------------------------------------
# vote merge (the navigator's view)
# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class MergedVote:
    """``state``: the label the navigator logs; ``clickable``: the navigator may click on it (only when the screen
    route recognised the state; a memory-only label never clicks); ``source``: ``agree`` | ``screen`` | ``memory`` |
    ``none``; ``conflict``: both routes knew a state and they differ (logged; the screen won)."""

    state: str
    clickable: bool
    source: str
    conflict: bool
    memory: str
    screen: str
    note: str = ""


def memory_vote(snap: ScreenSnapshot | None, *, now_ns: int | None = None, stale_s: float = 2.0) -> tuple[str, str]:
    """(state, why-not) of the memory route: :data:`UNKNOWN` with a reason when there is no usable snapshot (absent,
    dormant, no manager yet, heartbeat older than ``stale_s``)."""
    if snap is None:
        return UNKNOWN, "no screen segment"
    if snap.dormant:
        return UNKNOWN, "recorder dormant"
    if not snap.active:
        return UNKNOWN, "screen hook not armed"
    if not snap.has_manager:
        return UNKNOWN, "no CScreenManager yet"
    if snap.age_s(now_ns) > stale_s:
        return UNKNOWN, f"heartbeat {snap.age_s(now_ns):.1f} s old"
    st = snap.state()
    return st, "" if st != UNKNOWN else f"top screen {snap.top_class_name or snap.top_name!r} not in the table"


def merge_votes(memory: str | None, screen: str | None, *, memory_note: str = "") -> MergedVote:
    """Design 1b.3: memory first, screen second; on a conflict the screen wins (and it is logged); a state only the
    memory route sees is reported but not clickable (the screen route's UNKNOWN never clicks)."""
    m = memory or UNKNOWN
    s = screen or UNKNOWN
    if s != UNKNOWN and m != UNKNOWN:
        if s == m:
            return MergedVote(s, True, "agree", False, m, s)
        return MergedVote(s, True, "screen", True, m, s, f"memory says {m}, screen says {s}: screen wins")
    if s != UNKNOWN:
        return MergedVote(s, True, "screen", False, m, s, memory_note)
    if m != UNKNOWN:
        return MergedVote(m, False, "memory", False, m, s, "screen route did not recognise the state: no click")
    return MergedVote(UNKNOWN, False, "none", False, m, s, memory_note)
