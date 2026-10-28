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
file) names and the slot's tower and power loadout; 3 = appends to ``tower`` the manual target point
(``manual_x/y``, CBaseTower+0x264/+0x268, set by SetManualTargetPosition @0x1002b2430), the facing ``angle``
(+0xbc, degrees), the launch offset (``launch_x/y`` +0x2d8/+0x2dc, ``launch_rot`` +0x2e0 radians; launch point =
tower + |offset| * (cos, sin)(angle * pi / 180 + launch_rot)) and ``manual_dirty`` (+0x108), and to ``player`` the
local cursor (CInput at gsp+0x18, touch 0: ``touch_state`` mask, ``cursor_x/y`` = GetPosition type 1, the point
hover collection and manual aim use; ``touch0``/``touch2`` = types 0 / 2; NaN when ``has_input`` is 0). New fields
are appended, so the header schema of an older trace decodes it; records of older versions lack the new keys.
4 = adds the ``aircraft`` record: every ``CAircraft`` of the slot's ``CAircraftManager`` (gsp+0x108, manager order =
processing order), written after the towers, each followed by its own ``weapon`` records (``tower_id`` = the
aircraft's id): position, rotation ``angle`` (+0xbc), flight ``mode`` (+0x340, :data:`FLIGHT_MODES`), the movement
target ``target_x/y`` (+0x380: in FollowPlayer the cursor the owner's client applied, ``CAircraftManager::Input``
@0x100101ebc; on a mirror the value of network event 27), path / patrol / pursuit / curve state, ``radius`` and
``speed``, the parent tower (``parent_id``, +0x428) and the aircraft's position in its +0x128 list. A trace whose
header declares no ``aircraft`` record (v1-v3) recorded none: :attr:`reader.Frame.aircraft` is None for it.
5 = appends ``balance`` to ``weapon``: the banked money of a bank weapon, ``CWeapon+0x174`` (a
``CCryptVar<unsigned int>`` named "W_M": ``CWeapon::AddFunds`` @0x10036e1d8 adds to it and caps it at ``MaxMoney``
+0x16c, ``CWeapon::GivePlayerBankedMoney`` @0x10036e23c pays it out and zeroes it, the round-start handler
@0x10036c9b4 applies ``InterestMultiplier`` +0x170), written as a float (exact: the value is an integer below 2^24);
NaN for a weapon whose ``MaxMoney`` is 0 (not a bank). A v1-v4 weapon record has no ``balance`` key (decoded through
its header schema); :func:`view.canonical` reads it as NaN = not recorded.
6 = appends to ``frame`` the round-ended flag ``round_end`` (CGame+0xe17: set by ``CGame::HandleEvent(CRoundEndedEvent*)``
@0x10021795b, cleared by ``HandleEvent(CRoundStartedEvent*)`` @0x1002178af, tested by the round-end check of
``CGame::ProcessGame`` @0x100214828 = the engine's ``completed_at is not None``) and ``wall_ns``
(``clock_gettime_nsec_np(CLOCK_UPTIME_RAW)`` taken right after the slot's ``FixedProcess`` returned; 0 in a sim
export), and adds the ``nettick`` record: one per ``CGameNetTickMessage`` handled by ``CGameScreen::HandleGameNetTick``
@0x1004dc122 (hooked through its ``INetworkEventDelegate`` vtable entry, ``source`` 0; ``source`` 1 = detected from the
state, reserved). It is written between frames; :class:`reader.FrameAssembler` attaches it to the next frame
(``Frame.netticks``; the record carries its slot). A v1-v5 frame has no ``round_end`` / ``wall_ns`` key (consumers use
``.get``) and no ``nettick`` records.
v7 addition (branch ``btv-memscreen``, additive): the ``players`` record (type 24), written by the recorder right after
each ``setup`` record of a slot: ``slot n_players pad`` then ``n_players`` x ``[u16 len, bytes]``, the player names of
the match's ``SMatchMetadata`` (the slot's CGame+0xe8 packet copy +0xaf8, players[2] at +0x160 stride 0x68, the
``name`` std::string first; ``CGameScreen::EnterSpectateGame`` @0x1004c139a fills it for Battles TV, so other matches
carry empty names). Every address is a static check of ``tools/trace/gen_layout.py`` (``spectate.*``, ``packet.meta_*``,
``meta.*``, ``player.name_*``). No existing record changed, so the header keeps ``"version": 6`` (every v6 reader and
the pinned tests read such a trace unchanged); a trace has the record when its header declares type 24
(:attr:`reader.Trace.has_players`). :meth:`reader.Trace.player_names` returns the names per slot.
8 (branch ``data-ingest2``; 7 is the players record above, never a header version) = the ``players`` record continues
after the names with the match's arena room, from the same ``SMatchMetadata`` copy: ``[u16 len, bytes]``
``match_room_name`` (+0x68 std::string), ``u64`` ``match_room_crc`` (+0x80), ``[u16 len, bytes]`` ``match_room_icon``
(+0x88 std::string) (static checks ``meta.room_*`` / ``meta.copy_room_*``: optional JSON keys of
``SMatchMetadata(json)`` @0x100179014, so empty / 0 when the replay has none). The fixed part is unchanged, so a v6
header decodes a v8 record (the trailing bytes are ignored) and a v6 / v7 record decodes with ``room_name`` "" ,
``room_crc`` 0, ``room_icon`` "" and ``has_room`` False (:meth:`reader.Trace.room`). No other record changed.
Readers accept every version in :data:`SUPPORTED_VERSIONS`.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"BTDBTRC1"
CHUNK_MAGIC = b"CHNK"
FORMAT_NAME = "btdb-trace"
VERSION = 8
SUPPORTED_VERSIONS = (1, 2, 3, 4, 5, 6, 7, 8)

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
R_AIRCRAFT = 22
R_NETTICK = 23
R_PLAYERS = 24  # v7 addition (header version stays 6; see the module docstring)
R_NOTE = 30

#: ``nettick.source``: 0 = the HandleGameNetTick hook, 1 = detected from the mirror state (no hook)
NETTICK_HOOK = 0
NETTICK_DETECTED = 1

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
    _s(R_FRAME, "frame", "<BBBBIdffffIIIBQ",
       "slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers n_tasks round_end "
       "wall_ns"),
    _s(R_PLAYER, "player", "<ddfifdfBBIffffff",
       "cash income income_mult lives income_timer net_income_timer global_cd clock_started has_input touch_state "
       "touch0_x touch0_y cursor_x cursor_y touch2_x touch2_y"),
    _s(R_ROUND, "round", "<iBBHfiIIIffII",
       "round active spawning pad window rbe rf_round rf_rng bm_rng cell_w cell_h n_sent n_queue2"),
    _s(R_TIMER, "timer", "<ffI", "threshold elapsed round"),
    _s(R_POWER, "power", "<Qfq", "key elapsed uses"),
    _s(R_WAVE, "wave", "<BBBBIIIffIffIQ",
       "queue camo regen sent index bloon_type count raw_interval duration id interval timer n_mods ptr"),
    _s(R_BLOON, "bloon", "<IIfffff8sIBBHQI",
       "id type x y distance health max_health flags immunity removed n_status pad status_mask path_index"),
    _s(R_STATUS, "status", "<IIQQffiBBH", "bloon_id pad type vtable duration remaining layers expired pad2 pad3"),
    _s(R_TOWER, "tower", "<IQffIIIIIIBBBBQIffffffB",
       "id type x y ul0 ul1 spent target_mode rng shots removed hand n_slots pad vtable n_children manual_x manual_y "
       "angle launch_x launch_y launch_rot manual_dirty"),
    _s(R_WEAPON, "weapon", "<IBBBBIfIfffiiIIQf",
       "tower_id slot slot_enabled enabled manual state timer target_id fire_delay cooldown range ammo_cap ammo_left "
       "max_shots shots vtable balance"),
    _s(R_TASK, "task", "<QIBBHIffffiIIffIQ",
       "vtable owner_tower_id dead is_projectile pad id x y px py pierce hits target_id elapsed lifetime collision "
       "ptr"),
    _s(R_FRAME_END, "frame_end", "<BI", "slot tick"),
    _s(R_AIRCRAFT, "aircraft", "<IIiQQfffIIffBBBBBBBBifffffffffffiIIIffffIIQ",
       "id parent_id child_index type vtable x y angle mode prev_mode target_x target_y target_dirty on_path "
       "use_target_path removed rotates_to_target has_path n_slots pad path_index dist vel_x vel_y centre_x centre_y "
       "radius speed patrol_ax patrol_ay patrol_bx patrol_by patrol_idx pursuit_id curve_idx curve_target_id join_x "
       "join_y join_dx join_dy rng shots ptr"),
    _s(R_NETTICK, "nettick", "<BBHIIQddffd",
       "slot source pad local_tick mirror_tick wall_ns cash income process_mul ping opp_game_time"),
    _s(R_PLAYERS, "players", "<BBH", "slot n_players pad"),
    _s(R_NOTE, "note", "<H", "len"),
)}

