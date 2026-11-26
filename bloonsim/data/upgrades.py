"""Upgrade application: (tower, purchase sequence) -> :class:`ResolvedTower`.  [WS1]

**[RE-UPG] Default model ``swap_replay="binary"``, CONFIRMED statically in BTDB-Steam 6.24** (supersedes the
model notes below, which describe the legacy readings kept for the diff report):

* ``CTowerManager::UpgradeTower`` calls ``ApplyUpgrade`` (@0x10016e7ae) *before* ``IncrementUpgradeLevel``
  (@0x10016e7c4): every TowerUpgrade / WeaponUpgrade RMUC sees the tiers before the purchase.
* ``CTowerFactory::ApplyUpgrade`` @0x1000a270a: IsAircraftUpgrade -> the aircraft, else the tower; TowerUpgrade,
  TowerUpgrades, WeaponUpgrade, WeaponUpgrades in that order.
* ``ApplyTowerUpgrade`` @0x1000a2f08: RMUC fail skips it all; ``Weapons`` slots 0..34 ascending: a file loads a
  fresh weapon (``AddWeapon`` @0x10009fd0e; slot active reset to ActiveWeaponSlots) and replays every owned
  upgrade's WeaponUpgrade(s) on that slot, path 0 tiers then path 1 (0x1000a32cc-0x1000a364d); ``""`` removes
  it. Then EnableSlot, TargetingMode (appends First/Last/Close/Strong[/Submerged] or the mode), AvailableTargetModes
  (appended) and a fixed list of .tower fields; ``TargetRange`` is not read.
* ``CWeaponFactory::ApplyUpgrade`` @0x1000bb2bc: a TaskUpgrade bumps the weapon's per-path counter and is
  recorded (before the RMUC check); RMUC (from Replace, else the WU map) gates the fields; only the
  ``_BIN_WU_FIELDS`` are read (Replace sets, Adjust adds / ORs / appends); multipliers are multiplied in at once.
* Task trees (``ConstructSubTasks`` @0x1000afd52): file tasks + the weapon file's TaskUpgrade lists path 0
  [0, e0) then path 1 [0, e1) (lists filled first-writer-wins by ``BuildUpgradedTowers`` @0x1000a246e); op RMUC
  against (e0, e1); SelectByType = first match depth-first (``GetFirstChildByTaskType`` @0x1000c17b0).

**Engine model (ES §6.1, CONFIRMED; it wins over research):** ``CTowerFactory::ApplyUpgrade`` applies each upgrade
**incrementally at purchase time**, in purchase order. The research "rebuild model" (research/towers/
_schema_group_a.md §5, _schema_group_b.md §7) is an approximation: where it differs, the incremental result is
the truth, and the difference must be reported (WS1 acceptance).

Per purchased upgrade, in order, against the tower's *current* state:
1. ``TowerUpgrade(s)``: ``Weapons`` (a slot swap loads a fresh copy of the weapon file; ``""`` empties the slot;
   the runtime gives a swapped slot a new idle weapon), then ``Replace`` / ``Adjust`` / ``EnableSlot``. With
   ``IsAircraftUpgrade``, these go to the aircraft (``AircraftList[0]``).
2. ``WeaponUpgrade(s)`` on the current slots: ``SlotIndex``/``SlotIndices`` (neither -> slot 0), ``Adjust`` (numbers
   add, nested dicts add per key, lists append), ``Replace`` (nested dicts: ``ResolutionPolicy.nested_replace``),
   ``TaskUpgrade`` op scripts. ``SelectByType`` = all matches at the shallowest depth (siblings policy:
   ``ResolutionPolicy.select_by_type_siblings``); ``SelectByLocation`` indexes ``Tasks``.
   ``RequiresMinUpgradeCounters [a, b]`` is checked against the counters **after this purchase** (INFERRED: the
   counters at purchase time; WS1 documents any case where the choice matters).
Empty selections and empty target slots are no-ops (counted in ``ResolvedTower.noop_ops`` for the conformance
report). [WS1] Absent fields follow ``ResolutionPolicy.adjust_absent`` (default: inserted, see below).

Combo cost = ``BaseCost + sum of the listed prices of the bought tiers`` at PriceModifier 1.0. The match applies
PriceModifier, village discounts and powers on top.

[WS1] Choices the data forces, each a :class:`ResolutionPolicy` field backed by an ``UnknownsConfig`` knob:

* ``adjust_absent`` (``UnknownsConfig.adjust_absent_field``): an ``Adjust`` naming a field the target lacks.
  ``"insert"`` (default) treats the missing value as 0 / empty and stores the delta; ``"noop"`` skips it (group-A
  research generator). Evidence for "insert": every Monkey Village upgrade adjusts ``Modifier`` keys the base
  TowerModifier does not have (``Modifier`` holds only ``Cost``); under "noop" Monkey Beacon, Jungle Drums, Monkey
  Fort, Radar Scanner and MIB would do nothing. The insert reading is also what a JSON-tree implementation gives
  (a null member reads as 0). Absent-field adjusts are still logged in ``noop_ops`` under "noop" and
  ``inserted_ops`` (``ResolvedTower.extra``) under "insert".
* ``adjust_non_numeric`` (``UnknownsConfig.adjust_non_numeric``): ``Adjust`` carrying a string/bool/list on an
  existing field. ``"merge"`` (default; group-B generator): strings/bools overwrite (except a nested ``Type``,
  which is only a matching hint), a numeric pair adds element-wise, other lists append the new items.
  ``"ignore"`` (group-A generator): leave the field unchanged.
* ``rmuc_counters`` (``UnknownsConfig.rmuc_counters``): ``"after"`` (default) / ``"before"`` this purchase.
* ``swap_replay`` (``UnknownsConfig.upgrade_swap_replay``): what a slot swap does to the effects of upgrades bought
  earlier. ``"none"`` (the model above): the fresh weapon file replaces them, so they are lost.
  ``"replay"``: after the swap, the ``WeaponUpgrade`` entries of every earlier purchase (purchase order, each with
  the counters it was bought with) are re-applied to the swapped slots only. The data is written for the second
  reading (RingOfFire.weapon CooldownTime 1.3242857 = 0.2022857 + the three path-1 cuts; TripleDarts.weapon
  centre NumPersists 1 vs wiki 5; Bloonchipper's Suckier multiplier vs the p1t2 swap; More Bananas' slot-1
  MaxShots), but ES only says "incremental" and "new CWeapon"; see docs/simulator/upgrade_diff_report.md.
  ``"rebuild"``: every purchase rebuilds the definition from the base tower, applying the owned upgrades in
  purchase order (swaps first, then weapon ops; counters = current tiers). This is the research rebuild model
  with purchase order instead of file order; it also satisfies the cross-path ``RequiresMinUpgradeCounters``
  fix-ups in either order (Ring of Fire AoE range, Glaive damage type), which ``"replay"`` does not.
  ``"rebuild_file_order"`` (default since 2026-10-10): the research rebuild model itself at every purchase (file order; the result depends
  only on the tiers). It is the only reading consistent with every wiki-checked claim, including Sub "Barbed Darts
  has no effect when Airburst Darts is purchased, regardless of order".

Ops inside one ``WeaponUpgrade`` run as ``Adjust``, ``Replace``, then ``TaskUpgrade`` (both research generators;
the engine order is not traced and no 6.24 entry has two of them touching the same field).
"""

