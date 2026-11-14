"""Statuses really change bloon movement (real 6.24 data, scenario matches).  [CHECK]

Each test measures the path distance a bloon covers tick by tick and compares it with a float32 oracle built from
the data and docs/simulator/engine_semantics.md:
* §3.1: ``s = GetBloonSpeed`` then ``s = s * scale`` per status (ascending bit); expired statuses are removed after
  contributing to the tick; no movement while a stop status (Ice, Stun) is present; ``distance += late * s * dt``.
* §3.5: the regrow timer runs at half rate while glued.  §5.7: Freeze ORs Piercing into the immunity mask;
  StrongGlue on MOAB-class: duration x0.5, speed scale x knob.  §9.3: Bloon Boost speed status on sent bloons
  spawning in the window; children get the full original duration back (``bloon_boost_child_copy``).
* §5.8: a bloon held by the Bloonchipper (locked, then shredded) does not move along the path.
"""

from __future__ import annotations

import pytest
from conformance import _oracle as O
from conformance._support import (bloon_ids, find_tasks, point_at, route_def, row_of, run, scenario_match, step_ctx,
                                   submit_and_step)

from bloonsim.constants import DT, REGROW_INTERVAL_S, STATUS_FLAGS
from bloonsim.engine import status as S
from bloonsim.f32 import f32
from bloonsim.match.scenario import BloonSpec, TowerSpec
from bloonsim.unknowns import UnknownsConfig

ROUND = 20
START = 30.0  # path distance of the test bloon on park/left route 0


# ---------------------------------------------------------------------------------------------------------------
# oracle and helpers
# ---------------------------------------------------------------------------------------------------------------


def base_speed(gd, name: str, r: int = ROUND) -> float:
    b, rules = gd.bloons[name], gd.rules
    return O.bloon_speed(b.base_speed, b.speed_multiplier, rules.speed_modifier, r,
                         rules.difficulty_bloon_speed_round, rules.difficulty_bloon_speed_increase_per_round)


def step_len(base: float, *scales: float) -> float:
    """One tick of movement (ES §3.1): the status chain in float32, late ramp 1 (round <= 102), ``s * dt``."""
    s = f32(base)
    for k in scales:
        s = f32(s * f32(k))
    return f32(s * DT)


def timer_ticks(duration: float) -> int:
    """Ticks a status with ``duration`` contributes: ``remaining -= dt`` each tick, expired at ``<= 0`` (that tick
    still counts)."""
    r, n = f32(duration), 0
    while True:
        r, n = f32(r - DT), n + 1
        if r <= 0.0:
            return n


def expected_track(d0: float, steps: list[float]) -> list[float]:
    out, d = [], f32(d0)
    for s in steps:
        d = f32(d + s)
        out.append(d)
    return out


def status_task(gd, tower: str, seq: tuple[int, ...], status: str):
    rt = gd.resolved(tower, seq)
    for w in rt.weapons:
        if w is None:
            continue
        for t in find_tasks(getattr(w, "tasks", ()) or (), "StatusEffect"):
            if t.params.get("Status") == status:
                return t
    raise AssertionError(f"no {status} task on {tower} {seq}")


def one_bloon(gd, name: str, distance: float = START, unknowns: UnknownsConfig | None = None, **kw):
    m = scenario_match(gd, round=ROUND, bloons=((BloonSpec(name, 0, distance, **kw),), ()), unknowns=unknowns)
    side = m.state.sides[0]
    (bid,) = bloon_ids(side)
    return m, side, bid


def apply(m, side, bid, task) -> bool:
    return S.apply_status(side, m.gd, step_ctx(m, 0), side.bloons.row_of(bid), task, source_tower=None,
                          source_player=1)


def dist(side, bid) -> float:
    return float(side.bloons.distance[side.bloons.row_of(bid)])


def track(m, side, bid, n: int) -> list[float]:
    out = []
    for _ in range(n):
        m.step()
        out.append(dist(side, bid))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Glue (GlueGunner 0/0: SpeedScale 0.5, Duration 11.428)
# ---------------------------------------------------------------------------------------------------------------


def test_glue_halves_speed_for_its_duration(gd):
    task = status_task(gd, "GlueGunner", (), "Glue")
    scale, dur = float(task.params["SpeedScale"]), float(task.params["Duration"])
    m, side, bid = one_bloon(gd, "Red")
    assert apply(m, side, bid, task)
    n_glued = timer_ticks(dur)
    base = base_speed(gd, "Red")
    steps = [step_len(base, scale)] * n_glued + [step_len(base)] * 30
    got = track(m, side, bid, len(steps))
    assert got == expected_track(START, steps)
    # BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3): Red round 20 is 47.25, not 73.5
    assert n_glued == 686 and base == pytest.approx(73.5 * 9 / 14) and step_len(base, scale) == f32(f32(base * 0.5) * DT)


