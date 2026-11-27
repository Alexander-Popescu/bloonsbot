"""Bloons on one field: storage, the BLOONS phase, spawning, popping, children, regrow, leaks.  [WS2]

Engine rules (docs/simulator/engine_semantics.md "ES" §2.1, §3; all CONFIRMED unless noted):

**BLOONS phase** (``CBloonManager::Process``):
1. Spawn-modifier upkeep: decrement ``SideState.spawn_modifiers[*].remaining``; remove at <= 0 ("> 0 before
   subtracting", so a modifier lives one tick past zero).
2. Free the bloons deleted last tick.
3. For each bloon in vector order (= ascending id):
   1. **Leak check** first: ``distance >= route length`` -> ``CBloonEscapedEvent``, lives -= file RBE
      (``match.economy.lose_lives``). This happens even if the bloon was marked popped.
   2. ``CBloon::Process``: statuses tick in ascending bit order (``engine.status.tick_statuses``, WS4 seam). Then
      the speed: ``s = BaseSpeed*(SpeedMultiplier + max(1, 1+(r-31)*0.2)*SpeedModifier)``, times each status's
      speed scale, then the ZOMG floor ``max(s, 0.5*base)``. No move if Ice/Stun or stopped. Then
      ``distance += max(1, (round-85)/115*6.6) * s * dt``. All of this is float32. The bloon moves even when it
      is marked popped.
   3. If marked popped: pop it (children, below). Else, if a regrow is due: upgrade it. A regrow due on a popped
      bloon still drops the last history entry first, so its children copy the shorter history
      (:func:`_regen_pop_back`).
4. Children and regrown bloons are appended (they don't move this tick). Then the spatial grid is rebuilt
   (a derived cache in ``ctx.scratch``).

**Damage only marks** a bloon popped (``health <= 0``). The pop resolves in the next tick's BLOONS phase.

**Children**: ``n`` children (``ChildBloons`` order) at ``d - floor(n/2)*s + i*s`` with
``s = min(half sprite width, 20)`` ([RE-BLOONS] CONFIRMED, :func:`child_spacing`: Scale^2 x 15 for the small bloons,
20 for MOAB-class). Children get the
round MOAB-health scaling but never pass through ``Add``: no spawn modifiers, no sent half-health. Under
Freeplay, a non-MOAB parent makes only one child. Children copy the parent's hit memory (20-entry projectile
ring and 16-entry MOAB-ancestor ring; a MOAB-class parent adds its own id first). Statuses lose one layer;
the survivors are copied to the children whose filter accepts them, and only the first child inherits the
regrow timer.

**Overkill** is discarded unless the parent carries MultiLayerDamage (every child takes the full overflow)
or RBEDamage ([RE-BLOONS] CONFIRMED: pool = overflow, spent child by child with ApplyDamage, minus each popped
child's TrueRBE). With X = f32(TrueRBE - maxHealth) of the parent: no children when the overflow is >= X
(RBEDamage) or > X (MultiLayer with Kill). Dead children pop in the same tick, breadth-first
(``RecursivePop``).

**Regrow**: every 3.0 s the bloon grows back one step of its own type history ([RE-BLOONS] CONFIRMED lineage; the
timer runs at every type, a one-entry history does nothing). The timer runs at half rate when glued and pauses
under Ice/Shred/MoveOnCurve/Vac/Misdirection. The regrown bloon is a new full-health bloon appended at the same
distance, keeping hit memory; its timer restarts at 0 (GetCopy). Its statuses go through ClearStatusEffects(true) and
GetCopy as on a pop (``engine.status.on_regrow``).

**Natural list**: bloons added with ``sent = false`` count in ``SideState.round.natural_alive`` until popped or
leaked (children never count). Round completion depends on it (``match.rounds``).

**Freeplay** natural bloons (round > TargetRound) get the Freeplay status: Ceramic HP = 38, and a non-MOAB
parent pops into one child.

Columns other workstreams may READ: ``id, alive, popped, type_idx, health, x, y, distance, route, camo, regrow,
sent, natural``. WS4's status seam returns per-bloon speed factors and stop flags; it does not write columns.
Everything else is private to WS2. All float columns are float32.

WS2 implementation notes:
* **Camo and Regen are columns, not ``StatusInstance`` entries.** ``camo`` mirrors the Camo status (0x800) and
  ``regrow`` + ``regrow_timer`` + ``spawned_type_idx`` hold the Regen status (0x400): its timer, and the type
  recorded when it was applied. Neither has a speed effect, so leaving them out of ``statuses`` changes nothing in
  the ascending-bit speed chain. WS2 copies them to children (Camo: layers -1, INFERRED ES §3.6; Regen: first child
  inherits the timer, ES §3.3) and filters them with the child's ``StatusImmunity``. Decamo (WS4) clears ``camo``.
* ``freeplay`` mirrors the Freeplay status (0x400000); see ``UnknownsConfig.freeplay_status_inherited``.
* The status seam is called only for bloons that have an entry in ``statuses`` (the seam's default for the others
  is ``NO_EFFECT``), so the move is vectorized over float32 columns. The resolution step (leak / pop / regrow)
  then walks the affected rows in vector order, which gives the same state as the engine's per-bloon loop: a
  bloon's leak check, move and pop only read and write its own row, and children are appended after the loop.
* Pops do not emit events (they are too frequent); ``SideState.stats`` keeps counters.
"""

from __future__ import annotations

import weakref
from dataclasses import MISSING, dataclass, field, fields
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim import core as _core
from bloonsim.constants import (
    BLOON_TYPE_FLAGS,
    CHILD_SPACING_MAX_PX,
    FIELD_ORIGIN,
    FREEPLAY_CERAMIC_HEALTH,
    HIT_MEMORY_RING,
    LATE_SPEED_RAMP,
    MOAB_ANCESTOR_RING,
    REGROW_INTERVAL_S,
    SENT_MOAB_HEALTH_FACTOR,
    STATUS_FLAGS,
    ZOMG_MIN_SPEED_FRACTION,
)
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.paths import RuntimeRoute
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.state import SideState
    from bloonsim.match.state import MatchState

_F32 = np.float32


def _f(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.float32)


def _i(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.int64)


def _b(n: int = 0) -> np.ndarray:
    return np.zeros(n, dtype=np.bool_)


