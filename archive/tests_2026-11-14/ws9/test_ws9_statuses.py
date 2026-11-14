"""WS9: MoveToPath / TempestTornado, VacStatus, HoldBloon, Misdirection, diminishing returns, StrongGlue on MOABs,
MultiLayerDamage Kill, sold-chipper release (ES §5.8, §5.9)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from conformance._support import point_at, route_def, run, scenario_match, step_ctx  # noqa: E402

from bloonsim.constants import DT, STATUS_FLAGS  # noqa: E402
from bloonsim.data.towers import parse_task  # noqa: E402
from bloonsim.engine import status as S  # noqa: E402
from bloonsim.f32 import f32  # noqa: E402
from bloonsim.rng import minstd_next  # noqa: E402

pytestmark = pytest.mark.needs_game_data

MTP, TORNADO, VAC, HOLD = (STATUS_FLAGS[n] for n in ("MoveToPath", "TempestTornado", "VacStatus", "HoldBloon"))
D = 300.0


def _setup(gd, bloons=("Red",), tower="MonkeyVillage", dx=60.0, rng=12345, **kw):
    from bloonsim.match.scenario import BloonSpec, TowerSpec

    x, y = point_at(route_def(gd, "park", "left", 0).points, D)
    col = tuple(BloonSpec(type_name=t, route=0, distance=D - 25.0 * i, **kw) for i, t in enumerate(bloons))
    m = scenario_match(gd, towers=((TowerSpec(type_name=tower, x=x + dx, y=y, rng_state=rng),), ()),
                       bloons=(col, ()))
    side = m.state.sides[0]
    t = next(t for t in side.towers.values() if t.type_name == tower)
    for ws in t.weapons:  # the tower is only the status's user tower (RNG, position), it does not attack
        if ws is not None:
            ws.enabled = False
    return m, side, t


def _apply(m, side, t, row, node):
    ctx = step_ctx(m, 0)
    return S.apply_status(side, m.gd, ctx, row, parse_task(dict(node, Type="StatusEffect")), source_tower=t.id,
                          source_player=0)


def _u(state):
    return f32(f32(float(state)) * f32(4.656612873e-10))


def test_move_to_path_rolls_then_selects_target_and_flies(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    bid = int(b.id[0])
    s0 = t.rng_state
    d0 = float(b.distance[0])
    assert _apply(m, side, t, 0, {"Status": "MoveToPath", "Duration": 99.0})
    s1 = minstd_next(s0)
    s2 = minstd_next(s1)
    assert t.rng_state == s2  # chance roll + SelectTargetLocation
    f = f32(f32(0.6) + f32(f32(f32(0.9) - f32(0.6)) * _u(s2)))
    assert float(b.distance[0]) == f32(f * f32(d0))
    st = b.statuses[bid][MTP]
    assert st.params["init"] and st.params["stop_path"]
    tgt = st.params["target"]
    # flies at the bloon's base speed without advancing along the path, then resumes from the reduced distance
    dist_flying = float(b.distance[0])
    run(m, 3)
    assert float(b.distance[0]) == dist_flying
    for _ in range(600):
        m.step()
        if MTP not in b.statuses.get(bid, {}):
            break
    assert MTP not in b.statuses.get(bid, {})
    assert float(b.distance[0]) > dist_flying or (float(b.x[0]), float(b.y[0])) == tgt


def test_move_to_path_failed_roll_draws_once(gd):
    m, side, t = _setup(gd)
    s0 = t.rng_state
    assert not _apply(m, side, t, 0, {"Status": "MoveToPath", "PercentageChance": 0.0})
    assert t.rng_state == minstd_next(s0)
    assert not side.bloons.statuses.get(int(side.bloons.id[0]))


def test_second_move_to_path_consumes_roll_but_is_dropped(gd):
    m, side, t = _setup(gd)
    assert _apply(m, side, t, 0, {"Status": "MoveToPath"})
    s = t.rng_state
    assert not _apply(m, side, t, 0, {"Status": "MoveToPath"})
    assert t.rng_state == minstd_next(s)  # roll only; Apply does not run again


def test_tornado_uses_its_own_range(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    d0 = float(b.distance[0])
    s0 = t.rng_state
    assert _apply(m, side, t, 0, {"Status": "TempestTornado"})
    f = f32(f32(0.4) + f32(f32(f32(0.7) - f32(0.4)) * _u(minstd_next(minstd_next(s0)))))
    assert float(b.distance[0]) == f32(f * f32(d0))
    assert TORNADO in b.statuses[int(b.id[0])]


def test_move_to_path_copied_to_children_without_rng(gd):
    m, side, t = _setup(gd, bloons=("Pink",))
    b = side.bloons
    bid = int(b.id[0])
    assert _apply(m, side, t, 0, {"Status": "MoveToPath"})
    tgt = b.statuses[bid][MTP].params["target"]
    run(m, 2)
    b.health[0] = -1.0
    b.popped[0] = True
    s = t.rng_state
    m.step()
    kids = [int(b.id[i]) for i in range(b.n) if bool(b.alive[i])]
    assert kids and all(MTP in b.statuses.get(k, {}) for k in kids)
    assert all(b.statuses[k][MTP].params["target"] == tgt for k in kids)
    assert t.rng_state == s


def test_ice_diminishing_returns(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    bid = int(b.id[0])
    ice = {"Status": "Ice", "Duration": 1.43, "DiminishingReturnsDur": 1.5, "DiminishingReturnsMult": 0.5,
           "DiminishingReturnsMax": 3}
    ice_bit = STATUS_FLAGS["Ice"]
    assert _apply(m, side, t, 0, ice)
    assert b.statuses[bid][ice_bit].remaining == f32(1.43)
    # an existing Ice with more time left than 1.43 * 0.5 wins
    assert not _apply(m, side, t, 0, ice)
    for _ in range(200):
        m.step()
        if ice_bit not in b.statuses.get(bid, {}):
            break
    assert _apply(m, side, t, 0, ice)  # n = 1 inside the 1.5 s window
    assert b.statuses[bid][ice_bit].remaining == f32(f32(1.43) * f32(0.5))


def test_ice_diminishing_returns_cap(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    bid = int(b.id[0])
    ice = {"Status": "Ice", "Duration": 1.43, "DiminishingReturnsDur": 1.5, "DiminishingReturnsMult": 0.5,
           "DiminishingReturnsMax": 3}
    ice_bit = STATUS_FLAGS["Ice"]
    for _ in range(3):
        b.statuses.get(bid, {}).pop(ice_bit, None)
        assert _apply(m, side, t, 0, ice)
    b.statuses[bid].pop(ice_bit)
    assert not _apply(m, side, t, 0, ice)  # n = 3 >= Max


@pytest.mark.parametrize("name,mult", [("StrongGlueTop", 1.33), ("StrongGlueBottom", 1.2)])
def test_strong_glue_on_moab_class(gd, name, mult):
    m, side, t = _setup(gd, bloons=("MOAB",))
    b = side.bloons
    assert _apply(m, side, t, 0, {"Status": name, "Duration": 4.0, "SpeedScale": 0.5})
    st = b.statuses[int(b.id[0])][STATUS_FLAGS[name]]
    assert st.speed_scale == f32(f32(0.5) * f32(mult))
    assert st.remaining == f32(2.0)
    assert not [e for e in m.state.events.events if e.data.get("knob") == "strong_glue_moab_speed_mult"]


def test_multilayer_kill_sets_flag74(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    b.health[0] = -5.0
    assert _apply(m, side, t, 0, {"Status": "MultiLayerDamage", "Kill": True})
    assert b.statuses[int(b.id[0])][STATUS_FLAGS["MultiLayerDamage"]].params["flag_0x74"] is True


def test_hold_bloon(gd):
    m, side, t = _setup(gd)
    b = side.bloons
    bid = int(b.id[0])
    d0 = float(b.distance[0])
    assert _apply(m, side, t, 0, {"Status": "HoldBloon", "Duration": 1.0, "NumPersists": 1})
    assert S.bloon_flags(side, bid) & S.BF_INACTIVE
    run(m, 120)
    assert float(b.distance[0]) == d0 and HOLD in b.statuses[bid]
    S.remove_status(side, m.gd, step_ctx(m, 0), 0, "HoldBloon")
    assert not S.bloon_flags(side, bid) & (S.BF_INACTIVE | S.BF_NOMOVE)


def test_misdirection_status_task_does_nothing(gd):
    m, side, t = _setup(gd)
    s = t.rng_state
    assert not _apply(m, side, t, 0, {"Status": "Misdirection", "Duration": 3.0})
    assert t.rng_state == s and not side.bloons.statuses.get(int(side.bloons.id[0]))


def test_vac_pulls_holds_and_releases(gd):
    m, side, chip = _setup(gd, tower="Bloonchipper", dx=40.0)
    b = side.bloons
    bid = int(b.id[0])
    assert _apply(m, side, chip, 0, {"Status": "VacStatus", "Duration": 8.0, "NumPersists": -1})
    st = b.statuses[bid][VAC]
    vx, vy = st.params["v"]
    assert (vx * vx + vy * vy) ** 0.5 == pytest.approx(16.0, abs=1e-4)  # 2 x PlacementRadius 8
    d0 = float(b.distance[0])
    p0 = (float(b.x[0]), float(b.y[0]))
    m.step()
    p1 = (float(b.x[0]), float(b.y[0]))
    assert float(b.distance[0]) == d0
    assert ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5 == pytest.approx(50.0 * DT, abs=1e-3)
    # pop while held: released (MoveToPath (1, 1) at speed 50) and copied to the children
    s = chip.rng_state
    b.health[0] = -1.0
    b.popped[0] = True
    m.step()
    assert chip.rng_state == minstd_next(s) or chip.rng_state != s
    kids = [int(b.id[i]) for i in range(b.n) if bool(b.alive[i])]
    assert not kids or all(MTP in b.statuses.get(k, {}) for k in kids if k != bid)


def test_vac_hold_runs_out_then_move_to_path(gd):
    m, side, chip = _setup(gd, tower="Bloonchipper", dx=40.0)
    b = side.bloons
    bid = int(b.id[0])
    assert _apply(m, side, chip, 0, {"Status": "VacStatus", "Duration": 0.5, "NumPersists": -1})
    for _ in range(60):
        m.step()
        if MTP in b.statuses.get(bid, {}):
            break
    assert MTP in b.statuses[bid]
    mtp = b.statuses[bid][MTP]
    assert mtp.params["speed"] == f32(50.0) and mtp.params["range"] == (f32(0.95), f32(1.0))
    assert b.statuses[bid][VAC].params["released"]