def test_glue_halves_the_regrow_timer(gd):
    """A regrowing Green (spawned Yellow): its timer advances by f32(0.5 * dt) per tick while glued."""
    task = status_task(gd, "GlueGunner", (), "Glue")
    timers = {}
    for glued in (False, True):
        m, side, bid = one_bloon(gd, "Yellow", regrow=True)
        b = side.bloons
        b.type_idx[b.row_of(bid)] = gd.bloon_order.index("Green")  # one layer below its spawned type
        if glued:
            assert apply(m, side, bid, task)
        run(m, 120)
        timers[glued] = float(b.regrow_timer[b.row_of(bid)])
    inc = {False: f32(DT), True: f32(f32(0.5) * DT)}
    for glued, value in timers.items():
        t = 0.0
        for _ in range(120):
            t = f32(t + inc[glued])
        assert value == t, (glued, value, t)
    assert timers[True] == pytest.approx(timers[False] / 2, rel=1e-5)
    assert timers[False] < REGROW_INTERVAL_S  # (no regrow happened inside the window)


def test_glue_gunner_projectile_glues_and_slows(gd):
    """End to end: a real GlueGunner shot applies the data's Glue; from the next tick the bloon moves at half speed."""
    m, side, bid, _t = _tower_vs_bloon(gd, "GlueGunner", "Red")
    glue = STATUS_FLAGS["Glue"]
    for _ in range(300):
        m.step()
        if glue in side.bloons.statuses.get(bid, {}):
            break
    st = side.bloons.statuses[bid][glue]
    assert st.speed_scale == f32(0.5)
    d0 = dist(side, bid)
    got = track(m, side, bid, 30)
    assert got == expected_track(d0, [step_len(base_speed(gd, "Red"), 0.5)] * 30)


def _tower_vs_bloon(gd, tower, bloon, seq=(), d=300.0, dx=20.0):
    x, y = point_at(route_def(gd, "park", "left", 0).points, d)
    m = scenario_match(gd, round=ROUND, towers=((TowerSpec(tower, x + dx, y, upgrade_seq=tuple(seq)),), ()),
                       bloons=((BloonSpec(bloon, 0, d - 60.0),), ()))
    side = m.state.sides[0]
    (bid,) = bloon_ids(side)
    t = next(t for t in side.towers.values() if t.type_name == tower)
    return m, side, bid, t


# ---------------------------------------------------------------------------------------------------------------
# Ice / freeze (IceTower 0/0: Duration 1.43)
# ---------------------------------------------------------------------------------------------------------------


def test_freeze_stops_the_bloon_then_it_moves_on(gd):
    task = status_task(gd, "IceTower", (), "Ice")
    m, side, bid = one_bloon(gd, "Red", unknowns=UnknownsConfig(diminishing_returns="ignore"))
    assert apply(m, side, bid, task)
    n = timer_ticks(float(task.params["Duration"]))
    base = base_speed(gd, "Red")
    # frozen for n-1 ticks: in the n-th the expired Ice is removed before the stop check and the bloon moves
    steps = [0.0] * (n - 1) + [step_len(base)] * 20
    assert track(m, side, bid, len(steps)) == expected_track(START, steps)
    assert n == 86


def test_freeze_immunity_sharp_bounces_explosive_hits(gd):
    from bloonsim.engine.damage import apply_damage

    task = status_task(gd, "IceTower", (), "Ice")
    m, side, bid = one_bloon(gd, "Pink", unknowns=UnknownsConfig(diminishing_returns="ignore"))
    assert apply(m, side, bid, task)
    ctx, b = step_ctx(m, 0), side.bloons
    h0 = float(b.health[b.row_of(bid)])
    hit = apply_damage(side, gd, ctx, b.row_of(bid), 1, "Piercing")
    assert not hit.damaged and hit.bounce and float(b.health[b.row_of(bid)]) == h0
    hit = apply_damage(side, gd, ctx, b.row_of(bid), 1, "Explosive")
    assert hit.damaged and float(b.health[b.row_of(bid)]) == h0 - 1


def test_white_ignores_freeze_and_keeps_moving(gd):
    task = status_task(gd, "IceTower", (), "Ice")
    m, side, bid = one_bloon(gd, "White", unknowns=UnknownsConfig(diminishing_returns="ignore"))
    assert not apply(m, side, bid, task)
    steps = [step_len(base_speed(gd, "White"))] * 10
    assert track(m, side, bid, 10) == expected_track(START, steps)


# ---------------------------------------------------------------------------------------------------------------
# Stun (MortarTower 0/0: Duration 1)
# ---------------------------------------------------------------------------------------------------------------