from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Mapping

from bloonsim.data.towers import WeaponSpec, weapon_from_raw
from bloonsim.data.units import scale_task_op, scale_weapon_upgrade_adjust

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import UpgradeDef
    from bloonsim.unknowns import UnknownsConfig


_POLICY_VALUES: dict[str, tuple[str, ...]] = {
    "select_by_type_siblings": ("dfs_first", "all", "first"),
    "nested_replace": ("deep_merge", "replace"),
    "adjust_absent": ("insert", "noop"),
    "adjust_non_numeric": ("binary", "merge", "ignore"),
    "rmuc_counters": ("before", "after"),
    "swap_replay": ("binary", "none", "replay", "rebuild", "rebuild_file_order"),
}


@dataclass(frozen=True, slots=True)
class ResolutionPolicy:
    # [RE-UPG] defaults = the values CONFIRMED from the 6.24 binary (see the module docstring)
    select_by_type_siblings: str = "dfs_first"  # UnknownsConfig.select_by_type_siblings
    nested_replace: str = "deep_merge"  # UnknownsConfig.nested_replace
    adjust_absent: str = "insert"  # [WS1] UnknownsConfig.adjust_absent_field: "insert" | "noop"
    adjust_non_numeric: str = "binary"  # [WS1] UnknownsConfig.adjust_non_numeric: "binary" | "merge" | "ignore"
    rmuc_counters: str = "before"  # [WS1] UnknownsConfig.rmuc_counters: "before" | "after"
    #: [WS1] UnknownsConfig.upgrade_swap_replay: "binary" | "none" | "replay" | "rebuild" | "rebuild_file_order"
    swap_replay: str = "binary"  # matches UnknownsConfig.upgrade_swap_replay default

    def __post_init__(self) -> None:
        for name, allowed in _POLICY_VALUES.items():
            if getattr(self, name) not in allowed:
                raise ValueError(f"ResolutionPolicy.{name}={getattr(self, name)!r}; expected one of {allowed}")

    @classmethod
    def from_unknowns(cls, u: "UnknownsConfig") -> "ResolutionPolicy":
        return cls(select_by_type_siblings=u.select_by_type_siblings, nested_replace=u.nested_replace,
                   adjust_absent=getattr(u, "adjust_absent_field", "insert"),
                   adjust_non_numeric=getattr(u, "adjust_non_numeric", "binary"),
                   rmuc_counters=getattr(u, "rmuc_counters", "before"),
                   swap_replay=getattr(u, "upgrade_swap_replay", "binary"))


#: Policy that reproduces the group-A research generator (research/towers/_gen/gen_towers.py).
RESEARCH_GROUP_A_POLICY = ResolutionPolicy(select_by_type_siblings="all", nested_replace="deep_merge",
                                           adjust_absent="noop", adjust_non_numeric="ignore")
#: Policy that reproduces the group-B research generator (research/towers/_gen/group_b/engine.py).
RESEARCH_GROUP_B_POLICY = ResolutionPolicy(select_by_type_siblings="all", nested_replace="replace",
                                           adjust_absent="insert", adjust_non_numeric="merge")

#: (tower type, purchase sequence of path indices), e.g. ("BananaFarm", (0, 0, 1)) = 2/1 bought p1, p1, p2.
ResolvedKey = tuple[str, tuple[int, ...]]


@dataclass(frozen=True, slots=True)
class ResolvedTower:
    key: ResolvedKey
    tiers: tuple[int, int]  # (path-1 tier, path-2 tier)
    tower_fields: Mapping[str, Any]  # .tower fields after TowerUpgrade Replace/Adjust (CanTargetCamo, ...)
    weapons: tuple[WeaponSpec | None, ...]  # by slot (None = empty slot)
    active_slots: tuple[bool, ...]  # after EnableSlot ops (slots past the list: True)
    swapped_slots_last: tuple[int, ...]  # slots whose weapon the *last* upgrade replaced (runtime: new idle weapon)
    aircraft: "ResolvedTower | None"  # resolved aircraft sub-tower with IsAircraftUpgrade ops
    combo_cost: float  # base + listed upgrade prices (PriceModifier 1.0)
    noop_ops: tuple[str, ...] = ()  # descriptions of ops that selected nothing (diagnostics)
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def can_target_camo(self) -> bool:
        return bool(self.tower_fields.get("CanTargetCamo", False))

    def weapon(self, slot: int) -> WeaponSpec | None:
        return self.weapons[slot] if 0 <= slot < len(self.weapons) else None

    @property
    def slot_files(self) -> tuple[str, ...]:
        return tuple(self.extra.get("slot_files", ()))


# --------------------------------------------------------------------------------------------------
# Legality and prices
# --------------------------------------------------------------------------------------------------

def is_legal_combo(gd: "GameData", tower: str, p1: int, p2: int) -> bool:
    """True iff ``f"{p1}{p2}"`` is in the tower's sprite UpgradeLevels (21 combos for every player tower)."""
    t = gd.towers.get(tower)
    return t is not None and (p1, p2) in t.legal_combos


def tiers_of(seq: tuple[int, ...]) -> tuple[int, int]:
    return (sum(1 for p in seq if p == 0), sum(1 for p in seq if p == 1))


def is_legal_sequence(gd: "GameData", tower: str, seq: tuple[int, ...]) -> bool:
    """Every prefix of ``seq`` is a legal combo (tiers are bought in order within a path)."""
    if any(p not in (0, 1) for p in seq):
        return False
    a = b = 0
    for p in seq:
        a, b = (a + 1, b) if p == 0 else (a, b + 1)
        if not is_legal_combo(gd, tower, a, b):
            return False
    return True


def legal_sequences(gd: "GameData", tower: str) -> tuple[tuple[int, ...], ...]:
    """Every legal purchase sequence (every order of every legal combo), shortest first, then lexicographic."""
    out: list[tuple[int, ...]] = [()]
    frontier: list[tuple[int, ...]] = [()]
    while frontier:
        nxt = []
        for s in frontier:
            for p in (0, 1):
                s2 = s + (p,)
                if is_legal_combo(gd, tower, *tiers_of(s2)):
                    nxt.append(s2)
        out.extend(nxt)
        frontier = nxt
    return tuple(out)


def upgrade_price(gd: "GameData", tower: str, path: int, tier: int) -> float:
    """Price of buying ``tier`` (1..4) on ``path`` (0/1), before modifiers."""
    return float(gd.towers[tower].upgrade_prices[path][tier - 1])


def combo_cost(gd: "GameData", tower: str, p1: int, p2: int) -> float:
    t = gd.towers[tower]
    return float(t.base_cost) + sum(t.upgrade_prices[0][:p1]) + sum(t.upgrade_prices[1][:p2])


# --------------------------------------------------------------------------------------------------
# Mutable working state (copy-on-write per slot) and the primitive ops
# --------------------------------------------------------------------------------------------------

