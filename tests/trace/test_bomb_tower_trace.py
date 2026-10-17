"""[tv-bomb] Bomb Tower checked against a real Sandbox trace (snowy_castle, slot 1, towers 611 / 612).

Pins the fixes found while comparing the tower shot by shot:

* MultiFire children fly along ``GetVector2FromAngle(angle, 1)`` of the float32 running angle, normalised in float32
  by ``CForwardMovement::OnWeaponFired`` (cluster bombs at 45/135/315 deg reach their 62.5 cut-off one tick before
  the others);
* in a Sandbox game ManuallyFired weapons keep counting their cooldown outside rounds (``CWeapon::Process``
  @0x10036cfd8 tests CGameRules SandboxGame).

The trace tests replay one shot in isolation (tower, tiers, RNG, weapon state and bloons copied from the frame) and
are skipped when the trace is absent.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from bloonsim.f32 import f32

TRACE = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/"
             "btdb_20261017_001524_p99111_m1.btrace")
SLOT = 1


def test_game_angle_vector_is_float32_get_vector2_from_angle():
    from bloonsim.engine.projectiles import vector_from_angle

    # rad = f32(f32(deg / 180) * pi_f); (cosf, sinf)
    assert vector_from_angle(0.0) == (1.0, 0.0)
    gx, gy = vector_from_angle(225.0)
    assert (gx, gy) == (f32(-0.70710665), f32(-0.7071069))


def test_forward_cutoff_tick_depends_on_float32_direction():
    """CForwardMovement: dir normalised in float32, travelled += sqrtf(step^2): 62.5 is reached after 12 steps of
    312.5 px/s at 45 deg (|dir| rounds up) but after 13 at 0 or 225 deg."""
    from bloonsim.engine.projectiles import vector_from_angle

    dt, spd = f32(1 / 60), f32(312.5)

    def steps(deg: float) -> int:
        gx, gy = vector_from_angle(deg)
        ln = f32(math.sqrt(f32(f32(gy * gy) + f32(gx * gx))))
        dx, dy = f32(gx / ln), f32(gy / ln)
        t, n = f32(0.0), 0
        while t < f32(62.5):
            sx, sy = f32(f32(spd * dx) * dt), f32(f32(spd * dy) * dt)
            t = f32(t + f32(math.sqrt(f32(f32(sx * sx) + f32(sy * sy)))))
            n += 1
        return n

    assert [steps(d) for d in (0, 45, 90, 135, 180, 225, 270, 315)] == [13, 12, 13, 12, 13, 13, 13, 12]


def _sandbox_bomb_04(sandbox: bool):
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    mode = "Sandbox" if sandbox else "Assault"
    gd = load_game_data(None, mode, "FreePowerups_BoostsOnly")
    cfg = MatchConfig(map_name="snowy_castle", loadouts=(Loadout(("BombTower",), ()), Loadout(("BombTower",), ())),
                      seed=0, mode=mode, ruleset="FreePowerups_BoostsOnly", sandbox=sandbox)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                  players=(PlayerSpec(1e6, 0, 100), PlayerSpec(1e6, 0, 100, towers=(
                      TowerSpec("BombTower", 123.18, 145.78, (1, 1, 1, 1)),))),
                  natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    return Match.from_state(ms, gd), gd


@pytest.mark.parametrize("sandbox", [True, False])
def test_manual_weapon_cooldown_runs_outside_rounds_only_in_sandbox(sandbox):
    from bloonsim.engine.towers import WeaponPhase

    m, _ = _sandbox_bomb_04(sandbox)
    tw = next(iter(m.state.sides[SLOT].towers.values()))
    ws = tw.weapons[1]  # MOAB Assassin (ManuallyFired)
    ws.phase, ws.timer = WeaponPhase.COOLDOWN, 0.0
    m.step(19)
    if sandbox:  # real trace: 0.31667 nineteen ticks after the shot
        assert ws.phase == WeaponPhase.COOLDOWN and abs(ws.timer - 0.31666672) < 1e-6
    else:
        assert ws.timer == 0.0


# ---------------------------------------------------------------------------------------------------------------
# trace replay of single shots
# ---------------------------------------------------------------------------------------------------------------
needs_trace = pytest.mark.skipif(not TRACE.exists(), reason="real trace not present")


@pytest.fixture(scope="module")
def frames():
    from bloonsim.trace.reader import Trace

    tr = Trace.open(TRACE)
    out = {}
    for fr in tr.frames(SLOT):
        if 3860 <= fr.tick <= 4000 or 4540 <= fr.tick <= 4565:
            out[fr.tick] = fr
        elif fr.tick > 4565:
            break
    return out


def _tower(fr, tid):
    return next(t for t in fr.towers if t["id"] == tid)


def _replay(frames, tid, t0, n, ability_at=None, timers=None):
    """Sim from frame ``t0`` (tower + bloons + weapon state copied); returns {frame tick: [(x, y) of the tower's live
    projectiles in game coordinates]}."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import bloons as eb
    from bloonsim.engine import weapons as W
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.towers import WeaponPhase
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.trace.view import MODE_BY_FLAG, bloon_name

    gd = load_game_data(None, "Sandbox", "FreePowerups_BoostsOnly")
    fr = frames[t0]
    tw = _tower(fr, tid)
    seq = tuple([1] * tw["ul1"] + [0] * tw["ul0"]) if tid == 612 else tuple([0] * tw["ul0"] + [1] * tw["ul1"])
    cfg = MatchConfig(map_name="snowy_castle", loadouts=(Loadout(("BombTower",), ()), Loadout(("BombTower",), ())),
                      seed=0, mode="Sandbox", ruleset="FreePowerups_BoostsOnly", sandbox=True)
    sc = Scenario(config=cfg, round=0, time_into_round=0.0,
                  players=(PlayerSpec(1e6, 0, 100), PlayerSpec(1e6, 0, 100, towers=(
                      TowerSpec("BombTower", tw["x"] - 256.0, tw["y"], seq,
                                targeting=MODE_BY_FLAG.get(tw["target_mode"]), rng_state=tw["rng"]),))),
                  natural_waves="none", trust_positions=True)
    ms = build_state(sc, gd)
    side = ms.sides[SLOT]
    ctx = StepContext(ms=ms, gd=gd, tick=0)
    ids = {}
    for b in fr.bloons:
        if b["removed"]:
            continue
        bid = eb.add_bloon(side, gd, ctx, bloon_name(b["type"]), sent=False, camo=bool(b["status_mask"] >> 11 & 1),
                           regrow=bool(b["status_mask"] >> 10 & 1))
        row = side.bloons.row_of(bid)
        side.bloons.route[row] = int(b["path_index"])
        side.bloons.distance[row] = f32(b["distance"])
        eb._update_positions(side, eb.field_routes(side, gd, ctx), np.array([row]), eb.tables(gd).can_go_underground)
        side.bloons.health[row] = f32(b["health"])
        ids[b["id"]] = bid
    st = next(iter(side.towers.values()))
    for w in tw["weapons"]:
        ws = st.weapons[w["slot"]]
        ws.phase, ws.timer, ws.target = WeaponPhase(w["state"]), f32(w["timer"]), ids.get(w["target_id"])
    W._rotate_to_face_target(side, st, st.weapons[0])
    m = Match.from_state(ms, gd)
    out = {}
    for i in range(1, n + 1):
        if ability_at == t0 + i:
            from bloonsim.match.actions import UseAbility

            m.submit(SLOT, [UseAbility(tower_id=st.id, slot=1)], at_tick=m.state.tick)
        m.step()
        out[t0 + i] = sorted((f32(k.x + 256.0), k.y) for k in side.tasks.values()
                             if getattr(k, "kind", "") == "projectile" and k.owner_tower == st.id and k.alive)
        if timers is not None:
            timers[t0 + i] = sum(1 for k in side.tasks.values()
                                 if getattr(k, "kind", "") in ("timer", "timerfire") and k.alive)
    return out