def test_stun_stops_the_bloon_for_its_duration(gd):
    task = status_task(gd, "MortarTower", (), "Stun")
    m, side, bid = one_bloon(gd, "Red")
    assert apply(m, side, bid, task)
    n = timer_ticks(float(task.params["Duration"]))
    # [merge] unlike Ice, the Stun stops the bloon on its expiry tick too: CBloon::Process @0x100173012 flags type 0x40
    # (0x1001730b3) before testing the expired flag +0x58 (0x1001730c4) and skips UpdateMotion on it (0x10017319d)
    steps = [0.0] * n + [step_len(base_speed(gd, "Red"))] * 20
    assert track(m, side, bid, len(steps)) == expected_track(START, steps)
    assert n == 61  # float32 1.0 - 60 * dt is still > 0: 61 stopped ticks (60 + the expiry tick)


# ---------------------------------------------------------------------------------------------------------------
# StrongGlue on MOAB-class (GlueGunner 3/0: StrongGlueTop, SpeedScale 0.5, Duration 11.428)
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("knob", [None, {"MOAB": 1.33}, {"MOAB": 1.2}])
def test_strong_glue_on_moab(gd, knob):
    task = status_task(gd, "GlueGunner", (0, 0, 0), "StrongGlueTop")
    m, side, bid = one_bloon(gd, "MOAB", unknowns=UnknownsConfig(strong_glue_moab_speed_mult=knob))
    assert apply(m, side, bid, task)
    scale = f32(float(task.params["SpeedScale"]))
    # [merge] None = the WS9-confirmed rule: StrongGlueTop x1.33 on MOAB-class (CApplyStatusEffectTask::Apply
    # 0x10039672c, constant @0x100b1e2a4); a dict overrides it
    from bloonsim.engine.status import _STRONG_GLUE_MOAB_SPEED

    scale = f32(scale * (knob["MOAB"] if knob is not None else _STRONG_GLUE_MOAB_SPEED["StrongGlueTop"]))
    dur = f32(f32(float(task.params["Duration"])) * 0.5)
    n = timer_ticks(dur)
    base = base_speed(gd, "MOAB")
    steps = [step_len(base, scale)] * n + [step_len(base)] * 20
    assert track(m, side, bid, len(steps)) == expected_track(START, steps)
    assert n == 343


def test_plain_glue_does_not_touch_a_moab(gd):
    m, side, bid = one_bloon(gd, "MOAB")
    assert not apply(m, side, bid, status_task(gd, "GlueGunner", (), "Glue"))
    assert track(m, side, bid, 5) == expected_track(START, [step_len(base_speed(gd, "MOAB"))] * 5)


# ---------------------------------------------------------------------------------------------------------------
# Bloon Boost (BloonPower_Boost: x1.2 on sent bloons spawning in the 12 s window)
# ---------------------------------------------------------------------------------------------------------------

BB = "BloonPower_Boost"
READY = ({"TowerPower_Boost": 30.0, BB: 30.0}, {"TowerPower_Boost": 30.0, BB: 30.0})
BOOST = STATUS_FLAGS["BloonSpeedBoost"]


def _boosted_send(gd, mode: str, send: str = "BlueGroup1", wait: int = 540, **knobs):
    """Player 0 casts Bloon Boost; ``wait`` ticks into the window player 0's ``send`` arrives on side 1. Returns the
    match, side 1 and the first sent bloon (the tick after it spawned)."""
    from bloonsim.engine.spawning import enqueue_sent_wave
    from bloonsim.match.actions import ActivatePower

    m = scenario_match(gd, round=ROUND, power_elapsed=READY,
                       unknowns=UnknownsConfig(bloon_boost_child_copy=mode, **knobs))
    recv = m.state.sides[1]
    assert submit_and_step(m, 0, ActivatePower(BB)).accepted
    run(m, 1)
    assert recv.spawn_modifiers
    run(m, wait)
    assert enqueue_sent_wave(recv, gd, step_ctx(m, 1), send, camo=False, regrow=False, sender=0)
    for _ in range(720):
        m.step()
        ids = [i for i in bloon_ids(recv) if bool(recv.bloons.sent[row_of(recv, i)])]
        if ids:
            return m, recv, ids[0]
    raise AssertionError("send never spawned")


def test_bloon_boost_speeds_up_a_sent_bloon_for_the_window_remainder(gd):
    m, side, bid = _boosted_send(gd, "full_duration")
    st = side.bloons.statuses[bid][BOOST]
    assert st.speed_scale == f32(1.2)
    n = timer_ticks(st.remaining)
    assert 60 < n < 240  # the window's last ~3 s (12 s - 9 s waited - send delay)
    base = base_speed(gd, "Blue")
    steps = [step_len(base, 1.2)] * n + [step_len(base)] * 20
    d0 = dist(side, bid)
    assert track(m, side, bid, len(steps)) == expected_track(d0, steps)


