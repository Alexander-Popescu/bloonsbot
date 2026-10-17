"""Boomerang Thrower against a real Sandbox trace, shot by shot.  [VERIFY]

Trace ``btdb_20261017_001524_p99111_m1.btrace`` (snowy_castle, local slot 1 = right field, screen x - 256 = sim x),
tower id 606: placed 0/0, then 0/1..0/4, 1/4, 2/4, Turbo Charge used once. For each pinned shot the sim starts from
the trace frame before the wind-up: the tower (position, purchase order, target mode, RNG state, weapon phase and
timer) and every bloon (type, route, path distance, health, popped flag) copied from that frame; upgrades and the
ability are applied on the ticks the trace shows them, and bloons the game marks popped (other towers) are marked
popped in the sim right after its TASKS phase. The sim's weapon phase/timer/target, tower RNG and the boomerang's
spawn point and every position of its flight must equal the trace.

Whole-trace result (scratch tool, 261 throws): 249 identical in every checked field; the other 12 (all 2/4, after
tick 6400) fly the identical path but run out of pierce a few ticks earlier, or pick another child bloon, because
children of bloons popped before the scenario start differ (their statuses are not copied): bloon state, not the
tower.
"""

from __future__ import annotations

import importlib
import math

import pytest

TRACE = "btdb_20261017_001524_p99111_m1.btrace"
TID = 606
OX = 256.0  # right field: screen x - 256 (CMap rect (256, 496, 0, 320))
#: (fire tick, first frame of the window); windows end 52 ticks after the fire tick
SHOTS = {2550: 2537, 2976: 2974, 3037: 3035, 4667: 4662, 6858: 6856}
TURBO = 4663  # Turbo Charge (slot 2) fired


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = game_data_root.parents[1] / "traces" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    want = set()
    for b, s in SHOTS.items():
        want.update(range(s, b + 53))
    frames = {}
    for fr in Trace.open(path).frames(1):
        if fr.tick in want:
            tw = [t for t in fr.towers if t["id"] == TID]
            frames[fr.tick] = {"tower": tw[0], "bloons": fr.bloons,
                               "tasks": [k for k in fr.tasks if k["owner_tower_id"] == TID and k["is_projectile"]]}
        if fr.tick > max(want):
            break
    return frames


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _build(F, S, gd):
    from bloonsim.engine.phases import PHASE_IMPL, Phase
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name, status_names

    T = F[S]["tower"]
    seq = tuple([1] * T["ul1"] + [0] * T["ul0"])  # purchase order in this trace: path 2 first
    tw = TowerSpec("BoomerangThrower", T["x"] - OX, T["y"], seq, targeting=MODE_BY_FLAG[T["target_mode"]],
                   rng_state=int(T["rng"]))
    live = [b for b in F[S]["bloons"] if not b["removed"]]
    specs = []
    for b in live:
        st = status_names(b["status_mask"])
        specs.append(BloonSpec(bloon_name(b["type"]), int(b["path_index"]), float(b["distance"]), camo="Camo" in st,
                               regrow="Regen" in st, health=float(b["health"])))
    cfg = MatchConfig(map_name="snowy_castle", loadouts=(Loadout(("DartMonkey",)), Loadout(("BoomerangThrower",))),
                      mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100, towers=(tw,))),
                              bloons=((), tuple(specs))), gd)
    side = ms.sides[1]
    tower = next(iter(side.towers.values()))
    for w in T["weapons"]:
        if w["slot"] == 0:
            tower.weapons[0].phase, tower.weapons[0].timer = WeaponPhase(w["state"]), float(w["timer"])
    bt = side.bloons
    real_of = {}
    for i, b in enumerate(live):
        real_of[int(bt.id[i])] = b["id"]
        assert math.hypot(float(bt.x[i]) - (b["x"] - OX), float(bt.y[i]) - b["y"]) < 1e-3
        if b["flags"][4]:
            bt.popped[i] = True
    sim_of = {v: k for k, v in real_of.items()}
    mod, fn = PHASE_IMPL[Phase.TASKS].split(":")
    tasks_phase = getattr(importlib.import_module(mod), fn)
    cur = {}

    def tasks_then_game_pops(ms_, gd_, ctx_):
        tasks_phase(ms_, gd_, ctx_)
        if ctx_.slot != 1 or cur.get("t") not in F:
            return
        b_ = ms_.sides[1].bloons
        for rb in F[cur["t"]]["bloons"]:
            j = b_.row_of(sim_of[rb["id"]]) if rb["flags"][4] and rb["id"] in sim_of else None
            if j is not None and b_.alive[j]:
                b_.popped[j] = True

    return Match.from_state(ms, gd, phase_overrides={Phase.TASKS: tasks_then_game_pops}), tower, real_of, cur