class _Body:
    """One tower body being upgraded (the placed tower, or its aircraft)."""

    __slots__ = ("type_name", "folder", "fields", "slots", "files", "active", "specs", "_own_fields", "_own",
                 "wcount")

    def __init__(self, type_name: str, folder: str, fields: dict, slots: list, files: list, active: list):
        self.type_name, self.folder = type_name, folder
        self.fields, self.slots, self.files, self.active = fields, slots, files, active
        self.specs: list[WeaponSpec | None | bool] = [False] * len(slots)  # False = not converted yet
        self._own_fields = True
        self._own = set(range(len(slots)))
        #: [RE-UPG] per slot: the weapon's TaskUpgrade counters (CWeapon +0xe0 path 0, +0xe4 path 1)
        self.wcount: list[tuple[int, int]] = [(0, 0)] * len(slots)

    def fork(self) -> "_Body":
        b = _Body.__new__(_Body)
        b.type_name, b.folder = self.type_name, self.folder
        b.fields, b.slots, b.files, b.active = self.fields, list(self.slots), list(self.files), list(self.active)
        b.specs = list(self.specs)
        b._own_fields = False
        b._own = set()
        b.wcount = list(self.wcount)
        return b

    def mutable_fields(self) -> dict:
        if not self._own_fields:
            self.fields = copy.deepcopy(self.fields)
            self._own_fields = True
        return self.fields

    def ensure_len(self, n: int) -> None:
        while len(self.slots) < n:
            self.slots.append(None)
            self.files.append("")
            self.specs.append(False)
            self.wcount.append((0, 0))
        while len(self.active) < n:
            self.active.append(True)  # slots past ActiveWeaponSlots / installed by upgrades are active

    def mutable_slot(self, i: int) -> dict | None:
        w = self.slots[i]
        if w is not None and i not in self._own:
            w = copy.deepcopy(w)
            self.slots[i] = w
            self._own.add(i)
        self.specs[i] = False
        return w

    def set_slot(self, i: int, raw: dict | None, file: str) -> None:
        self.ensure_len(i + 1)
        self.slots[i] = raw
        self.files[i] = file
        self.specs[i] = False
        self.wcount[i] = (0, 0)  # a fresh CWeapon starts with zero TaskUpgrade counters
        self._own.add(i)

    def spec(self, i: int) -> WeaponSpec | None:
        s = self.specs[i]
        if s is False:
            w = self.slots[i]
            s = weapon_from_raw(w, self.folder, self.files[i]) if w is not None else None
            self.specs[i] = s
        return s  # type: ignore[return-value]


class _State:
    __slots__ = ("body", "aircraft", "noop", "inserted", "swapped", "history", "tu_events")

    def __init__(self, body: _Body, aircraft: _Body | None):
        self.body, self.aircraft = body, aircraft
        self.noop: list[str] = []
        self.inserted: list[str] = []
        self.swapped: list[int] = []
        #: purchases so far: (upgrade, counters used for its RequiresMinUpgradeCounters)
        self.history: list[tuple["UpgradeDef", tuple[int, int]]] = []
        #: [RE-UPG] TaskUpgrade pushes in order: (folder, file, path, weapon counter after the increment, ops)
        self.tu_events: list[tuple[str, str, int, int, list]] = []

    def fork(self) -> "_State":
        s = _State(self.body.fork(), self.aircraft.fork() if self.aircraft is not None else None)
        s.noop, s.inserted, s.history = list(self.noop), list(self.inserted), list(self.history)
        s.tu_events = list(self.tu_events)
        return s


class _Ctx:
    """Per-op context: policy, counters for RequiresMinUpgradeCounters, diagnostics sink, label."""

    __slots__ = ("policy", "counters", "state", "label")

    def __init__(self, policy: ResolutionPolicy, counters: tuple[int, int], state: _State, label: str):
        self.policy, self.counters, self.state, self.label = policy, counters, state, label

    def noop(self, msg: str) -> None:
        self.state.noop.append(f"{self.label}: {msg}")

    def inserted(self, msg: str) -> None:
        self.state.inserted.append(f"{self.label}: {msg}")


_META_KEYS = ("Operation", "RequiresMinUpgradeCounters")


def _req_ok(d: Any, counters: tuple[int, int]) -> bool:
    if isinstance(d, Mapping) and "RequiresMinUpgradeCounters" in d:
        r = d["RequiresMinUpgradeCounters"]
        return counters[0] >= int(r[0]) and counters[1] >= int(r[1])
    return True


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _empty_like(v: Any) -> Any:
    if isinstance(v, Mapping):
        return {}
    if isinstance(v, list):
        return []
    return 0


def _adjust(target: dict, delta: Mapping[str, Any], ctx: _Ctx, where: str, nested: bool = False) -> None:
    for k, v in delta.items():
        if k in _META_KEYS:
            continue
        if k not in target:
            if k == "Type" and nested:
                if ctx.policy.adjust_absent == "insert":
                    target[k] = v  # nested Type hint on a dict that did not have one
                continue
            if ctx.policy.adjust_absent == "noop":
                ctx.noop(f"Adjust of absent field {where}.{k}")
                continue
            if not isinstance(v, (Mapping, list)):
                ctx.inserted(f"Adjust of absent field {where}.{k} = {v!r}")
                target[k] = copy.deepcopy(v)  # 0 + delta (numbers); the value itself otherwise
                continue
            if isinstance(v, list):
                ctx.inserted(f"Adjust of absent field {where}.{k} = {v!r}")
            target[k] = _empty_like(v)  # dicts: recurse below, logging each inserted member
        cur = target[k]
        if isinstance(v, Mapping):
            if isinstance(cur, dict):
                _adjust(cur, v, ctx, f"{where}.{k}", nested=True)
            else:
                ctx.noop(f"Adjust dict onto non-dict {where}.{k}")
        elif _is_num(v):
            if _is_num(cur):
                target[k] = cur + v
            else:
                ctx.noop(f"Adjust number onto non-number {where}.{k}={cur!r}")
        elif k == "Type":
            if cur != v:
                ctx.noop(f"Adjust Type hint {v!r} differs from {where}.Type={cur!r}")
        elif ctx.policy.adjust_non_numeric == "binary":
            # [RE-UPG] CONFIRMED JSON_PropertyReader adjust semantics: bool ORs (@0x100081cdc), string appends
            # (@0x100085588), arrays append (Adjust<vector> @0x100806844; TasksToProcessOnCollision @0x1000b67e3)
            if isinstance(v, bool):
                target[k] = bool(cur) or v
            elif isinstance(v, str):
                target[k] = (cur if isinstance(cur, str) else "") + v
            elif isinstance(v, list) and isinstance(cur, list):
                target[k] = list(cur) + copy.deepcopy(v)
            else:
                ctx.noop(f"Adjust {v!r} onto {where}.{k}={cur!r} (type mismatch)")
        elif cur == v:
            continue
        elif ctx.policy.adjust_non_numeric == "ignore":
            ctx.noop(f"Adjust non-numeric {where}.{k}: {cur!r} -> {v!r} ignored")
        elif isinstance(v, list):
            if not cur:
                target[k] = copy.deepcopy(v)
            elif (isinstance(cur, list) and len(cur) == 2 and len(v) == 2
                  and all(_is_num(x) for x in list(cur) + list(v))):
                target[k] = [cur[0] + v[0], cur[1] + v[1]]
                ctx.inserted(f"Adjust numeric pair {where}.{k}: {cur!r} + {v!r}")
            elif isinstance(cur, list):
                target[k] = list(cur) + [copy.deepcopy(x) for x in v if x not in cur]
            else:
                ctx.noop(f"Adjust list onto non-list {where}.{k}")
        else:
            target[k] = copy.deepcopy(v)


