"""Tack Shooter against a real Sandbox trace, tick by tick.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Tower 607: placed 3002, 1/0 3253, 2/0 3259, 3/0 3270, 4/0 Ring of Fire 3276, 4/1
3329, 4/2 3339, sold 3501. Tower 608: placed 3667, 0/1 3902 .. 0/4 3925, 1/4 3973, 2/4 3985, sold 4119. One MOAB
in range at a time; no other tower on the field.

The sim starts from a trace frame (tower position, purchase order, target mode, RNG state, weapon phase/timer/target
and every bloon copied in), applies the upgrades on the ticks the trace shows them and must then equal the trace on
every tick: weapon state/timer/target/shot count, effective CooldownTime/FireDelay/TargetRange, the tower RNG, every
tack/blade (count, spawn point = the MultiFire offset 21 rotated, 45 deg ring unaimed from +x screen, speed, pierce,
path, death tick) and the MOAB's health (tack hits and the Ring of Fire AoE every 14 ticks, its range 50 / 56.25 /
61.25 at 4/0, 4/1, 4/2).

Not modelled on purpose: the game keeps each Ring of Fire ``CAreaOfEffectTask`` in the task list ~92 ticks after it
fired, inert (``CAreaOfEffectTask::Process`` @0x10039be72: with Duration 0 it only counts +0x1e0 down to Terminate,
no FireAt); the sim resolves the AoE at once. Tacks in flight when slot 0 is swapped to Ring of Fire read as owner 0
in the trace (``towers._detach_tasks``) and fly on unchanged.
"""

from __future__ import annotations

import importlib
import math

import pytest

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
#: tower -> (window start, window end, path bought first)
WINDOWS = {607: (3002, 3500, 0), 608: (3775, 4118, 1)}


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / "validation" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    frames = {tid: {} for tid in WINDOWS}
    owned = {tid: set() for tid in WINDOWS}
    hi = max(e for _, e, _ in WINDOWS.values())
    for fr in Trace.open(path).frames(1):
        if fr.tick > hi:
            break
        for tid, (s, e, _) in WINDOWS.items():
            if not s <= fr.tick <= e:
                continue
            tw = [t for t in fr.towers if t["id"] == tid]
            ks = [k for k in fr.tasks if k["is_projectile"] and (k["owner_tower_id"] == tid or (
                k["owner_tower_id"] == 0 and k["id"] in owned[tid]))]
            owned[tid].update(k["id"] for k in ks)
            frames[tid][fr.tick] = {"tower": tw[0], "bloons": fr.bloons, "tasks": ks}
    return frames


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _build(F, S, gd, first):
    from bloonsim.engine.phases import PHASE_IMPL, Phase
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name, status_names

    T = F[S]["tower"]
    n = {0: T["ul0"], 1: T["ul1"]}
    seq = tuple([first] * n[first] + [1 - first] * n[1 - first])
    tw = TowerSpec("TackTower", T["x"] - OX, T["y"], seq, targeting=MODE_BY_FLAG[T["target_mode"]],
                   rng_state=int(T["rng"]))
    live = [b for b in F[S]["bloons"] if not b["removed"]]
    specs = []
    for b in live:
        st = status_names(b["status_mask"])
        specs.append(BloonSpec(bloon_name(b["type"]), int(b["path_index"]), float(b["distance"]), camo="Camo" in st,
                               regrow="Regen" in st, health=float(b["health"])))
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("TackTower",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(1e7, 0.0, 100), PlayerSpec(1e7, 0.0, 100, towers=(tw,))),
                              bloons=((), tuple(specs))), gd)
    side = ms.sides[1]
    tower = next(iter(side.towers.values()))
    bt = side.bloons
    real_of = {}
    for i, b in enumerate(live):
        real_of[int(bt.id[i])] = b["id"]
        assert math.hypot(float(bt.x[i]) - (b["x"] - OX), float(bt.y[i]) - b["y"]) < 1e-3
        if b["flags"][4]:
            bt.popped[i] = True
    sim_of = {v: k for k, v in real_of.items()}
    for w in T["weapons"]:
        ws = tower.weapons[w["slot"]]
        ws.phase, ws.timer, ws.target = WeaponPhase(w["state"]), f32(w["timer"]), sim_of.get(w["target_id"])
        ws.shots_this_round = w["shots"]
    mod, fn = PHASE_IMPL[Phase.TASKS].split(":")
    tasks_phase = getattr(importlib.import_module(mod), fn)
    cur = {}

    def tasks_then_game_pops(ms_, gd_, ctx_):  # no other tower here; kept for parity with the other trace tests
        tasks_phase(ms_, gd_, ctx_)
        if ctx_.slot != 1 or cur.get("t") not in F:
            return
        b_ = ms_.sides[1].bloons
        for rb in F[cur["t"]]["bloons"]:
            j = b_.row_of(sim_of[rb["id"]]) if rb["flags"][4] and rb["id"] in sim_of else None
            if j is not None and b_.alive[j]:
                b_.popped[j] = True

    return Match.from_state(ms, gd, phase_overrides={Phase.TASKS: tasks_then_game_pops}), tower, real_of, cur