@dataclass(slots=True)
class BloonTable:
    """Structure-of-arrays storage in **vector order** (creation order). No slot reuse: removal compacts stably
    at the start of the next BLOONS phase ("EmptyTrash"). All arrays have length ``n``."""

    n: int = 0
    id: np.ndarray = field(default_factory=_i)
    alive: np.ndarray = field(default_factory=_b)  # False once removed (compacted next tick)
    popped: np.ndarray = field(default_factory=_b)  # marked by damage; resolved next BLOONS phase
    type_idx: np.ndarray = field(default_factory=_i)  # index into GameData.bloon_order
    spawned_type_idx: np.ndarray = field(default_factory=_i)  # regrow target (type when Regen was applied)
    health: np.ndarray = field(default_factory=_f)  # float32 HP of the current layer
    max_health: np.ndarray = field(default_factory=_f)
    route: np.ndarray = field(default_factory=_i)  # start node index; see engine.paths.side_routes
    distance: np.ndarray = field(default_factory=_f)  # float32 distance along the route
    x: np.ndarray = field(default_factory=_f)
    y: np.ndarray = field(default_factory=_f)
    camo: np.ndarray = field(default_factory=_b)  # mirrors the Camo status, for fast filtering
    regrow: np.ndarray = field(default_factory=_b)  # mirrors the Regen status
    regrow_timer: np.ndarray = field(default_factory=_f)
    sent: np.ndarray = field(default_factory=_b)
    natural: np.ndarray = field(default_factory=_b)  # in the natural-bloon list (top-level natural, not yet popped)
    underground: np.ndarray = field(default_factory=_b)
    spawn_round: np.ndarray = field(default_factory=_i)
    #: sparse per-bloon data keyed by bloon id (never iterated for decisions without sorting by id)
    statuses: dict[int, dict[int, object]] = field(default_factory=dict)  # id -> {status bit: StatusInstance} (WS4)
    hit_ring: dict[int, list[int]] = field(default_factory=dict)  # id -> last <= 20 projectile ids
    moab_ancestors: dict[int, list[int]] = field(default_factory=dict)  # id -> last <= 16 MOAB-ancestor ids
    overflow: dict[int, float] = field(default_factory=dict)  # id -> overkill carried by MultiLayer/RBEDamage
    # [WS2] mirrors the Freeplay status (0x400000): Ceramic HP 38, a non-MOAB parent pops into one child
    freeplay: np.ndarray = field(default_factory=_b)
    #: [WS2] id -> damage type name of the last damaging hit (written by engine.damage, WS3); MultiLayerDamage
    #: re-applies the overflow with this type (ES §3.4)
    last_damage_type: dict[int, str] = field(default_factory=dict)
    #: [WS4b] id -> engine flag bits (``engine.status.BF_*``): CBloon +0x2f8 "locked" (carried by a Bloonchipper
    #: grab: no Process, untargetable, no collision, no AoE), +0x2f9 clear "inactive" (shredding non-MOAB), +0x2fa
    #: "no move" (shredding / MoveOnCurve). Absent = all clear (the normal bloon). Sparse; written by engine.status.
    engine_flags: dict[int, int] = field(default_factory=dict)
    #: [RE-BLOONS] id -> CRegenStatusEffect type history (type_idx, oldest first); the back is the current type.
    #: Absent for bloons that never had Regen (or were built without one: the graph fallback is used).
    regrow_history: dict[int, tuple[int, ...]] = field(default_factory=dict)
    #: [pw-bloon] id -> (type index, health) of a spawn-modifier rank-up not done yet: CBloon +0x288, set by
    #: ``apply_rank_increase_to_bloon`` @0x100106da3 at spawn; the bloon keeps its type until the next BLOONS phase,
    #: where ``CBloonManager::Process`` runs its Process (it moves as the old type) and then ``UpgradeBloon``
    #: @0x10010bd22 (a new bloon, appended)
    upgrade_to: dict[int, tuple[int, float]] = field(default_factory=dict, metadata={"digest": "unless_default"})
    #: [ug-hold] id -> the link-gap move flag (0x200 of CBloon +0x354) a child took from its parent, kept until the
    #: child's first move (:func:`_drop_ug_hold`). ``CBloonManager::PopBloon`` @0x10010b13c places each child with
    #: its own ``UpdateMotion(0, 0)`` (+0x37c, the flags copy, from the child's own distance) and then copies the
    #: parent's move result +0x344..+0x37b over the child's (flags +0x354 included); ``CBloon::IsUnderground``
    #: @0x100173460 = not a MOAB, +0x37c & 2 (underground link) and not +0x355 & 2 (gap). Until the child moves it is
    #: underground when its own located link is and the parent was not in a link gap (:func:`_pop`); its next
    #: ``UpdateMotion`` writes both from its own position (the route mask). Every child on a route with underground
    #: links has an entry until it moves: its distance can change without a move (a MoveOnCurve release offset).
    ug_hold: dict[int, bool] = field(default_factory=dict, metadata={"digest": "unless_default"})

    def __setstate__(self, state: Any) -> None:
        """Unpickle / copy (a slotted object's state is ``(None, {slot: value})``); a table pickled before a field
        was added (e.g. [ug-hold] ``ug_hold``) gets that field's default."""
        if isinstance(state, tuple) and len(state) == 2:
            vals = dict(state[0] or {})
            vals.update(state[1] or {})
        else:
            vals = dict(state)
        for f in fields(self):
            if f.name in vals:
                v = vals[f.name]
            elif f.default_factory is not MISSING:  # type: ignore[misc]
                v = f.default_factory()  # type: ignore[misc]
            else:
                v = f.default
            object.__setattr__(self, f.name, v)

    def append(self, **cols: object) -> int:
        """Append one bloon (all columns), return its row index."""
        self.append_rows([cols])
        return self.n - 1

    def append_rows(self, rows: list[dict[str, Any]]) -> None:
        """[WS2] Append several bloons at once (columns not given take their zero value)."""
        if not rows:
            return
        k = len(rows)
        for name, dtype in _ARRAY_COLS:
            add = np.zeros(k, dtype=dtype)
            for j, r in enumerate(rows):
                v = r.get(name)
                if v is not None:
                    add[j] = v
            setattr(self, name, np.concatenate((getattr(self, name)[: self.n], add)))
        self.n += k

    def compact(self) -> None:
        """Stable removal of rows with ``alive == False`` (keeps vector order)."""
        if self.n == 0:
            return
        keep = self.alive[: self.n]
        if keep.all():
            return
        dead_ids = self.id[: self.n][~keep]
        for name, _dtype in _ARRAY_COLS:
            setattr(self, name, getattr(self, name)[: self.n][keep])
        self.n = int(keep.sum())
        for d in (self.statuses, self.hit_ring, self.moab_ancestors, self.overflow, self.last_damage_type,
                  self.engine_flags, self.regrow_history, self.ug_hold, self.upgrade_to):
            if d:
                for bid in dead_ids.tolist():
                    d.pop(bid, None)

    def row_of(self, bloon_id: int) -> int:
        """Row of a bloon id (binary search: ids are ascending in vector order)."""
        r = int(np.searchsorted(self.id[: self.n], bloon_id))
        if r >= self.n or int(self.id[r]) != bloon_id:
            raise KeyError(bloon_id)
        return r


_ARRAY_COLS: tuple[tuple[str, Any], ...] = tuple(
    (f.name, {"_f": np.float32, "_i": np.int64, "_b": np.bool_}[f.default_factory.__name__])  # type: ignore[union-attr]
    for f in fields(BloonTable)
    if f.default_factory is not None and getattr(f.default_factory, "__name__", "") in ("_f", "_i", "_b")
)


# --------------------------------------------------------------------------------------------------
# Static per-GameData tables
# --------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class BloonTables:
    """[WS2] Lookup arrays derived from ``GameData.bloons`` (indexed by ``type_idx``)."""

    order: tuple[str, ...]
    index: dict[str, int]
    rbe: np.ndarray
    flag: np.ndarray
    is_moab: np.ndarray
    children: tuple[tuple[int, ...], ...]
    children_rbe: np.ndarray  # sum of the children's file RBE
    can_go_underground: np.ndarray
    camo_immune: np.ndarray
    regen_immune: np.ndarray
    zomg_idx: int
    ceramic_idx: int
    parents: tuple[tuple[int, ...], ...]
    descendants: tuple[frozenset[int], ...]
    speed_by_round: dict[int, np.ndarray] = field(default_factory=dict)
    regrow_next: dict[tuple[int, int, str], int] = field(default_factory=dict)
    health_cache: dict[tuple[int, int, bool, bool], float] = field(default_factory=dict)


_TABLES: "weakref.WeakKeyDictionary[Any, BloonTables]" = weakref.WeakKeyDictionary()


def tables(gd: "GameData") -> BloonTables:
    """[WS2] Memoized lookup tables for ``gd`` (process-level, keyed weakly by the GameData object)."""
    t = _TABLES.get(gd)
    if t is not None:
        return t
    order = tuple(gd.bloon_order)
    index = {name: i for i, name in enumerate(order)}
    defs = [gd.bloons[name] for name in order]
    children = tuple(tuple(index[_stem(c)] for c in d.children) for d in defs)
    rbe = np.array([d.rbe for d in defs], dtype=np.int64)
    parents_l: list[list[int]] = [[] for _ in order]
    for p, ch in enumerate(children):
        for c in ch:
            if p not in parents_l[c]:
                parents_l[c].append(p)
    desc: list[frozenset[int]] = []
    for i in range(len(order)):
        seen: set[int] = set()
        stack = list(children[i])
        while stack:
            c = stack.pop()
            if c not in seen:
                seen.add(c)
                stack.extend(children[c])
        desc.append(frozenset(seen))
    t = BloonTables(
        order=order,
        index=index,
        rbe=rbe,
        flag=np.array([BLOON_TYPE_FLAGS[name] for name in order], dtype=np.int64),
        is_moab=np.array([d.is_moab_class for d in defs], dtype=np.bool_),
        children=children,
        children_rbe=np.array([int(sum(rbe[c] for c in ch)) for ch in children], dtype=np.int64),
        can_go_underground=np.array([d.can_go_underground for d in defs], dtype=np.bool_),
        camo_immune=np.array(["Camo" in d.status_immunity for d in defs], dtype=np.bool_),
        regen_immune=np.array(["Regen" in d.status_immunity for d in defs], dtype=np.bool_),
        zomg_idx=index.get("ZOMG", -1),
        ceramic_idx=index.get("Ceramic", -1),
        parents=tuple(tuple(sorted(p, key=lambda j: BLOON_TYPE_FLAGS[order[j]])) for p in parents_l),
        descendants=tuple(desc),
    )
    _TABLES[gd] = t
    return t


def _stem(name: str) -> str:
    """``"Rainbow.bloon"`` -> ``"Rainbow"`` (ChildBloons may be stored with or without the extension)."""
    return name[:-6] if name.endswith(".bloon") else name


# --------------------------------------------------------------------------------------------------
# Speed and health
# --------------------------------------------------------------------------------------------------


def bloon_speed(gd: "GameData", type_name: str, round_index: int) -> float:
    """``CBloon::GetBloonSpeed`` (float32): base speed before statuses, floor and late ramp."""
    r = gd.rules
    d = gd.bloons[type_name]
    ramp = f32(1.0 + f32(f32(float(round_index - r.difficulty_bloon_speed_round))
                         * f32(r.difficulty_bloon_speed_increase_per_round)))
    mod = f32(max(1.0, ramp) * f32(r.speed_modifier))
    return f32(f32(d.base_speed) * f32(f32(d.speed_multiplier) + mod))