#: version-1/2 layouts of the records version 3 extended (used for an old trace whose header carries no schema)
LEGACY_V2: dict[int, Schema] = {s.type: s for s in (
    _s(R_PLAYER, "player", "<ddfifdfB",
       "cash income income_mult lives income_timer net_income_timer global_cd clock_started"),
    _s(R_TOWER, "tower", "<IQffIIIIIIBBBBQI",
       "id type x y ul0 ul1 spent target_mode rng shots removed hand n_slots pad vtable n_children"),
)}

#: version-1..5 layout of the frame record version 6 extended (an old trace whose header carries no schema)
LEGACY_V5: dict[int, Schema] = {s.type: s for s in (
    _s(R_FRAME, "frame", "<BBBBIdffffIII",
       "slot over1 over2 recorded_every tick clock step acc speed procmul n_bloons n_towers n_tasks"),
)}

_NAN = float("nan")
#: :func:`writer.encode_record` defaults other than 0: the version-3 fields are NaN unless given ("not recorded"),
#: as is the version-5 weapon ``balance`` (NaN = not a bank)
FIELD_DEFAULTS: dict[int, dict[str, float]] = {
    R_PLAYER: {k: _NAN for k in ("touch0_x", "touch0_y", "cursor_x", "cursor_y", "touch2_x", "touch2_y")},
    R_TOWER: {k: _NAN for k in ("manual_x", "manual_y", "angle", "launch_x", "launch_y", "launch_rot")},
    R_WEAPON: {"balance": _NAN},
    R_AIRCRAFT: {"child_index": -1, **{k: _NAN for k in (
        "angle", "target_x", "target_y", "dist", "vel_x", "vel_y", "centre_x", "centre_y", "radius", "speed",
        "patrol_ax", "patrol_ay", "patrol_bx", "patrol_by", "join_x", "join_y", "join_dx", "join_dy")}},
    # v6: ping / opp_game_time NaN = not known (the recorder's hook always writes both)
    R_NETTICK: {"ping": _NAN, "opp_game_time": _NAN},
}

