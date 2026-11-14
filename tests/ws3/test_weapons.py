"""WS3 weapon state machine (ES §6.1): exact tick timing, idle/wind-up, round-gated weapons, sequences."""

from __future__ import annotations

import math

import pytest

import ws3_fakes as F
from bloonsim.constants import DT
from bloonsim.engine import towers as T
from bloonsim.engine import weapons as W
from bloonsim.engine.towers import WeaponPhase

DART = {"TargetRange": 100.0, "CooldownTime": 0.75, "FireDelayTime": 0.2,
        "Tasks": [{"Type": "Projectile", "NumPersists": 1, "CollisionType": "Once", "Radius": 1,
                   "Movement": {"Type": "Forward", "Speed": 805.0, "CutOffDistance": 161},
                   "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}]}


def _root_damage_weapon(cd: float, fd: float) -> dict:
    return {"TargetRange": 100000.0, "CooldownTime": cd, "FireDelayTime": fd,
            "Tasks": [{"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]}


def _fire_ticks(sim: F.Sim, n_ticks: int) -> list[int]:
    fired: list[int] = []
    orig = W.fire

    def spy(*a, **k):  # noqa: ANN002, ANN003
        # [tv-bucc] count shots, not Fire calls: Fire refuses a MaxShots-capped weapon (CWeapon::Fire 0x10036dbbc)
        ws = a[4]
        n0 = ws.shots_this_round
        out = orig(*a, **k)
        if ws.shots_this_round != n0:
            fired.append(sim.ms.tick)
        return out

    W.fire = spy
    try:
        sim.step(n_ticks)
    finally:
        W.fire = orig
    return fired


def _place(sim: F.Sim, name: str, x: float = 100.0, y: float = 100.0) -> T.TowerState:
    return T.create_tower(sim.side, sim.gd, sim.ctx(), name, x, y, owner=0, price_paid=200.0)


@pytest.mark.parametrize("cd,fd,expected", [(0.75, 0.2, (46, 12)), (1.618, 0.2, (98, 12)), (0.8, 0.2, (49, 12)),
                                            (1.66, 0.0, (100, 1))])
def test_interval_ticks_float32(cd, fd, expected):
    assert W.interval_ticks(cd, fd, DT) == expected


def test_interval_sum_acceptance():
    assert sum(W.interval_ticks(0.75, 0.2, DT)) == 58  # Dart 0/0
    assert sum(W.interval_ticks(1.618, 0.2, DT)) == 110  # Sniper 0/0
    assert sum(W.interval_ticks(0.8, 0.2, DT)) == 61  # Glue Gunner 0/0


@pytest.mark.parametrize("cd,fd,interval", [(0.75, 0.2, 58), (1.618, 0.2, 110), (0.8, 0.2, 61)])
def test_simulated_attack_interval(fgd, cd, fd, interval):
    F.simple_tower(fgd, "T", _root_damage_weapon(cd, fd))
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    _place(sim, "T")
    fired = _fire_ticks(sim, interval * 4 + 20)
    gaps = {b - a for a, b in zip(fired, fired[1:])}
    assert gaps == {interval}


def test_dart_first_shot_12_ticks_after_target_acquired(fgd):
    F.simple_tower(fgd, "DartMonkey", DART)
    sim = F.Sim(fgd)
    _place(sim, "DartMonkey")
    sim.step(30)  # idle, no target: never fires
    assert sim.projectiles() == []
    tw = next(iter(sim.side.towers.values()))
    assert tw.weapons[0].phase == WeaponPhase.IDLE
    F.add_bloon(sim.side, fgd, "Ceramic", 150.0, 100.0, health=1e9, ms=sim.ms)
    acquire_tick = sim.ms.tick + 1  # the bloon is in the grid from the next tick's BLOONS phase
    fired = _fire_ticks(sim, 80)
    assert fired[0] == acquire_tick + 12
    assert fired[1] - fired[0] == 58


def test_no_banked_shot_cooldown_then_idle(fgd):
    """A cooldown that ends with no target goes IDLE; a later target waits a full wind-up (no banked shot)."""
    F.simple_tower(fgd, "DartMonkey", DART)
    sim = F.Sim(fgd)
    tw = _place(sim, "DartMonkey")
    bid = F.add_bloon(sim.side, fgd, "Ceramic", 150.0, 100.0, health=1e9, ms=sim.ms)
    fired = _fire_ticks(sim, 13)
    assert len(fired) == 1
    row = sim.side.bloons.id.tolist().index(bid)
    sim.side.bloons.alive[row] = False  # target gone
    sim.step(100)
    assert tw.weapons[0].phase == WeaponPhase.IDLE
    F.add_bloon(sim.side, fgd, "Ceramic", 150.0, 100.0, health=1e9, ms=sim.ms)
    t0 = sim.ms.tick + 1
    fired = _fire_ticks(sim, 20)
    assert fired == [t0 + 12]


def test_manual_and_starts_on_cooldown_frozen_between_rounds(fgd):
    F.simple_tower(fgd, "T", _root_damage_weapon(1.0, 0.0), extra_weapons=[
        {**_root_damage_weapon(5.0, 0.0), "ManuallyFired": True, "StartsOnCooldown": True},
        {**_root_damage_weapon(5.0, 0.0), "StartsOnCooldown": True}])
    sim = F.Sim(fgd)
    tw = _place(sim, "T")
    assert tw.weapons[1].phase == WeaponPhase.COOLDOWN and tw.weapons[2].phase == WeaponPhase.COOLDOWN
    sim.side.round.active = False
    sim.step(30)
    assert tw.weapons[1].timer == 0.0 and tw.weapons[2].timer == 0.0
    sim.side.round.active = True
    sim.step(30)
    assert tw.weapons[1].timer > 0.4 and tw.weapons[2].timer > 0.4


def test_manually_fired_never_autofires_and_goes_idle(fgd):
    F.simple_tower(fgd, "T", {**_root_damage_weapon(0.1, 0.0), "ManuallyFired": True})
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    tw = _place(sim, "T")
    assert _fire_ticks(sim, 30) == []
    W.trigger(sim.side, fgd, sim.ctx(), tw, tw.weapons[0], fgd.resolved("T").weapons[0])
    assert tw.weapons[0].phase == WeaponPhase.COOLDOWN
    sim.step(10)
    assert tw.weapons[0].phase == WeaponPhase.IDLE


def test_requires_target_false_fires_without_bloons(fgd):
    F.simple_tower(fgd, "T", {**_root_damage_weapon(1.0, 0.0), "RequiresTargetToFire": False})
    sim = F.Sim(fgd)
    _place(sim, "T")
    assert len(_fire_ticks(sim, 200)) >= 3


def test_can_fire_with_no_targets_only_while_round_active(fgd):
    F.simple_tower(fgd, "T", {**_root_damage_weapon(1.0, 0.0), "CanFireWithNoTargetsAndRoundInProgress": True})
    sim = F.Sim(fgd)
    _place(sim, "T")
    sim.side.round.active = False
    assert _fire_ticks(sim, 120) == []
    sim.side.round.active = True
    assert len(_fire_ticks(sim, 120)) >= 1


def test_manual_passive_fires_on_empty_field_while_round_active(fgd):
    """[fix-manual] A ManualPassive tower (Dartling-like weapon: CooldownTime 0.2, FireDelayTime 0,
    CanFireWithNoTargetsAndRoundInProgress) keeps its 13-tick cycle with no bloon on the field while the round flag is
    set (CWeapon::BeginFiring 0x10036d2ac-0x10036d2de; no target-mode branch in CWeapon::Process / ProcessWeapon), and
    goes IDLE at the next cooldown end once the flag is clear (the park trace 5296-5340 pattern)."""
    w = {**DART, "CooldownTime": 0.2, "FireDelayTime": 0.0, "CanFireWithNoTargetsAndRoundInProgress": True}
    F.simple_tower(fgd, "Dartling", w, mode="ManualPassive")
    sim = F.Sim(fgd, F.make_state(hand_aim="off"))  # [dec-aim] the real game's un-aimed tower, no auto-aim stand-in
    tw = _place(sim, "Dartling")
    assert tw.targeting == "ManualPassive" and tw.aim_point == (101.0, 100.0)  # placement default aim pos + (1, 0)
    ws = tw.weapons[0]
    seq = []
    for _ in range(2 + 13 * 3):
        sim.step()
        assert ws.target is None
        seq.append((int(ws.phase), round(float(ws.timer), 4), ws.shots_this_round))
    # IDLE -> BeginFiring (no target, round active) -> WINDUP; the 0-length wind-up fires on the next tick
    assert seq[:2] == [(0, 0.0, 0), (1, 0.0, 1)]
    cycle = [(1, round(k * float(DT), 4)) for k in range(12)] + [(0, 0.0)]
    for n in range(3):  # cooldown 12 ticks (timer 0 .. 11 dt), wind-up 1 tick, then the next shot
        got = seq[1 + 13 * n:1 + 13 * (n + 1)]
        assert [(s, t) for s, t, _ in got] == cycle and {k for _, _, k in got} == {n + 1}
    assert seq[1 + 13 * 3] == (1, 0.0, 4)
    # every shot flies towards the manual aim point (+x from the tower)
    assert sim.projectiles() and all(abs(p.heading - math.pi / 2) < 1e-6 for p in sim.projectiles())
    # round flag cleared (outside Sandbox): the cooldown runs out and the weapon goes IDLE, no more shots
    sim.side.round.active = False
    sim.step(13)
    assert int(ws.phase) == int(WeaponPhase.IDLE) and ws.timer == 0.0 and ws.shots_this_round == 4
    sim.step(40)
    assert int(ws.phase) == int(WeaponPhase.IDLE) and ws.shots_this_round == 4


def test_fires_weapons_in_sequence(fgd):
    """Ninja-like [0,0,0,1]: slot 1 fires every 4th shot; non-sequenced slot 2 never fires (ES §6.1)."""
    w = _root_damage_weapon(0.5, 0.0)
    F.simple_tower(fgd, "N", w, extra_weapons=[w, w],
                   fields={"FiresWeaponsInSequence": True, "FiringSequence": [[0, 0, 0, 1]]})
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    _place(sim, "N")
    slots: list[int] = []
    orig = W.fire

    def spy(side, gd, ctx, tower, ws, spec):  # noqa: ANN001
        slots.append(ws.slot)
        return orig(side, gd, ctx, tower, ws, spec)

    W.fire = spy
    try:
        sim.step(31 * 9)
    finally:
        W.fire = orig
    assert 2 not in slots
    assert slots[:8] == [0, 0, 0, 1, 0, 0, 0, 1]


def test_farm_round_start_spreads_cooldown_and_max_shots(fgd):
    farm = {"TargetRange": 120, "CooldownTime": 1.0, "FireDelayTime": 0.0, "RequiresTargetToFire": False,
            "AllowFiringOnlyOnRoundStart": True, "MaxShots": 2,
            "Tasks": [{"Type": "Effect"}]}
    F.simple_tower(fgd, "Farm", farm)
    sim = F.Sim(fgd)
    sim.side.round.active = False
    tw = _place(sim, "Farm")
    sim.side.round.active = True
    sim.side.round.spawn_window = 10.0
    W.on_round_start(sim.ms, fgd, sim.ctx())
    assert tw.weapons[0].cooldown_override == pytest.approx(5.0)
    assert tw.weapons[0].phase == WeaponPhase.COOLDOWN
    fired = _fire_ticks(sim, 1500)
    assert len(fired) == 2
    cd_ticks, fd_ticks = W.interval_ticks(5.0, 0.0, DT)
    start = sim.ms.tick - 1500
    assert fired[0] == start + cd_ticks + fd_ticks
    assert fired[1] - fired[0] == cd_ticks + fd_ticks


def test_farm_placed_mid_round_starts_from_placement(fgd):
    farm = {"TargetRange": 120, "CooldownTime": 1.0, "FireDelayTime": 0.0, "RequiresTargetToFire": False,
            "AllowFiringOnlyOnRoundStart": True, "MaxShots": 2, "Tasks": [{"Type": "Effect"}]}
    F.simple_tower(fgd, "Farm", farm)
    sim = F.Sim(fgd)
    sim.side.round.spawn_window = 4.0
    tw = _place(sim, "Farm")
    assert tw.weapons[0].phase == WeaponPhase.COOLDOWN
    assert tw.weapons[0].cooldown_override == pytest.approx(2.0)


def test_fires_on_round_end_only_from_hook(fgd):
    """[RE-ECO] FiresOnRoundEnd weapons fire from the ROUND START hook (CWeapon::HandleEvent(CRoundStartedEvent)
    0x10036ca53; the round-end handler is empty): was ``W.on_round_end``."""
    bank = {"TargetRange": 120, "CooldownTime": 1.0, "FireDelayTime": 0.0, "RequiresTargetToFire": False,
            "FiresOnRoundEnd": True, "Tasks": [{"Type": "Effect"}]}
    F.simple_tower(fgd, "Bank", bank)
    sim = F.Sim(fgd)
    _place(sim, "Bank")
    assert _fire_ticks(sim, 200) == []
    fired = []
    orig = W.fire
    W.fire = lambda *a, **k: (fired.append(1), orig(*a, **k))
    try:
        W.on_round_start(sim.ms, fgd, sim.ctx())
    finally:
        W.fire = orig
    assert fired == [1]


def test_disabled_slot_does_not_process(fgd):
    w = _root_damage_weapon(0.2, 0.0)
    F.simple_tower(fgd, "T", w, extra_weapons=[w], active=(True, False))
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    tw = _place(sim, "T")
    slots = []
    orig = W.fire
    W.fire = lambda side, gd, ctx, tower, ws, spec: (slots.append(ws.slot), orig(side, gd, ctx, tower, ws, spec))
    try:
        sim.step(100)
    finally:
        W.fire = orig
    assert set(slots) == {0}
    # [tv2-engineer] CWeapon::Process @0x10036cfd8: a disabled slot still targets (only BeginFiring is refused)
    assert tw.weapons[1].target is not None and tw.weapons[1].phase == W.WeaponPhase.IDLE


def test_disabled_on_target_mode_blocks_begin_firing(fgd):
    F.simple_tower(fgd, "Sub", {**_root_damage_weapon(0.2, 0.0), "DisabledOnTargetModes": ["Submerged"]})
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    tw = _place(sim, "Sub")
    tw.targeting = "Submerged"
    assert _fire_ticks(sim, 60) == []
    tw.targeting = "First"
    assert len(_fire_ticks(sim, 60)) >= 1


def test_stunned_tower_freezes_timers(fgd):
    F.simple_tower(fgd, "T", _root_damage_weapon(1.0, 0.0))
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    tw = _place(sim, "T")
    sim.step(10)
    before = (tw.weapons[0].phase, tw.weapons[0].timer)
    tw.enabled = False
    sim.step(50)
    assert (tw.weapons[0].phase, tw.weapons[0].timer) == before


def test_ammo_gated_weapon(fgd):
    F.simple_tower(fgd, "T", {**_root_damage_weapon(0.1, 0.0), "TotalAmmo": 3, "RemainingAmmo": 3,
                              "ReloadOnRoundStart": True})
    sim = F.Sim(fgd)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    tw = _place(sim, "T")
    assert len(_fire_ticks(sim, 200)) == 3
    assert tw.weapons[0].ammo == 0
    W.on_round_start(sim.ms, fgd, sim.ctx())
    assert tw.weapons[0].ammo == 3