def late_speed_factor(round_index: int) -> float:
    """``max(1, (round - 85)/115 * 6.6)`` from UpdateMotion (1.0 up to round 102)."""
    v = _LATE.get(round_index)
    if v is None:
        a, b, c = LATE_SPEED_RAMP
        v = max(1.0, f32(f32(f32(float(round_index) - a) / f32(b)) * f32(c)))
        _LATE[round_index] = v
    return v


_LATE: dict[int, float] = {}


def speed_table(gd: "GameData", round_index: int) -> np.ndarray:
    """[WS2] float32 ``bloon_speed`` per type_idx for a round (memoized)."""
    t = tables(gd)
    arr = t.speed_by_round.get(round_index)
    if arr is None:
        arr = np.array([bloon_speed(gd, name, round_index) for name in t.order], dtype=np.float32)
        t.speed_by_round[round_index] = arr
    return arr


def initial_health(gd: "GameData", type_name: str, round_index: int, *, sent: bool, freeplay: bool) -> float:
    """HP of a new layer: MOAB-class round scaling x BloonInitialHealthModifier, x0.5 for sent MOAB-class while
    round < DifficultyMOABFullStrengthRound (``Add`` only, never children); Freeplay Ceramic = 38."""
    r = gd.rules
    d = gd.bloons[type_name]
    # CBloonFactory::Instantiate @0x100083d92: health = InitialHealth x CGameRules::GetBloonInitialHealthModifier
    # @0x10029cca4 (type, current round): m = 1, MOAB-class past DifficultyMOABHealthRound m = f32(over x inc) + 1, then
    # m x BloonInitialHealthModifier[type] for any type; CBloonManager::Add halves a sent MOAB-class bloon after that
    m = f32(1.0)
    if d.is_moab_class:
        over = round_index - r.difficulty_moab_health_round
        if over > 0:
            m = f32(1.0 + f32(f32(float(over)) * f32(r.difficulty_moab_health_increase_per_round)))
    mods = r.bloon_initial_health_modifier
    if mods and type_name in mods:
        m = f32(m * f32(float(mods[type_name])))
    h = f32(f32(d.initial_health) * m)
    if d.is_moab_class and sent and round_index < r.difficulty_moab_full_strength_round:
        h = f32(h * SENT_MOAB_HEALTH_FACTOR)
    if freeplay and type_name == "Ceramic":
        h = f32(FREEPLAY_CERAMIC_HEALTH)
    return h


# --------------------------------------------------------------------------------------------------
# Routes, spawn nodes
# --------------------------------------------------------------------------------------------------


def field_routes(side: "SideState", gd: "GameData", ctx: "StepContext") -> dict[int, "RuntimeRoute"]:
    """[WS2] The side's runtime routes, built with the match's UnknownsConfig."""
    from bloonsim.engine.paths import side_routes

    unk = ctx.unknowns
    if not unk.path_lengths_euclidean:
        ctx.report_unknown("path_lengths_euclidean", "only Euclidean segment lengths are implemented")
    return side_routes(gd, side.map_name, side.map_side, unk.link_flag_underground_bit,
                       underground_span=unk.underground_span)


def _route_lut(side: "SideState", gd: "GameData", ctx: "StepContext") -> np.ndarray:
    from bloonsim.engine.paths import route_length_lut

    routes = field_routes(side, gd, ctx)
    key = ("ws2.route_lut", id(routes))
    lut = _LUTS.get(key)
    if lut is None:
        lut = route_length_lut(routes)
        _LUTS[key] = lut
    return lut


_LUTS: dict[tuple[str, int], np.ndarray] = {}


def natural_spawn_node(side: "SideState", gd: "GameData", ctx: "StepContext") -> int:
    """[WS2] Start node of the next natural bloon (``CPatternedPathModifier``; ES §3.2)."""
    msd = gd.map(side.map_name).sides[side.map_side]
    pat = msd.spawn_pattern
    if pat:
        inner = pat[side.round.pattern_round % len(pat)]
        return int(msd.spawn_nodes[inner[side.round.pattern_pos % len(inner)]])
    policy = ctx.unknowns.natural_spawn_without_pattern
    if policy != "first_spawn_flagged":
        ctx.report_unknown("natural_spawn_without_pattern", f"policy {policy!r} not implemented; using the first")
    return int(msd.spawn_nodes[0])


def _advance_pattern(side: "SideState", gd: "GameData") -> None:
    """``OnBloonSpawned``: rotate the natural spawn node on every spawned bloon (sends included)."""
    msd = gd.map(side.map_name).sides[side.map_side]
    pat = msd.spawn_pattern
    if pat:
        inner = pat[side.round.pattern_round % len(pat)]
        side.round.pattern_pos = (side.round.pattern_pos + 1) % len(inner)


def reset_pattern_on_round_end(side: "SideState", gd: "GameData") -> None:
    """[WS2] ``CPatternedPathModifier::OnRoundEnd``: node resets to ``pattern[(round+1) % n][0]``."""
    msd = gd.map(side.map_name).sides[side.map_side]
    pat = msd.spawn_pattern
    if pat:
        side.round.pattern_round = (side.round.round + 1) % len(pat)
        side.round.pattern_pos = 0


# --------------------------------------------------------------------------------------------------
# Add / damage / remove
# --------------------------------------------------------------------------------------------------


def add_bloon(side: "SideState", gd: "GameData", ctx: "StepContext", type_name: str, *, sent: bool, camo: bool,
              regrow: bool) -> int:
    """``CBloonManager::Add``: spawn at distance 0 of the natural or send route (pattern rotation advances, sends
    included), apply the field's alive spawn modifiers to sent bloons (Bloon Boost speed status with
    ``duration = remaining``), half HP for sent MOAB-class, Camo/Regen statuses, Freeplay status. Natural bloons
    join the natural list. Returns the bloon id."""
    t = tables(gd)
    ti = t.index[type_name]
    rnd = side.round.round
    unk = ctx.unknowns
    routes = field_routes(side, gd, ctx)
    if sent:
        node = int(gd.map(side.map_name).sides[side.map_side].bloon_send_path)
    else:
        node = natural_spawn_node(side, gd, ctx)
    _advance_pattern(side, gd)
    freeplay = rnd > gd.rules.target_round and (not sent or unk.freeplay_status_on_sent)
    health = initial_health(gd, type_name, rnd, sent=sent, freeplay=freeplay)
    camo = bool(camo) and not bool(t.camo_immune[ti])
    regrow = bool(regrow) and not bool(t.regen_immune[ti])
    bid = ctx.new_id()
    statuses: dict[int, object] = {}
    upgraded = False
    up_to = None
    if side.spawn_modifiers:
        # [pw-bloon] the CBloonManager::Add modifier loop: filter, persists, rank-up, health, speed status
        from bloonsim.engine.tasks.powers_bloon import apply_at_spawn

        h0 = health
        new_type, health, statuses, upgraded = apply_at_spawn(side, gd, ctx, type_name, sent=sent, health=health,
                                                              round_index=rnd)
        if upgraded:
            # the rank-up is the pending +0x288 (BloonTable.upgrade_to); the bloon spawns as its own type
            up_to = (t.index[new_type], float(health))
            health = h0
    r = routes[node]
    x, y, ug_here = r.point_at(0.0)  # position_at + underground_mask at 0
    ug = bool(t.can_go_underground[ti]) and ug_here
    b = side.bloons
    b.append(id=bid, alive=True, popped=False, type_idx=ti, spawned_type_idx=ti, health=health, max_health=health,
             route=node, distance=0.0, x=x, y=y, camo=camo, regrow=regrow, regrow_timer=0.0, sent=sent,
             natural=not sent, underground=ug, spawn_round=rnd, freeplay=freeplay)
    if statuses:
        b.statuses[bid] = statuses
    if up_to is not None:
        b.upgrade_to[bid] = up_to
    if regrow:
        # [RE-BLOONS] CRegenStatusEffect::Apply pushes the current type; [pw-bloon] a spawn-modifier rank-up empties it
        b.regrow_history[bid] = () if upgraded else (ti,)
    if not sent:
        side.round.natural_alive += 1
    st = side.stats
    st["spawned"] = st.get("spawned", 0) + 1
    if side.tasks or side.pending_tasks:
        # [tv2-ninja] CBloonManager::Add sends CBloonSpawnedEvent last (0x10010a1ea-0x10010a223): live
        # BloonSpawnedEvent tasks (Ninja Sabotage Supply Lines) apply their sub-tasks to the new bloon
        from bloonsim.engine.tasks.special import on_bloon_spawned

        on_bloon_spawned(side, gd, ctx, bid)
    return bid


def mark_damage(side: "SideState", row: int, new_health: float) -> None:
    """Set the float32 health; ``<= 0`` marks the bloon popped (called by engine.damage, WS3)."""
    b = side.bloons
    b.health[row] = _F32(new_health)
    if b.health[row] <= 0:
        b.popped[row] = True


