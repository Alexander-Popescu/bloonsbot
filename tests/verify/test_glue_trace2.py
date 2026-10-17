"""Glue Gunner against a real Sandbox trace, tick by tick.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Only Glue Gunners stand on that field in these windows:

* tower 620: placed 13615, 1/0..4/0 (14039-14056), 4/1, 4/2 (14084, 14090), sold 14256;
* tower 621: placed 14676, 0/1..0/4 (14953-14970), 1/4, 2/4 (15023, 15030), sold 15329.

Each run starts from the placement frame (tower position, target mode, RNG, weapon phase; every bloon with its
statuses), upgrades and the sell on the trace's ticks, bloons the player spawns (Sandbox) injected when they appear
at the path start, children mapped to the real ones by type and position. Every tick, for the tower: weapon
phase/timer/target, RNG, each glue projectile (position, pierce); for every bloon: type, position, health, popped flag,
each glue status (type, remaining, layers). Both runs match the trace on every tick (620 to 14675, 621 to 15576,
before tower 622 is placed): Glue / StrongGlueTop / StrongGlueBottom slow x0.5, durations (11.428, 22.856 with
Stickier Glue), layers, target choice skipping glued bloons, the Liquefier (0.1 s) and Corrosive (2.1 s) DoT pops.

Fixes pinned here:
* the AoE splash is selected with the weapon's TargetingFilter (CAreaOfEffectTask::FireAt 0x10039bb0f-0x10039bc4b):
  a 0/4 hit at 14979 glues 1 + 5 bloons (the splash skips the just-glued one), not 1 + 4;
* a glue status copied to a child restarts its DoT timer at 0 (CGlueStatusEffect::GetCopy @0x1001d894e): the zebras
  of the 2/4-glued rainbows pop at 15470, not 15469.
StrongGlue on MOAB-class (x1.33 Top / x1.2 Bottom, duration x0.5) is not exercised: no MOAB-class bloon is glued in
this trace (binary: CApplyStatusEffectTask::Apply 0x100396743 / 0x100396256). Glue Strike is never used.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

TRACE = "validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
LO, HI = 13615, 15576
RUNS = {620: (13615, 14675), 621: (14676, 15576)}
_NO_COPY = (1 << 10, 1 << 11)  # Regen / Camo: mirrored columns, not compared


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup
    from bloonsim.data.gamedata import load_game_data

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(1):
        if fr.tick > HI:
            break
        if fr.tick >= LO:
            frames[fr.tick] = fr
    from bloonsim.constants import DEFAULT_RULESET

    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    st.ruleset = st.ruleset or DEFAULT_RULESET  # Sandbox: no RuleSets/*.ruleset lists the recorded rules
    return frames, tr.match, st, load_game_data(game_data_root, st.mode, st.ruleset)


def _tower(fr, tid):
    return next((x for x in fr.towers if x["id"] == tid), None)


def _add_bloon(side, gd, ctx, b):
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.status import StatusInstance
    from bloonsim.f32 import f32
    from bloonsim.trace.view import bloon_name

    bid = eb.add_bloon(side, gd, ctx, bloon_name(b["type"]), sent=False, camo=bool(b["status_mask"] & (1 << 11)),
                       regrow=bool(b["status_mask"] & (1 << 10)))
    row = side.bloons.row_of(bid)
    side.bloons.route[row] = int(b["path_index"])
    side.bloons.distance[row] = f32(b["distance"])
    eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
    side.bloons.health[row] = f32(b["health"])
    for s in b["statuses"]:
        if s["type"] not in _NO_COPY:
            side.bloons.statuses.setdefault(bid, {})[s["type"]] = StatusInstance(
                bit=s["type"], remaining=f32(s["remaining"]), layers_left=int(s["layers"]), speed_scale=f32(0.5),
                damage_rate=f32(-1.0), duration=f32(s["duration"]), params={"Status": "?"})
    return bid


def _bloons_sim(side, gd, xf):
    b = side.bloons
    out = {}
    for i in range(b.n):
        if b.alive[i]:
            bid = int(b.id[i])
            x, y = xf(1, float(b.x[i]), float(b.y[i]))
            out[bid] = (gd.bloon_order[int(b.type_idx[i])], x, y, float(b.health[i]), bool(b.popped[i]),
                        {k: (float(v.remaining), v.layers_left) for k, v in (b.statuses.get(bid) or {}).items()
                         if k not in _NO_COPY})
    return out


def _bloons_real(fr):
    from bloonsim.trace.view import bloon_name

    return {b["id"]: (bloon_name(b["type"]), b["x"], b["y"], b["health"], bool(b["flags"][4]),
                      {s["type"]: (s["remaining"], s["layers"]) for s in b["statuses"] if s["type"] not in _NO_COPY},
                      b["distance"])
            for b in fr.bloons if not b["removed"]}


def _run(trace, tid):
    """Run tower ``tid`` over its window; returns (mismatch lines, {trace tick: sim bloons by real id})."""
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.actions import SellTower, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.diff import rect_inverse_xform
    from bloonsim.trace.view import MODE_BY_FLAG

    F, match, st, gd = trace
    xf = rect_inverse_xform(match)
    T0, T1 = RUNS[tid]
    tw = _tower(F[T0], tid)
    seq = tuple([1] * tw["ul1"] + [0] * tw["ul0"]) if tid == 621 else tuple([0] * tw["ul0"] + [1] * tw["ul1"])
    cfg = MatchConfig(map_name=st.map_name, loadouts=(Loadout(("GlueGunner",), ()), Loadout(("GlueGunner",), ())),
                      seed=0, map_sides=st.map_sides, mode=st.mode, ruleset=st.ruleset, sandbox=True)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(1e6, 0, 100), PlayerSpec(1e6, 0, 100, towers=(TowerSpec(
                                  "GlueGunner", tw["x"] - OX, tw["y"], seq, targeting=MODE_BY_FLAG[tw["target_mode"]],
                                  rng_state=tw["rng"]),)))), gd)
    side = ms.sides[1]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    idmap = {b["id"]: _add_bloon(side, gd, ctx, b) for b in F[T0].bloons if not b["removed"]}
    tower = next(iter(side.towers.values()))
    for w in tw["weapons"]:
        if w["slot"] < len(tower.weapons) and tower.weapons[w["slot"]] is not None:
            ws = tower.weapons[w["slot"]]
            ws.phase, ws.timer, ws.target = WeaponPhase(w["state"]), f32(w["timer"]), idmap.get(w["target_id"])
    m = Match.from_state(ms, gd)
    inv = {v: k for k, v in idmap.items()}
    bad, snaps = [], {}
    for t in range(T0 + 1, T1 + 1):
        a, c = _tower(F[t - 1], tid), _tower(F[t], tid)
        if c is None and a is not None:
            m.submit(1, [SellTower(tower.id)], at_tick=m.state.tick)
        if c is not None:
            for path, key in ((0, "ul0"), (1, "ul1")):
                for _ in range(c[key] - a[key]):
                    m.submit(1, [UpgradeTower(tower.id, path)], at_tick=m.state.tick)
        m.step()
        sb, rb = _bloons_sim(side, gd, xf), _bloons_real(F[t])
        for k in [k for k in sb if k not in inv]:  # children: same type, same place
            for r, rr in rb.items():
                if r not in idmap and rr[0] == sb[k][0] and abs(rr[1] - sb[k][1]) < 0.05 and abs(rr[2] - sb[k][2]) < 0.05:
                    idmap[r], inv[k] = k, r
                    break
        ctx = StepContext(ms=m.state, gd=gd, tick=m.state.tick)
        for r in [r for r, rr in rb.items() if r not in idmap and rr[6] < 3.0]:  # Sandbox spawns
            k = _add_bloon(side, gd, ctx, next(b for b in F[t].bloons if b["id"] == r))
            idmap[r], inv[k] = k, r
        sb = _bloons_sim(side, gd, xf)
        snaps[t] = {inv.get(k, -k): v for k, v in sb.items()}
        if c is not None:
            ws, rw = tower.weapons[0], c["weapons"][0]
            tg = inv.get(ws.target, -1) if ws.target is not None else 0
            if (int(ws.phase), round(float(ws.timer), 4), tg) != (rw["state"], round(rw["timer"], 4), rw["target_id"]):
                bad.append((t, "weapon", rw, ws))
            if tower.rng_state != c["rng"]:
                bad.append((t, "rng"))
            rp = sorted((k["x"], k["y"], k["pierce"]) for k in F[t].tasks
                        if k["owner_tower_id"] == tid and k["is_projectile"] and not k["dead"])
            sp = sorted((*xf(1, k.x, k.y), k.pierce_left) for k in side.tasks.values()
                        if getattr(k, "kind", "") == "projectile" and k.owner_tower == tower.id and k.alive)
            if len(rp) != len(sp) or any(abs(p[0] - q[0]) > 1e-4 or abs(p[1] - q[1]) > 1e-4 or p[2] != q[2]
                                         for p, q in zip(rp, sp)):
                bad.append((t, "projectiles", rp, sp))
        for r, rr in rb.items():
            s = sb.get(idmap.get(r, -1))
            if s is None:
                bad.append((t, "bloon missing", r, rr[0]))
                continue
            if (s[0], s[3], s[4]) != (rr[0], rr[3], rr[4]) or math.hypot(s[1] - rr[1], s[2] - rr[2]) > 1e-4 \
                    or set(s[5]) != set(rr[5]) \
                    or any(abs(s[5][q][0] - rr[5][q][0]) > 1e-5 or s[5][q][1] != rr[5][q][1] for q in rr[5]):
                bad.append((t, "bloon", r, rr[:6], s))
        bad += [(t, "extra sim bloon", k, v[0]) for k, v in sb.items() if k not in inv]
    return bad, snaps


@pytest.fixture(scope="module")
def runs(trace):
    return {tid: _run(trace, tid) for tid in RUNS}


def test_620_every_tick(runs):
    """0/0 -> 4/0 (Bloon Liquefier: DoT 0.1 s from InitialTimer 0.1) -> 4/2, sold at 14256: no difference."""
    bad, _ = runs[620]
    assert bad == []


def test_621_every_tick(runs):
    """0/0 -> 0/4 (Glue Hose) -> 2/4 (Corrosive Glue, DoT 2.1 s), sold at 15329, statuses run on: no difference."""
    bad, _ = runs[621]
    assert bad == []


def test_0_4_splash_uses_the_weapon_filter(trace, runs):
    """14979: the 0/4 hit glues six bloons with StrongGlueBottom (the direct hit + five splash targets, the splash
    excluding the already strong-glued bloon). Without the weapon filter in the AoE, 685 kept its Glue."""
    F = trace[0]
    bottom = 1 << 38
    before = {b["id"] for b in F[14978].bloons if b["status_mask"] & bottom}
    real = sorted(b["id"] for b in F[14979].bloons if b["status_mask"] & bottom and b["id"] not in before)
    assert real == [679, 680, 685, 687, 688, 689]
    s0, s1 = runs[621][1][14978], runs[621][1][14979]
    assert sorted(r for r, v in s1.items() if bottom in v[5] and not (r in s0 and bottom in s0[r][5])) == real


def test_child_glue_dot_timer_restarts(trace, runs):
    """The rainbows glued by the 2/4 (DoT 2.1 s) pop to zebras; the zebras' copy starts its DoT timer at 0 and
    they pop at 15470 (with the parent's remainder carried they popped at 15469)."""
    F = trace[0]
    snaps = runs[621][1]
    for bid in (700, 701, 702, 703, 704, 705):
        assert any(b["id"] == bid for b in F[15469].bloons) and not any(b["id"] == bid for b in F[15470].bloons)
        assert bid in snaps[15469] and bid not in snaps[15470]


def test_glue_copy_resets_dot_timer():
    """CGlueStatusEffect::GetCopy @0x1001d894e passes timer 0.0 (xorps xmm3); remaining/rate/speed are kept."""
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine.status import StatusInstance, _copy_for_child

    for name in ("Glue", "StrongGlueTop", "StrongGlueBottom"):
        st = StatusInstance(bit=STATUS_FLAGS[name], remaining=5.0, layers_left=-1, speed_scale=0.5, damage_rate=2.1,
                            dot_timer=1.25, duration=22.856)
        c = _copy_for_child(st, None)
        assert (c.dot_timer, c.remaining, c.damage_rate, c.speed_scale) == (0.0, 5.0, 2.1, 0.5)
    nap = StatusInstance(bit=STATUS_FLAGS["Napalm"], remaining=2.0, layers_left=-1, damage_rate=0.5, dot_timer=0.3)
    assert _copy_for_child(nap, None).dot_timer == 0.3  # other DoT statuses unchanged here