def _real(frames, tid, t):
    return sorted((k["x"], k["y"]) for k in frames[t].tasks
                  if k["owner_tower_id"] == tid and k["is_projectile"] and not k["dead"])


@needs_trace
def test_bomb_0_0_first_shot_matches_trace(frames):
    """Tower 611 placed at 3864: fires at 3875 from the sprite FirePosition, flies, explodes at 3882."""
    sim = _replay(frames, 611, 3864, 20)
    for t in range(3865, 3885):
        r = _real(frames, 611, t)
        assert len(sim[t]) == len(r), t
        for a, b in zip(sim[t], r):
            assert abs(a[0] - b[0]) < 1e-3 and abs(a[1] - b[1]) < 1e-3, (t, a, b)


@needs_trace
def test_bloon_impact_cluster_bombs_cut_off_ticks_match_trace(frames):
    """Tower 611 at 4/0 fires at 3970; the bomb bursts at 3977 into 8 cluster bombs (CollisionType None, cut-off
    62.5): three die at 3989, five at 3990 (float32 directions)."""
    sim = _replay(frames, 611, 3965, 27)
    counts = {t: (len(sim[t]), len(_real(frames, 611, t))) for t in range(3978, 3992)}
    assert counts[3988] == (8, 8)
    assert counts[3989] == (5, 5)
    assert counts[3990] == (0, 0)
    for t in range(3978, 3990):
        for a, b in zip(sim[t], _real(frames, 611, t)):
            assert abs(a[0] - b[0]) < 1e-3 and abs(a[1] - b[1]) < 1e-3, (t, a, b)


@needs_trace
def test_moab_assassin_missile_and_timer_aoe_match_trace(frames):
    """Tower 612 at 2/4: MOAB Assassin used in frame 4545 (the game applies the click after that tick's update, so
    the sim gets it at the start of 4546). The homing missile follows the trace, hits at 4552 and the 0.1 s TimerFire
    AoE goes off 7 ticks later at 4559 (CTimerFireTask counts down)."""
    timers = {}
    # ability_at 4545 (was 4546): LATE_ACTIONS phase applies UseAbility after the tick's update, as the game does
    sim = _replay(frames, 612, 4544, 16, ability_at=4545, timers=timers)
    for t in range(4546, 4552):
        r = [p for p in _real(frames, 612, t) if p[0] < 379.0 or t == 4546]
        assert any(abs(a[0] - b[0]) < 1e-3 and abs(a[1] - b[1]) < 1e-3 for a in sim[t] for b in r), t
    assert timers[4551] == 0 and timers[4552] == 1 and timers[4558] == 1 and timers[4559] == 0