def _replace(target: dict, vals: Mapping[str, Any], ctx: _Ctx) -> None:
    for k, v in vals.items():
        if k in _META_KEYS:
            continue
        if isinstance(v, Mapping) and isinstance(target.get(k), dict) and ctx.policy.nested_replace == "deep_merge":
            _replace(target[k], v, ctx)
        else:
            target[k] = copy.deepcopy(v)


def _children(t: Any) -> list:
    if isinstance(t, dict):
        c = t.get("Tasks")
        return c if isinstance(c, list) else []
    return []


def _dfs_first(node: Any, typ: str) -> dict | None:
    for c in _children(node):
        if isinstance(c, dict):
            if c.get("Type") == typ:
                return c
            hit = _dfs_first(c, typ)
            if hit is not None:
                return hit
    return None


def _select_by_type(weapon: dict, typ: str, siblings: str) -> list[dict]:
    """``"dfs_first"`` ([RE-UPG] CONFIRMED ``SNode::GetFirstChildByTaskType`` @0x1000c17b0): the first task of
    ``typ`` in depth-first pre-order (file order). Legacy readings: breadth-first, all tasks of ``typ`` at the
    shallowest depth where any exists (``"all"``) or only the first of them (``"first"``)."""
    if siblings == "dfs_first":
        hit = _dfs_first(weapon, typ)
        return [hit] if hit is not None else []
    level = [t for t in _children(weapon) if isinstance(t, dict)]
    while level:
        hits = [t for t in level if t.get("Type") == typ]
        if hits:
            return hits if siblings == "all" else hits[:1]
        level = [c for t in level for c in _children(t) if isinstance(c, dict)]
    return []


def _select_by_location(weapon: dict, loc: list) -> list[dict]:
    node: Any = weapon
    for i in loc:
        ch = _children(node)
        if not isinstance(i, int) or i < 0 or i >= len(ch):
            return []
        node = ch[i]
    return [node] if isinstance(node, dict) and node is not weapon else []


def _apply_task_upgrade(w: dict, ops: list, ctx: _Ctx, where: str) -> None:
    sel: list[dict] = []
    sel_desc = "(none)"
    for op in ops:
        if not isinstance(op, Mapping):
            continue
        o = op.get("Operation")
        if o == "SelectByType":
            sel = _select_by_type(w, str(op.get("Type")), ctx.policy.select_by_type_siblings)
            sel_desc = f"SelectByType {op.get('Type')}"
            if not sel:
                ctx.noop(f"{where}: {sel_desc} selected nothing")
        elif o == "SelectByLocation":
            sel = _select_by_location(w, list(op.get("Location") or ()))
            sel_desc = f"SelectByLocation {op.get('Location')}"
            if not sel:
                ctx.noop(f"{where}: {sel_desc} selected nothing")
        elif o in ("Adjust", "Replace"):
            if not _req_ok(op, ctx.counters):
                continue
            for t in sel:
                sop = scale_task_op(t, op)  # ES §1.5: the 0.625 keys of the selected task's type
                if o == "Adjust":
                    _adjust(t, sop, ctx, f"{where}/{t.get('Type')}")
                else:
                    _replace(t, sop, ctx)
        else:
            ctx.noop(f"{where}: unknown TaskUpgrade operation {o!r}")


def _load_raw_weapon(gd: "GameData", folder: str, file: str) -> dict | None:
    spec = gd.weapons.get((folder, file))
    return spec.to_raw() if spec is not None else None


def _apply_tower_upgrade(gd: "GameData", body: _Body, tu: Mapping[str, Any], ctx: _Ctx, swapped: list[int]) -> None:
    if not _req_ok(tu, ctx.counters):
        return
    for k, f in (tu.get("Weapons") or {}).items():
        i = int(k)
        if f:
            raw = _load_raw_weapon(gd, body.folder, f)
            if raw is None:
                ctx.noop(f"weapon file {body.folder}/{f} missing (slot {i} left empty)")
            body.set_slot(i, raw, f)
        else:
            body.set_slot(i, None, "")
        swapped.append(i)
    if isinstance(tu.get("Replace"), Mapping):
        _replace(body.mutable_fields(), tu["Replace"], ctx)
    if isinstance(tu.get("Adjust"), Mapping):
        _adjust(body.mutable_fields(), tu["Adjust"], ctx, "tower")
    if "EnableSlot" in tu:
        i = int(tu["EnableSlot"])
        body.ensure_len(i + 1)
        body.active[i] = True


def _slot_indices(wu: Mapping[str, Any]) -> list[int]:
    """CTowerFactory::ApplyWeaponUpgrade @0x1000a50ce: ``SlotIndex`` first, else ``SlotIndices``, else slot 0."""
    if "SlotIndex" in wu:
        return [int(wu["SlotIndex"])]
    if "SlotIndices" in wu:
        return [int(i) for i in wu["SlotIndices"]]
    return [0]


def _apply_weapon_upgrade(body: _Body, wu: Mapping[str, Any], ctx: _Ctx, only: Iterable[int] | None = None) -> None:
    if not _req_ok(wu, ctx.counters):
        return
    for i in _slot_indices(wu):
        if only is not None and i not in only:
            continue
        if i >= len(body.slots) or body.slots[i] is None:
            ctx.noop(f"slot {i} is empty")
            continue
        w = body.mutable_slot(i)
        where = f"slot{i}:{body.files[i]}"
        if isinstance(wu.get("Adjust"), Mapping) and _req_ok(wu["Adjust"], ctx.counters):
            _adjust(w, scale_weapon_upgrade_adjust(wu["Adjust"]), ctx, where)  # ES §1.5
        if isinstance(wu.get("Replace"), Mapping) and _req_ok(wu["Replace"], ctx.counters):
            _replace(w, wu["Replace"], ctx)
        if isinstance(wu.get("TaskUpgrade"), list):
            _apply_task_upgrade(w, wu["TaskUpgrade"], ctx, where)


def _initial_body(gd: "GameData", type_name: str, noop: list[str]) -> _Body:
    t = gd.towers[type_name]
    body = _Body(type_name, t.weapon_folder or type_name, copy.deepcopy(dict(t.raw)), [], [], list(t.active_weapon_slots))
    for i, f in enumerate(t.default_weapons):
        raw = _load_raw_weapon(gd, body.folder, f) if f else None
        if f and raw is None:
            noop.append(f"base: default weapon {body.folder}/{f} missing (slot {i} left empty)")
        body.set_slot(i, raw, f if raw is not None else "")
    return body


