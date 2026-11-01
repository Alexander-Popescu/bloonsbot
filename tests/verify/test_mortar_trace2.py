"""Mortar Tower against a real Sandbox trace, tick by tick.  [VERIFY round 2]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Tower 636: placed 21723, 1/0..4/0, 4/1, 4/2, sold 22417; tower 637: placed 22488,
0/1..0/4, 1/4, 2/4, sold 22754. Each run starts from the placement frame (position, RNG, weapon phase/timer); upgrades
are applied on the ticks the trace shows them and the player's target point comes from ``trace.inputs.derive_actions``
(explosion - RandomFire offset; a shot whose offset is zero lands exactly on it). Bloons are copied in when they appear (one ZOMG-class
bloon, Sandbox-spawned at 22096). Checked every tick: weapon phase/timer/target, tower RNG; every shot: the AoE centre
(RandomFire point), the damage applied, the bloon's statuses and health.

Pinned fix: a placed ManualActive tower aims at (x, y - 1) until the player moves its target
(``tower_placement::set_tower_position`` @0x10053b5d0), so tower 636's first shot lands where the game's does.
"""

from __future__ import annotations

import math

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
#: tower id -> (first tick, last tick, aim set at tick (None = from the start), tick of a zero-offset shot)
TOWERS = {636: (21723, 22416, 21800, 22032), 637: (22488, 22753, None, 22683)}
AOE = "17CAreaOfEffectTask"


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(f"validation/{TRACE}"))
    from bloonsim.trace.reader import Trace

    tr = Trace.open(path)
    frames = {}
    lo, hi = min(v[0] for v in TOWERS.values()), max(v[1] for v in TOWERS.values())
    for fr in tr.frames(1):
        if lo - 1 <= fr.tick <= hi:
            frames[fr.tick] = fr
        if fr.tick > hi:
            break
    return frames, tr.classes


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _tw(fr, tid):
    return next((t for t in fr.towers if t["id"] == tid), None)


def _new_aoes(F, cls, t, tid):
    old = {k["ptr"] for k in F[t - 1].tasks} if t - 1 in F else set()
    return [(k["x"], k["y"]) for k in F[t].tasks
            if k["owner_tower_id"] == tid and cls.get(k["vtable"]) == AOE and k["ptr"] not in old]


def _add_bloon(ms, gd, b):
    import numpy as np

    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.f32 import f32
    from bloonsim.trace.view import bloon_name

    side = ms.sides[1]
    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    bid = eb.add_bloon(side, gd, ctx, bloon_name(b["type"]), sent=False, camo=bool(b["status_mask"] & (1 << 11)),
                       regrow=bool(b["status_mask"] & (1 << 10)))
    row = side.bloons.row_of(bid)
    side.bloons.route[row] = int(b["path_index"])
    side.bloons.distance[row] = f32(b["distance"])
    eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
    side.bloons.health[row] = f32(b["health"])
    return bid


def _derived_aims(F, cls, gd):
    """SetAimPoint actions recovered by ``derive_actions`` from the window, per real tower id."""
    from bloonsim.match import actions as A
    from bloonsim.trace.inputs import derive_actions, ordinal_ref
    from bloonsim.trace.view import Names

    names = Names(towers=[], powers=[])
    names.tower = lambda flag: "MortarTower" if flag == 32768 else f"?{flag}"  # the window's only tower types
    acts, _ = derive_actions([F[t] for t in sorted(F)], names, gd, xform=lambda s, x, y: (x - OX, y),
                             classes=cls)
    places = [a for a in acts if isinstance(a.action, A.PlaceTower)]
    by_ref = {}
    for k, a in enumerate(places):
        tid = next(tid for tid, v in TOWERS.items() if v[0] == a.tick)
        by_ref[ordinal_ref(k)] = tid
    out = {tid: [] for tid in TOWERS}
    for a in acts:
        if isinstance(a.action, A.SetAimPoint):
            out[by_ref[a.action.tower_id]].append((a.tick, a.action.x, a.action.y))
    return out


def test_aim_points_are_derived_from_the_shots(trace, sgd):
    """[tv2-mortar] trace.inputs: explosion - RandomFire offset gives the player's target; one SetAimPoint per change,
    on the shot tick. Both equal the explosion of a later zero-offset shot exactly."""
    F, cls = trace
    aims = _derived_aims(F, cls, sgd)
    for tid, (T0, T1, aim_tick, zero_shot) in TOWERS.items():
        x, y = _new_aoes(F, cls, zero_shot, tid)[0]
        first_shot = 21874 if tid == 636 else 22530  # 636's first shot (21765) uses the placement default
        assert aims[tid] == [(first_shot, x - OX, y)]


