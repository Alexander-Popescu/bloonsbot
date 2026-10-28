"""Read ``.btrace`` files (streaming) into :class:`Frame` objects.

>>> tr = Trace.open(path)
>>> tr.header["match"], tr.match          # header JSON and the ``match`` record
>>> for fr in tr.frames():                # in file order (slot 0 / slot 1 interleaved)
...     fr.slot, fr.tick, fr.player["cash"], len(fr.bloons)

Every record becomes a plain dict keyed by the schema field names. Name tables are complete on first access (one
metadata-only scan of the file): ``tr.typenames[0]`` (tower TypeNames, flag ``1 << i``), ``tr.typenames[1]``
(powers), ``tr.classes`` (vtable -> C++ class name), ``tr.setup(slot)`` (map, mode, loadout; version >= 2).
Version 4: ``fr.aircraft`` lists the slot's aircraft (each with ``"weapons"``); None for v1-v3 (``tr.has_aircraft``).
Version 6: ``fr.frame["round_end"]`` / ``["wall_ns"]`` (absent before v6: use ``.get``) and ``fr.netticks``, the
``nettick`` records written since the previous frame (empty before v6).
v7 addition (header still version 6): ``tr.player_names()`` / ``tr.players`` from the ``players`` records (None / empty
for older traces; ``tr.has_players``).
Version 8: ``tr.room()``, the arena room from the ``players`` record (None for v6 / v7 traces).
"""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from bloonsim.trace import format as F


class TraceFormatError(ValueError):
    pass


@dataclass
class Frame:
    """One slot's state at the end of one tick."""

    slot: int
    tick: int
    frame: dict[str, Any]
    player: dict[str, Any] | None = None
    round: dict[str, Any] | None = None
    timers: list[dict[str, Any]] = field(default_factory=list)
    powers: list[dict[str, Any]] = field(default_factory=list)
    waves: list[dict[str, Any]] = field(default_factory=list)
    bloons: list[dict[str, Any]] = field(default_factory=list)  # each with "statuses": [...]
    towers: list[dict[str, Any]] = field(default_factory=list)  # each with "weapons": [...]
    tasks: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False  # frame_end seen
    #: v4: CAircraftManager's aircraft in manager order, each with "weapons": [...]; None = not recorded (v1-v3)
    aircraft: list[dict[str, Any]] | None = None
    #: v6: the ``nettick`` records written after the previous frame (of any slot) and before this one, in order; each
    #: carries its own ``slot`` (the mirror the message updated). Empty for v1-v5 traces.
    netticks: list[dict[str, Any]] = field(default_factory=list)


_STRUCTS = {t: struct.Struct(s.fmt) for t, s in F.SCHEMAS.items()}


def decode_record(t: int, payload: bytes, schema: F.Schema | None = None,
                  st: struct.Struct | None = None) -> dict[str, Any]:
    """Payload -> dict (default schema: :data:`format.SCHEMAS`)."""
    s = schema or F.SCHEMAS[t]
    st = st or _STRUCTS.get(t) or struct.Struct(s.fmt)
    d = dict(zip(s.fields, st.unpack_from(payload, 0)))
    rest = payload[st.size:]
    if t == F.R_TYPENAMES:
        names, off = [], 0
        for _ in range(d["count"]):
            (ln,) = struct.unpack_from("<H", rest, off)
            names.append(rest[off + 2: off + 2 + ln].decode("utf-8", "replace"))
            off += 2 + ln
        d["names"] = names
    elif t == F.R_CLASS:
        d["name"] = rest[: d["name_len"]].decode("utf-8", "replace")
    elif t == F.R_NOTE:
        d["text"] = rest[: d["len"]].decode("utf-8", "replace")
    elif t == F.R_SETUP:
        d["map"] = rest[: d["map_len"]].decode("utf-8", "replace")
        off = d["map_len"]
        for key, n in (("rules", d["n_rules"]), ("towers", d["n_towers"]), ("powers", d["n_powers"])):
            out = []
            for _ in range(n):
                if off + 2 > len(rest):
                    break
                (ln,) = struct.unpack_from("<H", rest, off)
                out.append(rest[off + 2: off + 2 + ln].decode("utf-8", "replace"))
                off += 2 + ln
            d[key] = out
        gm = d["game_mode"]
        d["game_mode_name"] = F.GAME_MODES[gm] if 0 <= gm < len(F.GAME_MODES) else f"?{gm}"
    elif t == F.R_PLAYERS:  # v7 addition: n_players x [u16 len, bytes]; v8: room name, u64 crc, room icon
        names, off = [], 0
        for _ in range(d["n_players"]):
            if off + 2 > len(rest):
                break
            (ln,) = struct.unpack_from("<H", rest, off)
            names.append(rest[off + 2: off + 2 + ln].decode("utf-8", "replace"))
            off += 2 + ln
        d["names"] = names
        d["room_name"], d["room_crc"], d["room_icon"], d["has_room"] = "", 0, "", False
        if off + 12 <= len(rest):  # v8: u16 + name, u64, u16 + icon (a v6 / v7 record ends after the names)
            (ln,) = struct.unpack_from("<H", rest, off)
            if off + 2 + ln + 10 <= len(rest):
                d["room_name"] = rest[off + 2: off + 2 + ln].decode("utf-8", "replace")
                off += 2 + ln
                (d["room_crc"],) = struct.unpack_from("<Q", rest, off)
                off += 8
                (ln,) = struct.unpack_from("<H", rest, off)
                d["room_icon"] = rest[off + 2: off + 2 + ln].decode("utf-8", "replace")
                d["has_room"] = True
    return d