def _initial_state(gd: "GameData", tower: str) -> _State:
    t = gd.towers[tower]
    noop: list[str] = []
    body = _initial_body(gd, tower, noop)
    air = None
    if t.aircraft_list and t.aircraft_list[0] in gd.towers:
        air = _initial_body(gd, t.aircraft_list[0], noop)
    s = _State(body, air)
    s.noop.extend(noop)
    return s


def _upgrade_label(u: "UpgradeDef") -> str:
    return f"p{u.path + 1}t{u.tier} {u.name}"


def _apply_purchase(gd: "GameData", st: _State, u: "UpgradeDef", counters: tuple[int, int],
                    policy: ResolutionPolicy) -> None:
    ctx = _Ctx(policy, counters, st, _upgrade_label(u))
    body = st.body
    if u.is_aircraft_upgrade:
        if st.aircraft is None:
            ctx.noop("IsAircraftUpgrade but the tower has no aircraft")
            st.history.append((u, counters))
            return
        body = st.aircraft
    for tu in u.tower_upgrades:
        _apply_tower_upgrade(gd, body, tu, ctx, st.swapped)
    swapped = {i for i in st.swapped if i < len(body.slots) and body.slots[i] is not None}
    if policy.swap_replay == "replay" and swapped:
        for prev, prev_counters in st.history:
            if prev.is_aircraft_upgrade != u.is_aircraft_upgrade:
                continue  # other body
            rctx = _Ctx(policy, prev_counters, st, f"replay {_upgrade_label(prev)} onto {_upgrade_label(u)}")
            for wu in prev.weapon_upgrades:
                _apply_weapon_upgrade(body, wu, rctx, only=swapped)
    for wu in u.weapon_upgrades:
        _apply_weapon_upgrade(body, wu, ctx)
    st.history.append((u, counters))


# --------------------------------------------------------------------------------------------------
# [RE-UPG] The binary model (swap_replay="binary"), traced statically in BTDB-Steam 6.24
# --------------------------------------------------------------------------------------------------

#: CWeaponFactory::ApplyUpgrade @0x1000bb2bc reads only these WeaponUpgrade fields, in this order. Any other key is
#: ignored. The two multipliers are baked into the stat right away (``CooldownTime *= mult`` in float).
_BIN_WU_FIELDS = ("TargetRange", "CooldownTime", "CooldownTimeMultiplier", "FireDelayTime",
                  "FireDelayTimeMultiplier", "ManuallyFired", "TotalAmmo", "MaxMoney", "MaxShots",
                  "InterestMultiplier", "CanSpotFromOtherTowers", "DefaultSprite", "BloonStoreCap")
_BIN_MULTIPLIERS = {"CooldownTimeMultiplier": "CooldownTime", "FireDelayTimeMultiplier": "FireDelayTime"}
#: CTowerFactory::ApplyTowerUpgrade @0x1000a2f08 reads these .tower fields (Replace = primary, Adjust = adjust).
#: ``TargetRange`` is not read (Monkey Town / MIB tower-level Adjust TargetRange has no effect).
_BIN_TOWER_FIELDS = ("SkipFirstFrameWhenFiring", "UseDefaultRangeCircle", "DrawWeaponsOnTop", "InitialAngle",
                     "PlacementFiringSequence", "FiringSequence", "AircraftSpeed", "FlightMode",
                     "AvailableFlightModes")
#: ... and these only when the TowerUpgrade has a ``Replace`` map.
_BIN_TOWER_REPLACE_ONLY = ("CanTargetCamo", "RotatesToTarget", "FiresWeaponsInSequence", "DontResetAnimation")
_FOUR_MODES = ("First", "Last", "Close", "Strong")  # flags 1, 2, 4, 8 (bitmask 0x116 test @0x1000a3a54)
_MAX_WEAPON_SLOTS = 35  # ApplyTowerUpgrade walks "Weapons" keys 0..34


def _bin_value(cur: Any, prim: Mapping[str, Any], adj: Mapping[str, Any], k: str) -> Any:
    """JSON_PropertyReader: the primary value replaces, then the adjust value is added (numbers; computed in
    double), ORed (bools), appended (strings, arrays)."""
    v = copy.deepcopy(prim[k]) if k in prim else cur
    if k in adj:
        a = adj[k]
        if isinstance(a, bool):
            v = bool(v) or a
        elif _is_num(a):
            v = (v if _is_num(v) else 0) + a
        elif isinstance(a, str):
            v = (v if isinstance(v, str) else "") + a
        elif isinstance(a, list):
            v = (list(v) if isinstance(v, list) else []) + copy.deepcopy(a)
        else:
            v = copy.deepcopy(a)
    return v


def _bin_weapon_upgrade(st: _State, body: _Body, wu: Mapping[str, Any], path: int, ctx: _Ctx,
                        only: int | None = None) -> None:
    """CTowerFactory::ApplyWeaponUpgrade @0x1000a50ce (slot list; ``only`` = the replay's slot filter) ->
    CWeaponFactory::ApplyUpgrade @0x1000bb2bc per weapon."""
    for i in _slot_indices(wu):
        if only is not None and i != only:
            continue
        if i < 0 or i >= len(body.slots) or body.slots[i] is None:
            ctx.noop(f"slot {i} is empty")
            continue
        w = body.mutable_slot(i)
        where = f"slot{i}:{body.files[i]}"
        tu = wu.get("TaskUpgrade")
        if isinstance(tu, list):
            # +0xe0/+0xe4 counter, then push into SWeaponInfo +0x110/+0x128 (before the RMUC check)
            e = list(body.wcount[i])
            e[path] += 1
            body.wcount[i] = (e[0], e[1])
            st.tu_events.append((body.folder, body.files[i], path, e[path], tu))
        prim = wu["Replace"] if isinstance(wu.get("Replace"), Mapping) else wu
        # [merge] ES §1.5: ApplyUpgrade reads the TargetRange adjust with the 0.625 scale (@0x1000bb692)
        adj = scale_weapon_upgrade_adjust(wu["Adjust"]) if isinstance(wu.get("Adjust"), Mapping) else {}
        if not _req_ok(prim, ctx.counters):
            ctx.noop(f"{where}: RequiresMinUpgradeCounters {prim['RequiresMinUpgradeCounters']} not met by "
                     f"{ctx.counters}; WeaponUpgrade fields skipped")
            continue
        for k in list(prim) + list(adj):
            if k not in _BIN_WU_FIELDS and k not in _META_KEYS and k not in (
                    "SlotIndex", "SlotIndices", "TaskUpgrade", "Replace", "Adjust"):
                ctx.noop(f"{where}: WeaponUpgrade field {k} is not read by the binary")
        for k in _BIN_WU_FIELDS:
            if k not in prim and k not in adj:
                continue
            if k in _BIN_MULTIPLIERS:
                m = _bin_value(1.0, prim, adj, k)
                stat = _BIN_MULTIPLIERS[k]
                w[stat] = float(w.get(stat, 0.0)) * float(m)
                continue
            if k not in w and k not in prim:
                if ctx.policy.adjust_absent == "noop":
                    ctx.noop(f"Adjust of absent field {where}.{k}")
                    continue
                ctx.inserted(f"Adjust of absent field {where}.{k} = {adj[k]!r}")
            w[k] = _bin_value(w.get(k), prim, adj, k)