def _leave_natural_list(side: "SideState", row: int) -> None:
    b = side.bloons
    if b.natural[row]:
        b.natural[row] = False
        side.round.natural_alive -= 1


def remove_bloon(side: "SideState", row: int, *, counts_as_popped: bool) -> None:
    """Delete without children (Bloonchipper suck, Snipe, empty-region removal); leaves the natural list if
    ``counts_as_popped``."""
    b = side.bloons
    b.alive[row] = False
    if counts_as_popped:
        _leave_natural_list(side, row)


def remaining_rbe(gd: "GameData", side: "SideState", row: int) -> float:
    """RBE still represented by a bloon (current layer HP + children RBE), for analyzers and observations."""
    t = tables(gd)
    b = side.bloons
    ti = int(b.type_idx[row])
    ch = t.children[ti]
    if b.freeplay[row] and not t.is_moab[ti]:
        ch = ch[:1]
    return float(max(0.0, float(b.health[row]))) + float(sum(int(t.rbe[c]) for c in ch))


# --------------------------------------------------------------------------------------------------
# The BLOONS phase
# --------------------------------------------------------------------------------------------------


def _upkeep_spawn_modifiers(side: "SideState", dt: float) -> None:
    if not side.spawn_modifiers:
        return
    from bloonsim.engine.tasks.powers_bloon import upkeep  # [pw-bloon] persists 0 / expiry + RemoveModifier

    upkeep(side, dt)


def _update_positions(side: "SideState", routes: dict[int, "RuntimeRoute"], rows: np.ndarray,
                      ug_ok: np.ndarray) -> None:
    b = side.bloons
    if rows.size == 0:
        return
    rts = b.route[rows]
    first = int(rts[0])
    nodes = [first] if bool((rts == first).all()) else np.unique(rts).tolist()
    for node in nodes:
        sel = rows if len(nodes) == 1 else rows[rts == node]
        r = routes[int(node)]
        d = b.distance[sel]
        x, y = r.positions_at(d)
        b.x[sel] = x
        b.y[sel] = y
        if r.underground:
            b.underground[sel] = r.underground_mask(d) & ug_ok[b.type_idx[sel]]
        else:
            b.underground[sel] = False