def _run_window(F, gd, tid):
    """Step the whole window; assert every tick equals the trace. Returns {fire tick: [initial pierces]}."""
    from bloonsim.engine import towers as ET
    from bloonsim.engine import weapons as EW
    from bloonsim.match.actions import UpgradeTower
    from bloonsim.trace.diff import rect_inverse_xform

    xf = rect_inverse_xform({"rect1_a": 256.0, "rect1_b": 496.0, "rect1_c": 0.0, "rect1_d": 320.0,
                             "rect0_a": 16.0, "rect0_b": 256.0, "rect0_c": 0.0, "rect0_d": 320.0})
    S, E, first = WINDOWS[tid]
    m, tower, real_of, cur = _build(F, S, gd, first)
    side = m.state.sides[1]
    seen, volleys = set(F[S]["tasks"][i]["id"] for i in range(len(F[S]["tasks"]))), {}
    for t in range(S + 1, E + 1):
        a, c = F[t - 1]["tower"], F[t]["tower"]
        for path, key in ((0, "ul0"), (1, "ul1")):
            for _ in range(c[key] - a[key]):
                m.submit(1, [UpgradeTower(tower.id, path)], at_tick=m.state.tick)
        cur["t"] = t
        m.step()
        # weapon state / timer / target / shots, effective parameters, RNG
        sim_w = [(w.slot, int(w.phase), round(float(w.timer), 5), real_of.get(w.target, -1) if w.target else 0,
                  w.shots_this_round) for w in tower.weapons if w is not None]
        real_w = [(w["slot"], w["state"], round(w["timer"], 5), w["target_id"], w["shots"]) for w in c["weapons"]]
        assert sim_w == real_w, t
        rt = ET.spec(gd, tower)
        sim_p = [(w.slot, round(float(EW.effective_cooldown(tower, rt.weapons[w.slot], w)), 5),
                  round(float(EW.effective_fire_delay(tower, rt.weapons[w.slot])), 5),
                  round(float(EW.weapon_range(tower, rt.weapons[w.slot])), 4)) for w in tower.weapons if w is not None]
        real_p = [(w["slot"], round(w["cooldown"], 5), round(w["fire_delay"], 5), round(w["range"], 4))
                  for w in c["weapons"]]
        assert sim_p == real_p, t
        assert tower.rng_state == c["rng"], t
        # every live tack/blade: same multiset of (position, pierce)
        real = [(k["x"], k["y"], k["pierce"]) for k in F[t]["tasks"] if not k["dead"]]
        sim = [(*xf(1, float(k.x), float(k.y)), k.pierce_left) for k in side.tasks.values()
               if getattr(k, "kind", "") == "projectile" and k.owner_tower == tower.id and k.alive]
        assert len(sim) == len(real), t
        left = list(sim)
        for x, y, pc in real:
            best = min(left, key=lambda q: (q[0] - x) ** 2 + (q[1] - y) ** 2)
            left.remove(best)
            assert abs(best[0] - x) < 2e-4 and abs(best[1] - y) < 2e-4 and best[2] == pc, (t, best, (x, y, pc))
        new = [k for k in F[t]["tasks"] if k["id"] not in seen]
        seen |= {k["id"] for k in F[t]["tasks"]}
        if new:
            volleys[t] = sorted(k["pierce"] for k in new)
        # the MOAB (tack hits, Ring of Fire AoE)
        b = side.bloons
        hp = {real_of.get(int(b.id[j])): float(b.health[j]) for j in range(b.n) if b.alive[j]}
        assert hp == {rb["id"]: rb["health"] for rb in F[t]["bloons"] if not rb["removed"]}, t
    return volleys


def test_607_tacks_then_ring_of_fire(trace, sgd):
    """0/0 and 2/0 volleys (8 tacks, pierce 1), then 4/0..4/2 Ring of Fire: 11 AoE pulses every 14 ticks (CooldownTime
    0.2022857 -> 13 ticks + the 1-tick wind-up), range 50 -> 56.25 -> 61.25, 1 Plasma per pulse on the MOAB."""
    volleys = _run_window(trace[607], sgd, 607)
    assert volleys == {3227: [1] * 8, 3268: [1] * 8}
    assert trace[607][3500]["tower"]["weapons"][0]["shots"] == 11  # Ring of Fire pulses (the sim count is checked)


def test_608_tacks_then_blades(trace, sgd):
    """0/0 volleys 101 ticks apart (CooldownTime 1.66), 0/3+ Blade Shooter blades (pierce 3, speed 306.25, radius 5,
    cut-off 41.875) at 1/4 and 2/4; ranges 43.75 / 50 / 55 / 55."""
    volleys = _run_window(trace[608], sgd, 608)
    assert volleys == {3795: [1] * 8, 3896: [1] * 8, 3974: [3] * 8, 4006: [3] * 8}


def test_tack_sprayer_offsets(vsim):
    """3/0 (not fired in the trace): 16 tacks, unaimed, AngleIncrement 22.5 as Replaced by the upgrade (no FireCount
    rescale: it is a data Replace, not a modifier), spawn = the upgrade's 16 Offsets rotated by +90 deg
    (CMultiFireTask::FireShots @0x100417dc4), 34 ticks apart (CooldownTime 0.538)."""
    import vharness as V

    s, ticks, first = V.volley(vsim, "TackTower", (0, 0, 0), target=(30.0, 0.0))
    assert V.intervals(ticks) == {34}
    offs = [(0, -21), (8, -19.4), (14.85, -14.85), (19.4, -8), (21, 0), (19.4, 8), (14.85, 14.85), (8, 19.4), (0, 21),
            (-8, 19.4), (-14.85, 14.85), (-19.4, 8), (-21, 0), (-19.4, -8), (-14.85, -14.85), (-8, -19.4)]
    got = sorted((round(V.heading_deg(p) - 90.0, 3) % 360.0, p) for p in first)
    assert [g for g, _ in got] == [22.5 * i for i in range(16)]
    for i, (_, p) in enumerate(got):
        ox, oy = offs[i]
        a = math.pi / 2 + math.atan2(oy, ox)
        x, y, _h, _pc = s.spawn_state[p.id]
        assert abs(x - (100.0 + math.hypot(ox, oy) * math.cos(a))) < 1e-4
        assert abs(y - (160.0 + math.hypot(ox, oy) * math.sin(a))) < 1e-4
