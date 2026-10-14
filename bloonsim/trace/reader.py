"""Read ``.btrace`` files (streaming) into :class:`Frame` objects.

>>> tr = Trace.open(path)
>>> tr.header["match"], tr.match          # header JSON and the ``match`` record
>>> for fr in tr.frames():                # in file order (slot 0 / slot 1 interleaved)
...     fr.slot, fr.tick, fr.player["cash"], len(fr.bloons)

Every record becomes a plain dict keyed by the schema field names. Names are resolved on the fly:
``tr.typenames[0]`` (tower TypeNames, flag ``1 << i``), ``tr.typenames[1]`` (powers), ``tr.classes`` (vtable ->
C++ class name).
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
    return d


class FrameAssembler:
    """Feed decoded records in order; returns a :class:`Frame` at each ``frame_end``."""

    def __init__(self) -> None:
        self.cur: Frame | None = None
        self._last_bloon: dict[str, Any] | None = None
        self._towers: dict[int, dict[str, Any]] = {}

    def feed(self, t: int, d: dict[str, Any]) -> Frame | None:
        if t == F.R_FRAME:
            self.cur = Frame(slot=d["slot"], tick=d["tick"], frame=d)
            self._last_bloon = None
            self._towers = {}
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
            if tw is not None:
                tw["weapons"].append(d)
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
    if int(hdr.get("version", 0)) != F.VERSION:
        raise TraceFormatError(f"unsupported version {hdr.get('version')!r}")
    return hdr


class Trace:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        with self.path.open("rb") as fh:
            self.header = read_header(fh)
        self.schemas = F.schema_from_header(self.header) or dict(F.SCHEMAS)
        for t, s in F.SCHEMAS.items():
            self.schemas.setdefault(t, s)
        self._structs = {t: struct.Struct(s.fmt) for t, s in self.schemas.items()}
        self.match: dict[str, Any] | None = None
        self.typenames: dict[int, list[str]] = {}
        self.typemodes: dict[int, int] = {}
        self.classes: dict[int, str] = {}
        self.notes: list[str] = []
        self.unknown_records = 0

    @classmethod
    def open(cls, path: str | Path) -> "Trace":
        return cls(path)

    # ---- decoding ----
    def decode(self, t: int, payload: bytes) -> dict[str, Any]:
        return decode_record(t, payload, self.schemas[t], self._structs[t])

    def records(self) -> Iterator[tuple[int, dict[str, Any]]]:
        """Every decoded record in file order (also updates match/typenames/classes/notes)."""
        with self.path.open("rb") as fh:
            read_header(fh)
            for t, payload in iter_raw_records(fh):
                if t not in self.schemas:
                    self.unknown_records += 1
                    continue
                d = self.decode(t, payload)
                if t == F.R_MATCH:
                    self.match = d
                elif t == F.R_TYPENAMES:
                    self.typenames[d["category"]] = d["names"]
                    self.typemodes[d["category"]] = d.get("mode", 0)
                elif t == F.R_CLASS:
                    self.classes[d["vtable"]] = d["name"]
                elif t == F.R_NOTE:
                    self.notes.append(d["text"])
                yield t, d

    def frames(self, slot: int | None = None) -> Iterator[Frame]:
        """Complete frames in file order (optionally one slot only)."""
        fa = FrameAssembler()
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
