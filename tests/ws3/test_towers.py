"""WS3 tower lifecycle: purchase-order upgrades, RNG, reseed, sell, placement, removal, robustness."""

from __future__ import annotations

import math

import pytest

import ws3_fakes as F
from bloonsim.data.towers import TaskSpec
from bloonsim.engine import placement as PL
from bloonsim.engine import tasks
from bloonsim.engine import towers as T
from bloonsim.engine.towers import WeaponPhase
from bloonsim.match.events import EventKind
from bloonsim.rng import minstd_next

DART = {"TargetRange": 100.0, "CooldownTime": 0.75, "FireDelayTime": 0.2,
        "Tasks": [{"Type": "Projectile", "NumPersists": 1, "CollisionType": "Once", "Radius": 1,
                   "Movement": {"Type": "Forward", "Speed": 805.0, "CutOffDistance": 161},
                   "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}]}
PULT = {"TargetRange": 100.0, "CooldownTime": 1.34, "FireDelayTime": 0.2,
        "Tasks": [{"Type": "Projectile", "NumPersists": 50, "CollisionType": "Once", "Radius": 5,
                   "Movement": {"Type": "Forward", "Speed": 385.0, "CutOffDistance": 440},
                   "Tasks": [{"Type": "Damage", "DamageType": "Piercing", "Amount": 1}]}]}


def dart_gd(gd: F.FakeGD) -> F.FakeGD:
    w = F.weapon_from_dict(DART)
    w125 = F.weapon_from_dict({**DART, "TargetRange": 125.0})
    w150 = F.weapon_from_dict({**DART, "TargetRange": 150.0})
    pult = F.weapon_from_dict(PULT)
    tf = {"TypeName": "DartMonkey", "CanTargetCamo": False, "TargetingMode": "First"}
    gd.add_tower({**tf, "BaseCost": 200}, {
        (): F.resolved("DartMonkey", (), [w], tower_fields=tf),
        (0,): F.resolved("DartMonkey", (0,), [w125], tower_fields=tf),
        (0, 0): F.resolved("DartMonkey", (0, 0), [w150], tower_fields={**tf, "CanTargetCamo": True}),
        (0, 0, 0): F.resolved("DartMonkey", (0, 0, 0), [pult], tower_fields={**tf, "CanTargetCamo": True},
                              swapped=(0,)),
    })
    return gd


def place(sim, name="DartMonkey", x=100.0, y=100.0, owner=0, side=None):
    side = side or sim.side
    return T.create_tower(side, sim.gd, sim.ctx(side.index), name, x, y, owner=owner, price_paid=200.0)


def test_upgrade_advances_rng_one_minstd_step(fgd):
    sim = F.Sim(dart_gd(fgd))
    tw = place(sim)
    s0 = tw.rng_state
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 90.0)
    assert tw.rng_state == minstd_next(s0)
    assert tw.upgrade_seq == (0,) and tw.total_spent == 290.0


def test_in_place_edit_keeps_timer_swap_gives_idle_weapon(fgd):
    sim = F.Sim(dart_gd(fgd))
    tw = place(sim)
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1e9, ms=sim.ms)
    sim.step(20)  # fired at tick 13, now cooling down
    ws = tw.weapons[0]
    assert ws.phase == WeaponPhase.COOLDOWN
    timer = ws.timer
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 90.0)
    assert tw.weapons[0] is ws and ws.phase == WeaponPhase.COOLDOWN and ws.timer == timer
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 160.0)
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 500.0)  # Spike-O-Pult swaps slot 0
    new = tw.weapons[0]
    assert new is not ws and new.phase == WeaponPhase.IDLE and new.timer == 0.0


def test_weapon_on_swap_keep_all_knob(fgd):
    from bloonsim.unknowns import UnknownsConfig

    sim = F.Sim(dart_gd(fgd), F.make_state(UnknownsConfig(weapon_on_swap="keep_all")))
    tw = place(sim)
    tw.weapons[0].phase, tw.weapons[0].timer = WeaponPhase.COOLDOWN, 0.5
    for _ in range(3):
        T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 0.0)
    assert tw.weapons[0].phase == WeaponPhase.COOLDOWN and tw.weapons[0].timer == 0.5