@pytest.mark.parametrize("send,bloon", [("BlueGroup1", "Blue"), ("PinkGroup1", "Pink")])
def test_boost_and_glue_chain_in_float32(gd, send, bloon):
    """Two speed statuses: ``s = f32(f32(base * 0.5) * 1.2)`` (ascending bit: Glue 0x2, then BloonSpeedBoost)."""
    m, side, bid = _boosted_send(gd, "full_duration", send=send)
    assert apply(m, side, bid, status_task(gd, "GlueGunner", (), "Glue"))
    n = timer_ticks(side.bloons.statuses[bid][BOOST].remaining)
    base = base_speed(gd, bloon)
    steps = [step_len(base, 0.5, 1.2)] * n + [step_len(base, 0.5)] * 20
    d0 = dist(side, bid)
    assert track(m, side, bid, len(steps)) == expected_track(d0, steps)


def test_boost_and_strong_glue_on_a_sent_moab_chain_in_float32(gd):
    """Non-exact scales: ``s = f32(f32(base * 1.2) * f32(0.5 * 1.2))`` (BloonSpeedBoost bit < StrongGlueTop bit);
    ``base * f32(1.2 * 0.6)`` differs in the last bits (52.920006 vs 52.920002 per second for a MOAB)."""
    m, side, bid = _boosted_send(gd, "full_duration", send="MOABSpaced1", wait=0,
                                 strong_glue_moab_speed_mult={"MOAB": 1.2})
    assert apply(m, side, bid, status_task(gd, "GlueGunner", (0, 0, 0), "StrongGlueTop"))
    glue = side.bloons.statuses[bid][STATUS_FLAGS["StrongGlueTop"]].speed_scale
    assert glue == f32(f32(0.5) * 1.2)
    n = timer_ticks(side.bloons.statuses[bid][BOOST].remaining)
    base = base_speed(gd, "MOAB")
    steps = [step_len(base, 1.2, glue)] * n + [step_len(base, glue)] * 20
    d0 = dist(side, bid)
    assert track(m, side, bid, len(steps)) == expected_track(d0, steps)


@pytest.mark.parametrize("mode", ["full_duration", "remaining"])
def test_bloon_boost_child_copy(gd, mode):
    """Pop a boosted Blue: its Red child keeps x1.2, for the full original duration (GetCopy) or the parent's
    remaining time, per ``bloon_boost_child_copy``."""
    from bloonsim.engine.bloons import mark_damage

    m, side, bid = _boosted_send(gd, mode)
    st = side.bloons.statuses[bid][BOOST]
    original = f32(st.remaining)  # remaining at spawn (spawning runs after BLOONS: not ticked yet)
    assert dist(side, bid) == 0.0
    run(m, 30)
    before = set(bloon_ids(side))
    mark_damage(side, row_of(side, bid), 0.0)
    m.step()  # parent ticks its statuses, then pops
    left = f32(st.remaining)  # the parent's remaining after its last tick
    (kid,) = [i for i in bloon_ids(side) if i not in before]
    kst = side.bloons.statuses[kid][BOOST]
    want = original if mode == "full_duration" else left
    assert kst.remaining == want and kst.speed_scale == f32(1.2)
    n = timer_ticks(want)
    base = base_speed(gd, "Red")
    d0 = dist(side, kid)
    steps = [step_len(base, 1.2)] * n + [step_len(base)] * 20
    assert track(m, side, kid, len(steps)) == expected_track(d0, steps)


# ---------------------------------------------------------------------------------------------------------------
# Bloonchipper: a held bloon does not move along the path
# ---------------------------------------------------------------------------------------------------------------


def test_bloonchipper_held_bloon_does_not_move(gd):
    m, side, bid, _chip = _tower_vs_bloon(gd, "Bloonchipper", "Pink", d=300.0)
    held = S.BF_LOCKED | S.BF_NOMOVE
    for _ in range(300):
        m.step()
        if S.bloon_flags(side, bid) & S.BF_LOCKED:
            break
    assert S.bloon_flags(side, bid) & S.BF_LOCKED
    d_held = dist(side, bid)
    n_held = 0
    before = set(bloon_ids(side))
    while bid in set(bloon_ids(side)) and S.bloon_flags(side, bid) & held:
        assert dist(side, bid) == d_held  # grabbed (locked), carried, shredded: path distance unchanged
        before = set(bloon_ids(side))
        m.step()
        n_held += 1
        assert n_held < 600
    assert n_held >= 60  # carried in, then a 1 s shred (DamageRate 1)
    # the Yellow child is spat out on a curve (non-MOAB: path distance += 0) and only then moves on
    (kid,) = [i for i in bloon_ids(side) if i not in before]
    assert dist(side, kid) == d_held
    while S.bloon_flags(side, kid) & held:
        assert dist(side, kid) == d_held
        m.step()
    assert dist(side, kid) > d_held