def _run(F, cls, gd, tid, monkeypatch):
    from bloonsim.engine import damage as DM
    from bloonsim.engine.tasks import core as TC
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import SetAimPoint, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG

    T0, T1, _, _ = TOWERS[tid]
    aims = _derived_aims(F, cls, gd)[tid]  # [(tick, local x, y)] from trace.inputs.derive_actions
    log = {"aoe": [], "dmg": []}
    cur = [0]
    orig_aoe, orig_dmg = TC._aoe_apply, DM.apply_damage

    def aoe(task, tctx, center):
        log["aoe"].append((cur[0], float(center[0]) + OX, float(center[1])))
        return orig_aoe(task, tctx, center)

    def dmg(side, gd_, ctx, row, amount, dtype, **kw):
        log["dmg"].append((cur[0], amount, dtype))
        return orig_dmg(side, gd_, ctx, row, amount, dtype, **kw)

    monkeypatch.setattr(TC, "_aoe_apply", aoe)
    monkeypatch.setattr(DM, "apply_damage", dmg)
    T = _tw(F[T0], tid)
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("MortarTower",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True,
                      hand_aim="off")  # [dec-aim] a real trace: recorded aims only
    sc = Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                  players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(1e6, 0.0, 100, towers=(
                      TowerSpec("MortarTower", T["x"] - OX, T["y"], (), targeting=MODE_BY_FLAG[T["target_mode"]],
                                rng_state=int(T["rng"])),))))
    ms = build_state(sc, gd)
    side = ms.sides[1]
    st = next(iter(side.towers.values()))
    # the default target of a freshly placed mortar (the fix): 1 px above the tower
    assert st.aim_point == (f32(T["x"] - OX), f32(f32(T["y"]) - 1.0))
    for w in T["weapons"]:
        st.weapons[w["slot"]].phase = WeaponPhase(w["state"])
        st.weapons[w["slot"]].timer = f32(w["timer"])
    idmap = {b["id"]: _add_bloon(ms, gd, b) for b in F[T0].bloons if not b["removed"]}
    m = Match.from_state(ms, gd)
    bad, added = [], set()
    for t in range(T0 + 1, T1 + 1):
        a, c = _tw(F[t - 1], tid), _tw(F[t], tid)
        acts = [SetAimPoint(st.id, x, y) for at, x, y in aims if at == t]
        for path, key in ((0, "ul0"), (1, "ul1")):
            acts += [UpgradeTower(st.id, path)] * (c[key] - a[key])
        if acts:
            m.submit(1, acts, at_tick=m.state.tick)
        cur[0] = t
        m.step()
        for b in F[t].bloons:  # Sandbox-spawned bloons enter the sim at the end of the tick they appear
            if not b["removed"] and b["id"] not in idmap:
                idmap[b["id"]] = _add_bloon(m.state, gd, b)
                added.add(t)
        inv = {v: k for k, v in idmap.items()}
        for w in c["weapons"]:
            ws = st.weapons[w["slot"]]
            tgt = inv.get(ws.target, 0 if ws.target is None else -1)
            if (int(ws.phase), round(float(ws.timer), 5)) != (w["state"], round(w["timer"], 5)) or (
                    tgt != w["target_id"] and t not in added):
                bad.append((t, w["slot"], (w["state"], w["timer"], w["target_id"]), (int(ws.phase), ws.timer, tgt)))
        if int(st.rng_state) != c["rng"]:
            bad.append((t, "rng", c["rng"], int(st.rng_state)))
        bt = side.bloons
        for b in F[t].bloons:
            if b["removed"] or b["id"] not in idmap:
                continue
            j = bt.row_of(idmap[b["id"]])
            mask = 0
            for bit in bt.statuses.get(idmap[b["id"]]) or {}:
                mask |= int(bit)
            if (mask, float(bt.health[j])) != (b["status_mask"] & ~0xC00, float(b["health"])):
                bad.append((t, "bloon", b["id"], b["status_mask"], b["health"], mask, float(bt.health[j])))
    real = [(t, x, y) for t in range(T0 + 1, T1 + 1) for x, y in _new_aoes(F, cls, t, tid)]
    real_dmg = [t for t in range(T0 + 1, T1 + 1) for k in F[t].tasks
                if k["owner_tower_id"] == tid and cls.get(k["vtable"]) == "16CApplyDamageTask"]
    return bad, real, log, real_dmg


@pytest.mark.parametrize("tid,n_shots", [(636, 8), (637, 6)])
def test_mortar_trace_tick_by_tick(trace, sgd, monkeypatch, tid, n_shots):
    F, cls = trace
    bad, real, log, real_dmg = _run(F, cls, sgd, tid, monkeypatch)
    assert bad == []
    assert len(real) == len(log["aoe"]) == n_shots
    for (rt, rx, ry), (st_, sx, sy) in zip(real, log["aoe"]):
        assert rt == st_
        assert math.hypot(rx - sx, ry - sy) < 1e-4  # world vs side-local float32 grids: one ulp of 512
    assert [t for t, _, _ in log["dmg"]] == real_dmg
    want = (5, "Plasma") if tid == 636 else (1, "Explosive")  # 4/x The Big One vs 0/x .. 2/x
    assert {(a, d) for _, a, d in log["dmg"]} == {want}


def test_placed_mortar_default_target(sgd):
    """``tower_placement::set_tower_position`` @0x10053b5d0: ManualActive -> SetManualTargetPosition(x, y - 1)."""
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("MortarTower",))),
                      map_sides=("left", "right"), mode="Sandbox", ruleset=sgd.rules.ruleset, sandbox=True,
                      hand_aim="off")  # [dec-aim] the real game's default aim
    sc = Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                  players=(PlayerSpec(0.0, 0.0, 100),
                           PlayerSpec(1e6, 0.0, 100, towers=(TowerSpec("MortarTower", 197.3341, 242.6909),))))
    st = next(iter(build_state(sc, sgd).sides[1].towers.values()))
    assert st.targeting == "ManualActive"
    assert st.aim_point == (f32(197.3341), f32(f32(242.6909) - 1.0))