def test_upgrade_rng_copied_to_children(fgd):
    sim = F.Sim(dart_gd(fgd))
    tw = place(sim)
    child = T.create_tower(sim.side, fgd, sim.ctx(), "DartMonkey", 10.0, 10.0, owner=0, price_paid=0.0,
                           kind="aircraft", parent_id=tw.id, own_definition=True)
    sub = T.create_tower(sim.side, fgd, sim.ctx(), "DartMonkey", 20.0, 10.0, owner=0, price_paid=0.0,
                         kind="subtower", parent_id=tw.id)
    sub.rng_state = 1
    assert child.rng_state == tw.rng_state and tw.children == [child.id, sub.id]
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 0.0)
    assert child.rng_state == tw.rng_state
    # [tv2-engineer] a CreateTower sub-tower is not in the parent's +0x128 list: no copy
    assert sub.rng_state == 1


def test_new_tower_seed_from_named_stream(fgd):
    sim = F.Sim(dart_gd(fgd))
    a = place(sim)
    sim2 = F.Sim(fgd, F.make_state(seed=3))
    b = place(sim2)
    assert a.rng_state == b.rng_state and 1 <= a.rng_state <= 2**31 - 2


def test_reseed_global_order_host_first(fgd):
    sim = F.Sim(dart_gd(fgd))
    s0, s1 = sim.ms.sides
    a = place(sim, side=s0)
    b = place(sim, x=150.0, side=s0)
    c = place(sim, owner=1, side=s1)
    T.reseed_all_towers(sim.ms)
    assert [a.rng_state, b.rng_state, c.rng_state] == [16807, 282475249, 1622650073]


def test_reseed_steps_per_child(fgd):
    sim = F.Sim(dart_gd(fgd))
    a = place(sim)
    ac = T.create_tower(sim.side, fgd, sim.ctx(), "DartMonkey", 0.0, 0.0, owner=0, price_paid=0.0,
                        kind="aircraft", parent_id=a.id)
    b = place(sim, x=150.0)
    T.reseed_all_towers(sim.ms)
    assert a.rng_state == 16807 and ac.rng_state == 282475249 and b.rng_state == 1622650073


def test_reseed_host_slot_knob(fgd):
    from bloonsim.unknowns import UnknownsConfig

    sim = F.Sim(dart_gd(fgd), F.make_state(UnknownsConfig(host_slot=1)))
    a = place(sim, side=sim.ms.sides[0])
    c = place(sim, owner=1, side=sim.ms.sides[1])
    T.reseed_all_towers(sim.ms)
    assert c.rng_state == 16807 and a.rng_state == 282475249


def test_sell_value(fgd):
    sim = F.Sim(dart_gd(fgd))
    tw = place(sim)
    assert T.sell_value(tw, fgd, 1) == 160
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 90.0)
    assert T.sell_value(tw, fgd, 1) == 232


def test_remove_tower_terminates_bound_projectiles(fgd):
    dart = {**DART, "Tasks": [{**DART["Tasks"][0], "TerminateOnTowerRemoved": True}]}
    F.simple_tower(fgd, "D", dart)
    F.simple_tower(fgd, "E", DART)
    sim = F.Sim(fgd)
    d = place(sim, "D")
    e = place(sim, "E", x=110.0)
    F.add_bloon(sim.side, fgd, "ZOMG", 100.0, 190.0, health=1e9, ms=sim.ms)
    sim.step(13)
    ps = sim.projectiles()
    assert len(ps) == 2
    T.remove_tower(sim.side, sim.ctx(), d.id)
    alive = [p.owner_tower for p in ps if p.alive]
    assert alive == [e.id] and d.id not in sim.side.towers


def test_tower_events_not_emitted_by_engine(fgd):
    sim = F.Sim(dart_gd(fgd))
    tw = place(sim)
    T.apply_upgrade(sim.side, fgd, sim.ctx(), tw, 0, 90.0)
    kinds = {e.kind for e in sim.ms.events.events}
    assert EventKind.TOWER_PLACED not in kinds and EventKind.TOWER_UPGRADED not in kinds


def test_tower_lifetime(fgd):
    F.simple_tower(fgd, "Tmp", {"TargetRange": 1.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []},
                   fields={"Duration": 0.1})
    sim = F.Sim(fgd)
    tw = place(sim, "Tmp")
    sim.step(5)
    assert tw.id in sim.side.towers
    sim.step(5)
    assert tw.id not in sim.side.towers


