"""The ``.btrace`` binary format (written by ``tools/trace/recorder.cpp`` and by :mod:`bloonsim.trace.writer`).

Layout::

    b"BTDBTRC1"  u32 json_len  header JSON (utf-8)
    repeated:  b"CHNK"  u32 raw_len  u32 comp_len  zlib(records)

Each record is ``u16 type, u16 0, u32 len, payload``; payload starts with the fixed struct ``fmt`` of its type
(little endian, no padding), and the variable-size types (typenames, class, note) append bytes after it.
The header carries the schema (``records``: type, name, fmt, fields), so readers use the header and only fall
back to :data:`SCHEMAS`. Keep this table in sync with ``kSchemas`` in recorder.cpp (the tests check it).

Frames: one snapshot of one slot = records between ``frame`` and ``frame_end``. Semantics: the state at the end of
tick ``tick`` of that slot (after ``CGame::Process`` and the controller ``FixedProcess``), which equals the sim
state after ``Match.step`` with ``state.tick == tick + 1``.

Versions: 1 = no ``setup`` record; 2 = adds the ``setup`` record (one per slot, before that slot's first frame and
again if the slot's CGameProfile is replaced): map name, field side, game mode / type / difficulty, the rule (mode
file) names and the slot's tower and power loadout. Readers accept every version in :data:`SUPPORTED_VERSIONS`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"BTDBTRC1"
CHUNK_MAGIC = b"CHNK"
FORMAT_NAME = "btdb-trace"
VERSION = 2
SUPPORTED_VERSIONS = (1, 2)

R_MATCH = 1
R_TYPENAMES = 2
R_CLASS = 3
R_SETUP = 4
R_FRAME = 10
R_PLAYER = 11
R_ROUND = 12
R_TIMER = 13
R_POWER = 14
R_WAVE = 15
R_BLOON = 16
R_STATUS = 17
R_TOWER = 18
R_WEAPON = 19
R_TASK = 20
R_FRAME_END = 21
R_NOTE = 30

#: typenames categories (trace-level, not engine categories)
CAT_TOWERS = 0
CAT_POWERS = 1


@dataclass(frozen=True)
class Schema:
    type: int
    name: str
    fmt: str
    fields: tuple[str, ...]

    @property
    def size(self) -> int:
        return struct.calcsize(self.fmt)


def _s(t: int, name: str, fmt: str, fields: str) -> Schema:
    f = tuple(fields.split())
    assert len(struct.unpack(fmt, bytes(struct.calcsize(fmt)))) == len(f), name
    return Schema(t, name, fmt, f)


SCHEMAS: dict[int, Schema] = {s.type: s for s in (
    _s(R_MATCH, "match", "<IiBBBBIIQQQfffffffffQQBB",
       "match_index local_slot spectating online_flag skip_connection ghost screen_w screen_h gs game0 game1 step "
       "rect0_a rect0_b rect0_c rect0_d rect1_a rect1_b rect1_c rect1_d ctrl_vtable0 ctrl_vtable1 simtype0 simtype1"),
    _s(R_TYPENAMES, "typenames", "<III", "category count mode"),
    _s(R_CLASS, "class", "<QH", "vtable name_len"),
    _s(R_SETUP, "setup", "<BBHiiiiHHHH",
       "slot pad0 pad1 side game_mode game_type difficulty map_len n_rules n_towers n_powers"),
    _s(R_FRAME, "frame", "<BBBBIdffffIII",
       "slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers n_tasks"),
    _s(R_PLAYER, "player", "<ddfifdfB",
       "cash income income_mult lives income_timer net_income_timer global_cd clock_started"),
    _s(R_ROUND, "round", "<iBBHfiIIIffII",
       "round active spawning pad window rbe rf_round rf_rng bm_rng cell_w cell_h n_sent n_queue2"),
    _s(R_TIMER, "timer", "<ffI", "threshold elapsed round"),
    _s(R_POWER, "power", "<Qfq", "key elapsed uses"),
    _s(R_WAVE, "wave", "<BBBBIIIffIffIQ",
       "queue camo regen sent index bloon_type count raw_interval duration id interval timer n_mods ptr"),
    _s(R_BLOON, "bloon", "<IIfffff8sIBBHQI",
       "id type x y distance health max_health flags immunity removed n_status pad status_mask path_index"),
    _s(R_STATUS, "status", "<IIQQffiBBH", "bloon_id pad type vtable duration remaining layers expired pad2 pad3"),
    _s(R_TOWER, "tower", "<IQffIIIIIIBBBBQI",
       "id type x y ul0 ul1 spent target_mode rng shots removed hand n_slots pad vtable n_children"),
    _s(R_WEAPON, "weapon", "<IBBBBIfIfffiiIIQ",
       "tower_id slot slot_enabled enabled manual state timer target_id fire_delay cooldown range ammo_cap ammo_left "
       "max_shots shots vtable"),
    _s(R_TASK, "task", "<QIBBHIffffiIIffIQ",
       "vtable owner_tower_id dead is_projectile pad id x y px py pierce hits target_id elapsed lifetime collision "
       "ptr"),
    _s(R_FRAME_END, "frame_end", "<BI", "slot tick"),
    _s(R_NOTE, "note", "<H", "len"),
)}

#: types whose payload continues after the fixed struct
VARIABLE = {R_TYPENAMES, R_CLASS, R_NOTE, R_SETUP}

#: eGameModes (ToString(eGameModes) 0x100246fc2, table eGameModesStrings 0x100c0ad30); ``setup.game_mode``
GAME_MODES = ("Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox")

#: CBloon flags byte (record field ``flags``, 8 raw bytes from CBloon+0x2f8): index 4 = popped (+0x2fc)
BLOON_FLAG_POPPED_BYTE = 4

#: CWeapon+0x60 states (same numbering as bloonsim.engine.towers.WeaponPhase)
WEAPON_STATES = {0: "windup", 1: "cooldown", 2: "idle"}


def schema_from_header(header: dict) -> dict[int, Schema]:
    """Schemas declared in a trace header (field names are the words before any parenthesis)."""
    out: dict[int, Schema] = {}
    for r in header.get("records", []):
        fields = str(r["fields"]).split("(")[0].split()
        out[int(r["type"])] = Schema(int(r["type"]), str(r["name"]), str(r["fmt"]), tuple(fields))
    return out


def header_records() -> list[dict]:
    """Schema list for a header written by Python."""
    return [{"type": s.type, "name": s.name, "fmt": s.fmt, "fields": " ".join(s.fields)} for s in SCHEMAS.values()]