class FrameAssembler:
    """Feed decoded records in order; returns a :class:`Frame` at each ``frame_end``. ``aircraft``: the source
    records aircraft (format v4; frames then carry a list, possibly empty), else ``Frame.aircraft`` stays None.
    v6 ``nettick`` records seen outside a frame are kept and attached to the next frame (any slot:
    :attr:`Frame.netticks`); one inside a frame (not written by the recorder) joins that frame."""

    def __init__(self, aircraft: bool = True) -> None:
        self.cur: Frame | None = None
        self.aircraft = aircraft
        self._last_bloon: dict[str, Any] | None = None
        self._towers: dict[int, dict[str, Any]] = {}
        self._aircraft: dict[int, dict[str, Any]] = {}
        #: v6 nettick records waiting for the next frame
        self.pending_netticks: list[dict[str, Any]] = []

    def feed(self, t: int, d: dict[str, Any]) -> Frame | None:
        if t == F.R_FRAME:
            self.cur = Frame(slot=d["slot"], tick=d["tick"], frame=d, aircraft=[] if self.aircraft else None,
                             netticks=self.pending_netticks)
            self.pending_netticks = []
            self._last_bloon = None
            self._towers = {}
            self._aircraft = {}
            return None
        if t == F.R_NETTICK:
            (self.cur.netticks if self.cur is not None else self.pending_netticks).append(d)
            return None
        cur = self.cur
        if cur is None:
            return None
        if t == F.R_PLAYER:
            cur.player = d
        elif t == F.R_ROUND:
            cur.round = d
        elif t == F.R_TIMER:
            cur.timers.append(d)
        elif t == F.R_POWER:
            cur.powers.append(d)
        elif t == F.R_WAVE:
            cur.waves.append(d)
        elif t == F.R_BLOON:
            d["statuses"] = []
            cur.bloons.append(d)
            self._last_bloon = d
        elif t == F.R_STATUS:
            if self._last_bloon is not None and self._last_bloon["id"] == d["bloon_id"]:
                self._last_bloon["statuses"].append(d)
        elif t == F.R_TOWER:
            d["weapons"] = []
            cur.towers.append(d)
            self._towers[d["id"]] = d
        elif t == F.R_WEAPON:
            tw = self._towers.get(d["tower_id"])
            if tw is None:
                tw = self._aircraft.get(d["tower_id"])
            if tw is not None:
                tw["weapons"].append(d)
        elif t == F.R_AIRCRAFT:
            d["weapons"] = []
            if cur.aircraft is None:
                cur.aircraft = []
            cur.aircraft.append(d)
            self._aircraft[d["id"]] = d
        elif t == F.R_TASK:
            cur.tasks.append(d)
        elif t == F.R_FRAME_END:
            cur.complete = True
            self.cur = None
            return cur
        return None


def iter_raw_records(fh: BinaryIO) -> Iterator[tuple[int, bytes]]:
    """(type, payload) for every record after the header (``fh`` positioned after the header)."""
    buf = b""
    while True:
        h = fh.read(12)
        if not h:
            break
        if len(h) < 12 or h[:4] != F.CHUNK_MAGIC:
            raise TraceFormatError("bad chunk header (truncated trace?)")
        raw_len, comp_len = struct.unpack("<II", h[4:])
        comp = fh.read(comp_len)
        if len(comp) < comp_len:
            break  # truncated last chunk (game killed): stop at the last complete chunk
        data = zlib.decompress(comp)
        if len(data) != raw_len:
            raise TraceFormatError("chunk length mismatch")
        buf += data
        off = 0
        n = len(buf)
        while off + 8 <= n:
            t, _z, ln = struct.unpack_from("<HHI", buf, off)
            if off + 8 + ln > n:
                break
            yield t, buf[off + 8: off + 8 + ln]
            off += 8 + ln
        buf = buf[off:]
    if buf:
        raise TraceFormatError(f"{len(buf)} trailing bytes after the last record")