def test_round_lifetime_counts_only_in_round(fgd):
    F.simple_tower(fgd, "S", {"TargetRange": 1.0, "CooldownTime": 1.0, "FireDelayTime": 0.0, "Tasks": []})
    sim = F.Sim(fgd)
    tw = place(sim, "S")
    tw.round_lifetime_left = 0.1
    sim.side.round.active = False
    sim.step(20)
    assert tw.id in sim.side.towers
    sim.side.round.active = True
    sim.step(10)
    assert tw.id not in sim.side.towers


def test_placement_firing_sequence_fires_on_place(fgd):
    F.simple_tower(fgd, "P", {"TargetRange": 1.0, "CooldownTime": 1.0, "FireDelayTime": 0.0,
                              "Tasks": [{"Type": "Projectile", "NumPersists": 1, "Radius": 1,
                                         "Movement": {"Type": "Forward", "Speed": 0.0}}]},
                   fields={"PlacementFiringSequence": [0]})
    sim = F.Sim(fgd)
    place(sim, "P")
    assert len(sim.projectiles()) == 1


# ---------------------------------------------------------------------------------------------- placement


class _Mask:
    width, height = 240, 320


def _overlaps(fp_new, p_new, fp_old, p_old):  # test stand-in for data.mask.footprints_overlap (circles only)
    if fp_old.can_be_overlapped:
        return False
    d = math.hypot(p_new[0] - p_old[0], p_new[1] - p_old[1])
    return fp_new.radius + fp_old.radius > d


@pytest.fixture
def fake_mask(monkeypatch):
    from types import SimpleNamespace

    from bloonsim.data import mask as M

    monkeypatch.setattr(M, "mask_allows", lambda m, fp, x, y, bounds=None: 20.0 <= x <= 220.0 and y >= 20.0)
    monkeypatch.setattr(M, "footprints_overlap", _overlaps)
    side_def = SimpleNamespace(mask=_Mask())
    return SimpleNamespace(sides={"left": side_def, "right": side_def})


def test_placement_overlap_16_vs_15_9(fgd, fake_mask):
    sim = F.Sim(dart_gd(fgd))
    fgd.maps["fake"] = fake_mask
    place(sim, x=100.0, y=100.0)
    assert PL.can_place(sim.side, fgd, "fake", "DartMonkey", 116.0, 100.0).ok
    chk = PL.can_place(sim.side, fgd, "fake", "DartMonkey", 115.9, 100.0)
    assert not chk.ok and chk.reason == "overlap" and chk.blocking_tower is not None


def test_placement_mask_and_bounds(fgd, fake_mask):
    sim = F.Sim(dart_gd(fgd))
    fgd.maps["fake"] = fake_mask
    assert PL.can_place(sim.side, fgd, "fake", "DartMonkey", 230.0, 100.0).reason == "mask"
    assert PL.can_place(sim.side, fgd, "fake", "DartMonkey", 236.0, 100.0).reason == "bounds"


def test_placement_can_be_overlapped_skipped(fgd, fake_mask):
    sim = F.Sim(dart_gd(fgd))
    fgd.maps["fake"] = fake_mask
    fgd.add_tower({"TypeName": "Sentry", "CanBeOverlapped": True}, {(): F.resolved("Sentry", (), [])})
    place(sim, "Sentry", 100.0, 100.0)
    assert PL.can_place(sim.side, fgd, "fake", "DartMonkey", 101.0, 100.0).ok


def test_footprint_of(fgd):
    dart_gd(fgd)
    fp = PL.footprint_of(fgd, "DartMonkey")
    assert fp.use_radius and fp.radius == 8.0 and fp.on_land and not fp.on_path


