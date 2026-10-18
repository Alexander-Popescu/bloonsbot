"""All-tower exactness sweep of the C++ full-tick engine (``bloonsim._cfull``) against the Python reference.  [perf]

For every tower type in the game data and every upgrade sequence (``bloonsim.fast._upgrade_sequences``):

1. **compile verdict**: what the bridge says of a placed tower at that sequence: ``ok`` (its spec compiles, and its
   list aircraft's spec when it has one) or the structured refusal (``FallbackReason`` kind ``spec`` + detail), with
   the wave-2 package expected to unlock it;
2. **digest verdict** (loadout towers, compiling sequences): seeded zoos, six sequences per field on both fields, run
   on ``park`` and one other map (rotating; ``--maps`` replaces both), natural round 18+ plus a send queue, more
   copies placed / upgraded through the native PlaceTower / UpgradeTower actions at several ticks, every ability used
   (UseAbility, first slot and each ManuallyFired slot), targeting modes cycled (SetTargeting; SetAimPoint for the
   manual modes), sends through SendBloons; the Python ``Match`` and a ``Rollout`` (``BLOONSIM_NATIVE_TOWERS=all``)
   are compared by ``state_digest`` every tick. A chunk that diverges is re-run one sequence at a time to attribute
   the divergence; the first divergent tick is explained with ``tools/diff_engines.py`` (trace view + state fields).

Verdict per sequence: ``eq`` (digest-equal, no Python tick), ``py`` (digest-equal, but some ticks ran on Python:
reasons listed), ``div`` (diverged), ``err`` (an engine raised), ``-`` (not run: refused / not a loadout tower).

Usage (from the worktree root, through tools/venv_run.py)::

    sweep_towers.py                                  # every tower: markdown + JSON in --out (default sweep_out/)
    sweep_towers.py --towers GlueGunner,MortarTower --ticks 1200
    sweep_towers.py --quick                          # one map, 600 ticks, digests every 5 ticks
    sweep_towers.py --verdicts-only                  # compile verdicts only (no engine runs)
    sweep_towers.py --write-verdicts                 # regenerate tests/fast/sweep_verdicts.json
    sweep_towers.py --merge a.json,b.json            # merge per-group JSON outputs into one table
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

VERDICTS_PATH = _REPO / "tests" / "fast" / "sweep_verdicts.json"
OTHER_MAPS = ("mine", "interchange", "the_rift", "hydro_dam")
SEND_SETS = ("RedGroup1", "BlueGroup1", "GreenGroup1", "RedGroup1")
CHUNK = 6

#: refusal detail substring -> wave-2 package expected to unlock it (docs/simulator/cpp_resync_b.md §B7)
PACKAGE_OF: tuple[tuple[str, str], ...] = (
    ("ChainTasks", "3"), ("TimerFire", "3"), ("ShotDelay", "3"), ("AreaOfEffect.Duration", "3"),
    ("DamageSpread", "3"), ("EnableWeaponSlot", "3"), ("RestoreAmmo", "3"), ("ChangeSubtaskEnabled", "3"),
    ("TrapBloon", "3"), ("BloonSpawnedEvent", "3"), ("Effect with sub-tasks", "3"), ("BoostReducer", "3"),
    ("PlayerDamage", "3"), ("BloonAdjustment", "3"), ("TransferGame", "3"), ("Sacrifice", "3"),
    ("OnlyTargetPathLocations", "3"), ("RayIntersect", "3"),
    ("LaunchAircraft", "6+"), ("aircraft Duration", "6+"), ("RedeployTower", "6+"),
    ("RemoveStatusEffect", "1+"), ("IceShards", "1+/3"), ("ViralFrost", "1+/3"),
    ("IncomeChange.power", "8"), ("ScreenWipe", "8"), ("FireOverTime", "8"), ("CreateAtPathPoint", "8"),
    ("TargetAll / ApplyOnSpawn / ApplyForDuration", "8"),
)
#: short codes of the refusal details in the markdown grid
SHORT: tuple[tuple[str, str], ...] = (
    ("ChainTasks", "CT"), ("TimerFire", "TF"), ("ShotDelay", "SD"), ("AreaOfEffect.Duration", "AD"),
    ("DamageSpread", "DS"), ("EnableWeaponSlot", "EW"), ("RestoreAmmo", "RA"), ("ChangeSubtaskEnabled", "CS"),
    ("TrapBloon", "TB"), ("BloonSpawnedEvent", "BS"), ("Effect with sub-tasks", "EF"), ("BoostReducer", "BR"),
    ("PlayerDamage", "PD"), ("BloonAdjustment", "BA"), ("TransferGame", "TG"), ("Sacrifice", "SC"),
    ("OnlyTargetPathLocations", "RP"), ("RayIntersect", "RI"), ("LaunchAircraft", "LA"), ("RedeployTower", "RT"),
    ("RemoveStatusEffect", "RS"), ("IceShards", "IS"), ("ViralFrost", "VF"), ("aircraft", "AC"),
)


def package_of(detail: str) -> str:
    for key, pkg in PACKAGE_OF:
        if key in detail:
            return pkg
    return "?"


def short_of(detail: str) -> str:
    for key, code in SHORT:
        if key in detail:
            return code
    return "R?"


def seq_str(seq: tuple[int, ...]) -> str:
    return "".join(str(int(s)) for s in seq) or "-"


def combo_of(seq: tuple[int, ...]) -> str:
    return f"{seq.count(0)}/{seq.count(1)}"


# ------------------------------------------------------------------------------------------------------------------
# tower types and compile verdicts
# ------------------------------------------------------------------------------------------------------------------

def _walk_tasks(tasks: Any, out: dict[str, set[str]]) -> None:
    for t in tasks:
        p = t.params
        if t.type == "CreateTower" and p.get("TowerType"):
            out["subtower"].add(str(p["TowerType"]))
        if t.type == "LaunchAircraft" and p.get("Aircraft"):  # engine.aircraft.launch
            from bloonsim.engine.subtowers import tower_ref_name

            out["launched"].add(tower_ref_name(p["Aircraft"]))
        _walk_tasks(t.children, out)


def tower_types(gd: Any) -> dict[str, dict[str, Any]]:
    """Every tower type of the game data: ``{name: {"category", "parent"}}``. Categories: ``loadout`` (the player
    towers), ``subtower`` (built by a CreateTower), ``aircraft`` (an AircraftList body), ``launched`` (a LaunchAircraft
    aircraft), ``other`` (powers' track objects, lobby / test types)."""
    from bloonsim import fast
    from bloonsim.engine.subtowers import tower_ref_name

    out: dict[str, dict[str, Any]] = {}
    players = list(gd.player_towers)
    for name in players:
        out[name] = {"category": "loadout", "parent": None}
    for name in players:
        found: dict[str, set[str]] = {"subtower": set(), "launched": set()}
        aircraft: set[str] = set()
        for seq in fast._upgrade_sequences(gd, name):
            rt = gd.resolved(name, seq)
            for w in rt.weapons:
                if w is not None:
                    _walk_tasks(w.tasks, found)
            names = rt.tower_fields.get("AircraftList", gd.towers[name].raw.get("AircraftList", ())) or ()
            aircraft.update(tower_ref_name(n) for n in names)
        for cat, names in (("subtower", found["subtower"]), ("aircraft", aircraft), ("launched", found["launched"])):
            for n in sorted(names):
                if n in gd.towers and n not in out:
                    out[n] = {"category": cat, "parent": name}
    for name in sorted(gd.towers):
        if name not in out:
            out[name] = {"category": "other", "parent": None}
    return out


def verdict(gd: Any, name: str, seq: tuple[int, ...], category: str = "loadout",
            parent: str | None = None) -> dict[str, Any]:
    """The bridge's compile verdict of a ``name`` tower at ``seq`` (an ``aircraft`` type: its parent's list aircraft
    at the parent's ``seq``)."""
    from bloonsim.fast import bridge, static

    def refuse(kind: str, detail: str, why: str) -> dict[str, Any]:
        return {"v": "refuse", "kind": kind, "detail": detail, "why": why, "package": package_of(why)}

    if category == "aircraft":
        try:
            static.compile_aircraft_spec(gd, parent, seq)
        except static.SpecUnsupported as e:
            return refuse("spec", f"{parent}{seq} aircraft: {e}", f"aircraft: {e}")
        except (LookupError, ValueError, TypeError) as e:
            return refuse("spec", f"{parent}{seq} aircraft: {type(e).__name__}: {e}", f"{type(e).__name__}")
        return {"v": "ok"}
    try:
        r = bridge.spec_reason(gd, name, seq)
    except (LookupError, ValueError, TypeError) as e:
        return refuse("spec", f"{name}{seq}: {type(e).__name__}: {e}", f"{type(e).__name__}")
    if r is not None:
        prefix = f"{name}{tuple(seq)}: "
        return refuse(r.kind, r.detail, r.detail[len(prefix):] if r.detail.startswith(prefix) else r.detail)
    try:
        static.aircraft_type_of(gd, name, seq)
        has_air = True
    except static.SpecUnsupported:
        has_air = False
    if has_air:
        try:
            static.compile_aircraft_spec(gd, name, seq)
        except static.SpecUnsupported as e:
            return refuse("spec", f"{name}{seq} aircraft: {e}", f"aircraft: {e}")
    return {"v": "ok"}


def sequences_of(gd: Any, name: str, info: dict[str, Any]) -> list[tuple[int, ...]]:
    from bloonsim import fast

    if info["category"] == "aircraft":
        return fast._upgrade_sequences(gd, info["parent"])
    if info["category"] in ("other", "launched"):
        return [()]
    return fast._upgrade_sequences(gd, name)


def compile_verdicts(gd: Any, towers: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """``{tower: {"category", "parent", "seqs": {seq_str: verdict}}}`` for every tower type (or ``towers``)."""
    types = tower_types(gd)
    out: dict[str, dict[str, Any]] = {}
    for name, info in types.items():
        if towers and name not in towers:
            continue
        seqs = {seq_str(s): verdict(gd, name, s, info["category"], info["parent"])
                for s in sequences_of(gd, name, info)}
        out[name] = {"category": info["category"], "parent": info["parent"], "seqs": seqs}
    return out


def verdict_table(cv: dict[str, dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """The committed form (``tests/fast/sweep_verdicts.json``): ``{tower: {"ok" | "<kind>: <detail without the
    tower prefix>": [seq strings]}}``."""
    out: dict[str, dict[str, list[str]]] = {}
    for name in sorted(cv):
        groups: dict[str, list[str]] = collections.defaultdict(list)
        for s, v in cv[name]["seqs"].items():
            if v["v"] == "ok":
                groups["ok"].append(s)
            else:
                groups[f"{v['kind']}: {v['why']}"].append(s)
        out[name] = {k: sorted(v) for k, v in sorted(groups.items())}
    return out


# ------------------------------------------------------------------------------------------------------------------
# digest runs
# ------------------------------------------------------------------------------------------------------------------

def _route_points(gd: Any, map_name: str, side: str) -> tuple[list[float], list[float]]:
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig

    rr = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
    rr = rr[min(rr)]
    return [float(x) for x in rr.xs], [float(y) for y in rr.ys]


def chunk_state(gd: Any, tower: str, chunk: list[tuple[int, ...]], map_name: str, rnd: int) -> Any:
    """``chunk`` (up to six sequences) placed along the first route of both fields (as the package sweeps place
    them), natural round ``rnd`` plus the zoo send queue on both fields, lots of cash (the action placements and
    upgrades are paid), lives 10**6."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from tests.fast.zoos import SENDS

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout((tower,)),) * 2, seed=5, core="py")
    specs = []
    for side in cfg.map_sides:
        xs, ys = _route_points(gd, map_name, side)
        n = len(xs)
        out = []
        for k, seq in enumerate(chunk):
            j = int((k + 1) * (n - 1) / (len(chunk) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = xs[j2] - xs[j], ys[j2] - ys[j]
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            out.append(TowerSpec(tower, min(max(xs[j] - dy / norm * off, 5.0), 235.0),
                                 min(max(ys[j] + dx / norm * off, 5.0), 315.0), seq))
        specs.append(tuple(out))
    return build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=5.0e6, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
        incoming_sends=(SENDS, SENDS), trust_positions=True), gd)


def _free_spot(gd: Any, ms: Any, p: int, tower: str, k: int) -> tuple[float, float] | None:
    """A legal placement for ``tower`` on field ``p`` near the route (offset by ``k`` along it)."""
    from bloonsim.engine.placement import can_place

    side = ms.sides[p]
    xs, ys = _route_points(gd, ms.config.map_name, ms.config.map_sides[p])
    n = len(xs)
    for t in range(n):
        j = (int((k * 0.37 + 0.11) % 1.0 * (n - 1)) + t * 7) % n
        j2 = min(j + 1, n - 1)
        dx, dy = xs[j2] - xs[j], ys[j2] - ys[j]
        norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
        for off in (16.0, -16.0, 28.0, -28.0, 40.0, -40.0):
            x = min(max(xs[j] - dy / norm * off, 5.0), 235.0)
            y = min(max(ys[j] + dx / norm * off, 5.0), 315.0)
            if can_place(side, gd, ms.config.map_name, tower, x, y).ok:
                return x, y
    for y in range(20 + 7 * (k % 3), 310, 11):  # anywhere on the field (a map whose track edge is all water)
        for x in range(15 + 5 * (k % 3), 230, 13):
            if can_place(side, gd, ms.config.map_name, tower, float(x), float(y)).ok:
                return float(x), float(y)
    return None


class _Plan:
    """The scripted actions of one run, decided from the (digest-equal) Python state at their tick."""

    def __init__(self, gd: Any, tower: str, extra: list[tuple[int, ...]], ticks: int) -> None:
        self.gd = gd
        self.tower = tower
        self.extra = extra  # sequences placed through PlaceTower + UpgradeTower
        self.ticks = ticks
        span = max(ticks, 60)
        self.place_at = [int(span * f) for f in (0.03, 0.25, 0.5)][:max(1, len(extra))] if extra else []
        self.ability_at = sorted({int(span * f) for f in (0.05, 0.35, 0.65, 0.95)})
        self.slot_at = int(span * 0.55)
        self.target_at = sorted({int(span * f) for f in (0.12, 0.29, 0.46, 0.63, 0.8, 0.97)})
        self.send_every = max(30, span // 10)
        self.upgrades: dict[int, list[tuple[int, int, int]]] = collections.defaultdict(list)  # dt -> (p, tid, path)
        #: dt -> (player, sequence, tower ids before the placement)
        self.pending_place: dict[int, list[tuple[int, tuple[int, ...], set[int]]]] = collections.defaultdict(list)

    def actions(self, ms: Any, dt: int) -> list[tuple[int, Any]]:
        from bloonsim.match import actions as A
        from bloonsim.match.match import allowed_target_modes

        gd = self.gd
        out: list[tuple[int, Any]] = []
        # placements: each extra sequence once per field, round robin over the placement ticks
        if dt in self.place_at:
            i = self.place_at.index(dt)
            for k in range(i, len(self.extra), max(1, len(self.place_at))):
                for p in (0, 1):
                    xy = _free_spot(gd, ms, p, self.tower, k + 3 * p)
                    if xy is not None:
                        out.append((p, A.PlaceTower(self.tower, *xy)))
                        self.pending_place[dt + 2].append((p, self.extra[k], set(ms.sides[p].towers)))
        if dt in self.pending_place:
            for p, seq, before in self.pending_place.pop(dt):
                ids = [t.id for t in ms.sides[p].towers.values()
                       if t.id not in before and t.kind == "tower" and t.type_name == self.tower]
                if len(ids) == 1:
                    tid = ids[0]
                    for j, path in enumerate(seq):
                        self.upgrades[dt + 3 * (j + 1)].append((p, tid, path))
        for p, tid, path in self.upgrades.pop(dt, []):
            out.append((p, A.UpgradeTower(tid, path)))
        towers = [(p, t) for p in (0, 1) for t in ms.sides[p].towers.values() if t.kind == "tower"]
        if dt in self.ability_at or dt == self.slot_at:
            for p, t in towers:
                rt = gd.resolved(t.type_name, tuple(t.upgrade_seq))
                slots = [i for i, w in enumerate(rt.weapons) if w is not None and w.params.get("ManuallyFired")]
                if not slots:
                    continue
                if dt == self.slot_at:
                    out += [(p, A.UseAbility(t.id, slot=s)) for s in slots]
                else:
                    out.append((p, A.UseAbility(t.id)))
        if dt in self.target_at:
            j = self.target_at.index(dt)
            for i, (p, t) in enumerate(towers):
                modes = allowed_target_modes(ms, gd, t)
                if any(str(m).startswith("Manual") for m in modes):
                    xs, ys = _route_points(gd, ms.config.map_name, ms.config.map_sides[p])
                    q = (17 * j + 5 * i) % len(xs)
                    out.append((p, A.SetAimPoint(t.id, xs[q], ys[q])))
                if modes:
                    out.append((p, A.SetTargeting(t.id, str(modes[(i + j + 1) % len(modes)]))))
        if dt > 0 and dt % self.send_every == 0:
            p = (dt // self.send_every) % 2
            out.append((p, A.SendBloons(SEND_SETS[(dt // self.send_every // 2) % len(SEND_SETS)])))
        return out


def run_one(gd: Any, tower: str, pre: list[tuple[int, ...]], extra: list[tuple[int, ...]], map_name: str,
            rnd: int, ticks: int, every: int, explain: bool = True) -> dict[str, Any]:
    """One lockstep run (Python Match vs Rollout, BLOONSIM_NATIVE_TOWERS=all set by the caller)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    t0 = time.perf_counter()
    res: dict[str, Any] = {"tower": tower, "map": map_name, "round": rnd, "pre": [seq_str(s) for s in pre],
                           "extra": [seq_str(s) for s in extra], "ticks": 0}
    try:
        ms = chunk_state(gd, tower, pre, map_name, rnd)
        start = clone_state(ms)
        m = Match.from_state(ms, gd)
        r = Rollout(ms, gd, require_native=False)
        plan = _Plan(gd, tower, extra, ticks)
        tstart = m.tick
        diverged = None
        for k in range(ticks):
            for p, a in plan.actions(m.state, k):
                m.submit(p, [a], at_tick=m.tick)
                r.submit(p, a, at_tick=m.tick)
            m.step(1)
            r.step(1)
            if (k + 1) % every == 0 or k + 1 == ticks:
                if r.digest() != m.digest():
                    diverged = m.tick
                    break
            if m.result is not None:
                break
        res["ticks"] = m.tick - tstart
        res["rounds"] = [rnd, m.state.round.current]
        res["python_ticks"] = r.python_ticks
        res["fallback"] = {getattr(why, "label", str(why)): n for why, n in r.fallback_counts.most_common(6)}
        acc = collections.Counter(type(x.action).__name__ for x in m.state.action_results if x.accepted)
        rej = collections.Counter(type(x.action).__name__ for x in m.state.action_results if not x.accepted)
        res["accepted"], res["rejected"] = dict(acc), dict(rej)
        if diverged is not None:
            res["verdict"] = "div"
            res["tick"] = diverged
            if explain:
                res["explain"] = _explain(gd, start, m.action_log, diverged)
        else:
            res["verdict"] = "py" if r.python_ticks else "eq"
    except Exception as e:  # noqa: BLE001 - an engine raising is a verdict
        res["verdict"] = "err"
        res["error"] = f"{type(e).__name__}: {e}"
        res["trace"] = traceback.format_exc()[-1500:]
    res["seconds"] = round(time.perf_counter() - t0, 1)
    return res


def _explain(gd: Any, start: Any, log: list, tick: int) -> str:
    """tools/diff_engines.py on the run's start state and action log, up to the divergent tick."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("_sweep_diff_engines", _REPO / "tools" / "diff_engines.py")
    de = importlib.util.module_from_spec(spec)
    sys.modules["_sweep_diff_engines"] = de
    spec.loader.exec_module(de)
    try:
        inp = de.Inputs(start, list(log), tick + 1, "sweep run")
        rep = de.diff_engines(inp, gd, every=max(1, min(60, tick - start.tick)), native_towers="all")
        return rep.format(show=12)
    except Exception as e:  # noqa: BLE001
        return f"diff_engines failed: {type(e).__name__}: {e}"


def sweep_tower(gd: Any, tower: str, cv: dict[str, Any], ticks: int, every: int, maps: list[str] | None,
                quick: bool, log: Any = None, round_override: int | None = None) -> dict[str, Any]:
    """Every compiling sequence of a loadout tower through ``run_one`` (chunks of six per field)."""
    seqs = [tuple(int(c) for c in s) if s != "-" else () for s, v in cv["seqs"].items() if v["v"] == "ok"]
    okset = {s for s, v in cv["seqs"].items() if v["v"] == "ok"}

    def prefixes_ok(s: tuple[int, ...]) -> bool:
        return all(seq_str(s[:i]) in okset for i in range(len(s) + 1))

    runs: list[dict[str, Any]] = []
    per_seq: dict[str, dict[str, Any]] = {}
    for ci in range(0, len(seqs), CHUNK):
        k = ci // CHUNK
        chunk = seqs[ci:ci + CHUNK]
        extra = [s for s in chunk if prefixes_ok(s) and s][:3]
        mlist = maps or (["park"] if quick else ["park", OTHER_MAPS[k % len(OTHER_MAPS)]])
        rnd = round_override or 18 + k % 15
        for mp in mlist:
            res = run_one(gd, tower, chunk, extra, mp, rnd, ticks, every)
            res["chunk"] = k
            runs.append(res)
            if log:
                log(f"{tower} chunk {k} {mp} r{rnd}: {res['verdict']} ({res['ticks']} ticks, "
                    f"{res.get('python_ticks', '?')} py, {res['seconds']}s)")
            for s in chunk:
                e = per_seq.setdefault(seq_str(s), {"v": "eq", "runs": []})
                e["runs"].append(len(runs) - 1)
            if res["verdict"] == "eq":
                continue
            # attribute: one sequence at a time (two copies per field: placed as a chunk of [s, s])
            for s in chunk:
                solo = run_one(gd, tower, [s, s], [s] if s in extra else [], mp, rnd, ticks, every,
                               explain=res["verdict"] == "div")
                solo["solo"] = seq_str(s)
                solo["chunk"] = k
                runs.append(solo)
                if log:
                    log(f"  solo {seq_str(s)} {mp}: {solo['verdict']}")
                e = per_seq[seq_str(s)]
                e["runs"].append(len(runs) - 1)
                # a "-mix" verdict from the other map's chunk ranks as its base verdict
                rank = {"eq": 0, "py": 1, "py-mix": 1, "div": 2, "div-mix": 2, "err": 3, "err-mix": 3}
                if rank[solo["verdict"]] > rank[e["v"]]:
                    e["v"] = solo["verdict"]
            if res["verdict"] in ("div", "err") and all(
                    runs[i].get("verdict") == "eq" for s in chunk for i in per_seq[seq_str(s)]["runs"]
                    if runs[i].get("solo")):
                for s in chunk:  # only the mix diverges
                    per_seq[seq_str(s)]["v"] = res["verdict"] + "-mix"
            elif res["verdict"] == "py":
                for s in chunk:
                    if per_seq[seq_str(s)]["v"] == "eq":
                        per_seq[seq_str(s)]["v"] = "py-mix"
    return {"runs": runs, "seqs": per_seq}


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------

def _cell(cv_seqs: dict[str, Any], dg: dict[str, Any] | None, combo: str) -> str:
    items = [(s, v) for s, v in cv_seqs.items() if combo_of(tuple(int(c) for c in s) if s != "-" else ()) == combo]
    if not items:
        return ""
    marks = collections.Counter()
    for s, v in items:
        if v["v"] != "ok":
            marks[short_of(v["why"])] += 1
        elif dg is None:
            marks["ok"] += 1
        else:
            d = dg["seqs"].get(s, {}).get("v", "-")
            marks[{"eq": "✓", "py": "P", "py-mix": "P", "div": "✗", "div-mix": "✗m", "err": "E",
                   "err-mix": "E"}.get(d, "?")] += 1
    order = ["✗", "✗m", "E", "P", "?"]
    worst = [k for k in order if k in marks]
    if worst:
        k = worst[0]
        return k if marks[k] == len(items) else f"{k}{marks[k]}/{len(items)}"
    if len(marks) == 1:
        return next(iter(marks))
    return "/".join(sorted(marks))


def markdown(cv: dict[str, Any], dg: dict[str, Any], native: set[str]) -> str:
    combos = sorted({combo_of(tuple(int(c) for c in s) if s != "-" else ())
                     for name, e in cv.items() if e["category"] == "loadout" for s in e["seqs"]},
                    key=lambda c: (int(c.split("/")[1]) > 0, int(c.split("/")[1]), int(c.split("/")[0])))
    L = ["| tower | native | ok / seqs | eq | " + " | ".join(combos) + " |",
         "|---|---|---|---|" + "---|" * len(combos)]
    for name in sorted(cv, key=lambda n: (cv[n]["category"] != "loadout", n)):
        e = cv[name]
        if e["category"] != "loadout":
            continue
        ok = sum(v["v"] == "ok" for v in e["seqs"].values())
        d = dg.get(name)
        eq = "-" if d is None else str(sum(x["v"] == "eq" for x in d["seqs"].values()))
        L.append(f"| {name} | {'yes' if name in native else ''} | {ok} / {len(e['seqs'])} | {eq} | "
                 + " | ".join(_cell(e["seqs"], d, c) for c in combos) + " |")
    L += ["", "Other tower types (compile verdict only; sub-tower / aircraft types run inside their parent's zoos):", "",
          "| type | category | parent | ok / seqs | refusals |", "|---|---|---|---|---|"]
    for name in sorted(cv):
        e = cv[name]
        if e["category"] == "loadout":
            continue
        ok = sum(v["v"] == "ok" for v in e["seqs"].values())
        reasons = collections.Counter(v["why"] for v in e["seqs"].values() if v["v"] != "ok")
        L.append(f"| {name} | {e['category']} | {e['parent'] or ''} | {ok} / {len(e['seqs'])} | "
                 + "; ".join(f"{n} x {r}" for r, n in reasons.most_common(3)) + " |")
    L += ["", "Refusals of loadout towers by the package expected to unlock them:", "",
          "| package | reason | towers (sequences) |", "|---|---|---|"]
    by: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    for name, e in cv.items():
        if e["category"] != "loadout":
            continue
        for v in e["seqs"].values():
            if v["v"] != "ok":
                by[(v["package"], v["why"])][name] += 1
    for (pkg, r), c in sorted(by.items()):
        L.append(f"| {pkg} | `{r}` | " + ", ".join(f"{n} {k}" for n, k in sorted(c.items())) + " |")
    bad = [(name, s, x) for name, d in dg.items() for s, x in d["seqs"].items() if x["v"] != "eq"]
    if bad:
        L += ["", "Compiling sequences that are not digest-equal / native:", ""]
        for name, s, x in bad:
            rs = [dg[name]["runs"][i] for i in x["runs"]]
            first = next((r for r in rs if r["verdict"] in ("div", "err")), None) or \
                next((r for r in rs if r["verdict"] == "py"), rs[0])
            why = first.get("error") or (f"tick {first.get('tick')}" if first["verdict"] == "div" else "") or \
                "; ".join(first.get("fallback", {}))
            L.append(f"* {name} `{s}` ({combo_of(tuple(int(c) for c in s) if s != '-' else ())}): {x['v']} "
                     f"[{first['map']} r{first['round']}] {why}")
    L += ["", "Legend: ✓ every purchase order digest-equal with no Python tick; ✗ diverged (alone); ✗m only in a mix; "
          "P digest-equal with Python ticks; E an engine raised; `k/n` = k of n orders; codes = refused by the spec "
          "(" + ", ".join(f"{c} {k}" for k, c in SHORT) + ")."]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--towers", help="comma-separated tower types (default: every loadout tower + other types)")
    ap.add_argument("--ticks", type=int, default=1200)
    ap.add_argument("--every", type=int, default=1, help="compare digests every N ticks (default 1)")
    ap.add_argument("--maps", help="comma-separated maps for every chunk (default: park + a rotating other map)")
    ap.add_argument("--quick", action="store_true", help="park only, 600 ticks, digests every 5")
    ap.add_argument("--round", type=int, help="natural round of every chunk (default 18 + chunk %% 15; a low round "
                                              "ends quickly: round transitions inside the run)")
    ap.add_argument("--verdicts-only", action="store_true", help="compile verdicts only (no engine runs)")
    ap.add_argument("--write-verdicts", action="store_true", help=f"write {VERDICTS_PATH.relative_to(_REPO)}")
    ap.add_argument("--out", default="sweep_out", help="output directory (markdown + JSON)")
    ap.add_argument("--name", default="sweep", help="output file stem")
    ap.add_argument("--merge", help="comma-separated JSON outputs to merge (no runs)")
    a = ap.parse_args(argv)

    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fast import bridge

    gd = load_game_data()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    native = set(bridge.NATIVE_TOWER_TYPES)
    if a.merge:
        cv: dict[str, Any] = {}
        dg: dict[str, Any] = {}
        for f in a.merge.split(","):
            j = json.loads(Path(f).read_text())
            cv.update(j["compile"])
            dg.update(j["digest"])
        cv = {**compile_verdicts(gd), **cv} if not a.towers else cv
    else:
        fast.require_extension()
        towers = [t.strip() for t in a.towers.split(",")] if a.towers else None
        cv = compile_verdicts(gd, towers)
        if a.write_verdicts:
            VERDICTS_PATH.write_text(json.dumps(verdict_table(compile_verdicts(gd)), indent=1, ensure_ascii=False)
                                     + "\n")
            print(f"wrote {VERDICTS_PATH.relative_to(_REPO)}")
        dg = {}
        if not a.verdicts_only:
            ticks, every = (600, 5) if a.quick else (a.ticks, a.every)
            maps = [m.strip() for m in a.maps.split(",")] if a.maps else None
            env_old = os.environ.get(bridge.NATIVE_TOWERS_ENV)
            os.environ[bridge.NATIVE_TOWERS_ENV] = "all"
            try:
                for name in sorted(cv):
                    if cv[name]["category"] != "loadout":
                        continue
                    t0 = time.perf_counter()
                    dg[name] = sweep_tower(gd, name, cv[name], ticks, every, maps, a.quick,
                                           log=lambda s: print(s, flush=True), round_override=a.round)
                    c = collections.Counter(x["v"] for x in dg[name]["seqs"].values())
                    print(f"== {name}: {dict(c)} ({time.perf_counter() - t0:.0f}s)", flush=True)
            finally:
                if env_old is None:
                    os.environ.pop(bridge.NATIVE_TOWERS_ENV, None)
                else:
                    os.environ[bridge.NATIVE_TOWERS_ENV] = env_old
    md = markdown(cv, dg, native)
    (out_dir / f"{a.name}.md").write_text(md + "\n")
    (out_dir / f"{a.name}.json").write_text(json.dumps({"compile": cv, "digest": dg}, indent=1, ensure_ascii=False,
                                                       default=str))
    print(f"wrote {out_dir / (a.name + '.md')} and {a.name}.json")
    bad = sum(x["v"] not in ("eq",) for d in dg.values() for x in d["seqs"].values())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