#: CAircraft+0x340 flight modes (CFlagStringConvertor category, CTowerFactory::CTowerFactory 0x100036b94;
#: same values as bloonsim.engine.aircraft.MODE_BITS)
FLIGHT_MODES = {1: "FollowPath", 2: "Patrol", 4: "FollowPlayer", 8: "LockInPlace", 0x10: "RedeployTower",
                0x20: "Pursuit"}
FLIGHT_FOLLOW_PATH = 1
FLIGHT_PATROL = 2
FLIGHT_FOLLOW_PLAYER = 4
FLIGHT_LOCK_IN_PLACE = 8
FLIGHT_REDEPLOY = 0x10
FLIGHT_PURSUIT = 0x20
#: aircraft ``pursuit_id`` / ``curve_target_id``: the pointer was set but is not a bloon of the frame
BLOON_REF_NOT_LIVE = 0xFFFFFFFF

#: types whose payload continues after the fixed struct (and that :func:`writer.encode_record` can build); the v7
#: ``players`` record also does, see :data:`VARIABLE_V7` / :func:`encode_players`
VARIABLE = {R_TYPENAMES, R_CLASS, R_NOTE, R_SETUP}
#: v7 variable-size types (the recorder writes them; Python builds them with :func:`encode_players`)
VARIABLE_V7 = {R_PLAYERS}


def encode_players(slot: int, names: list[str] | tuple[str, ...],
                   room: tuple[str, int, str] | None = None) -> bytes:
    """One whole ``players`` record (8-byte record header + payload) as the recorder writes it: ``<BBH`` slot,
    n_players, 0, then per name ``u16 len + utf-8 bytes`` (each name cut to 255 bytes, as ``send_players`` does);
    ``room`` = (name, crc, icon): the v8 room fields after the names (None: a v7 record without them)."""
    def s16(s: str) -> bytes:
        b = s.encode("utf-8")[:255]
        return struct.pack("<H", len(b)) + b

    body = struct.pack("<BBH", slot & 0xFF, len(names) & 0xFF, 0)
    for n in names:
        body += s16(n)
    if room is not None:
        body += s16(room[0]) + struct.pack("<Q", int(room[1]) & 0xFFFFFFFFFFFFFFFF) + s16(room[2])
    return struct.pack("<HHI", R_PLAYERS, 0, len(body)) + body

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