def _bin_tower_upgrade(gd: "GameData", st: _State, body: _Body, tu: Mapping[str, Any], ctx: _Ctx,
                       parent: str) -> None:
    """CTowerFactory::ApplyTowerUpgrade @0x1000a2f08."""
    if not _req_ok(tu, ctx.counters):
        ctx.noop(f"TowerUpgrade RequiresMinUpgradeCounters {tu['RequiresMinUpgradeCounters']} not met by "
                 f"{ctx.counters}; skipped")
        return
    weapons = {int(k): f for k, f in (tu.get("Weapons") or {}).items()}
    pdef = gd.towers[parent]
    for i in range(_MAX_WEAPON_SLOTS):
        if i not in weapons:
            continue
        f = weapons[i]
        if not f:
            body.set_slot(i, None, "")  # CWeaponSlot::RemoveWeapon
            st.swapped.append(i)
            continue
        raw = _load_raw_weapon(gd, body.folder, f)
        if raw is None:
            ctx.noop(f"weapon file {body.folder}/{f} missing (slot {i} left empty)")
        body.set_slot(i, raw, f)  # AddWeapon @0x10009fd0e: a fresh CWeapon
        aws = pdef.active_weapon_slots
        body.active[i] = bool(aws[i]) if i < len(aws) else True  # slot active byte reset @0x10009fe7c
        st.swapped.append(i)
        if raw is None:
            continue
        # replay @0x1000a32cc: every owned upgrade (path 0 tiers, then path 1; counters before this purchase),
        # its WeaponUpgrade(s) restricted to this slot, with that upgrade's path. No IsAircraftUpgrade filter.
        for j in (0, 1):
            for k in range(1, ctx.counters[j] + 1):
                pu = gd.upgrades.get((parent, j, k))
                if pu is None:
                    continue
                rctx = _Ctx(ctx.policy, ctx.counters, st, f"{ctx.label} replay {_upgrade_label(pu)}")
                for wu in pu.weapon_upgrades:
                    _bin_weapon_upgrade(st, body, wu, j, rctx, only=i)
    if "EnableSlot" in tu and int(tu["EnableSlot"]) != -1:
        i = int(tu["EnableSlot"])
        body.ensure_len(i + 1)
        body.active[i] = True
    prim = tu["Replace"] if isinstance(tu.get("Replace"), Mapping) else {}
    adj = tu["Adjust"] if isinstance(tu.get("Adjust"), Mapping) else {}
    if not prim and not adj:
        return
    fields = body.mutable_fields()
    if "TargetingMode" in prim or "TargetingMode" in adj:
        mode = str(prim.get("TargetingMode", adj.get("TargetingMode")))
        avail = list(fields.get("AvailableTargetModes") or [])
        if mode in _FOUR_MODES:
            avail += list(_FOUR_MODES)
        elif mode == "Submerged":
            avail += list(_FOUR_MODES) + ["Submerged"]
        else:
            avail.append(mode)
        fields["AvailableTargetModes"] = avail
        fields["TargetingMode"] = mode
    if "AvailableTargetModes" in prim or "AvailableTargetModes" in adj:
        extra = list(prim.get("AvailableTargetModes") or []) + list(adj.get("AvailableTargetModes") or [])
        fields["AvailableTargetModes"] = list(fields.get("AvailableTargetModes") or []) + [str(m) for m in extra]
    names = _BIN_TOWER_FIELDS + (_BIN_TOWER_REPLACE_ONLY if prim else ())
    for k in names:
        if k in prim or k in adj:
            fields[k] = _bin_value(fields.get(k), prim, adj, k)
    for k in list(prim) + list(adj):
        if k not in names and k not in ("TargetingMode", "AvailableTargetModes") and k not in _META_KEYS:
            ctx.noop(f"tower field {k} is not read by ApplyTowerUpgrade (ignored)")


def _apply_purchase_binary(gd: "GameData", st: _State, u: "UpgradeDef", counters: tuple[int, int],
                           policy: ResolutionPolicy, tower: str) -> None:
    """CTowerFactory::ApplyUpgrade @0x1000a270a, called by CTowerManager::UpgradeTower before
    IncrementUpgradeLevel: ``counters`` = the tiers before this purchase."""
    ctx = _Ctx(policy, counters, st, _upgrade_label(u))
    body = st.body
    if u.is_aircraft_upgrade:
        if st.aircraft is None:
            ctx.noop("IsAircraftUpgrade but the tower has no aircraft")
            return
        body = st.aircraft
    for tu in u.tower_upgrades:
        _bin_tower_upgrade(gd, st, body, tu, ctx, tower)
    for wu in u.weapon_upgrades:
        _bin_weapon_upgrade(st, body, wu, u.path, ctx)
    st.history.append((u, counters))


def _bin_caches(gd: "GameData") -> dict:
    c = getattr(gd, "_bin_upg_caches", None)
    if c is None:
        c = {"registry": {}, "built": set(), "trees": {}}
        try:
            gd._bin_upg_caches = c  # type: ignore[attr-defined]
        except AttributeError:
            pass
    return c


def _tu_registry(gd: "GameData", tower: str, policy: ResolutionPolicy) -> dict:
    """SWeaponInfo TaskUpgrade lists (+0x110 path 0, +0x128 path 1), filled at load by
    CTowerFactory::BuildUpgradedTowers @0x1000a246e: p1 0..4 outer, p2 0..4 inner (skipping p1>=3 and p2>2), each
    combo a fresh tower bought path 0 then path 1; a list entry is only pushed while the list is shorter than the
    weapon's counter, so the first writer wins. Key (folder, file, path, n) -> ops of the n-th entry."""
    c = _bin_caches(gd)
    reg = c["registry"].setdefault(policy, {})
    if (tower, policy) in c["built"]:
        return reg
    c["built"].add((tower, policy))
    for p1 in range(5):
        for p2 in range(5):
            if p1 >= 3 and p2 > 2:
                continue
            st, _ = _incremental_state(gd, tower, (0,) * p1 + (1,) * p2, policy)
            for folder, file, path, n, ops in st.tu_events:
                reg.setdefault((folder, file, path, n), ops)
    return reg


def _bin_task_adjust(node: dict, op: Mapping[str, Any], ctx: _Ctx, where: str) -> None:
    """ReadTask(op, node, 1, 4): ``op`` is the adjust map."""
    for k, v in op.items():
        if k in _META_KEYS or k == "Type":
            continue
        if k == "Modifier" and node.get("Type") == "TowerModifier" and isinstance(v, Mapping):
            # ReadTowerModifier @0x1000a064a: each stat pair is *set* from the merged map
            mod = node.setdefault("Modifier", {})
            for s, pair in v.items():
                if s not in mod:
                    if ctx.policy.adjust_absent == "noop":
                        ctx.noop(f"Adjust of absent field {where}.Modifier.{s}")
                        continue
                    ctx.inserted(f"Adjust of absent field {where}.Modifier.{s} = {pair!r}")
                mod[s] = copy.deepcopy(pair)
            continue
        if k == "Movement" and isinstance(v, Mapping):
            mv = node.get("Movement")
            if not isinstance(mv, dict):
                mv = node["Movement"] = {}
            t = v.get("Type")
            if t is not None and mv.get("Type") not in (None, t):
                # ReadMovement @0x1000b9d86: a different Type builds a fresh movement (C++ defaults)
                ctx.noop(f"Adjust {where}.Movement.Type {mv.get('Type')!r} -> {t!r}: fresh movement")
                mv.clear()
                mv["Type"] = t
            _adjust(mv, {kk: vv for kk, vv in v.items() if kk != "Type"}, ctx, f"{where}.Movement", nested=True)
            continue
        _adjust(node, {k: v}, ctx, where)


