"""Upgrade application: (tower, purchase sequence) -> :class:`ResolvedTower`.  [WS1]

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

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.towers import UpgradeDef
    from bloonsim.unknowns import UnknownsConfig


_POLICY_VALUES: dict[str, tuple[str, ...]] = {
    "select_by_type_siblings": ("all", "first"),
    "nested_replace": ("deep_merge", "replace"),
    "adjust_absent": ("insert", "noop"),
    "adjust_non_numeric": ("merge", "ignore"),
    "rmuc_counters": ("after", "before"),
    "swap_replay": ("none", "replay", "rebuild", "rebuild_file_order"),
}


@dataclass(frozen=True, slots=True)
class ResolutionPolicy:
    select_by_type_siblings: str = "all"  # UnknownsConfig.select_by_type_siblings
    nested_replace: str = "deep_merge"  # UnknownsConfig.nested_replace
    adjust_absent: str = "insert"  # [WS1] UnknownsConfig.adjust_absent_field: "insert" | "noop"
    adjust_non_numeric: str = "merge"  # [WS1] UnknownsConfig.adjust_non_numeric: "merge" | "ignore"
    rmuc_counters: str = "after"  # [WS1] UnknownsConfig.rmuc_counters: "after" | "before"
    #: [WS1] UnknownsConfig.upgrade_swap_replay: "none" | "replay" | "rebuild" | "rebuild_file_order"
    swap_replay: str = "rebuild_file_order"  # matches UnknownsConfig.upgrade_swap_replay default

    def __post_init__(self) -> None:
        for name, allowed in _POLICY_VALUES.items():
            if getattr(self, name) not in allowed:
                raise ValueError(f"ResolutionPolicy.{name}={getattr(self, name)!r}; expected one of {allowed}")

    @classmethod
    def from_unknowns(cls, u: "UnknownsConfig") -> "ResolutionPolicy":
        return cls(select_by_type_siblings=u.select_by_type_siblings, nested_replace=u.nested_replace,
                   adjust_absent=getattr(u, "adjust_absent_field", "insert"),
                   adjust_non_numeric=getattr(u, "adjust_non_numeric", "merge"),
                   rmuc_counters=getattr(u, "rmuc_counters", "after"),
                   swap_replay=getattr(u, "upgrade_swap_replay", "rebuild_file_order"))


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

    __slots__ = ("type_name", "folder", "fields", "slots", "files", "active", "specs", "_own_fields", "_own")

    def __init__(self, type_name: str, folder: str, fields: dict, slots: list, files: list, active: list):
        self.type_name, self.folder = type_name, folder
        self.fields, self.slots, self.files, self.active = fields, slots, files, active
        self.specs: list[WeaponSpec | None | bool] = [False] * len(slots)  # False = not converted yet
        self._own_fields = True
        self._own = set(range(len(slots)))

    def fork(self) -> "_Body":
        b = _Body.__new__(_Body)
        b.type_name, b.folder = self.type_name, self.folder
        b.fields, b.slots, b.files, b.active = self.fields, list(self.slots), list(self.files), list(self.active)
        b.specs = list(self.specs)
        b._own_fields = False
        b._own = set()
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
        self._own.add(i)

    def spec(self, i: int) -> WeaponSpec | None:
        s = self.specs[i]
        if s is False:
            w = self.slots[i]
            s = weapon_from_raw(w, self.folder, self.files[i]) if w is not None else None
            self.specs[i] = s
        return s  # type: ignore[return-value]


class _State:
    __slots__ = ("body", "aircraft", "noop", "inserted", "swapped", "history")

    def __init__(self, body: _Body, aircraft: _Body | None):
        self.body, self.aircraft = body, aircraft
        self.noop: list[str] = []
        self.inserted: list[str] = []
        self.swapped: list[int] = []
        #: purchases so far: (upgrade, counters used for its RequiresMinUpgradeCounters)
        self.history: list[tuple["UpgradeDef", tuple[int, int]]] = []

    def fork(self) -> "_State":
        s = _State(self.body.fork(), self.aircraft.fork() if self.aircraft is not None else None)
        s.noop, s.inserted, s.history = list(self.noop), list(self.inserted), list(self.history)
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


def _select_by_type(weapon: dict, typ: str, siblings: str) -> list[dict]:
    """Breadth-first: all tasks of ``typ`` at the shallowest depth where any exists ("first": only the first)."""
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
                if o == "Adjust":
                    _adjust(t, op, ctx, f"{where}/{t.get('Type')}")
                else:
                    _replace(t, op, ctx)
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
    if "SlotIndices" in wu:
        return [int(i) for i in wu["SlotIndices"]]
    if "SlotIndex" in wu:
        return [int(wu["SlotIndex"])]
    return [0]  # neither -> slot 0 (_schema_group_a.md §4, wiki-checked)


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
            _adjust(w, wu["Adjust"], ctx, where)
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
# Freezing
# --------------------------------------------------------------------------------------------------

def _freeze_body(body: _Body, key: ResolvedKey, tiers: tuple[int, int], cost: float, swapped: tuple[int, ...],
                 noop: tuple[str, ...], inserted: tuple[str, ...], aircraft: ResolvedTower | None) -> ResolvedTower:
    return ResolvedTower(
        key=key,
        tiers=tiers,
        tower_fields=body.fields,
        weapons=tuple(body.spec(i) for i in range(len(body.slots))),
        active_slots=tuple(body.active),
        swapped_slots_last=swapped,
        aircraft=aircraft,
        combo_cost=cost,
        noop_ops=noop,
        extra={"slot_files": tuple(body.files), "inserted_ops": inserted},
    )


def _freeze(gd: "GameData", tower: str, seq: tuple[int, ...], st: _State, last_swapped: tuple[int, int, tuple]) -> ResolvedTower:
    tiers = tiers_of(seq)
    noop, inserted = tuple(st.noop), tuple(st.inserted)
    air = None
    sw_body, sw_air = last_swapped[2] if last_swapped else ((), ())
    if st.aircraft is not None:
        at = gd.towers[st.aircraft.type_name]
        air = _freeze_body(st.aircraft, (st.aircraft.type_name, seq), tiers, float(at.base_cost), tuple(sw_air),
                           noop, inserted, None)
    return _freeze_body(st.body, (tower, seq), tiers, combo_cost(gd, tower, *tiers), tuple(sw_body),
                        noop, inserted, air)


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
    return _freeze(gd, tower, seq, st, last)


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
