"""Incremental-vs-rebuild upgrade diff report (WS1 acceptance, ARCHITECTURE §8).  [WS1]

For every player tower, every legal combo and every purchase order, compare
* :func:`bloonsim.data.upgrades.resolve_tower` (incremental, purchase order: the engine model, ES §6.1) with
* :func:`bloonsim.data.upgrades.rebuild_model` (the research model behind every resolved table in
  ``research/towers/*.md``),
and check that ``rebuild_model`` reproduces the research generators themselves
(``research/towers/_gen/gen_towers.py`` for group A, ``research/towers/_gen/group_b/engine.py`` for group B),
so a difference is attributable to the order model and not to a porting error.

Usage (writes the committed report)::

    python -m bloonsim.data.upgrade_diff --out docs/simulator/upgrade_diff_report.md

Not imported by the engine; analysis only.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

from bloonsim.data.upgrades import (RESEARCH_GROUP_A_POLICY, RESEARCH_GROUP_B_POLICY, ResolutionPolicy,
                                    ResolvedTower, legal_sequences, rebuild_model, resolve_tower, tiers_of)

#: research/towers/_schema_group_a.md scope (group-A generator TOWERS list)
GROUP_A: tuple[str, ...] = ("DartMonkey", "TackTower", "BoomerangThrower", "BombTower", "SniperMonkey",
                            "NinjaMonkey", "MonkeyApprentice", "MonkeyBuccaneer", "MonkeySub", "MonkeyAce",
                            "HeliPilot")
#: research/towers/_schema_group_b.md scope (group-B generator TOWERS list)
GROUP_B: tuple[str, ...] = ("SpikeFactory", "GlueGunner", "IceTower", "MortarTower", "DartlingGun", "SuperMonkey",
                            "MonkeyVillage", "BananaFarm", "MonkeyEngineer", "Bloonchipper", "CobraMonkey")

#: Tower fields that are UI text / art only; excluded from the diff (they never change and only add noise).
_COSMETIC_TOWER_KEYS = {"Description", "UpgradeDescriptions", "ShortUpgradeDescriptions", "UpgradeIcons",
                        "UpgradeAvatars", "Icon", "DefaultSprite", "SpriteUpgradeDefinition", "UpgradeGateway"}


# --------------------------------------------------------------------------------------------------
# Flattening and diffing
# --------------------------------------------------------------------------------------------------

def _norm(o: Any) -> Any:
    """Drop empty ``Tasks`` lists (the loader omits them) and tuples -> lists, recursively."""
    if isinstance(o, Mapping):
        return {k: _norm(v) for k, v in o.items() if not (k == "Tasks" and not v)}
    if isinstance(o, (list, tuple)):
        return [_norm(v) for v in o]
    return o


def _flatten(o: Any, prefix: str, out: dict[str, Any]) -> None:
    if isinstance(o, Mapping):
        for k in sorted(o):
            if k == "Tasks" and isinstance(o[k], list):
                for i, t in enumerate(o[k]):
                    label = t.get("Type", "?") if isinstance(t, Mapping) else "?"
                    _flatten(t, f"{prefix}.Tasks[{i}:{label}]", out)
            elif k != "Type" or not prefix.endswith("]"):
                _flatten(o[k], f"{prefix}.{k}", out)
        return
    if isinstance(o, list) and any(isinstance(x, Mapping) for x in o):
        for i, x in enumerate(o):
            _flatten(x, f"{prefix}[{i}]", out)
        return
    out[prefix] = tuple(o) if isinstance(o, list) else o


_FLAT_CACHE: dict[int, tuple[ResolvedTower, dict[str, Any]]] = {}


def flatten_resolved(r: ResolvedTower, prefix: str = "") -> dict[str, Any]:
    """Path -> leaf value for a resolved tower (memoized per object while a report is built)."""
    if not prefix:
        hit = _FLAT_CACHE.get(id(r))
        if hit is not None and hit[0] is r:
            return hit[1]
        out = _flatten_resolved(r, "")
        _FLAT_CACHE[id(r)] = (r, out)
        return out
    return _flatten_resolved(r, prefix)


def _flatten_resolved(r: ResolvedTower, prefix: str) -> dict[str, Any]:
    out: dict[str, Any] = {f"{prefix}slots": r.slot_files, f"{prefix}active": r.active_slots}
    for i, w in enumerate(r.weapons):
        if w is not None:
            _flatten(_norm(w.to_raw()), f"{prefix}slot{i}", out)
    fields = {k: v for k, v in r.tower_fields.items() if k not in _COSMETIC_TOWER_KEYS}
    _flatten(_norm(fields), f"{prefix}tower", out)
    if r.aircraft is not None:
        out.update(_flatten_resolved(r.aircraft, prefix + "aircraft."))
    return out


def diff_flat(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[tuple[str, Any, Any]]:
    """[(path, a value, b value)] for every path whose values differ (missing = ``<absent>``)."""
    miss = "<absent>"
    return [(k, a.get(k, miss), b.get(k, miss)) for k in sorted(set(a) | set(b)) if a.get(k, miss) != b.get(k, miss)]


def order_str(seq: Iterable[int]) -> str:
    """Purchase order as path digits, e.g. (0, 0, 1) -> "112" (p1, p1, p2)."""
    s = "".join(str(p + 1) for p in seq)
    return s or "-"


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return repr(round(v, 6))
    if isinstance(v, tuple):
        return "[" + ", ".join(_fmt(x) for x in v) + "]"
    return repr(v) if isinstance(v, str) else str(v)


# --------------------------------------------------------------------------------------------------
# Research generators (loaded from the repository's research/ folder, read-only)
# --------------------------------------------------------------------------------------------------

def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _research_modules(root: Path) -> tuple[Any, Any]:
    gen_dir = _repo_root() / "research" / "towers" / "_gen"
    a = b = None
    if (gen_dir / "gen_towers.py").is_file():
        a = _load_module("_ws1_research_gen_towers", gen_dir / "gen_towers.py")
        a.ROOT = str(root)  # read the same (located) data
    if (gen_dir / "group_b" / "engine.py").is_file():
        b = _load_module("_ws1_research_group_b_engine", gen_dir / "group_b" / "engine.py")
        b.ROOT = str(root).rstrip("/") + "/"
    return a, b


def _research_flat_a(mod: Any, tower: str, combo: tuple[int, int]) -> dict[str, Any]:
    """Flatten the group-A generator's build() like :func:`flatten_resolved` (weapons + tower fields of the body
    that fights: the aircraft for IsAircraftUpgrade towers)."""
    built = mod.build(tower, combo)
    out: dict[str, Any] = {}
    for i, w in enumerate(built.slots):
        if w is not None:
            _flatten(_norm(w), f"slot{i}", out)
    fields = {k: v for k, v in built.tower.items() if k not in _COSMETIC_TOWER_KEYS and k != "_parent"}
    _flatten(_norm(fields), "tower", out)
    return out


def _research_flat_b(mod: Any, tower: str, combo: tuple[int, int]) -> dict[str, Any]:
    built = mod.build(tower, *combo)
    out: dict[str, Any] = {}
    for i, w in sorted(built["weapons"].items()):
        _flatten(_norm(w), f"slot{i}", out)
    fields = dict(built["tdef"])
    fields.update(built["tower_fields"])  # its Adjust results live only in tower_fields
    fields = {k: v for k, v in fields.items() if k not in _COSMETIC_TOWER_KEYS}
    _flatten(_norm(fields), "tower", out)
    return out


def _ours_for_research(r: ResolvedTower, aircraft_body: bool) -> dict[str, Any]:
    body = r.aircraft if (aircraft_body and r.aircraft is not None) else r
    out: dict[str, Any] = {}
    for i, w in enumerate(body.weapons):
        if w is not None:
            _flatten(_norm(w.to_raw()), f"slot{i}", out)
    fields = {k: v for k, v in body.tower_fields.items() if k not in _COSMETIC_TOWER_KEYS}
    _flatten(_norm(fields), "tower", out)
    return out


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

@dataclasses.dataclass
class DiffSummary:
    towers: int = 0
    combos: int = 0
    sequences: int = 0
    combos_differing: int = 0
    sequences_differing: int = 0
    research_mismatches: int = 0
    research_checked: int = 0
    #: sequences whose only differences are float rounding (|delta| <= 1e-9 relative; order of additions)
    sequences_rounding_only: int = 0
    #: same counts under the "replay" swap reading (ResolutionPolicy.swap_replay)
    replay_combos_differing: int = 0
    replay_sequences_differing: int = 0
    replay_sequences_rounding_only: int = 0
    #: natural orders (all path-1 purchases, then all path-2) that differ, default policy / replay
    natural_order_differing: int = 0
    replay_natural_order_differing: int = 0
    #: same counts under swap_replay = "rebuild" (rebuild on each purchase, purchase order)
    rebuild_combos_differing: int = 0
    rebuild_sequences_differing: int = 0
    rebuild_natural_order_differing: int = 0


def _is_rounding(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b):
        return all(x == y or _is_rounding(x, y) for x, y in zip(a, b))
    return False


@dataclasses.dataclass
class _Compare:
    per_tower: list[tuple[str, int, int, int, int, int]]
    details: list[str]
    combos_differing: int
    sequences_differing: int
    rounding_only: int
    natural_differing: int
    natural_examples: list[str]


def _compare(gd: Any, towers: list[str], policy: ResolutionPolicy, rebuild_policy: ResolutionPolicy) -> _Compare:
    """Incremental (``policy``) vs rebuild (``rebuild_policy``) for every legal sequence."""
    per_tower, details = [], []
    tot_c = tot_s = tot_r = nat = 0
    nat_ex: list[str] = []
    for t in towers:
        seqs = _sequences_by_combo(gd, t)
        n_c = n_s = d_c = d_s = r_s = 0
        for combo in _combos(gd, t):
            reb = flatten_resolved(rebuild_model(gd, t, *combo, policy=rebuild_policy))
            groups: dict[tuple, list[str]] = {}
            n_c += 1
            orders = seqs.get(combo, [])
            natural = (0,) * combo[0] + (1,) * combo[1]
            for s in orders:
                n_s += 1
                d = diff_flat(flatten_resolved(gd.resolved(t, s, policy)), reb)
                if not d:
                    continue
                d_s += 1
                if all(_is_rounding(x, y) for _, x, y in d):
                    r_s += 1
                elif s == natural:
                    nat += 1
                    real = [(p, x, y) for p, x, y in d if not _is_rounding(x, y)]
                    nat_ex.append(f"{t} {combo[0]}/{combo[1]}: " + "; ".join(
                        f"`{p}` {_fmt(x)} vs {_fmt(y)}" for p, x, y in real[:5])
                        + (f"; (+{len(real) - 5} more)" if len(real) > 5 else ""))
                groups.setdefault(tuple(d), []).append(order_str(s))
            if groups:
                d_c += 1
                details.append(f"#### {t} {combo[0]}/{combo[1]}  ({sum(len(v) for v in groups.values())} of "
                               f"{len(orders)} orders differ)\n")
                for d, ords in sorted(groups.items(), key=lambda kv: kv[1]):
                    rounding = all(_is_rounding(x, y) for _, x, y in d)
                    details.append(f"- orders {', '.join(ords)}{' (float rounding only)' if rounding else ''}:")
                    for path, inc, rb in d[:12]:
                        details.append(f"  - `{path}`: incremental {_fmt(inc)}, rebuild {_fmt(rb)}")
                    if len(d) > 12:
                        details.append(f"  - ... {len(d) - 12} more paths")
                differing = {o for v in groups.values() for o in v}
                agree = [order_str(s) for s in orders if order_str(s) not in differing]
                details.append(f"- orders equal to rebuild: {', '.join(agree) if agree else 'none'}\n")
        per_tower.append((t, n_c, n_s, d_c, d_s, r_s))
        tot_c += d_c
        tot_s += d_s
        tot_r += r_s
    return _Compare(per_tower, details, tot_c, tot_s, tot_r, nat, nat_ex)


#: Checks that discriminate between the swap readings: (label, tower, sequence, flattened path, expected, source).
EVIDENCE: tuple[tuple[str, str, tuple[int, ...], str, float, str], ...] = (
    ("Tack 4/0 Ring of Fire cooldown", "TackTower", (0, 0, 0, 0), "slot0.CooldownTime", 0.202,
     "wiki 0.202 s (_schema_group_a.md §2); RingOfFire.weapon 1.3242857 = 0.2022857 + the path-1 cuts"),
    ("Dart 0/3 Triple Darts centre pierce", "DartMonkey", (1, 1, 1), "slot0.Tasks[0:Projectile].NumPersists", 5,
     "wiki centre 5, sides 4 (_schema_group_a.md §4)"),
    ("Bank 2/3 deposits, order 11222", "BananaFarm", (0, 0, 1, 1, 1), "slot1.MaxShots", 63,
     "wiki 45 -> 49 -> 63 (_schema_group_b.md §7)"),
    ("Bank 2/3 deposits, order 22211", "BananaFarm", (1, 1, 1, 0, 0), "slot1.MaxShots", 63,
     "wiki 45 -> 49 -> 63 (_schema_group_b.md §7)"),
    ("Bloonchipper 2/0 Suckier speed kept after the p1t2 swap", "Bloonchipper", (0, 0),
     "slot0.CooldownTimeMultiplier", 0.75, "Suckier is never re-specified by the swapping tiers"),
    ("Tack 4/1 RoF AoE range, Extra Range Tacks bought last (11112)", "TackTower", (0, 0, 0, 0, 1),
     "slot0.Tasks[0:AreaOfEffect].Range", 90, "RoF's own RMUC [0,1] fix-up (data design; no wiki number)"),
    ("Sub 1/2 Barbed Darts vs Airburst, order 221", "MonkeySub", (1, 1, 0), "slot0.Tasks[0:Projectile].NumPersists",
     1, "wiki: Barbed Darts has no effect with Airburst Darts, regardless of order (_schema_group_a.md §5)"),
)
SWAP_READINGS: tuple[str, ...] = ("none", "replay", "rebuild", "rebuild_file_order")

#: The report studies the pure-incremental reading ("none") against the rebuild model. Since 2026-10-10 the simulator
#: default is "rebuild_file_order" (matches observed in-game numbers), so the report pins "none" explicitly.
INCREMENTAL_POLICY = ResolutionPolicy(swap_replay="none")


def evidence_rows(gd: Any, policy: ResolutionPolicy = INCREMENTAL_POLICY) -> list[tuple[str, list[Any], float, str]]:
    out = []
    for label, tower, seq, path, expected, source in EVIDENCE:
        vals = []
        for reading in SWAP_READINGS:
            r = gd.resolved(tower, seq, dataclasses.replace(policy, swap_replay=reading))
            vals.append(flatten_resolved(r).get(path, "<absent>"))
        out.append((label, vals, expected, source))
    return out


def _combos(gd: Any, tower: str) -> list[tuple[int, int]]:
    return sorted(gd.towers[tower].legal_combos)


def _sequences_by_combo(gd: Any, tower: str) -> dict[tuple[int, int], list[tuple[int, ...]]]:
    out: dict[tuple[int, int], list[tuple[int, ...]]] = {}
    for s in legal_sequences(gd, tower):
        out.setdefault(tiers_of(s), []).append(s)
    return out


def build_report(gd: Any, policy: ResolutionPolicy = INCREMENTAL_POLICY, with_research: bool = True) -> tuple[str, DiffSummary]:
    lines: list[str] = []
    W = lines.append
    summ = DiffSummary()
    towers = list(gd.player_towers)
    summ.towers = len(towers)

    # ---- 1. incremental vs rebuild (default swap reading, then "replay") ----
    cmp_none = _compare(gd, towers, policy, policy)
    replay_policy = dataclasses.replace(policy, swap_replay="replay")
    cmp_replay = _compare(gd, towers, replay_policy, policy)
    per_tower = cmp_none.per_tower
    details = cmp_none.details
    summ.combos = sum(r[1] for r in per_tower)
    summ.sequences = sum(r[2] for r in per_tower)
    summ.combos_differing = cmp_none.combos_differing
    summ.sequences_differing = cmp_none.sequences_differing
    summ.sequences_rounding_only = cmp_none.rounding_only
    summ.natural_order_differing = cmp_none.natural_differing
    summ.replay_combos_differing = cmp_replay.combos_differing
    summ.replay_sequences_differing = cmp_replay.sequences_differing
    summ.replay_sequences_rounding_only = cmp_replay.rounding_only
    summ.replay_natural_order_differing = cmp_replay.natural_differing
    cmp_rebuild = _compare(gd, towers, dataclasses.replace(policy, swap_replay="rebuild"), policy)
    summ.rebuild_combos_differing = cmp_rebuild.combos_differing
    summ.rebuild_sequences_differing = cmp_rebuild.sequences_differing
    summ.rebuild_natural_order_differing = cmp_rebuild.natural_differing

    # ---- 2. rebuild_model vs the research generators ----
    research_rows: list[str] = []
    if with_research:
        mod_a, mod_b = _research_modules(Path(gd.root))
        for t in towers:
            if t in GROUP_A and mod_a is not None:
                pol, fn, grp = RESEARCH_GROUP_A_POLICY, _research_flat_a, "A"
                air = bool(gd.towers[t].aircraft_list) and any(
                    u.is_aircraft_upgrade for k, u in gd.upgrades.items() if k[0] == t)
                mod = mod_a
            elif t in GROUP_B and mod_b is not None:
                pol, fn, grp, air, mod = RESEARCH_GROUP_B_POLICY, _research_flat_b, "B", False, mod_b
            else:
                research_rows.append(f"| {t} | - | not covered by a research generator | |")
                continue
            bad: list[str] = []
            for combo in _combos(gd, t):
                summ.research_checked += 1
                ours = _ours_for_research(rebuild_model(gd, t, *combo, policy=pol), air)
                theirs = fn(mod, t, combo)
                d = diff_flat(ours, theirs)
                if d:
                    summ.research_mismatches += 1
                    bad.append(f"{combo[0]}/{combo[1]}: " + "; ".join(f"`{p}` ours {_fmt(x)} research {_fmt(y)}"
                                                                     for p, x, y in d[:3]))
            research_rows.append(f"| {t} | {grp} | {len(_combos(gd, t)) - len(bad)}/{len(_combos(gd, t))} combos identical | "
                                 f"{'<br>'.join(bad) if bad else ''} |")

    # ---- 3. policy sensitivity of the incremental model ----
    alts = [
        ("swap_replay", "replay", "earlier purchases' weapon ops re-applied to a swapped-in weapon"),
        ("swap_replay", "rebuild", "rebuild from the base tower on every purchase, purchase order"),
        ("rmuc_counters", "before", "RequiresMinUpgradeCounters checked before the purchase"),
        ("adjust_absent", "noop", "Adjust of an absent field skipped (group-A reading)"),
        ("adjust_non_numeric", "ignore", "non-numeric Adjust ignored (group-A reading)"),
        ("select_by_type_siblings", "first", "SelectByType takes only the first sibling"),
        ("nested_replace", "replace", "Replace with a nested dict replaces the whole dict"),
    ]
    sens_rows: list[str] = []
    sens_details: list[str] = []
    for fld, val, desc in alts:
        alt = dataclasses.replace(policy, **{fld: val})
        hit: dict[str, list[str]] = {}
        n = 0
        for t in towers:
            for s in legal_sequences(gd, t):
                d = diff_flat(flatten_resolved(gd.resolved(t, s, alt)), flatten_resolved(gd.resolved(t, s, policy)))
                if d:
                    n += 1
                    paths = sorted({p for p, _, _ in d})
                    key = f"{t}: " + ", ".join(f"`{p}`" for p in paths[:4]) + (f" (+{len(paths) - 4})" if len(paths) > 4 else "")
                    hit.setdefault(key, []).append(order_str(s))
        sens_rows.append(f"| `{fld}` = `{val}` | {desc} | {n} |")
        if hit:
            sens_details.append(f"**`{fld}` = `{val}`**\n")
            for key, ords in sorted(hit.items()):
                shown = ", ".join(ords[:8]) + (f", ... ({len(ords)} orders)" if len(ords) > 8 else "")
                sens_details.append(f"- {key}: orders {shown}")
            sens_details.append("")

    # ---- 4. diagnostics inventory (default policy) ----
    noop: dict[str, set[str]] = {}
    ins: dict[str, set[str]] = {}
    for t in towers:
        for s in legal_sequences(gd, t):
            r = gd.resolved(t, s, policy)
            for m in r.noop_ops:
                noop.setdefault(f"{t}: {m}", set()).add(order_str(s))
            for m in r.extra.get("inserted_ops", ()):
                ins.setdefault(f"{t}: {m}", set()).add(order_str(s))

    # ---- assemble ----
    W("# Upgrade resolution: incremental (purchase order) vs rebuild model")
    W("")
    W("Generated by `python -m bloonsim.data.upgrade_diff --out docs/simulator/upgrade_diff_report.md` (WS1). "
      "Do not edit by hand; `tests/ws1/test_ws1_upgrade_diff.py` checks that this file is current.")
    W("")
    W(f"- Game data fingerprint: `{gd.fingerprint[:16]}`")
    W(f"- Policy: `{policy}`")
    W("- Incremental model: `bloonsim.data.upgrades.resolve_tower` (ES §6.1, CONFIRMED: upgrades apply at purchase, "
      "in purchase order). Rebuild model: `rebuild_model` (research/towers/_schema_group_a.md §5, "
      "_schema_group_b.md §7: swaps first, then weapon ops in file order, counters = final combo).")
    W("- Order notation: one digit per purchase, `1` = path 1, `2` = path 2 (`1122` = p1, p1, p2, p2).")
    W("")
    W("## Headline")
    W("")
    W(f"- {summ.towers} player towers, {summ.combos} legal combos, {summ.sequences} purchase sequences.")
    W(f"- **{summ.combos_differing} of {summ.combos} combos** have at least one purchase order whose incremental "
      f"result differs from the rebuild model; **{summ.sequences_differing} of {summ.sequences} sequences** differ "
      f"({summ.sequences_rounding_only} of them only by float rounding from a different order of additions).")
    W(f"- **{summ.natural_order_differing} combos differ even in the natural order** (all path-1 tiers first, then "
      f"path 2), e.g. Ring of Fire, Triple Darts, Spike-O-Pult, Heavy Duty Suction: a tier that swaps the weapon "
      f"drops every earlier tier's weapon ops. The data is authored against that: `RingOfFire.weapon` CooldownTime "
      f"1.3242857151 = 0.2022857 (wiki) + 0.4285714 + 0.5714286 + 0.122 (the three path-1 cuts), and "
      f"`TripleDarts.weapon` keeps centre NumPersists 1 (wiki 5 = 1 + 1 + 3) while the upgrade re-sets only the side "
      f"darts. Path-1 tier 4 and path-2 tier 3 are always bought after the lower tiers, so under the pure "
      f"incremental model those designed values could never be reached.")
    W(f"- With the alternative swap reading `upgrade_swap_replay = \"replay\"` (earlier purchases' weapon ops re-applied "
      f"to a swapped-in weapon, in purchase order), {summ.replay_combos_differing} combos / "
      f"{summ.replay_sequences_differing} sequences still differ from the rebuild model "
      f"({summ.replay_sequences_rounding_only} by rounding only; natural orders differing: "
      f"{summ.replay_natural_order_differing}); §1.3 lists them. The natural-order ones are cross-path "
      f"`RequiresMinUpgradeCounters` fix-ups inside the swapping upgrade (Ring of Fire AoE range/effect scale for "
      f"path 2, Glaive damage type) that `replay` evaluates only once, at the swap.")
    W(f"- With `upgrade_swap_replay = \"rebuild\"` (every purchase rebuilds from the base tower with the owned "
      f"upgrades in purchase order, counters = current tiers), {summ.rebuild_combos_differing} combos / "
      f"{summ.rebuild_sequences_differing} sequences differ from the file-order rebuild (natural orders: "
      f"{summ.rebuild_natural_order_differing}); what remains is Replace-vs-Replace order (Bloonchipper Suckier "
      f"vs Triple Barrel) and float rounding. This reading satisfies every cross-path fix-up in the data in either "
      f"order, but contradicts ES §6.1 (\"incremental at purchase, not by rebuilding the tower\").")
    W("- **Default kept at `none`** (ES §6.1 / WS0 model). The swap question goes to the engine-RE agent as an "
      "extension of ES dynamic check #29: (a) buy Tack 1,1,1,1 and read the Ring of Fire weapon's `CooldownTime` "
      "(+0x190 in `CWeapon::Process`, check #10): 1.324 = `none`, 0.202 = `replay`/`rebuild`; (b) buy Tack "
      "1,1,1,1 then 2 and read the AoE task `Range`: 80 = `none`/`replay`, 90 = `rebuild`; (c) buy Banana Farm "
      "1,1,2,2,2 and read bank `MaxShots`: 45 = `none`, 63 = `replay`/`rebuild`; (d) buy Sub 2,2,1 and read the "
      "dart's `NumPersists`: 3 = purchase order, 1 = `rebuild_file_order`.")
    if with_research:
        W(f"- Rebuild-model port vs the research generators: {summ.research_checked - summ.research_mismatches} of "
          f"{summ.research_checked} combos identical ({summ.research_mismatches} mismatches; see §2). The research "
          f"tables (`research/towers/*.md`) are produced by those generators, so every incremental difference below "
          f"is also a difference from the research tables.")
    W("")
    W("## 0. Evidence for the swap reading (`upgrade_swap_replay`)")
    W("")
    W("Values resolved by this code under each reading; a check mark means the value matches the expected one.")
    W("")
    W("| Check | Expected | " + " | ".join(f"`{r}`" for r in SWAP_READINGS) + " | Source |")
    W("|---|---|" + "---|" * len(SWAP_READINGS) + "---|")
    for label, vals, expected, source in evidence_rows(gd, policy):
        cells = []
        for v in vals:
            ok = isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v - expected) <= 1e-3
            cells.append(f"{_fmt(v)} {'✓' if ok else '✗'}")
        W(f"| {label} | {_fmt(expected)} | " + " | ".join(cells) + f" | {source} |")
    W("")
    W("ES §6.1 (CONFIRMED in the binary: `CTowerFactory::ApplyUpgrade` applies an upgrade at purchase, \"not by "
      "rebuilding the tower\") supports `none` or `replay`; only the rebuild readings satisfy every row. "
      "`rebuild_file_order` equals the research model at every purchase. Default: `none`, pending the lldb checks "
      "listed in the headline.")
    W("")
    W("## 1. Per tower")
    W("")
    W("Columns: default policy (`swap_replay = none`) vs the file-order rebuild model, then `replay` and "
      "`rebuild` (purchase order) vs the same.")
    W("")
    W("| Tower | Combos | Sequences | Combos differing | Sequences differing | of which rounding only "
      "| replay: combos / sequences | rebuild: combos / sequences |")
    W("|---|---|---|---|---|---|---|---|")
    for (t, a, b, c, d, r), rp, rb in zip(per_tower, cmp_replay.per_tower, cmp_rebuild.per_tower):
        W(f"| {t} | {a} | {b} | {c} | {d} | {r} | {rp[3]} / {rp[4]} | {rb[3]} / {rb[4]} |")
    W("")
    W("### 1.1 Known case: Banana Farm 2/3 bank deposits")
    W("")
    W("More Bananas (p1t1) and Banana Plantation (p1t2) adjust `MaxShots` on slot 0 (bananas, +1/+4) **and slot 1** "
      "(+4/+14). Slot 1 only exists after Monkey Bank (p2t3) swaps in `MonkeyBank.weapon` (MaxShots 45). Neither "
      "upgrade carries `RequiresMinUpgradeCounters`, and Monkey Bank has no op that re-applies them: **the data has "
      "no conditional re-application.** So under the incremental model the deposit count depends on the order: "
      "45 when both come before Monkey Bank (their slot-1 ops find an empty slot), 59 when only Plantation follows "
      "it, 63 (= 45 + 4 + 14) when Monkey Bank comes first. The wiki and the rebuild model say 63 for 2/3 "
      "regardless of order; `replay` also gives 63 in every order. **Unresolved: added to the ES dynamic check #29 "
      "list** (read `MaxShots` of slot 1 after buying 1,1 then 2,2,2). The same applies to 1/3 (45 vs 49) and "
      "x/4 (100 vs 104/118).")
    W("")
    W("### 1.2 Natural-order differences (default policy)")
    W("")
    for ex in cmp_none.natural_examples:
        W(f"- {ex}")
    W("")
    W("### 1.3 Remaining differences under `replay`")
    W("")
    W("Natural orders:")
    W("")
    for ex in cmp_replay.natural_examples or ["(none)"]:
        W(f"- {ex}")
    W("")
    lines.extend(cmp_replay.details or ["(none)\n"])
    W("### 1.3b Remaining differences under `rebuild` (purchase order)")
    W("")
    lines.extend(cmp_rebuild.details or ["(none)\n"])
    W("### 1.4 All differences by combo (default policy)")
    W("")
    W("Each entry lists the purchase orders that differ, grouped by identical difference; `<absent>` = the field "
      "or slot does not exist in that model.")
    W("")
    lines.extend(details)
    W("## 2. Rebuild-model port vs research generators")
    W("")
    W("Each player tower is rebuilt with the policy of its research group (group A: deep-merge Replace, absent-field "
      "Adjust skipped, non-numeric Adjust ignored; group B: plain Replace, absent-field Adjust inserted) and "
      "compared field by field with the generator's own `build()`.")
    W("")
    if with_research:
        W("| Tower | Group | Result | Mismatches |")
        W("|---|---|---|---|")
        lines.extend(research_rows)
    else:
        W("(skipped)")
    W("")
    W("## 3. Sensitivity to the open resolution knobs")
    W("")
    W("Sequences whose incremental result changes when one `ResolutionPolicy` field (= `UnknownsConfig` knob) takes "
      "its alternative value.")
    W("")
    W("| Knob | Alternative | Sequences changed |")
    W("|---|---|---|")
    lines.extend(sens_rows)
    W("")
    lines.extend(sens_details)
    W("## 4. Diagnostics inventory (default policy)")
    W("")
    W("### 4.1 No-op operations (empty selection, empty slot, missing file)")
    W("")
    for m in sorted(noop):
        ords = sorted(noop[m], key=lambda o: (len(o), o))
        W(f"- {m} (in {len(ords)} sequences, e.g. {', '.join(ords[:4])})")
    W("")
    W("### 4.2 Adjusts that inserted an absent field (`adjust_absent_field` = insert)")
    W("")
    for m in sorted(ins):
        ords = sorted(ins[m], key=lambda o: (len(o), o))
        W(f"- {m} (in {len(ords)} sequences)")
    W("")
    _FLAT_CACHE.clear()
    return "\n".join(lines) + "\n", summ


def main(argv: list[str] | None = None) -> int:
    import argparse

    from bloonsim.data.gamedata import load_game_data

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=None, help="write the report here (default: stdout)")
    ap.add_argument("--no-research", action="store_true", help="skip the research-generator comparison")
    args = ap.parse_args(argv)
    gd = load_game_data()
    text, summ = build_report(gd, with_research=not args.no_research)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    print(f"combos differing {summ.combos_differing}/{summ.combos}, sequences {summ.sequences_differing}/"
          f"{summ.sequences} (rounding only {summ.sequences_rounding_only}), natural orders "
          f"{summ.natural_order_differing}; replay: natural {summ.replay_natural_order_differing}, combos "
          f"{summ.replay_combos_differing}, sequences "
          f"{summ.replay_sequences_differing}; rebuild: natural {summ.rebuild_natural_order_differing}, combos "
          f"{summ.rebuild_combos_differing}, sequences {summ.rebuild_sequences_differing}; "
          f"research mismatches {summ.research_mismatches}/{summ.research_checked}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
