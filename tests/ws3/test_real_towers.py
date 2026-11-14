"""WS3 end to end on the real tower/weapon files (test-only loader until WS1 merges; skips without game_data).

A straight vertical track at x=120 carries a stream of bloons past one tower; every listed tower and purchase
sequence must run without crashing, and attack towers must pop bloons. Task types without an implementation
(WS4 seams) are allowed only from the expected list.
"""

from __future__ import annotations

import pytest

import ws3_fakes as F
from bloonsim.constants import DT
from bloonsim.engine import towers as T
from bloonsim.engine import weapons as W
from bloonsim.engine.towers import WeaponPhase
from bloonsim.match.events import EventKind


@pytest.fixture
def rgd(game_data_root):
    return F.RealGD(game_data_root)


def _interval(rgd, tower, seq=(), slot=0):
    w = rgd.resolved(tower, seq).weapons[slot]
    return sum(W.interval_ticks(W.base_cooldown(w), W.base_fire_delay(w), DT))


@pytest.mark.needs_game_data
@pytest.mark.conformance
def test_real_attack_intervals(rgd):
    assert _interval(rgd, "DartMonkey") == 58
    assert _interval(rgd, "SniperMonkey") == 110
    assert _interval(rgd, "GlueGunner") == 61


@pytest.mark.needs_game_data
def test_real_sniper_simulated_interval(rgd):
    sim = F.Sim(rgd)
    F.add_bloon(sim.side, rgd, "ZOMG", 200.0, 300.0, health=50000.0, ms=sim.ms)
    T.create_tower(sim.side, rgd, sim.ctx(), "SniperMonkey", 20.0, 20.0, owner=0, price_paid=350.0)
    hp = []
    for _ in range(400):
        sim.step()
        hp.append(float(sim.side.bloons.health[0]))
    hits = [i for i in range(1, len(hp)) if hp[i] < hp[i - 1]]
    assert {b - a for a, b in zip(hits, hits[1:])} == {110}
    assert hp[hits[0]] == 50000.0 - 2.0


@pytest.mark.needs_game_data
def test_real_spike_o_pult_swap(rgd):
    sim = F.Sim(rgd)
    tw = T.create_tower(sim.side, rgd, sim.ctx(), "DartMonkey", 100.0, 100.0, owner=0, price_paid=200.0)
    tw.weapons[0].phase, tw.weapons[0].timer = WeaponPhase.COOLDOWN, 0.3
    for p in (0, 0, 0):
        T.apply_upgrade(sim.side, rgd, sim.ctx(), tw, p, 0.0)
    rt = rgd.resolved("DartMonkey", (0, 0, 0))
    assert rt.weapons[0].tasks[0].params["NumPersists"] == 50
    assert tw.weapons[0].phase == WeaponPhase.IDLE and tw.weapons[0].timer == 0.0


@pytest.mark.needs_game_data
def test_real_dart_camo_upgrade(rgd):
    sim = F.Sim(rgd)
    tw = T.create_tower(sim.side, rgd, sim.ctx(), "DartMonkey", 100.0, 100.0, owner=0, price_paid=200.0)
    bid = F.add_bloon(sim.side, rgd, "Red", 100.0, 150.0, camo=True, ms=sim.ms)
    sim.step()
    assert tw.weapons[0].target is None
    T.apply_upgrade(sim.side, rgd, sim.ctx(), tw, 0, 0.0)
    T.apply_upgrade(sim.side, rgd, sim.ctx(), tw, 0, 0.0)
    sim.step()
    assert tw.weapons[0].target == bid


# Expected UNIMPLEMENTED reports: seams owned by WS4 (statuses, tower modifiers, aircraft, abilities).
WS4_OK = ("StatusEffect:", "status:", "TowerModifier", "LaunchAircraft", "CreateTower", "RestoreAmmo", "EnableWeaponSlot",
          "ChangeSubtaskEnabled", "modifiers.recombine_if_dirty", "BloonSpawnedEvent", "Collectable",
          "CollectCollectables", "IncomeChange", "live:collectable", "live:tower_modifier", "AircraftList")

CASES = [
    ("DartMonkey", (), True), ("DartMonkey", (1, 1), True), ("DartMonkey", (0, 0, 0), True),
    ("DartMonkey", (1, 1, 1), True), ("DartMonkey", (0, 0, 0, 0), True),
    ("TackTower", (), True), ("TackTower", (0, 0, 0, 0), True), ("TackTower", (1, 1, 1, 1), True),
    ("BombTower", (), True), ("BombTower", (1, 1, 1), True), ("BombTower", (0, 0, 0), True),
    ("BoomerangThrower", (), True), ("BoomerangThrower", (0, 0, 0), True), ("BoomerangThrower", (1, 1), True),
    ("SniperMonkey", (), True), ("SniperMonkey", (0, 0, 0), True),
    ("NinjaMonkey", (), True), ("NinjaMonkey", (1,), True), ("NinjaMonkey", (0, 0, 0), True),
    ("NinjaMonkey", (1, 1, 1), True),
    ("MonkeyApprentice", (), True), ("MonkeyApprentice", (0, 0), True), ("MonkeyApprentice", (0, 1), True),
    ("MonkeyApprentice", (1, 1, 1), True), ("MonkeyApprentice", (0, 0, 0, 0), True),
    ("AcePlane", (), True),
    ("Bloonchipper", (), False),
    ("SpikeFactory", (), True), ("GlueGunner", (), False), ("IceTower", (), False), ("DartlingGun", (), False),
    ("MortarTower", (), False), ("MonkeyBuccaneer", (), True), ("MonkeySub", (), True), ("SuperMonkey", (), True),
    ("MonkeyEngineer", (), True), ("CobraMonkey", (), False), ("BananaFarm", (), False), ("MonkeyVillage", (), False),
    ("HeliPilot", (), False), ("MonkeyAce", (), False),
]


def run_stream(rgd, tower, seq, n_bloons=25, ticks=900, kind="Red"):
    sim = F.Sim(rgd)
    tw = T.create_tower(sim.side, rgd, sim.ctx(), tower, 90.0, 160.0, owner=0, price_paid=0.0)
    for p in seq:
        T.apply_upgrade(sim.side, rgd, sim.ctx(), tw, p, 0.0)
    if tower == "AcePlane":
        tw.targeting = "Close"
    spawned = 0
    for t in range(ticks):
        if spawned < n_bloons and t % 12 == 0:
            bid = F.add_bloon(sim.side, rgd, kind, 120.0, 0.0, ms=sim.ms)
            sim.velocity[bid] = (0.0, 73.5)
            spawned += 1
        sim.step()
    un = sorted({e.data["what"] for e in sim.ms.events.events if e.kind is EventKind.UNIMPLEMENTED})
    return sim, un


@pytest.mark.needs_game_data
@pytest.mark.parametrize("tower,seq,attacks", CASES)
def test_real_tower_stream(rgd, tower, seq, attacks):
    sim, un = run_stream(rgd, tower, seq)
    pops = len(sim.popped_at)
    unexpected = [u for u in un if not u.startswith(WS4_OK)]
    assert not unexpected, unexpected
    if attacks:
        assert pops > 0, (tower, seq, un)