@pytest.mark.needs_game_data
def test_placement_real_data(gd):
    """Two Darts 16.0 apart allowed, 15.9 rejected, on the real park mask (needs WS1)."""
    from bloonsim.engine.state import SideState

    side = SideState(index=0, map_name="park", map_side="left")
    ms = F.make_state()
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=0, slot=0)
    spot = None
    for y in range(20, 300, 4):
        for x in range(20, 200, 4):
            if all(PL.can_place(side, gd, "park", "DartMonkey", x + dx, float(y)).ok for dx in (0.0, 15.9, 16.0)):
                spot = (float(x), float(y))
                break
        if spot:
            break
    assert spot is not None
    T.create_tower(side, gd, ctx, "DartMonkey", spot[0], spot[1], owner=0, price_paid=200.0)
    assert PL.can_place(side, gd, "park", "DartMonkey", spot[0] + 16.0, spot[1]).ok
    chk = PL.can_place(side, gd, "park", "DartMonkey", spot[0] + 15.9, spot[1])
    assert not chk.ok and chk.reason == "overlap"


# ---------------------------------------------------------------------------------------------- robustness


def test_unknown_task_type_reports_once_and_continues(fgd):
    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 0.1, "FireDelayTime": 0.0,
                              "Tasks": [{"Type": "TotallyNewTask"},
                                        {"Type": "Damage", "DamageType": "Plasma", "Amount": 1}]})
    sim = F.Sim(fgd)
    place(sim, "T")
    F.add_bloon(sim.side, fgd, "ZOMG", 150.0, 100.0, health=1000.0, ms=sim.ms)
    sim.step(60)
    un = [e.data["what"] for e in sim.ms.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert un == ["TotallyNewTask"]
    assert sim.side.bloons.health[0] < 1000.0  # the rest of the tree still ran


def test_unknown_live_kind_and_movement(fgd):
    from types import SimpleNamespace

    sim = F.Sim(fgd)
    sim.side.tasks[999] = SimpleNamespace(id=999, kind="brand_new_kind", alive=True)
    sim.step(3)
    t = TaskSpec(type="Projectile", params={"Movement": {"Type": "Teleport"}, "Radius": 1})
    sim.gd.weapons[("X", "x")] = F.weapon_from_dict({"Tasks": []})
    tctx = tasks.TaskContext(side=sim.side, gd=fgd, ctx=sim.ctx(), owner_player=0, ref=("weapon", "X", "x"))
    tasks.run_task(t, tctx)
    un = [e.data["what"] for e in sim.ms.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert un == ["live:brand_new_kind", "movement:Teleport"]


def test_ws4_seam_not_implemented_is_reported(fgd, monkeypatch):
    from bloonsim.engine import status

    def nyi(*a, **k):  # noqa: ANN002, ANN003
        raise NotImplementedError("seam not filled")

    monkeypatch.setattr(status, "apply_status", nyi)
    monkeypatch.setitem(tasks.HANDLERS, "TowerModifier", nyi)
    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 0.1, "FireDelayTime": 0.0,
                              "Tasks": [{"Type": "StatusEffect", "Status": "Stun", "Duration": 1},
                                        {"Type": "TowerModifier", "Range": 10, "Duration": 1}]})
    sim = F.Sim(fgd)
    place(sim, "T")
    F.add_bloon(sim.side, fgd, "Red", 150.0, 100.0, ms=sim.ms)
    sim.step(30)
    un = [e.data["what"] for e in sim.ms.events.events if e.kind is EventKind.UNIMPLEMENTED]
    assert "StatusEffect:Stun" in un and "TowerModifier" in un and len(un) == len(set(un))


def test_strict_mode_raises_on_unimplemented(fgd):
    from bloonsim.unknowns import UnknownBehaviourError, UnknownsConfig

    F.simple_tower(fgd, "T", {"TargetRange": 100.0, "CooldownTime": 0.1, "FireDelayTime": 0.0,
                              "RequiresTargetToFire": False, "Tasks": [{"Type": "TotallyNewTask"}]})
    sim = F.Sim(fgd, F.make_state(UnknownsConfig(strict=True)))
    place(sim, "T")
    with pytest.raises(UnknownBehaviourError):
        sim.step(5)


def test_state_with_towers_and_projectiles_pickles(fgd):
    import pickle

    sim = F.Sim(dart_gd(fgd))
    place(sim)
    F.add_bloon(sim.side, fgd, "ZOMG", 100.0, 190.0, health=1e9, ms=sim.ms)
    sim.step(14)
    assert sim.projectiles()
    clone = pickle.loads(pickle.dumps(sim.ms))
    assert list(clone.sides[0].tasks) == list(sim.side.tasks)