def read_header(fh: BinaryIO) -> dict[str, Any]:
    if fh.read(8) != F.MAGIC:
        raise TraceFormatError("not a btdb trace (bad magic)")
    (n,) = struct.unpack("<I", fh.read(4))
    hdr = json.loads(fh.read(n).decode("utf-8"))
    if hdr.get("format") != F.FORMAT_NAME:
        raise TraceFormatError(f"unexpected format {hdr.get('format')!r}")
    if int(hdr.get("version", 0)) not in F.SUPPORTED_VERSIONS:
        raise TraceFormatError(f"unsupported version {hdr.get('version')!r}")
    return hdr


#: records that only describe the trace (names, match, setup, notes, v7 players); :meth:`Trace.load_tables` reads
#: just these
_META = (F.R_MATCH, F.R_TYPENAMES, F.R_CLASS, F.R_NOTE, F.R_SETUP, F.R_PLAYERS)


class Trace:
    """A trace file. The name tables (``typenames``, ``typemodes``, ``classes``), ``match``, ``setups`` and
    ``notes`` are complete on first access: the first lookup scans the whole file once (metadata records only),
    so ``Names.of_trace(tr)`` works before any frame was read."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        with self.path.open("rb") as fh:
            self.header = read_header(fh)
        self.version = int(self.header.get("version", 1))
        self.schemas = F.schema_from_header(self.header)
        #: the trace records aircraft (format v4: the header declares the aircraft record)
        self.has_aircraft = F.R_AIRCRAFT in self.schemas
        #: the recorder wrote ``players`` records (v7 addition: the header declares type 24)
        self.has_players = F.R_PLAYERS in self.schemas
        if self.version < 3:  # a type the header does not declare has its old layout
            for t, s in F.LEGACY_V2.items():
                self.schemas.setdefault(t, s)
        if self.version < 6:
            for t, s in F.LEGACY_V5.items():
                self.schemas.setdefault(t, s)
        for t, s in F.SCHEMAS.items():
            self.schemas.setdefault(t, s)
        self._structs = {t: struct.Struct(s.fmt) for t, s in self.schemas.items()}
        self._match: dict[str, Any] | None = None
        self._typenames: dict[int, list[str]] = {}
        self._typemodes: dict[int, int] = {}
        self._classes: dict[int, str] = {}
        self._notes: list[str] = []
        self._setups: dict[int, list[dict[str, Any]]] = {}
        self._players: dict[int, list[dict[str, Any]]] = {}
        self._tables_loaded = False
        self.unknown_records = 0

    @classmethod
    def open(cls, path: str | Path) -> "Trace":
        return cls(path)

    # ---- metadata (complete on first access) ----
    def load_tables(self) -> None:
        """Read every metadata record once (idempotent). A damaged tail keeps what was read before it."""
        if self._tables_loaded:
            return
        notes: list[str] = []
        setups: dict[int, list[dict[str, Any]]] = {}
        players: dict[int, list[dict[str, Any]]] = {}
        try:
            with self.path.open("rb") as fh:
                read_header(fh)
                for t, payload in iter_raw_records(fh):
                    if t in _META and t in self.schemas:
                        self._absorb(t, self.decode(t, payload), notes, setups, players)
        except TraceFormatError:
            pass
        self._notes, self._setups, self._players = notes, setups, players
        self._tables_loaded = True

    def _absorb(self, t: int, d: dict[str, Any], notes: list[str] | None,
                setups: dict[int, list[dict[str, Any]]] | None,
                players: dict[int, list[dict[str, Any]]] | None = None) -> None:
        if t == F.R_PLAYERS:
            if players is not None:
                players.setdefault(d["slot"], []).append(d)
            return
        if t == F.R_MATCH:
            if self._match is None:
                self._match = d
        elif t == F.R_TYPENAMES:
            # re-sent whenever the engine's list grows: keep the longest (later lists extend earlier ones)
            if len(d["names"]) >= len(self._typenames.get(d["category"], [])):
                self._typenames[d["category"]] = d["names"]
                self._typemodes[d["category"]] = d.get("mode", 0)
        elif t == F.R_CLASS:
            self._classes[d["vtable"]] = d["name"]
        elif t == F.R_NOTE:
            if notes is not None:
                notes.append(d["text"])
        elif t == F.R_SETUP:
            if setups is not None:
                setups.setdefault(d["slot"], []).append(d)

    @property
    def match(self) -> dict[str, Any] | None:
        self.load_tables()
        return self._match

    @property
    def typenames(self) -> dict[int, list[str]]:
        self.load_tables()
        return self._typenames

    @property
    def typemodes(self) -> dict[int, int]:
        self.load_tables()
        return self._typemodes

    @property
    def classes(self) -> dict[int, str]:
        self.load_tables()
        return self._classes

    @property
    def notes(self) -> list[str]:
        self.load_tables()
        return self._notes

    @property
    def setups(self) -> dict[int, list[dict[str, Any]]]:
        """slot -> every ``setup`` record of that slot in file order (empty for version-1 traces)."""
        self.load_tables()
        return self._setups

    def setup(self, slot: int) -> dict[str, Any] | None:
        """The first ``setup`` record of ``slot`` (the configuration the match started with), or None."""
        s = self.setups.get(slot)
        return s[0] if s else None

    @property
    def players(self) -> dict[int, list[dict[str, Any]]]:
        """slot -> every v7 ``players`` record of that slot in file order (each with ``names``); empty when the
        recorder did not write them (traces before the btv-memscreen recorder)."""
        self.load_tables()
        return self._players

    def player_names(self, slot: int | None = None) -> list[str] | None:
        """The match's two player names (SMatchMetadata, metadata slot order) from the first ``players`` record of
        ``slot`` (default: the lowest slot that has one); None when the trace has no ``players`` record. Names are
        empty strings outside Battles TV (the metadata is only filled by ``CGameScreen::EnterSpectateGame``)."""
        p = self.players
        if slot is None:
            slot = min(p) if p else None
        recs = p.get(slot) if slot is not None else None
        return list(recs[0]["names"]) if recs else None

    def room(self, slot: int | None = None) -> dict[str, Any] | None:
        """The match's arena room (v8 ``players`` record: SMatchMetadata ``match_room_name`` / ``match_room_crc`` /
        ``match_room_icon``) as ``{"name", "crc", "icon"}`` from the first ``players`` record of ``slot`` (default: the
        lowest slot that has one); None when the trace has no v8 room fields (v6 / v7 traces). The keys are optional
        in the replay's metadata, so a v8 trace can carry empty strings / 0."""
        p = self.players
        if slot is None:
            slot = min(p) if p else None
        recs = p.get(slot) if slot is not None else None
        if not recs or not recs[0].get("has_room"):
            return None
        r = recs[0]
        return {"name": r["room_name"], "crc": int(r["room_crc"]), "icon": r["room_icon"]}

    # ---- decoding ----
    def decode(self, t: int, payload: bytes) -> dict[str, Any]:
        return decode_record(t, payload, self.schemas[t], self._structs[t])

    def records(self) -> Iterator[tuple[int, dict[str, Any]]]:
        """Every decoded record in file order (also fills the name tables, if not loaded yet)."""
        loaded = self._tables_loaded
        with self.path.open("rb") as fh:
            read_header(fh)
            for t, payload in iter_raw_records(fh):
                if t not in self.schemas:
                    self.unknown_records += 1
                    continue
                d = self.decode(t, payload)
                if not loaded and t in _META:
                    self._absorb(t, d, None, None)
                yield t, d

    def frames(self, slot: int | None = None) -> Iterator[Frame]:
        """Complete frames in file order (optionally one slot only). ``Frame.aircraft`` is a list in a trace that
        records aircraft (v4), else None."""
        fa = FrameAssembler(aircraft=self.has_aircraft)
        for t, d in self.records():
            fr = fa.feed(t, d)
            if fr is not None and (slot is None or fr.slot == slot):
                yield fr

    # ---- names ----
    def tower_name(self, flag: int) -> str:
        return flag_name(self.typenames.get(F.CAT_TOWERS, []), flag, self.typemodes.get(F.CAT_TOWERS, 0))

    def power_name(self, flag: int) -> str:
        return flag_name(self.typenames.get(F.CAT_POWERS, []), flag, self.typemodes.get(F.CAT_POWERS, 0))


def flag_name(names: list[str], flag: int, mode: int = 0) -> str:
    """Name for a flag-string value: ``1 << i`` (category mode 0) or the index ``i`` (other modes);
    ``?<flag>`` when unknown (CFlagStringConvertor::StringToFlag 0x100029c08)."""
    if mode:
        return names[flag] if 0 <= flag < len(names) else f"?{flag:#x}"
    if flag > 0 and flag & (flag - 1) == 0:
        i = flag.bit_length() - 1
        if i < len(names):
            return names[i]
    return f"?{flag:#x}"
