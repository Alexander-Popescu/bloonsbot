"""Bomb Tower against a real Sandbox trace, tick by tick over each tower's whole life.  [VERIFY]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). One ZOMG (Sabotage-slowed) is the only bloon.

* tower 616: placed 10047, 1/0..4/0 (10096..10118; tier 3 replaces the weapon), 4/1, 4/2 (10152, 10160), sold 10311;
* tower 617: placed 10424, 0/1..0/4 (10486..10515; tier 3 replaces the weapon, tier 4 adds the MOAB Assassin slot),
  1/4, 2/4 (10566, 10575), MOAB Assassin used at 10628, sold 10738.

The sim starts from the placement frame (tower position, target mode, RNG, weapon phase/timer; the ZOMG's route,
distance and health), replays the upgrades / ability / sell on the trace's ticks, and forces the ZOMG's path distance
to the trace value after every BLOONS phase (its Sabotage slow is not a Bomb Tower effect). On every tick the weapon
slots (phase, timer, target, shots), the tower RNG, every live projectile (position within 2e-3 px, pierce), the
ZOMG's health and statuses must equal the trace; the sell refund must equal the cash change.

Known cosmetic difference (no effect on any compared field): the game keeps each fired CAreaOfEffectTask in the task
list, not dead, for 92 ticks after its single damage pass (or until its weapon is replaced by an upgrade); the sim
drops it at once.
"""

from __future__ import annotations

import importlib

import pytest

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
LIFE = {616: (10047, 10310), 617: (10424, 10737)}  # first / last frame with the tower
ABILITY = {617: 10628}


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / "validation" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    lo, hi = min(a for a, _ in LIFE.values()) - 1, max(b for _, b in LIFE.values()) + 2
    frames = {}
    for fr in Trace.open(path).frames(1):
        if lo <= fr.tick <= hi:
            frames[fr.tick] = {"towers": {t["id"]: t for t in fr.towers}, "bloons": fr.bloons, "player": fr.player,
                               "tasks": [k for k in fr.tasks if k["owner_tower_id"] in LIFE and k["is_projectile"]]}
        if fr.tick > hi:
            break
    return frames


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.constants import DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", DEFAULT_RULESET)


def _build(F, tid, gd):
    import numpy as np

    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import PHASE_IMPL, Phase
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.f32 import f32
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    T0 = LIFE[tid][0]
    T = F[T0]["towers"][tid]
    assert (T["ul0"], T["ul1"]) == (0, 0)
    tw = TowerSpec("BombTower", T["x"] - OX, T["y"], (), targeting=MODE_BY_FLAG[T["target_mode"]],
                   rng_state=int(T["rng"]))
    live = [b for b in F[T0]["bloons"] if not b["removed"]]
    specs = tuple(BloonSpec(bloon_name(b["type"]), int(b["path_index"]), float(b["distance"]),
                            health=float(b["health"])) for b in live)
    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("BombTower",)), Loadout(("BombTower",))),
                      mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(1e7, 0.0, 100), PlayerSpec(1e7, 0.0, 100, towers=(tw,))),
                              bloons=((), specs)), gd)
    side = ms.sides[1]
    tower = next(iter(side.towers.values()))
    bt = side.bloons
    real_of = {int(bt.id[i]): b["id"] for i, b in enumerate(live)}
    sim_of = {v: k for k, v in real_of.items()}
    for w in T["weapons"]:
        ws = tower.weapons[w["slot"]] if w["slot"] < len(tower.weapons) else None
        if ws is not None:
            ws.phase, ws.timer = WeaponPhase(w["state"]), f32(w["timer"])
            ws.target, ws.shots_this_round = sim_of.get(w["target_id"]), w["shots"]
    mod, fn = PHASE_IMPL[Phase.BLOONS].split(":")
    bloons_phase = getattr(importlib.import_module(mod), fn)
    cur = {}

    def bloons_then_trace_distance(ms_, gd_, ctx_):
        bloons_phase(ms_, gd_, ctx_)
        if ctx_.slot != 1 or cur.get("t") not in F:
            return
        b_ = ms_.sides[1].bloons
        rows = []
        for rb in F[cur["t"]]["bloons"]:
            j = b_.row_of(sim_of[rb["id"]]) if rb["id"] in sim_of and not rb["removed"] else None
            if j is not None:
                b_.distance[j] = f32(rb["distance"])
                rows.append(j)
        if rows:
            eb._update_positions(ms_.sides[1], eb.field_routes(ms_.sides[1], gd_, ctx_), np.array(rows),
                                 eb.tables(gd_).can_go_underground)

    return Match.from_state(ms, gd, phase_overrides={Phase.BLOONS: bloons_then_trace_distance}), tower, real_of, cur


