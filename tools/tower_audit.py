"""Audit of the bot's three towers (``league.game.BOT_TOWERS``) at every legal combo, on both engines.

Per combo (higher path bought first): the resolved spec the Python engine places (``engine.towers.create_tower`` +
``apply_upgrade`` in a one-tower ``Scenario``) against the spec compiled for the C++ engine (``fast.static.
compile_spec``): per slot weapon file, TargetRange, CooldownTime, MaxShots, MaxMoney, InterestMultiplier, store cap,
camo, plus the first Projectile / Damage / Collectable / IncomeChange / StatusEffect fields of the task tree. Then a
behaviour run: N bloons of one type on the first route of ``--map`` with the tower beside the route at 50%, no
natural waves, run on the Python ``Match`` and on a C++ ``Rollout`` until the field is empty (or ``--ticks``);
printed: pops, leaks, leaked RBE per engine. Farms: cash and bank after ``--farm-rounds`` natural rounds.

    tower_audit.py [--towers MonkeyApprentice] [--combos 0/0,2/0] [--bloons Red,Lead] [--n 20] [--no-run]
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BLOONS = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic",
          "camo:Green", "MOAB", "BFB", "ZOMG")
TASK_KEYS = {"Projectile": ("NumPersists", "Radius", "Duration"), "Damage": ("Amount", "DamageType"),
             "Collectable": ("MoneyRange", "MoneyMultiplier", "Duration", "CollectionRadius", "Bank"),
             "IncomeChange": ("MoneyRange",),
             "StatusEffect": ("Status", "Duration", "Amount", "DamageRate", "ShredsMultipleLayers", "PercentageChance"),
             "AreaOfEffect": ("Range", "MaxTargets"), "ChainTasks": ("NumPersists", "NumJumps", "CutOffDistance"),
             "RandomFire": ("Range", "WaitTimeRange"), "LaunchAircraft": ("Aircraft",),
             "MultiFire": ("FireCount", "AngleIncrement")}


def combos(gd, tower):
    return sorted(gd.towers[tower].legal_combos)


def seq_of(a, b):
    hi, lo = (0, 1) if a >= b else (1, 0)
    return (hi,) * max(a, b) + (lo,) * min(a, b)


def task_summary(tasks, out, depth=0):
    for t in tasks:
        keys = TASK_KEYS.get(t.type)
        if keys is not None:
            vals = {k: t.params[k] for k in keys if k in t.params}
            if "Movement" in t.params and isinstance(t.params["Movement"], dict):
                mv = t.params["Movement"]
                vals.update({f"mv.{k}": mv[k] for k in ("Type", "Speed", "CutOffDistance") if k in mv})
            out.append(f"{'.' * depth}{t.type}{vals}")
        task_summary(t.children, out, depth + 1)
    return out


def py_rows(rt):
    rows = {"camo": bool(rt.tower_fields.get("CanTargetCamo", False))}
    for i, w in enumerate(rt.weapons):
        if w is None:
            continue
        p = w.params
        rows[f"s{i}"] = (w.file, rt.active_slots[i] if i < len(rt.active_slots) else True)
        for k in ("TargetRange", "CooldownTime", "FireDelayTime", "MaxShots", "MaxMoney", "InterestMultiplier",
                  "BloonStoreCap", "ManuallyFired"):
            if k in p:
                rows[f"s{i}.{k}"] = p[k]
        rows[f"s{i}.tasks"] = "; ".join(task_summary(w.tasks, []))
    return rows


def cpp_rows(gd, tower, seq):
    from bloonsim.fast import static
    from bloonsim.f32 import f32

    try:
        pack = static.compile_spec(gd, tower, seq)
    except static.SpecUnsupported as e:
        return {"refused": str(e)}
    rows = {"camo": pack["can_target_camo"]}
    for i, w in enumerate(pack["weapons"]):
        if w is None:
            continue
        rows[f"s{i}.TargetRange"] = w["target_range"]
        rows[f"s{i}.CooldownTime"] = w["cooldown_time"]
        rows[f"s{i}.base_cooldown"] = w["base_cooldown"]
        if w["max_shots"] is not None:
            rows[f"s{i}.MaxShots"] = w["max_shots"]
        if w["bank"] is not None:
            rows[f"s{i}.bank"] = w["bank"]
        rows[f"s{i}.store_cap"] = w["store_cap"]
    return rows


def scenario(gd, tower, seq, bloon, n, map_name, rounds_mode, rnd=1):
    import numpy as np  # noqa: F401
    from bloonsim.engine.paths import side_routes
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig

    lo = Loadout(tuple(BOT_TOWERS))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=5, core="py")
    side = cfg.map_sides[0]
    routes = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
    rid = min(routes)
    r = routes[rid]
    j = int(0.5 * (len(r.xs) - 1))
    j2 = min(j + 1, len(r.xs) - 1)
    dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
    nrm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
    x = min(max(float(r.xs[j]) - dy / nrm * 22.0, 5.0), 235.0)
    y = min(max(float(r.ys[j]) + dx / nrm * 22.0, 5.0), 315.0)
    towers = (TowerSpec(tower, x, y, seq),)
    bl = ()
    if bloon == "farm":  # natural rounds from round 1, nothing else
        sc = Scenario(config=cfg, round=1, time_into_round=0.0,
                      players=(PlayerSpec(cash=0.0, income=0.0, lives=100000, towers=towers),
                               PlayerSpec(cash=0.0, income=0.0, lives=100000)), trust_positions=True)
        return build_state(sc, gd)
    if bloon:
        camo = bloon.startswith("camo:")
        name = bloon.split(":")[-1]
        bl = tuple(BloonSpec(name, rid, float(max(0.0, 60.0 - 6.0 * k)), camo=camo) for k in range(n))
    sc = Scenario(config=cfg, round=rnd if bloon else 0, time_into_round=0.0,
                  players=(PlayerSpec(cash=0.0, income=0.0, lives=100000, towers=towers),
                           PlayerSpec(cash=0.0, income=0.0, lives=100000)),
                  bloons=(bl, ()), natural_waves="none" if bloon else rounds_mode, trust_positions=True)
    ms = build_state(sc, gd)
    if bloon:
        for s in ms.sides:  # round already complete: no round end, so no next round and no natural waves
            s.round.completed_at = 0.0
    return ms


def run(gd, ms, core, ticks, until_empty=True, trace=False, ability=False):
    """Step ``ticks`` (60 at a time; stop when the field is empty). ``trace``: print the summed HP of the alive
    bloons after every step. ``ability``: UseAbility (first ability slot) of the tower at tick 0."""
    from bloonsim.match.actions import UseAbility
    from bloonsim.match.snapshot import clone_state

    s = clone_state(ms)
    s.config = dataclasses.replace(s.config, core=core)
    if core == "py":
        from bloonsim.match.match import Match

        e = Match.from_state(s, gd)
    else:
        from bloonsim.fast import Rollout

        e = Rollout(s, gd, copy=False)
    if ability:
        act = UseAbility(next(iter(s.sides[0].towers)))
        e.submit(0, [act]) if core == "py" else e.submit(0, act)
    step = 60
    done = 0
    hp = []
    while done < ticks:
        e.step(step)
        done += step
        b = e.state.sides[0].bloons
        alive = [i for i in range(b.n) if bool(b.alive[i])]
        if trace:
            hp.append(round(sum(float(b.health[i]) for i in alive)))
        if until_empty and not alive:
            break
    if trace:
        print(f"    {core} summed HP every {step} ticks: {hp}", flush=True)
    return e.state, done


def moab_hp(gd, map_name, rnd, ticks):
    """Round ``rnd``'s natural waves on both engines: the first HP seen of each MOAB-class type (spawned by that
    engine) and ``engine.bloons.initial_health``."""
    from bloonsim.engine.bloons import initial_health, tables
    from bloonsim.match.snapshot import clone_state
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    lo = Loadout(tuple(BOT_TOWERS))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=5, core="py")
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=0.0, income=0.0, lives=100000),) * 2, trust_positions=True)
    ms = build_state(sc, gd)
    names = ("MOAB", "BFB", "ZOMG")
    print(f"## round {rnd}: initial_health " + " ".join(
        f"{n}={initial_health(gd, n, rnd, sent=False, freeplay=False)}" for n in names), flush=True)
    for core in ("py", "cpp_full"):
        s = clone_state(ms)
        s.config = dataclasses.replace(s.config, core=core)
        if core == "py":
            from bloonsim.match.match import Match

            e = Match.from_state(s, gd)
        else:
            from bloonsim.fast import Rollout

            e = Rollout(s, gd, copy=False)
        seen = {}
        for _ in range(0, ticks, 10):
            b = e.state.sides[0].bloons
            order = tables(gd).order
            for i in range(b.n):
                n = order[int(b.type_idx[i])]
                if n in names and n not in seen and bool(b.alive[i]):
                    seen[n] = (float(b.health[i]), e.state.sides[0].round.round)
            e.step(10)
        print(f"  {core}: first HP seen (HP, round) {seen}", flush=True)


def stats(st):
    """pops, leaks, leaked RBE, alive bloons, their summed HP of the current layer."""
    s = st.sides[0].stats
    b = st.sides[0].bloons
    alive = [i for i in range(b.n) if bool(b.alive[i])]
    return (s.get("pops", 0), s.get("leaks", 0), s.get("leaked_rbe", 0), len(alive),
            round(sum(float(b.health[i]) for i in alive)))


def farm_run(gd, ms, core, ticks):
    """Every pickup collected (CollectIds every 30 ticks); per round start: cash, bank balance, pickups so far."""
    from bloonsim.engine.collectables import collectables_of
    from bloonsim.engine.towers import bank_balance
    from bloonsim.match.actions import CollectIds
    from bloonsim.match.snapshot import clone_state

    s = clone_state(ms)
    s.config = dataclasses.replace(s.config, core=core)
    if core == "py":
        from bloonsim.match.match import Match

        e = Match.from_state(s, gd)
        submit = lambda a: e.submit(0, [a])  # noqa: E731
    else:
        from bloonsim.fast import Rollout

        e = Rollout(s, gd, copy=False)
        submit = lambda a: e.submit(0, a)  # noqa: E731
    seen: set[int] = set()
    out, last_round = [], None
    for _ in range(0, ticks, 30):
        st = e.state
        r = st.sides[0].round.round
        if r != last_round:
            bank = sum(bank_balance(t) for t in st.sides[0].towers.values())
            out.append(f"r{r}:{st.players[0].cash:.0f}/{bank:.0f}/{len(seen)}")
            last_round = r
        ids = tuple(int(c.id) for c in collectables_of(st.sides[0], 0) if int(c.id) not in seen)
        if ids:
            seen.update(ids)
            submit(CollectIds(ids))
        e.step(30)
    return "cash/bank/pickups at round start " + " ".join(out)


def main() -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league.game import BOT_TOWERS

    ap = argparse.ArgumentParser()
    ap.add_argument("--towers", default=",".join(BOT_TOWERS))
    ap.add_argument("--combos", default="")
    ap.add_argument("--bloons", default=",".join(BLOONS))
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--map", default="park")
    ap.add_argument("--ticks", type=int, default=3600)
    ap.add_argument("--no-run", action="store_true")
    ap.add_argument("--no-cpp", action="store_true")
    ap.add_argument("--ability", action="store_true", help="use the tower's first ability at tick 0")
    ap.add_argument("--trace", action="store_true", help="print the bloons' summed HP every 60 ticks")
    ap.add_argument("--round", type=int, default=1, help="round index of the behaviour runs (MOAB-class HP)")
    ap.add_argument("--moab-hp", default="", help="rounds, e.g. 31,32,43: MOAB-class HP of natural waves")
    a = ap.parse_args()
    gd = load_game_data()
    if a.moab_hp:
        for r in a.moab_hp.split(","):
            moab_hp(gd, a.map, int(r), a.ticks)
        return 0
    for tower in a.towers.split(","):
        td = gd.towers[tower]
        print(f"## {tower} base {td.base_cost} prices {td.upgrade_prices} legal {combos(gd, tower)}", flush=True)
        want = [tuple(int(v) for v in c.split("/")) for c in a.combos.split(",") if c] or combos(gd, tower)
        for c in want:
            seq = seq_of(*c)
            ms = scenario(gd, tower, seq, None, 0, a.map, "none")
            t = next(iter(ms.sides[0].towers.values()))
            from bloonsim.engine.towers import spec, sell_value

            rt = spec(gd, t)
            pr, cr = py_rows(rt), cpp_rows(gd, tower, seq)
            print(f"### {tower} {c[0]}/{c[1]} seq {seq} cost {rt.combo_cost} sell(r1) {sell_value(t, gd, 1)} "
                  f"tiers {t.p1}/{t.p2}", flush=True)
            for k, v in pr.items():
                mark = "" if (k not in cr or cr[k] == v or (isinstance(v, (int, float)) and isinstance(cr[k], (int, float))
                                                           and abs(float(cr[k]) - float(v)) < 1e-4)) else "  <-- DIFF"
                print(f"  {k}: py={v} cpp={cr.get(k, '')}{mark}")
            for k in cr:
                if k not in pr:
                    print(f"  {k}: cpp={cr[k]}")
            if a.no_run:
                continue
            if tower == "BananaFarm":
                ms = scenario(gd, tower, seq, "farm", 0, a.map, "from_round")
                for core in ("py",) + (() if a.no_cpp else ("cpp_full",)):
                    print(f"  {core}: " + farm_run(gd, ms, core, a.ticks), flush=True)
                continue
            for bloon in a.bloons.split(","):
                ms = scenario(gd, tower, seq, bloon, a.n, a.map, "none", a.round)
                res = []
                for core in ("py",) + (() if a.no_cpp else ("cpp_full",)):
                    try:
                        st, n = run(gd, ms, core, a.ticks, trace=a.trace, ability=a.ability)
                        rep = {k: sorted(v) for k, v in (getattr(st, "reported", None) or {}).items() if v}
                        res.append(f"{core} pops/leaks/rbe {stats(st)} t{n}" + (f" reported {rep}" if rep else ""))
                    except Exception as e:  # noqa: BLE001
                        res.append(f"{core} ERROR {type(e).__name__}: {e}")
                print(f"  {a.n}x{bloon}: " + " | ".join(res), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