def process_bloons(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase BLOONS for field ``ctx.slot`` (see module doc for the exact order)."""
    from bloonsim.engine import status as status_mod

    assert ctx.slot is not None
    side = ms.sides[ctx.slot]
    b = side.bloons
    _upkeep_spawn_modifiers(side, ctx.dt)
    b.compact()
    n0 = b.n
    # [tv2-ice] a ViralFrost effect reads other bloons' positions in its Process (GetLastBloon + the +0x340 distance
    # test): the bloons before it in the vector have already moved this tick (CBloonManager::Process runs
    # CBloon::Process = statuses then UpdateMotion, bloon by bloon). Then the status pass and the moves interleave
    # (Python path only).
    interleave = bool(b.statuses) and status_mod.needs_interleave(b)
    # [pop-order] a bloon marked popped whose MoveOnCurve copies draw its chipper's RNG on the children (Apply on
    # insertion) pops at its own place in the vector, before the later bloons' statuses tick (a later chipper release
    # draws the same RNG): glacier 224338 s1 9762, the Yellow 1921's child curve draws before the Green 1924's release
    early = _early_pop_rows(b, n0) if n0 and b.statuses else ()
    if n0 and _core.use_cpp(ctx) and not interleave and not early:
        t = tables(gd)
        routes = field_routes(side, gd, ctx)
        leak, due, todo = _move_cpp(side, gd, ctx, t, routes, _route_lut(side, gd, ctx), n0)
        if b.upgrade_to:
            todo = _upgrade_due(b, n0, leak, due, todo)
        if todo.size:
            _resolve(ms, side, gd, ctx, t, routes, todo, leak, due)
    elif n0:
        t = tables(gd)
        routes = field_routes(side, gd, ctx)
        lut = _route_lut(side, gd, ctx)
        rnd = side.round.round
        lengths = lut[b.route[:n0]]
        leak = b.alive[:n0] & (b.distance[:n0] >= lengths)
        active = b.alive[:n0] & ~leak
        factor = np.ones(n0, dtype=np.float32)
        stop = np.zeros(n0, dtype=np.bool_)
        rate = np.ones(n0, dtype=np.float32)
        chains: dict[int, Any] = {}  # [CHECK] rows with 2+ speed statuses: float32 chain, not base * product
        base = speed_table(gd, rnd)[b.type_idx[:n0]]
        late = _F32(late_speed_factor(rnd))
        zmask = (b.type_idx[:n0] == t.zomg_idx) if t.zomg_idx >= 0 else None

        def move(lo: int, hi: int) -> None:
            # speed (float32): base * statuses, ZOMG floor, late ramp, Euler step (rows lo..hi-1)
            if hi <= lo:
                return
            sl = slice(lo, hi)
            s = (base[sl] * factor[sl]).astype(np.float32)
            for i, st in chains.items():  # [CHECK] ES §3.1: s = s * scale per status, float32 each step
                if lo <= i < hi:
                    s[i - lo] = st.scale_speed(float(base[i]))
            if zmask is not None:
                z = zmask[sl]
                if z.any():
                    s = np.where(z, np.maximum(s, (base[sl] * _F32(ZOMG_MIN_SPEED_FRACTION)).astype(np.float32)), s)
            step = ((late * s).astype(np.float32) * _F32(ctx.dt)).astype(np.float32)
            mv_local = np.flatnonzero(active[sl] & ~stop[sl])
            if mv_local.size:
                mv_rows = mv_local + lo
                b.distance[mv_rows] = (b.distance[mv_rows] + step[mv_local]).astype(np.float32)
                _update_positions(side, routes, mv_rows, t.can_go_underground)
                if b.ug_hold:
                    _drop_ug_hold(b, mv_rows)

        front = 0
        due = np.zeros(n0, dtype=np.bool_)
        if b.upgrade_to:
            _upgrade_due(b, n0, leak, due, np.zeros(0, dtype=np.int64))
        eligible = None
        if b.regrow[:n0].any():
            eligible = active & b.regrow[:n0]
            if not ctx.unknowns.regrow_timer_runs_at_spawned_type:
                eligible &= b.type_idx[:n0] != b.spawned_type_idx[:n0]
        done = 0  # [pop-order] rows below this are resolved already (timers, leak / pop / regrow)
        pending: list[dict[str, Any]] = []

        def timers(lo: int, hi: int) -> None:
            # regrow timers (the Regen status ticks with the statuses), rows lo..hi-1
            if eligible is None or hi <= lo:
                return
            er = np.flatnonzero(eligible[lo:hi]) + lo
            if er.size:
                inc = (rate[er] * _F32(ctx.dt)).astype(np.float32)
                b.regrow_timer[er] = (b.regrow_timer[er] + inc).astype(np.float32)
                d_rows = er[b.regrow_timer[er] >= _F32(REGROW_INTERVAL_S)]
                if d_rows.size:
                    b.regrow_timer[d_rows] = (b.regrow_timer[d_rows] - _F32(REGROW_INTERVAL_S)).astype(np.float32)
                    due[d_rows] = True

        if b.statuses or b.engine_flags:
            # [WS4b] bloons with engine flags (Bloonchipper grab / shred / curve) go through the seam too
            # [tv2-ice] status_mod.iter_status_ids: a bloon infected earlier in the pass (ViralFrost) is processed too
            for i in status_mod.iter_status_ids(b, n0, active):
                if (interleave or early) and i > front:
                    move(front, i)
                    front = i
                hi = status_mod.regen_high_bits(side, i) if b.regrow[i] else 0  # [regen-walk]
                st = status_mod.tick_statuses(side, gd, ctx, i)
                factor[i] = st.speed_factor
                if len(st.speed_scales) > 1:
                    chains[i] = st
                stop[i] = st.stop
                if b.regrow[i]:
                    rate[i] = status_mod.regrow_rate(side, i, hi)
                if i in early and active[i] and b.popped[i]:
                    # [pop-order] this bloon's whole CBloon::Process and PopBloon run now, with every earlier row's
                    # move, regrow timer and leak / pop / regrow (children still appended after the loop)
                    move(front, i + 1)
                    front = i + 1
                    timers(done, i + 1)
                    todo_e = np.flatnonzero(leak[done:i + 1] | (active[done:i + 1] & b.popped[done:i + 1])
                                            | due[done:i + 1]) + done
                    _resolve(ms, side, gd, ctx, t, routes, todo_e, leak, due, pending=pending, flush=False)
                    done = i + 1
        move(front, n0)
        timers(done, n0)
        # resolution in vector order: leak, else pop, else regrow
        todo = np.flatnonzero(leak[done:] | (active[done:] & b.popped[done:n0]) | due[done:]) + done
        if todo.size or pending:
            _resolve(ms, side, gd, ctx, t, routes, todo, leak, due, pending=pending, flush=True)
    _grid_hook(ms, side, gd, ctx)


def _upgrade_due(b: "BloonTable", n0: int, leak: np.ndarray, due: np.ndarray, todo: np.ndarray) -> np.ndarray:
    """[pw-bloon] Rows with a pending spawn-modifier rank-up (``upgrade_to``) come due like a regrow: after their
    Process, ``CBloonManager::Process`` upgrades a bloon whose +0x288 is set (0x10010bb7a). Returns ``todo`` with them."""
    rows = [int(np.searchsorted(b.id[:n0], bid)) for bid in b.upgrade_to]
    rows = [i for i in rows if i < n0 and int(b.id[i]) in b.upgrade_to and b.alive[i] and not leak[i]]
    if not rows:
        return todo
    due[rows] = True
    return np.union1d(todo, np.asarray(rows, dtype=np.int64)).astype(np.int64)


def _early_pop_rows(b: "BloonTable", n0: int) -> frozenset[int]:
    """[pop-order] Rows marked popped (alive) that carry a MoveOnCurve status: their children's curve copies draw the
    chipper's RNG in PopBloon (Apply on insertion), so the pop must come at the row's place in the vector, before the
    later rows' statuses tick. Empty in the common case (the phase then keeps its batched resolution)."""
    from bloonsim.engine.status import _CURVE

    out = []
    for bid, sts in b.statuses.items():
        if _CURVE not in sts:
            continue
        i = int(np.searchsorted(b.id[:n0], bid))
        if i < n0 and int(b.id[i]) == bid and b.alive[i] and b.popped[i]:
            out.append(i)
    return frozenset(out)


def _resolve(ms: "MatchState", side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables,
             routes: dict[int, "RuntimeRoute"], todo: np.ndarray, leak: np.ndarray, due: np.ndarray, *,
             pending: list[dict[str, Any]] | None = None, flush: bool = True) -> None:
    """Resolution in vector order: leak, else pop, else regrow (children/regrows appended after the loop).
    [pop-order] ``pending`` carries the children of rows resolved earlier in the pass; ``flush=False`` keeps them."""
    b = side.bloons
    if pending is None:
        pending = []
    for i in todo.tolist():
        if leak[i]:
            _leak(ms, side, gd, ctx, t, i)
        elif b.popped[i]:
            if due[i]:
                _regen_pop_back(b, i)
            _pop_recursive(side, gd, ctx, t, routes, i, pending)  # [RE-BLOONS] breadth-first RecursivePop
        elif due[i]:
            _regrow(side, gd, ctx, t, i, pending)
    if flush:
        _flush(side, pending)


def _regen_pop_back(b: BloonTable, row: int) -> None:
    """[fix-regen] CONFIRMED: a regrow that comes due on a bloon marked popped still shortens its type history.

    ``CRegenStatusEffect::Process`` @0x1001eaba2 (inside ``CBloon::Process``, CBloonManager::Process @0x10010baaa)
    tail-calls ``CRegenStatusEffect::UpgradeBloon`` @0x1001eac20 at ``timer >= 3.0``: with >= 2 entries it pops the
    back of the history deque (+0x78) and writes the new back to the bloon's upgrade type (+0x288). Only then does
    CBloonManager::Process test the popped flag (@0x10010baad -> PopBloon) before the upgrade type
    (@0x10010bbc1 -> CBloonManager::UpgradeBloon). So the pop wins, but PopBloon's GetCopy (@0x10010b7ce,
    deque copy @0x1001eab5e) hands the **shortened** history to the children, whose Apply pushes their own type
    (@0x1001eaa99-0x1001eaaed); the first child gets the timer remainder (@0x10010b7e8)."""
    bid = int(b.id[row])
    h = b.regrow_history.get(bid)
    if h is not None and len(h) >= 2:
        b.regrow_history[bid] = h[:-1]


# [perf] C++ core (bloonsim/cpp/ccore.cpp bloons_leak / bloons_move): the vectorized part of the phase above, bit
# for bit (same float32 operation order). Statuses still tick in Python, in the same place (after the leak test,
# before the move).
_PACKS: dict[int, Any] = {}


def _route_pack(routes: dict[int, "RuntimeRoute"]) -> Any:
    """C++ copy of a side's runtime routes (memoized per routes dict; route dicts are process-level memos)."""
    key = id(routes)
    hit = _PACKS.get(key)
    if hit is not None and hit[0] is routes:
        return hit[1]
    nodes = sorted(routes)
    arrs = [routes[k].c_arrays() for k in nodes]  # [verify1] world points + field origin (engine.paths)
    pack = _core.lib_or_raise().make_routes(
        list(nodes), [a[0] for a in arrs], [a[1] for a in arrs],
        [np.ascontiguousarray(routes[k].cum, dtype=np.float32) for k in nodes],
        [[(float(lo), float(hi)) for lo, hi in routes[k].underground] for k in nodes],
        [bool(routes[k].underground_left_open) for k in nodes], [a[2] for a in arrs])
    _PACKS[key] = (routes, pack)
    return pack


def _move_cpp(side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables, routes: dict[int, "RuntimeRoute"],
              lut: np.ndarray, n0: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    from bloonsim.engine import status as status_mod

    lib = _core.lib
    b = side.bloons
    rnd = side.round.round
    leak = lib.bloons_leak(b, n0, lut)
    ov_rows: list[int] = []
    ov_factor: list[float] = []
    ov_stop: list[bool] = []
    ov_rate: list[float] = []
    ov_has_s: list[bool] = []
    ov_s: list[float] = []
    if b.statuses or b.engine_flags:
        stab = speed_table(gd, rnd)
        active = b.alive[:n0] & ~leak
        for i in status_mod.iter_status_ids(b, n0, active):  # [tv2-ice] see process_bloons
            hi = status_mod.regen_high_bits(side, i) if b.regrow[i] else 0  # [regen-walk]
            st = status_mod.tick_statuses(side, gd, ctx, i)
            ov_rows.append(i)
            ov_factor.append(st.speed_factor)
            ov_stop.append(bool(st.stop))
            ov_rate.append(status_mod.regrow_rate(side, i, hi) if b.regrow[i] else 1.0)
            # 2+ speed statuses: the float32 chain (StatusTick.scale_speed) replaces base * factor, as above
            chain = len(st.speed_scales) > 1
            ov_has_s.append(chain)
            ov_s.append(st.scale_speed(float(stab[b.type_idx[i]])) if chain else 0.0)
    if ov_rows:
        ov = (np.array(ov_rows, dtype=np.int64), np.array(ov_factor, dtype=np.float32),
              np.array(ov_stop, dtype=np.bool_), np.array(ov_rate, dtype=np.float32),
              np.array(ov_has_s, dtype=np.bool_), np.array(ov_s, dtype=np.float32))
    else:
        ov = _NO_OVERRIDES
    todo, due = lib.bloons_move(
        b, n0, leak, _route_pack(routes), speed_table(gd, rnd), t.zomg_idx, ZOMG_MIN_SPEED_FRACTION,
        late_speed_factor(rnd), ctx.dt, *ov, t.can_go_underground, not ctx.unknowns.regrow_timer_runs_at_spawned_type,
        REGROW_INTERVAL_S)
    if b.ug_hold:  # [ug-hold] the rows bloons_move moved: alive, not leaking, not stopped
        moved = b.alive[:n0] & ~leak
        moved[ov[0][ov[2]]] = False
        _drop_ug_hold(b, np.flatnonzero(moved))
    return leak, due, todo


_NO_OVERRIDES = (np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.bool_),
                 np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.bool_), np.zeros(0, dtype=np.float32))


def _flush(side: "SideState", pending: list[dict[str, Any]]) -> None:
    if pending:
        side.bloons.append_rows(pending)
        pending.clear()


def _grid_hook(ms: "MatchState", side: "SideState", gd: "GameData", ctx: "StepContext") -> None:
    """``RebuildGrid`` at the end of the phase. The grid is WS3's derived cache; it is only needed when something
    on the field can target or collide (towers or live tasks)."""
    ctx.scratch.pop(("grid", side.index), None)
    if side.towers or side.tasks:
        from bloonsim.engine import targeting

        try:
            targeting.build_grid(side, gd, ctx)
        except NotImplementedError:
            ctx.report_unimplemented("engine.targeting.build_grid")