def _bin_task_replace(node: dict, op: Mapping[str, Any], ctx: _Ctx, where: str) -> None:
    """ReadTask(op, node, 1, 8): ``op`` is the primary map (each present field overwrites)."""
    for k, v in op.items():
        if k in _META_KEYS or k == "Type":
            continue
        if k == "Modifier" and node.get("Type") == "TowerModifier":
            node["Modifier"] = copy.deepcopy(v)  # +0x260 reset to default @0x100398911, then read
            continue
        cur = node.get(k)
        if k == "Movement" and isinstance(v, Mapping) and isinstance(cur, dict):
            t = v.get("Type")
            if t is not None and cur.get("Type") not in (None, t):
                node[k] = copy.deepcopy(v)  # a different Type builds a fresh movement
            else:
                _replace(cur, v, ctx)  # per-key overwrite on the existing movement
            continue
        if isinstance(v, Mapping) and isinstance(cur, dict) and ctx.policy.nested_replace == "deep_merge":
            _replace(cur, v, ctx)
        else:
            node[k] = copy.deepcopy(v)


def _bin_task_ops(root: dict, ops: list, ctx: _Ctx, where: str) -> None:
    """CWeaponFactory::ApplyTaskUpgrades @0x1000b04b0; op RMUC against the weapon's own TaskUpgrade counters."""
    sel: list[dict] = []
    for op in ops:
        if not isinstance(op, Mapping):
            continue
        o = op.get("Operation")
        if o == "SelectByType":
            sel = _select_by_type(root, str(op.get("Type")), ctx.policy.select_by_type_siblings)
            if not sel:
                ctx.noop(f"{where}: SelectByType {op.get('Type')} selected nothing")
        elif o == "SelectByLocation":
            sel = _select_by_location(root, list(op.get("Location") or ()))
            if not sel:
                ctx.noop(f"{where}: SelectByLocation {op.get('Location')} selected nothing")
        elif o in ("Adjust", "Replace"):
            if not _req_ok(op, ctx.counters):
                continue
            for t in sel:
                w2 = f"{where}/{t.get('Type')}"
                sop = scale_task_op(t, op)  # [merge] ES §1.5: ReadTask/ReadMovement 0.625 keys of this task
                if o == "Adjust":
                    if ctx.policy.adjust_non_numeric == "binary":
                        _bin_task_adjust(t, sop, ctx, w2)
                    else:
                        _adjust(t, sop, ctx, w2)
                else:
                    _bin_task_replace(t, sop, ctx, w2)
        else:
            ctx.noop(f"{where}: unknown TaskUpgrade operation {o!r}")


class _Sink:
    __slots__ = ("noop", "inserted")

    def __init__(self) -> None:
        self.noop: list[str] = []
        self.inserted: list[str] = []


def _bin_tasks(gd: "GameData", tower: str, policy: ResolutionPolicy, folder: str, file: str,
               base_tasks: Any, e: tuple[int, int], st: _State) -> tuple[tuple, tuple[str, ...], tuple[str, ...]]:
    """ConstructSubTasks @0x1000afd52: the file's task tree plus TaskUpgrade lists path 0 [0, e0), then path 1
    [0, e1) (file order whatever the purchase order). Cached per (folder, file, e0, e1) like SWeaponInfo +0x48."""
    from bloonsim.data.towers import parse_task

    reg = _tu_registry(gd, tower, policy)
    lists = []
    own = {(f, fi, p, n): ops for f, fi, p, n, ops in st.tu_events}
    fallback = False
    for j in (0, 1):
        for n in range(1, e[j] + 1):
            ops = reg.get((folder, file, j, n))
            if ops is None:  # pushed in this game only (not reached by the load-time build)
                ops = own.get((folder, file, j, n))
                fallback = True
            lists.append((j, n, ops))
    trees = _bin_caches(gd)["trees"]
    key = (policy, folder, file, e)
    if not fallback and key in trees:
        return trees[key]
    sink = _Sink()
    root = {"Tasks": copy.deepcopy(list(base_tasks or []))}
    for j, n, ops in lists:
        if not ops:
            continue
        ctx = _Ctx(policy, e, sink, f"{file} TaskUpgrade p{j + 1}#{n}")  # type: ignore[arg-type]
        _bin_task_ops(root, ops, ctx, f"{folder}/{file}")
    res = (tuple(parse_task(t) for t in root["Tasks"] if isinstance(t, Mapping)), tuple(sink.noop),
           tuple(sink.inserted))
    if not fallback:
        trees[key] = res
    return res


def _bin_freeze_weapons(gd: "GameData", tower: str, policy: ResolutionPolicy, body: _Body, st: _State,
                        noop: list[str], inserted: list[str]) -> tuple[WeaponSpec | None, ...]:
    out: list[WeaponSpec | None] = []
    for i, w in enumerate(body.slots):
        if w is None:
            out.append(None)
            continue
        params = {k: v for k, v in w.items() if k != "Tasks" and k not in _BIN_MULTIPLIERS}
        tasks, n1, n2 = _bin_tasks(gd, tower, policy, body.folder, body.files[i], w.get("Tasks"),
                                   body.wcount[i], st)
        noop.extend(n1)
        inserted.extend(n2)
        out.append(WeaponSpec(file=body.files[i], folder=body.folder, params=params, tasks=tasks))
    return tuple(out)


# --------------------------------------------------------------------------------------------------
# Freezing
# --------------------------------------------------------------------------------------------------

def _freeze_body(body: _Body, key: ResolvedKey, tiers: tuple[int, int], cost: float, swapped: tuple[int, ...],
                 noop: tuple[str, ...], inserted: tuple[str, ...], aircraft: ResolvedTower | None,
                 weapons: tuple[WeaponSpec | None, ...] | None = None) -> ResolvedTower:
    return ResolvedTower(
        key=key,
        tiers=tiers,
        tower_fields=body.fields,
        weapons=weapons if weapons is not None else tuple(body.spec(i) for i in range(len(body.slots))),
        active_slots=tuple(body.active),
        swapped_slots_last=swapped,
        aircraft=aircraft,
        combo_cost=cost,
        noop_ops=noop,
        extra={"slot_files": tuple(body.files), "inserted_ops": inserted},
    )