def _run(F, gd, b):
    """Step from the window start to 50 ticks after the fire tick ``b``; returns per-tick weapon/RNG rows and the
    tracks of every boomerang the sim fired: {sim task id: [(tick, x, y, pierce, alive)]}."""
    from bloonsim.match.actions import UpgradeTower, UseAbility

    S = SHOTS[b]
    m, tower, real_of, cur = _build(F, S, gd)
    side = m.state.sides[1]
    rows, tracks, objs, known = [], {}, {}, set(side.tasks)
    for t in range(S + 1, b + 51):
        if t not in F:
            break  # end of the trace
        a, c = F[t - 1]["tower"], F[t]["tower"]
        for path, key in ((0, "ul0"), (1, "ul1")):
            for _ in range(c[key] - a[key]):
                m.submit(1, [UpgradeTower(tower.id, path)], at_tick=m.state.tick)
        if t == TURBO:
            m.submit(1, [UseAbility(tower.id, 2)], at_tick=m.state.tick)
        cur["t"] = t
        m.step()
        ws = tower.weapons[0]
        rows.append((t, int(ws.phase), round(float(ws.timer), 5), real_of.get(ws.target, 0) if ws.target else 0,
                     tower.rng_state))
        for kid, k in side.tasks.items():
            if kid not in known and getattr(k, "kind", "") == "projectile":
                objs[kid], tracks[kid] = k, []
        known |= set(side.tasks)
        for kid, tr in tracks.items():
            k = objs[kid]
            tr.append((t, float(k.x), float(k.y), k.pierce_left, k.alive))
    return rows, tracks


def _real_rows(F, S, end):
    out = []
    for t in range(S + 1, end + 1):
        w = F[t]["tower"]["weapons"][0]
        out.append((t, w["state"], round(w["timer"], 5), w["target_id"], F[t]["tower"]["rng"]))
    return out


def _real_track(F, b, pid):
    tr = []
    for t in range(b, b + 51):
        k = [x for x in F[t]["tasks"] if x["id"] == pid] if t in F else []
        if not k:
            break
        tr.append((t, k[0]["x"] - OX, k[0]["y"], k[0]["pierce"], not k[0]["dead"]))
    return tr


def _check_shot(F, gd, b):
    rows, tracks = _run(F, gd, b)
    # weapon phase/timer/target and the tower RNG on every tick up to the throw
    assert [r for r in rows if r[0] <= b] == _real_rows(F, SHOTS[b], b)
    first = {x["id"] for x in F[b - 1]["tasks"]}
    pids = [k["id"] for k in F[b]["tasks"] if k["id"] not in first]
    fired = [k for k, tr in tracks.items() if tr[0][0] == b]
    assert len(pids) == len(fired) == 1
    real = _real_track(F, b, pids[0])
    sim = {r[0]: r for r in tracks[fired[0]]}
    assert real[0][3] == sim[b][3]  # initial pierce
    for t, x, y, pierce, alive in real:
        s = sim[t]
        assert s[4] == alive, t
        if alive:
            # positions: the game computes in screen coordinates (x ~ 320): a few float32 ulps
            assert abs(s[1] - x) < 2e-4 and abs(s[2] - y) < 2e-4, (t, s, (x, y))
    return rows, real, tracks


def test_first_throw_from_idle(trace, sgd):
    """0/0: 12-tick wind-up (FireDelay 0.2) from idle, launch point = sprite FirePosition rotated by the tower angle
    (16.66, -1.81 from the centre here), the two-curve flight (22 moves, a held tick, 24 moves, a held tick, dies),
    pierce 3, one hit at +17, one tower-RNG draw per throw."""
    rows, real, _ = _check_shot(trace, sgd, 2550)
    assert len(real) == 50 and real[17][3] == 2


def test_throw_on_the_tick_after_0_3(trace, sgd):
    """0/3 bought mid-cooldown (2975): CooldownTime 0.3186 / FireDelay 0 take effect at once."""
    _check_shot(trace, sgd, 2976)


def test_2_4_pierce_12(trace, sgd):
    """2/4 bought at 3036: the next throw carries pierce 12."""
    _, real, _ = _check_shot(trace, sgd, 3037)
    assert real[0][3] == 12


def test_turbo_charge_cadence(trace, sgd):
    """Turbo Charge (cooldown and fire delay x0.2 for 8 s): a throw every 4 ticks; the first four match the trace."""
    rows, _, tracks = _check_shot(trace, sgd, 4667)
    fire_ticks = sorted(tr[0][0] for tr in tracks.values())
    seen = {k["id"] for k in trace[SHOTS[4667]]["tasks"]}
    real_ticks = []
    for t in range(SHOTS[4667] + 1, 4667 + 51):
        new = {k["id"] for k in trace[t]["tasks"]} - seen
        seen |= new
        real_ticks += [t] * len(new)
    assert fire_ticks == real_ticks
    assert fire_ticks[:5] == [4663, 4667, 4671, 4675, 4679]  # Turbo Charge fired at 4663: one throw at once


def test_throw_after_target_popped_on_the_fire_tick(trace, sgd):
    """The wind-up target is popped (another tower) on the fire tick: the game still throws, target 0, along the
    last aim; the sim matches the path."""
    rows, _, _ = _check_shot(trace, sgd, 6858)
    assert [r[3] for r in rows if r[0] in (6857, 6858)] == [7126, 0]