def _leak(ms: "MatchState", side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables, row: int) -> None:
    """``CBloonEscapedEvent``: lives -= file RBE (also for a bloon marked popped)."""
    from bloonsim.match import economy
    from bloonsim.match.events import Event, EventKind

    b = side.bloons
    ti = int(b.type_idx[row])
    rbe = int(t.rbe[ti])
    natural = bool(b.natural[row])
    b.alive[row] = False
    _leave_natural_list(side, row)
    st = side.stats
    st["leaks"] = st.get("leaks", 0) + 1
    st["leaked_rbe"] = st.get("leaked_rbe", 0) + rbe
    if bool(b.sent[row]):  # a counter of the lives lost to the opponent's sends (``Rollout.sent_leaked``)
        st["leaked_sent_rbe"] = st.get("leaked_sent_rbe", 0) + rbe
    ctx.emit(Event(kind=EventKind.BLOON_LEAKED, tick=ctx.tick, player=side.index, side=side.index,
                   data={"id": int(b.id[row]), "type": t.order[ti], "rbe": rbe, "sent": bool(b.sent[row]),
                         "natural": natural}))
    economy.lose_lives(ms, ctx, side.index, rbe)
    if st.get("leak_observers"):  # [pw-eco] CGiveCashForLeaksTask::HandleEvent(CBloonEscapedEvent) @0x100103626
        from bloonsim.engine.tasks.powers_economy import on_bloon_escaped

        on_bloon_escaped(side, gd, ctx, row)
    if side.homing:  # [WS9] CBloonEscapedEvent -> CTargetMovement::OnTargetLost @0x100411792
        from bloonsim.engine.projectiles import homing_event

        homing_event(side, gd, ctx, "escaped", int(b.id[row]))


def sprite_scene(gd: "GameData", type_name: str, health: float, max_health: float) -> str | None:
    """[RE-BLOONS] The bloon's current sprite scene: ``SpriteFile``, or for MOAB-class the
    ``SpriteFilesAtDamageLevels`` entry ``CBloon::GetSpriteFileForDamageAmount`` @0x100172e0e picks for
    ``trunc(health)`` (the largest threshold <= it, else the smallest threshold). ApplyDamage @0x1001737d2-0x100173863
    swaps the sprite and copies the new prototype's bounds. ``CBloonManager::Add`` @0x100109e73-0x10010a0c9 rescales the
    keys to ``trunc(f32(key * GetBloonInitialHealthModifier))``; the sim uses ``max_health / InitialHealth`` as that
    modifier (exact for natural bloons; for a half-health send the game's modifier excludes the x0.5, PROVISIONAL).
    INFERRED: an undamaged bloon (health >= max_health) keeps the prototype's sprite, taken as the level for the file
    InitialHealth."""
    raw = getattr(gd.bloons[type_name], "raw", None) or {}
    sf = raw.get("SpriteFile")
    if sf:
        return str(sf)
    levels = raw.get("SpriteFilesAtDamageLevels")
    if not levels:
        return None
    ih = float(gd.bloons[type_name].initial_health)
    if health >= max_health:
        h, m = int(ih), 1.0
    else:
        h, m = int(health), (f32(max_health / ih) if ih > 0 else 1.0)
    cands = [(int(f32(float(thr) * m)), str(name)) for name, thr in levels]
    below = [c for c in cands if c[0] <= h]
    return (max(below) if below else min(cands))[1]  # trunc() of a float32 product: int() truncates toward 0


def sprite_bounds(gd: "GameData", type_name: str, health: float = 0.0,
                  max_health: float = 0.0) -> tuple[float, float, float, float] | None:
    """[RE-BLOONS] Local ``(minX, minY, maxX, maxY)`` of a bloon instance relative to its position: the scene bounds
    (``sprite_sizes.BLOON_SCENE_BOUNDS``) times the .bloon ``Scale`` twice, float32 ``f32(S * f32(S * b))``. The
    prototype is SetScale'd in CBloonFactory::Create @0x100082d9d, Instantiate @0x100083e02-0x100083e21 copies its
    world GetMinXY / GetMaxXY (prototype at the origin) into the instance bounds (+0x18c / +0x194) and SetScale
    @0x100083ec4 scales again (CCompoundSprite::GetMaxXY @0x100173be4 = pos + scale * bound)."""
    from bloonsim.data.sprite_sizes import BLOON_SCENE_BOUNDS

    scene = sprite_scene(gd, type_name, health, max_health)
    bb = BLOON_SCENE_BOUNDS.get(scene) if scene else None
    if bb is None:
        return None
    sc = getattr(gd.bloons[type_name], "scale", None)
    s = f32(sc if sc is not None else 1.0)
    return tuple(f32(s * f32(s * v)) for v in bb)  # type: ignore[return-value]


def child_spacing(ctx: "StepContext", type_name: str, gd: "GameData | None" = None, x: float = 0.0,
                  health: float = 0.0, max_health: float = 0.0) -> float:
    """[WS2] Child spacing of the parent.

    [RE-BLOONS] CONFIRMED (PopBloon @0x10010b2a5-0x10010b310): ``s = f32(f32(GetMaxX - GetMinX) * 0.5)`` with
    ``GetMinX = f32(x + minX)`` / ``GetMaxX = f32(x + maxX)`` (:func:`sprite_bounds`), replaced by 20 when
    ``20 <= s``. Small bloons: Scale^2 x 15 (Red 9.6 ... Pink 15); MOAB-class: 20. ``UnknownsConfig.child_spacing_px``
    (a dict) overrides it per type."""
    cs = ctx.unknowns.child_spacing_px
    if cs is not None:
        if type_name not in cs:
            ctx.report_unknown("child_spacing_px", f"no spacing for {type_name}; using 0")
            return 0.0
        return f32(min(float(cs[type_name]), CHILD_SPACING_MAX_PX))
    bb = sprite_bounds(gd, type_name, health, max_health) if gd is not None else None
    if bb is None:
        ctx.report_unknown("child_spacing_px", f"no sprite bounds for {type_name}; using 0")
        return 0.0
    s = f32(f32(f32(x + bb[2]) - f32(x + bb[0])) * 0.5)
    return float(CHILD_SPACING_MAX_PX) if float(CHILD_SPACING_MAX_PX) <= s else s


#: [RE-BLOONS] CONFIRMED RayIntersect radius offsets (CRayIntersectionTask::FireAt @0x10042e2fd-0x10042e35e):
#: -20 (@0x100b0e48c) for type flags >= 0x1000 (MOAB-class), else -3 (@0x100b0f0e8).
RAY_RADIUS_OFFSET_MOAB = -20.0
RAY_RADIUS_OFFSET = -3.0


def ray_radius(gd: "GameData", type_name: str, y: float = 0.0, health: float = 0.0,
               max_health: float = 0.0) -> float | None:
    """[RE-BLOONS] Circle radius of a bloon in the RayIntersect test: ``f32(f32(f32(y + maxY) - f32(y + minY)) + c)``,
    the full bounds **height** plus -20 (MOAB-class) / -3 (FireAt @0x10042e3a9-0x10042e3bb; Intersects @0x10042e65e
    squares it). Small bloons: Scale^2 x 28.5 - 3 (Red 15.24, Pink 25.5). None when the scene is unknown."""
    bb = sprite_bounds(gd, type_name, health, max_health)
    if bb is None:
        return None
    c = RAY_RADIUS_OFFSET_MOAB if gd.bloons[type_name].is_moab_class else RAY_RADIUS_OFFSET
    return f32(f32(f32(y + bb[3]) - f32(y + bb[1])) + c)


def true_rbe(gd: "GameData", type_name: str, max_health: float) -> int:
    """[RE-BLOONS] ``CBloon::GetTrueRBE`` @0x1001729a0 (unsigned): file RBE - trunc(file InitialHealth) +
    trunc(max health)."""
    d = gd.bloons[type_name]
    return (int(d.rbe) - int(d.initial_health) + int(max_health)) & 0xFFFFFFFF


def _ring(values: list[int], cap: int) -> list[int]:
    return values[-cap:] if len(values) > cap else values


def _move_gap(b: BloonTable, r: "RuntimeRoute", row: int) -> bool:
    """[ug-hold] The link-gap move flag a bloon hands to its children: the inherited one while it has not moved,
    else the route's gap at its distance."""
    h = b.ug_hold.get(int(b.id[row])) if b.ug_hold else None
    return r.gap_at(float(b.distance[row])) if h is None else h


def hold_move_gap(side: "SideState", gd: "GameData", ctx: "StepContext", row: int) -> None:
    """[ug-hold] Before a distance change that is not a move (``CMoveToPathStatusEffect::SelectTargetLocation``
    @0x1001e2754, the ``CMoveOnCurveStatusEffect::Apply`` release offset): the bloon keeps the flags of its last
    ``UpdateMotion``, so the gap flag at its old distance is held (an entry already held stays)."""
    b = side.bloons
    bid = int(b.id[row])
    if bid in b.ug_hold:
        return
    r = field_routes(side, gd, ctx)[int(b.route[row])]
    if r.underground:
        b.ug_hold[bid] = r.gap_at(float(b.distance[row]))


def _drop_ug_hold(b: BloonTable, moved: np.ndarray) -> None:
    """[ug-hold] The entries of the rows that just moved (ascending row indices): their ``UpdateMotion`` wrote the
    flags from their own position."""
    n = b.n
    for bid in list(b.ug_hold):
        r = int(np.searchsorted(b.id[:n], bid))
        k = int(np.searchsorted(moved, r))
        if r < n and int(b.id[r]) == bid and k < moved.size and int(moved[k]) == r:
            del b.ug_hold[bid]