def _freeze(gd: "GameData", tower: str, seq: tuple[int, ...], st: _State, last_swapped: tuple[int, int, tuple],
            policy: ResolutionPolicy | None = None) -> ResolvedTower:
    tiers = tiers_of(seq)
    sw_body, sw_air = last_swapped[2] if last_swapped else ((), ())
    wb = wa = None
    if policy is not None and policy.swap_replay == "binary":
        n_list, i_list = list(st.noop), list(st.inserted)
        wb = _bin_freeze_weapons(gd, tower, policy, st.body, st, n_list, i_list)
        if st.aircraft is not None:
            wa = _bin_freeze_weapons(gd, tower, policy, st.aircraft, st, n_list, i_list)
        noop, inserted = tuple(n_list), tuple(i_list)
    else:
        noop, inserted = tuple(st.noop), tuple(st.inserted)
    air = None
    if st.aircraft is not None:
        at = gd.towers[st.aircraft.type_name]
        air = _freeze_body(st.aircraft, (st.aircraft.type_name, seq), tiers, float(at.base_cost), tuple(sw_air),
                           noop, inserted, None, wa)
    return _freeze_body(st.body, (tower, seq), tiers, combo_cost(gd, tower, *tiers), tuple(sw_body),
                        noop, inserted, air, wb)


def _check(gd: "GameData", tower: str, seq: tuple[int, ...]) -> None:
    if tower not in gd.towers:
        raise KeyError(f"unknown tower {tower!r}")
    if seq and not is_legal_sequence(gd, tower, seq):
        raise ValueError(f"illegal purchase sequence {seq} for {tower}")


def _states(gd: "GameData") -> dict:
    cache = getattr(gd, "_states", None)
    if cache is None:
        cache = {}
        try:
            gd._states = cache  # type: ignore[attr-defined]
        except AttributeError:
            pass
    return cache


def _incremental_state(gd: "GameData", tower: str, seq: tuple[int, ...], policy: ResolutionPolicy) -> tuple[_State, tuple]:
    """Working state after buying ``seq`` (memoized per (tower, seq, policy), built from the prefix's state).
    Returns (state, (path, tier, (swapped body slots, swapped aircraft slots))) for the last purchase."""
    cache = _states(gd)
    key = (tower, seq, policy)
    hit = cache.get(key)
    if hit is not None:
        return hit
    if not seq:
        res = (_initial_state(gd, tower), ())
        cache[key] = res
        return res
    if policy.swap_replay in ("rebuild", "rebuild_file_order"):
        a, b = tiers_of(seq)
        owned = []
        n = [0, 0]
        for p in seq:
            n[p] += 1
            owned.append(gd.upgrades.get((tower, p, n[p])))
        last = owned[-1]
        if policy.swap_replay == "rebuild_file_order":
            owned = [gd.upgrades.get((tower, 0, t)) for t in range(1, a + 1)] + \
                    [gd.upgrades.get((tower, 1, t)) for t in range(1, b + 1)]
        st = _rebuild_state(gd, tower, owned, (a, b), policy)
        sw_slots: tuple[int, ...] = ()
        if last is not None:
            sw_slots = tuple(int(k) for tu in last.tower_upgrades if _req_ok(tu, (a, b))
                             for k in (tu.get("Weapons") or {}))
        sw = ((), sw_slots) if (last is not None and last.is_aircraft_upgrade) else (sw_slots, ())
        res = (st, (seq[-1], n[seq[-1]], sw))
        cache[key] = res
        return res
    prev, _ = _incremental_state(gd, tower, seq[:-1], policy)
    st = prev.fork()
    a, b = tiers_of(seq)
    path = seq[-1]
    tier = a if path == 0 else b
    counters = (a, b) if policy.rmuc_counters == "after" else tiers_of(seq[:-1])
    u = gd.upgrades.get((tower, path, tier))
    st.swapped = []
    if u is None:
        st.noop.append(f"p{path + 1}t{tier}: no upgrade entry")
        sw: tuple = ((), ())
    elif policy.swap_replay == "binary":
        # [RE-UPG] CONFIRMED ApplyUpgrade (@0x10016e7ae) runs before IncrementUpgradeLevel (@0x10016e7c4)
        _apply_purchase_binary(gd, st, u, tiers_of(seq[:-1]), policy, tower)
        sw = (tuple(st.swapped), ()) if not u.is_aircraft_upgrade else ((), tuple(st.swapped))
    else:
        _apply_purchase(gd, st, u, counters, policy)
        sw = (tuple(st.swapped), ()) if not u.is_aircraft_upgrade else ((), tuple(st.swapped))
    res = (st, (path, tier, sw))
    cache[key] = res
    return res


# --------------------------------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------------------------------

def resolve_tower(gd: "GameData", tower: str, seq: tuple[int, ...],
                  policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
    """Apply the upgrades of ``seq`` incrementally, in purchase order. ``GameData.resolved`` memoizes it per
    (key, policy), building each result from its memoized prefix."""
    seq = tuple(int(p) for p in seq)
    _check(gd, tower, seq)
    st, last = _incremental_state(gd, tower, seq, policy)
    return _freeze(gd, tower, seq, st, last, policy)


def rebuild_model(gd: "GameData", tower: str, p1: int, p2: int,
                  policy: ResolutionPolicy = ResolutionPolicy()) -> ResolvedTower:
    """The research rebuild model (file order), kept **only** to diff against the incremental model.

    1. Every owned upgrade in file order (path 1 t1..t4, then path 2): ``TowerUpgrade(s)`` (slot swaps load a
       fresh weapon file, then Replace / Adjust / EnableSlot).
    2. Then, again in file order, every owned upgrade's ``WeaponUpgrade(s)`` on the final slots.
    ``RequiresMinUpgradeCounters`` is checked against the final combo.
    """
    _check(gd, tower, ())
    owned = [gd.upgrades.get((tower, 0, t)) for t in range(1, p1 + 1)] + \
            [gd.upgrades.get((tower, 1, t)) for t in range(1, p2 + 1)]
    st = _rebuild_state(gd, tower, owned, (p1, p2), policy)
    seq = (0,) * p1 + (1,) * p2
    res = _freeze(gd, tower, seq, st, ())
    return dataclasses.replace(res, extra={**res.extra, "model": "rebuild"})


def _rebuild_state(gd: "GameData", tower: str, owned: list, counters: tuple[int, int],
                   policy: ResolutionPolicy) -> _State:
    """Rebuild from the base tower: every owned upgrade's TowerUpgrade(s), then every WeaponUpgrade(s), both in
    the order of ``owned``; RequiresMinUpgradeCounters against ``counters``."""
    st = _initial_state(gd, tower)
    for u in owned:
        if u is None:
            continue
        ctx = _Ctx(policy, counters, st, _upgrade_label(u))
        body = st.aircraft if u.is_aircraft_upgrade else st.body
        if body is None:
            ctx.noop("IsAircraftUpgrade but the tower has no aircraft")
            continue
        for tu in u.tower_upgrades:
            _apply_tower_upgrade(gd, body, tu, ctx, [])
    for u in owned:
        if u is None:
            continue
        ctx = _Ctx(policy, counters, st, _upgrade_label(u))
        body = st.aircraft if u.is_aircraft_upgrade else st.body
        if body is None:
            continue
        for wu in u.weapon_upgrades:
            _apply_weapon_upgrade(body, wu, ctx)
    return st