def _run(F, tid, gd):
    from bloonsim.match.actions import SellTower, UpgradeTower, UseAbility
    from bloonsim.trace.view import status_names

    m, tower, real_of, cur = _build(F, tid, gd)
    side = m.state.sides[1]
    T0, T1 = LIFE[tid]
    fires = []
    for t in range(T0 + 1, T1 + 1):
        a, c = F[t - 1]["towers"][tid], F[t]["towers"][tid]
        for path, key in ((0, "ul0"), (1, "ul1")):
            for _ in range(c[key] - a[key]):
                m.submit(1, [UpgradeTower(tower.id, path)], at_tick=m.state.tick)
        if ABILITY.get(tid) == t:
            m.submit(1, [UseAbility(tower.id, 1)], at_tick=m.state.tick)
        cur["t"] = t
        m.step()
        real_w = {w["slot"]: (w["state"], round(w["timer"], 4), w["target_id"], w["shots"]) for w in c["weapons"]}
        sim_w = {w.slot: (int(w.phase), round(float(w.timer), 4), real_of.get(w.target, 0) if w.target else 0,
                          w.shots_this_round) for w in tower.weapons if w is not None}
        assert sim_w == real_w, (t, c["ul0"], c["ul1"])
        assert tower.rng_state == c["rng"], t
        rp = sorted((k["x"] - OX, k["y"], k["pierce"]) for k in F[t]["tasks"]
                    if k["owner_tower_id"] == tid and not k["dead"])
        sp = sorted((float(k.x), float(k.y), k.pierce_left) for k in side.tasks.values()
                    if getattr(k, "owner_tower", None) == tower.id and getattr(k, "kind", "") == "projectile"
                    and k.alive)
        assert len(sp) == len(rp), t
        for r, s in zip(rp, sp):
            assert abs(r[0] - s[0]) < 2e-3 and abs(r[1] - s[1]) < 2e-3 and r[2] == s[2], (t, r, s)
        real_b = [(b["health"], tuple(n for n in status_names(b["status_mask"]) if n != "Sabotage"))
                  for b in F[t]["bloons"] if not b["removed"]]
        sim_b = []
        for j in range(side.bloons.n):
            if side.bloons.alive[j]:
                mask = 0
                for bit in side.bloons.statuses.get(int(side.bloons.id[j])) or {}:
                    mask |= int(bit)
                sim_b.append((float(side.bloons.health[j]), status_names(mask)))
        assert sim_b == real_b, t
        if c["weapons"][0]["shots"] != a["weapons"][0]["shots"]:
            fires.append(t)
    cash = m.state.players[1].cash
    m.submit(1, [SellTower(tower.id)], at_tick=m.state.tick)
    cur["t"] = T1 + 1
    m.step()
    assert tid not in F[T1 + 1]["towers"]
    assert m.state.players[1].cash - cash == F[T1 + 1]["player"]["cash"] - F[T1]["player"]["cash"]
    return fires, side


def test_path1_to_tier4_then_4_2(trace, sgd):
    """0/0 bomb; tier-3 path 1 replaces the weapon (phase/timer/shots reset); 4/0 and 4/2 plasma bombs with the
    larger AoE and the 8-frag ring from the impact point; refund = the trace's cash change (0.8 x 6050)."""
    fires, _side = _run(trace, 616, sgd)
    assert len(fires) >= 3


def test_path2_to_tier4_moab_assassin_then_2_4(trace, sgd):
    """0/3 replaces the weapon, 0/4 adds the MOAB Assassin slot (ready); MOAB Mauler damage on the ZOMG, 1/4 and
    2/4 bought mid-cooldown, MOAB Assassin fired once (missile, TimerFire, explosion), frags at 2/4."""
    fires, side = _run(trace, 617, sgd)
    assert len(fires) >= 4
    assert [float(side.bloons.health[j]) for j in range(side.bloons.n) if side.bloons.alive[j]] == [899.0]