def _pop(side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables, routes: dict[int, "RuntimeRoute"],
         row: int, pending: list[dict[str, Any]], top: bool = False) -> tuple[list[int], bool]:
    """``PopBloon``: remove the parent, create its children (appended). Returns (child ids, whether the children are
    already in the table — only those can have died to overkill in this pop). ``top``: the first bloon of a
    RecursivePop, whose DeleteBloon (status ``Remove`` calls) :func:`_pop_recursive` runs after the recursion."""
    from bloonsim.engine import status as status_mod

    b = side.bloons
    pid = int(b.id[row])
    ti = int(b.type_idx[row])
    b.alive[row] = False
    _leave_natural_list(side, row)
    st = side.stats
    st["pops"] = st.get("pops", 0) + 1
    if st.get("pop_observers"):  # [pw-eco] CBloonPoppedEvent -> CGrantCashPerPopTask::HandleEvent @0x1003475c8
        from bloonsim.engine.tasks.powers_economy import on_bloon_popped

        on_bloon_popped(side, gd, ctx, pid)
    ctypes = t.children[ti]
    if b.freeplay[row] and not t.is_moab[ti]:
        ctypes = ctypes[:1]
    pstat = b.statuses.get(pid) or {}
    ml = pstat.get(STATUS_FLAGS["MultiLayerDamage"])
    rbed = pstat.get(STATUS_FLAGS["RBEDamage"])
    overflow = float(max(_F32(0.0), -b.health[row]))
    if not ctypes:
        _no_child_event(side, gd, ctx, pid)
        if pstat:
            _status_pop_no_children(side, gd, ctx, pid)
        return [], False
    # [RE-BLOONS] CONFIRMED threshold (PopBloon @0x10010b178-0x10010b219): X = f32(float(TrueRBE) - maxHealth) of the
    # parent, independent of the Freeplay one-child truncation. MultiLayer with Kill (+0x74): no children when
    # -health > X; RBEDamage: no children when -health >= X.
    neg_h = f32(-float(b.health[row]))
    thr = f32(float(true_rbe(gd, t.order[ti], float(b.max_health[row]))) - float(b.max_health[row]))
    if ml is not None and _flag74(ml) and neg_h > thr:
        ctypes = ()
    spend = ctx.unknowns.rbe_damage_spend
    if rbed is not None and neg_h >= thr:
        ctypes = ()
    if not ctypes:
        _no_child_event(side, gd, ctx, pid)
        if pstat:
            _status_pop_no_children(side, gd, ctx, pid)
        return [], False
    shares: list[float] = [0.0] * len(ctypes)
    pool_mode = rbed is not None and overflow > 0 and spend == "true_rbe_pool"
    if rbed is not None and overflow > 0 and not pool_mode:
        if spend != "child_rbe_in_order":
            ctx.report_unknown("rbe_damage_spend", spend)
        pool = overflow
        keep = []
        for k, c in enumerate(ctypes):
            share = min(pool, float(t.rbe[c]))
            pool -= share
            if share >= float(t.rbe[c]):
                continue  # fully consumed: not created
            keep.append((c, share))
        ctypes = tuple(c for c, _s in keep)
        shares = [s for _c, s in keep]
        if not ctypes:
            _no_child_event(side, gd, ctx, pid)
            if pstat:
                _status_pop_no_children(side, gd, ctx, pid)
            return [], False
    n = len(ctypes)
    # [verify1] GetMinX / GetMaxX are world coordinates (side-local + FIELD_ORIGIN): their float32 rounding near
    # x = 256 sets the spacing (real trace tick 6752: a Black child 1.7e-5 off with the local x)
    wx = float(_F32(_F32(b.x[row]) + _F32(FIELD_ORIGIN.get(side.map_side, (0.0, 0.0))[0])))
    sp = child_spacing(ctx, t.order[ti], gd, wx, float(b.health[row]),
                       float(b.max_health[row])) if n > 1 else 0.0
    d = float(b.distance[row])
    phist = b.regrow_history.get(pid)
    half = n // 2
    rnd = side.round.round
    route = int(b.route[row])
    r = routes[route]
    p_gap = _move_gap(b, r, row) if r.underground else False  # [ug-hold]
    child_fp = bool(b.freeplay[row]) and ctx.unknowns.freeplay_status_inherited
    ring = b.hit_ring.get(pid)
    if ring:
        from bloonsim.engine.projectiles import ring_child
    anc = list(b.moab_ancestors.get(pid, ()))
    if t.is_moab[ti]:
        anc = _ring(anc + [pid], MOAB_ANCESTOR_RING)
    child_ids: list[int] = []
    rows_out: list[dict[str, Any]] = []
    for i, c in enumerate(ctypes):
        cd = f32(f32(d - f32(half * sp)) + f32(i * sp))
        cname = t.order[c]
        hp = initial_health(gd, cname, rnd, sent=False, freeplay=child_fp)
        if shares[i] > 0:
            hp_now = f32(hp - shares[i])
        else:
            hp_now = hp
        cid = ctx.new_id()
        child_ids.append(cid)
        camo = bool(b.camo[row]) and not bool(t.camo_immune[c])
        rg = bool(b.regrow[row]) and not bool(t.regen_immune[c])
        x, y = r.position_at(cd)
        ug = False
        if r.underground:  # [ug-hold] its own located link's underground bit, the parent's gap flag
            ug = bool(t.can_go_underground[c]) and r.raw_underground_at(float(cd)) and not p_gap
            b.ug_hold[cid] = p_gap
        rows_out.append(dict(
            id=cid, alive=True, popped=hp_now <= 0, type_idx=c,
            spawned_type_idx=int(b.spawned_type_idx[row]) if rg else c,
            health=hp_now, max_health=hp, route=route, distance=cd, x=x, y=y, camo=camo, regrow=rg,
            regrow_timer=float(b.regrow_timer[row]) if (rg and i == 0) else 0.0, sent=bool(b.sent[row]),
            natural=False, underground=ug, spawn_round=rnd, freeplay=child_fp))
        if ring:
            b.hit_ring[cid] = ring_child(ring)
        if anc:
            b.moab_ancestors[cid] = list(anc)
        if rg and phist is not None:
            # [RE-BLOONS] CRegenStatusEffect GetCopy copies the type history; Apply pushes the child's type when it
            # differs from the back (@0x1001eaa5e..0x1001eac93)
            b.regrow_history[cid] = phist if (phist and phist[-1] == c) else phist + (c,)  # empty: push
    st["children"] = st.get("children", 0) + n
    # [WS9] CBloonPoppedEvent (PopBloon 0x10010b287, right after ConstructChildren) carries the first child;
    # CTargetMovement::HandleEvent @0x100411656 retargets a homing projectile aimed at the parent onto it.
    if side.homing:
        from bloonsim.engine.projectiles import homing_event

        homing_event(side, gd, ctx, "popped", pid, child_ids[0])
    if pstat or ml is not None or pool_mode:
        # the status seam and the overkill damage need the children in the table
        _flush(side, pending)
        b.append_rows(rows_out)
        if ml is not None and overflow > 0:
            # [verify2] CONFIRMED order (PopBloon @0x10010b5f0-0x10010b714, per child): the MultiLayerDamage damage,
            # then the RBEDamage pool, then the status copy (whose MLD/RBEDamage Apply reads the damaged health)
            _multilayer(side, gd, ctx, pid, child_ids, overflow)
        if pool_mode:
            # [RE-BLOONS] the RBEDamage pool is spent at child creation, before the status copy
            _rbe_pool(side, gd, ctx, t, pid, child_ids, overflow)
        if pstat:
            # [WS4b] gd/ctx: children's StatusImmunity, and the Apply() of copied ShredBloon / MoveOnCurve
            if status_mod.on_pop is getattr(status_mod, "on_pop_full", None):
                status_mod.on_pop(side, pid, child_ids, gd=gd, ctx=ctx, delete=not top)
            else:  # a test double of the wave-1 seam signature
                status_mod.on_pop(side, pid, child_ids)
        return child_ids, True
    pending.extend(rows_out)
    return child_ids, False


