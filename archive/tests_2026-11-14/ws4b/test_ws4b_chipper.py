"""WS4b: Bloonchipper grab-and-shred (ReturnToSender, BloonChipperSuck, BloonStore, ShredBloon, MoveOnCurve), the
RemoveStatusEffect hook and aircraft (LaunchAircraft / AircraftList). Rules: docs/simulator/engine_semantics.md §5.8.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance._support import point_at, route_def, run, scenario_match, step_ctx  # noqa: E402

from bloonsim.constants import DT, STATUS_FLAGS  # noqa: E402
from bloonsim.engine import status as S  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402

pytestmark = pytest.mark.needs_game_data

SUCK, SHRED, CURVE = STATUS_FLAGS["BloonChipperSuck"], STATUS_FLAGS["ShredBloon"], STATUS_FLAGS["MoveOnCurve"]
D = 300.0


def _setup(gd, bloons, seq=(), tower="Bloonchipper", dx=20.0, **kw):
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    x, y = point_at(route_def(gd, "park", "left", 0).points, D)
    col = tuple(BloonSpec(type_name=t, route=0, distance=D - 40.0 - 25.0 * i, **kw) for i, t in enumerate(bloons))
    m = scenario_match(gd, towers=((TowerSpec(type_name=tower, x=x + dx, y=y, upgrade_seq=tuple(seq)),), ()),
                       bloons=(col, ()))
    side = m.state.sides[0]
    t = next(t for t in side.towers.values() if t.type_name == tower)
    return m, side, t


def _bid(side, i=0):
    return int(side.bloons.id[i])


def _row(side, bid):
    return side.bloons.row_of(bid)


def _until(m, pred, limit=600):
    for _ in range(limit):
        m.step()
        if pred():
            return m.tick
    raise AssertionError("condition not reached")


def test_grab_locks_carries_and_shreds_a_red(gd):
    m, side, chip = _setup(gd, ["Red"])
    bid = _bid(side)
    b = side.bloons
    _until(m, lambda: S.bloon_flags(side, bid) & S.BF_LOCKED)
    r = _row(side, bid)
    assert SUCK in b.statuses[bid]  # collision task ran at fire time (StartOnTarget)
    store = chip.weapons[0].private["bloon_store"]
    assert store == [bid]
    # locked: no targeting / collision / AoE candidate, does not move along the path
    from bloonsim.engine.targeting import rows_in_range

    ctx = step_ctx(m, 0)
    assert r not in set(rows_in_range(side, gd, ctx, chip.x, chip.y, 1000.0, camo_ok=True).tolist())
    d0 = float(b.distance[r])
    pos0 = (float(b.x[r]), float(b.y[r]))
    run(m, 2)
    r = _row(side, bid)
    assert float(b.distance[r]) == d0
    pos1 = (float(b.x[r]), float(b.y[r]))
    # pulled toward the tower at ReturnSpeed 420 x 0.625 = 262.5 (ES §1.5; one step = 4.375 units per tick)
    d_before = ((pos0[0] - chip.x) ** 2 + (pos0[1] - chip.y) ** 2) ** 0.5
    d_after = ((pos1[0] - chip.x) ** 2 + (pos1[1] - chip.y) ** 2) ** 0.5
    assert d_before - d_after == pytest.approx(2 * 262.5 * DT, abs=0.05)
    # arrival: ShredBloon, stopped + inactive, sitting on the tower
    _until(m, lambda: SHRED in b.statuses.get(bid, {}))
    r = _row(side, bid)
    assert SUCK not in b.statuses[bid]
    assert S.bloon_flags(side, bid) == S.BF_NOMOVE | S.BF_INACTIVE
    assert (float(b.x[r]), float(b.y[r])) == (chip.x, chip.y)
    sh = b.statuses[bid][SHRED]
    assert sh.params["layers"] == 1 and sh.remaining == f32(1.0)
    t_shred = m.tick
    # one layer after DamageRate 1 s (timer >= rate - 0.0001), then the pop clears the store
    _until(m, lambda: b.row_of(bid) is None if bid not in set(b.id[: b.n].tolist()) else not bool(b.alive[_row(side, bid)]))
    assert 59 <= m.tick - t_shred <= 62
    assert side.stats["pops"] >= 1
    run(m, 1)
    from bloonsim.engine.weapons import store_can_fire
    from bloonsim.engine.towers import spec

    w = spec(gd, chip).weapons[0]
    assert store_can_fire(side, gd, step_ctx(m, 0), chip.weapons[0], w)
    assert chip.weapons[0].private["bloon_store"] == []


def test_children_are_spat_out_on_a_curve_and_released(gd):
    m, side, chip = _setup(gd, ["Pink"])
    b = side.bloons
    pid = _bid(side)
    _until(m, lambda: pid not in set(b.id[: b.n].tolist()) or not bool(b.alive[_row(side, pid)]))
    kids = [int(i) for i in b.id[: b.n] if int(i) != pid]
    assert len(kids) == 1
    kid = kids[0]
    # the child inherits ShredBloon (GetCopy keeps ~0 s remaining -> rate > remaining -> 0 layers) and expires on its
    # first Process; Remove() spits it out with MoveOnCurve (same tick, higher bit)
    _until(m, lambda: CURVE in b.statuses.get(kid, {}))
    assert SHRED not in b.statuses[kid] and SUCK not in b.statuses[kid]
    assert S.bloon_flags(side, kid) == S.BF_NOMOVE
    cur = b.statuses[kid][CURVE]
    p0, p1, p2, p3 = cur.params["curve"]
    assert ((p0[0] - chip.x) ** 2 + (p0[1] - chip.y) ** 2) ** 0.5 == pytest.approx(30.0, abs=1e-3)
    assert 60.0 <= ((p1[0] - chip.x) ** 2 + (p1[1] - chip.y) ** 2) ** 0.5 <= (100.0 ** 2 + 25.0) ** 0.5 + 1e-3
    assert p2 == p3
    end = (float(p3[0]), float(p3[1]))
    d_end = float(b.distance[_row(side, kid)])
    # released after 0.8 s (remaining < 0): it moves on from its path distance in the same tick
    t0 = m.tick
    _until(m, lambda: CURVE not in b.statuses.get(kid, {}))
    assert 48 <= m.tick - t0 <= 50
    assert S.bloon_flags(side, kid) == 0
    r = _row(side, kid)
    assert float(b.distance[r]) > d_end
    moved = float(b.distance[r]) - d_end  # one tick of path movement from the curve's end point
    assert ((float(b.x[r]) - end[0]) ** 2 + (float(b.y[r]) - end[1]) ** 2) ** 0.5 <= moved + 1e-3


@pytest.mark.parametrize("bloon,layers,amount,remaining", [
    ("Ceramic", 10, 1, 10.0), ("MOAB", 2, 100, 2.0), ("BFB", 6, 65, 6.0), ("Rainbow", 1, 1, 1.0)])
def test_shred_apply_per_type(gd, bloon, layers, amount, remaining):
    m, side, chip = _setup(gd, [bloon])
    ctx = step_ctx(m, 0)
    inst = S._new_shred(f32(1.0), f32(1.0), 1, False, chip.id, 0)
    if bloon in ("MOAB", "BFB"):
        remaining = remaining  # rate 1.0 > 0.4: no clamp
    side.bloons.statuses[_bid(side)] = {SHRED: inst}
    S._shred_apply(side, gd, ctx, 0, inst)
    assert inst.params["layers"] == (int(float(side.bloons.health[0])) if bloon == "Ceramic" else layers)
    assert inst.params["amount"] == amount
    if bloon != "Ceramic":
        assert inst.remaining == f32(remaining)
    moab = bloon in ("MOAB", "BFB")
    assert S.bloon_flags(side, _bid(side)) == S.BF_NOMOVE | (0 if moab else S.BF_INACTIVE)


def test_shred_moab_rate_floor_and_zero_layers(gd):
    m, side, chip = _setup(gd, ["MOAB"])
    ctx = step_ctx(m, 0)
    inst = S._new_shred(f32(1.0), f32(0.3), 3, True, chip.id, 0)
    side.bloons.statuses[_bid(side)] = {SHRED: inst}
    S._shred_apply(side, gd, ctx, 0, inst)
    assert inst.params["rate"] == f32(0.4) and inst.remaining == f32(0.8) and inst.params["layers"] == 2
    inst2 = S._new_shred(f32(1.0), f32(1.0), 1, False, chip.id, 0)
    inst2.remaining = f32(0.01)  # a copy with less time left than one rate: nothing to shred
    S._shred_apply(side, gd, ctx, 0, inst2)
    assert inst2.params["layers"] == 0


def test_store_can_fire_counts(gd):
    from bloonsim.engine.towers import spec
    from bloonsim.engine.weapons import store_can_fire

    m, side, chip = _setup(gd, ["Red", "Ceramic", "MOAB"])
    ctx = step_ctx(m, 0)
    ws = chip.weapons[0]
    w = spec(gd, chip).weapons[0]
    ids = [_bid(side, i) for i in range(3)]
    cap = ctx.unknowns.bloon_store_default_cap
    ws.private["bloon_store"] = [ids[0]] * (cap - 1)
    assert store_can_fire(side, gd, ctx, ws, w)
    ws.private["bloon_store"] = [ids[0]] * (cap - 3) + [ids[1]]  # Ceramic counts 3
    assert not store_can_fire(side, gd, ctx, ws, w)
    ws.private["bloon_store"] = [ids[2]]  # a stored MOAB-class bloon blocks firing
    assert not store_can_fire(side, gd, ctx, ws, w)


def test_bezier_cache_lookup():
    c = ((0.0, 0.0), (0.0, 30.0), (100.0, 100.0), (100.0, 100.0))
    assert S.curve_point(c, 0.0) == (0.0, 0.0)
    last = S.curve_point(c, 1.0)  # index 299 -> B(299/300), never the exact end point
    assert last != (100.0, 100.0) and abs(last[0] - 100.0) < 1.0
    assert S.curve_point(c, 0.5) == S.curve_point(c, 0.5 + 1e-4)  # 300-entry cache, no interpolation


def test_remove_status_hook_runs_remove(gd):
    m, side, chip = _setup(gd, ["Red"], camo=True)
    ctx = step_ctx(m, 0)
    bid = _bid(side)
    S.remove_status(side, gd, ctx, 0, "Camo")
    assert not bool(side.bloons.camo[0])
    inst = S._new_shred(f32(1.0), f32(1.0), 1, False, chip.id, 0)
    side.bloons.statuses[bid] = {SHRED: inst}
    S._shred_apply(side, gd, ctx, 0, inst)
    S.remove_status(side, gd, ctx, 0, "ShredBloon")  # Remove() spits it out (MoveOnCurve)
    assert CURVE in side.bloons.statuses[bid] and SHRED not in side.bloons.statuses[bid]


def test_tower_sold_expires_the_shred(gd):
    from bloonsim.engine.towers import remove_tower

    m, side, chip = _setup(gd, ["Ceramic"], seq=(0, 0))  # Heavy Duty Suction grabs Ceramic
    b = side.bloons
    bid = _bid(side)
    _until(m, lambda: SHRED in b.statuses.get(bid, {}))
    remove_tower(side, step_ctx(m, 0), chip.id)
    run(m, 1)
    assert SHRED not in b.statuses.get(bid, {}) and CURVE in b.statuses[bid]
    # [WS9] CONFIRMED: the sold tower object stays alive while referenced; the normal spit-out curve starts at its
    # last position (chipper_release_without_tower = "curve_from_sold_tower")
    curve = b.statuses[bid][CURVE].params["curve"]
    assert curve is not None
    p0 = curve[0]
    assert ((p0[0] - chip.x) ** 2 + (p0[1] - chip.y) ** 2) ** 0.5 == pytest.approx(30.0, abs=1e-3)
    run(m, 60)
    assert S.bloon_flags(side, bid) == 0


def test_launch_aircraft_carrier_uses_its_own_tower(gd):
    m, side, buc = _setup(gd, ["Red"] * 3, seq=(0, 0, 0, 0, 1, 1), tower="MonkeyBuccaneer")
    run(m, 400)
    carriers = [t for t in side.towers.values() if t.type_name == "AircraftCarrier"]
    assert 1 <= len(carriers) <= 3  # MaxAircraft 3
    a = carriers[0]
    assert a.kind == "aircraft" and a.flags.get("launched") and a.parent_id == buc.id and a.upgrade_seq == ()
    from bloonsim.engine.subtowers import aircraft_spec

    assert aircraft_spec(gd, side, a).weapons[0] is not None


@pytest.mark.parametrize("tower,plane", [("MonkeyAce", "AcePlane"), ("HeliPilot", "HeliPilotAircraft")])
def test_aircraft_list_spawns_and_fires(gd, tower, plane):
    m, side, t = _setup(gd, ["Red"] * 6, tower=tower)
    planes = [a for a in side.towers.values() if a.kind == "aircraft"]
    assert [a.type_name for a in planes] == [plane] and planes[0].parent_id == t.id
    run(m, 300)
    assert side.stats.get("pops", 0) > 0