def _pop_recursive(side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables,
                   routes: dict[int, "RuntimeRoute"], row: int, pending: list[dict[str, Any]]) -> None:
    """[RE-BLOONS] ``CBloonManager::RecursivePop`` @0x10010afcc: breadth-first. Every popped bloon of a level is
    popped (PopBloon, in order) before any of the next level; the survivors keep creation order, so the vector holds
    level-1 survivors, then level-2 survivors, ... (ids ascending).

    [fix-popremove] CONFIRMED ``DeleteBloon`` (status ``Remove`` calls, ``engine.status.on_delete``): a recursively
    popped child right after its PopBloon (RecursivePop @0x10010b05b, inside ``on_pop``); the top-level bloon after
    the recursion and the RemoveOnPop pass (CBloonManager::Process @0x10010bc08)."""
    level = [row]
    b = side.bloons
    top_id = int(b.id[row])
    survivors: list[int] = []
    while level:
        nxt: list[int] = []
        for r in level:
            kids, in_table = _pop(side, gd, ctx, t, routes, r, pending, top=r == row)
            if in_table:
                for cid in kids:
                    crow = b.row_of(cid)
                    if b.alive[crow] and b.health[crow] <= 0:
                        nxt.append(crow)
                    else:
                        survivors.append(cid)
        level = nxt
    if b.statuses:
        from bloonsim.engine import status as status_mod

        if survivors:
            status_mod.remove_on_pop(side, survivors)
        if top_id in b.statuses and status_mod.on_pop is getattr(status_mod, "on_pop_full", None):
            status_mod.on_delete(side, top_id, gd=gd, ctx=ctx)


def _rbe_pool(side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables, pid: int,
              child_ids: list[int], overflow: float) -> None:
    """[RE-BLOONS] CONFIRMED RBEDamage spend (PopBloon @0x10010b69f-0x10010b6fe): pool = -parentHealth; for each child
    in order while pool > 0: ``ApplyDamage(child, pool, parent's last damage type)``; if it popped,
    ``pool = f32(pool - float(GetTrueRBE(child)))``, else pool = 0."""
    from bloonsim.engine import damage

    b = side.bloons
    dtype = b.last_damage_type.get(pid, "")
    pool = f32(overflow)
    for cid in child_ids:
        if not pool > 0.0:
            break
        crow = b.row_of(cid)
        damage.apply_damage(side, gd, ctx, crow, pool, dtype)  # type: ignore[arg-type]
        if b.health[crow] <= 0:
            pool = f32(pool - float(true_rbe(gd, t.order[int(b.type_idx[crow])], float(b.max_health[crow]))))
        else:
            pool = 0.0


def _no_child_event(side: "SideState", gd: "GameData", ctx: "StepContext", pid: int) -> None:
    """[WS9] CBloonPoppedEvent without children: a homing projectile aimed at the bloon gets a null target."""
    if side.homing:
        from bloonsim.engine.projectiles import homing_event

        homing_event(side, gd, ctx, "popped", pid, None)


def _status_pop_no_children(side: "SideState", gd: "GameData", ctx: "StepContext", pid: int) -> None:
    """[WS9] ClearStatusEffects for a pop without children (the CBloonPoppedEvent hooks, e.g. a Vac release, still
    run and may draw tower RNG)."""
    from bloonsim.engine import status as status_mod

    if status_mod.on_pop is getattr(status_mod, "on_pop_full", None):
        status_mod.on_pop(side, pid, [], gd=gd, ctx=ctx)
    else:
        status_mod.on_pop(side, pid, [])


def _flag74(ml: Any) -> bool:
    """MultiLayerDamage effect flag +0x74 ("no children if the overflow exceeds their RBE", ES §3.4). WS4 is
    expected to expose it as ``StatusInstance.params["flag_0x74"]``."""
    params = getattr(ml, "params", None) or {}
    return bool(params.get("flag_0x74", False))


def _multilayer(side: "SideState", gd: "GameData", ctx: "StepContext", pid: int, child_ids: list[int],
                overflow: float) -> None:
    """Every child takes ``ApplyDamage(overflow, lastDamageType)``; dead children pop in the same tick
    (:func:`_pop_recursive`, breadth-first)."""
    from bloonsim.engine import damage

    b = side.bloons
    dtype = b.last_damage_type.get(pid, "")
    for cid in child_ids:
        crow = b.row_of(cid)
        if dtype:
            b.last_damage_type[cid] = dtype
        damage.apply_damage(side, gd, ctx, crow, overflow, dtype)  # type: ignore[arg-type]


def regrow_target(t: BloonTables, cur: int, spawned: int, choice: str) -> int | None:
    """[WS2] The type one layer up from ``cur`` toward ``spawned`` (``UnknownsConfig.regrow_parent_choice``)."""
    key = (cur, spawned, choice)
    if key in t.regrow_next:
        v = t.regrow_next[key]
        return None if v < 0 else v
    cands = [p for p in t.parents[cur] if p == spawned or p in t.descendants[spawned]]
    res: int | None
    if not cands:
        res = None
    elif choice == "highest_flag":
        res = cands[-1]
    else:
        res = cands[0]
    t.regrow_next[key] = -1 if res is None else res
    return res


def _regrow(side: "SideState", gd: "GameData", ctx: "StepContext", t: BloonTables, row: int,
            pending: list[dict[str, Any]]) -> None:
    """``UpgradeBloon``: replace with a full-health bloon one layer up, same distance and memory; the statuses are
    copied as on a pop (``engine.status.on_regrow``)."""
    b = side.bloons
    cur = int(b.type_idx[row])
    spawned = int(b.spawned_type_idx[row])
    old = int(b.id[row])
    choice = ctx.unknowns.regrow_parent_choice
    up = b.upgrade_to.pop(old, None)  # [pw-bloon] a spawn-modifier rank-up (same UpgradeBloon)
    hist = b.regrow_history.get(old) if (choice == "lineage" and up is None) else None
    new_hist: tuple[int, ...] | None = None
    hp: float | None = None
    if up is not None:
        nxt, hp = up
        spawned = nxt
        h = b.regrow_history.get(old)
        if h is not None:
            # the Regen copy's Apply on the new bloon pushes its type (as a child's): park 163103 t11632, a Black child
            # of such a Zebra regrows into a Zebra
            new_hist = h if (h and h[-1] == nxt) else h + (nxt,)
    elif hist is not None:
        # [RE-BLOONS] CONFIRMED (CRegenStatusEffect @0x1001eaa5e..0x1001eac93): a history of one type does nothing;
        # else pop_back and grow into the new back (+0x288)
        if len(hist) < 2:
            return
        nxt: int | None = hist[-2]
        new_hist = hist[:-1]
    else:
        if cur == spawned:
            return
        if choice not in ("lowest_flag", "highest_flag", "lineage"):
            ctx.report_unknown("regrow_parent_choice", choice)
        nxt = regrow_target(t, cur, spawned, "highest_flag" if choice == "highest_flag" else "lowest_flag")
    if nxt is None:
        return
    new = ctx.new_id()
    fp = bool(b.freeplay[row])
    if hp is None:
        hp = initial_health(gd, t.order[nxt], side.round.round, sent=False, freeplay=fp)
    # [RE-BLOONS] CONFIRMED: CBloonManager::UpgradeBloon @0x10010bd22 builds a full-health bloon (Construct) and copies
    # the statuses with GetCopy, which resets the regen timer (+0xac = 0, CRegenStatusEffect::GetCopy @0x1001eab70):
    # the regrown bloon starts at 0.
    pending.append(dict(
        id=new, alive=True, popped=False, type_idx=nxt, spawned_type_idx=spawned, health=hp, max_health=hp,
        route=int(b.route[row]), distance=float(b.distance[row]), x=float(b.x[row]), y=float(b.y[row]),
        camo=bool(b.camo[row]) and not bool(t.camo_immune[nxt]), regrow=bool(b.regrow[row]),
        regrow_timer=0.0, sent=bool(b.sent[row]), natural=False,
        underground=bool(b.underground[row]) and bool(t.can_go_underground[nxt]),
        spawn_round=int(b.spawn_round[row]), freeplay=fp))
    for d in (b.hit_ring, b.moab_ancestors, b.last_damage_type, b.ug_hold):  # [ug-hold] the cursor goes along
        if old in d:
            d[new] = d.pop(old)
    b.regrow_history.pop(old, None)
    if new_hist is not None:
        b.regrow_history[new] = new_hist
    if b.statuses.get(old):
        # [fix-regrow] CONFIRMED UpgradeBloon @0x10010be1f ClearStatusEffects(true) on the old bloon, then
        # @0x10010c07e-0x10010c0e1 every survivor's GetCopy (vtable +0x10) goes through AddStatusEffect(copy, false,
        # false) on the new one: the copies (e.g. a glue DoT timer restarting at 0) need the new row in the table
        from bloonsim.engine import status as status_mod

        _flush(side, pending)
        status_mod.on_regrow(side, old, new, gd=gd, ctx=ctx)
    b.statuses.pop(old, None)
    b.alive[row] = False
    _leave_natural_list(side, row)
    st = side.stats
    if up is None:
        st["regrows"] = st.get("regrows", 0) + 1
    if side.homing:  # [WS9] CBloonUpgradedEvent: a homing projectile follows the new bloon (@0x100411686)
        from bloonsim.engine.projectiles import homing_event

        homing_event(side, gd, ctx, "upgraded", old, new)
    # [p-pursuit] CBloonUpgradedEvent: an aircraft pursuing the old bloon follows the new one (SPursuitInfo @0x1002b07d4)
    from bloonsim.engine.aircraft import on_bloon_upgraded

    on_bloon_upgraded(side, old, new)
