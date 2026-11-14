"""[RE-BLOONS] Statically confirmed bloon / path / round / send rules (addresses in the code comments)."""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.data.maps import PathNode, RouteDef
from bloonsim.engine import bloons, status
from bloonsim.engine.paths import RuntimeRoute
from bloonsim.f32 import f32
from bloonsim.unknowns import UnknownsConfig

pytestmark = pytest.mark.needs_game_data


class _Ctx:
    def __init__(self, unknowns: UnknownsConfig | None = None) -> None:
        self.unknowns = unknowns or UnknownsConfig()
        self.reported: list[str] = []

    def report_unknown(self, knob: str, detail: str = "") -> None:
        self.reported.append(knob)


def _tick(h, n: int = 1, slot: int = 0) -> None:
    for _ in range(n):
        bloons.process_bloons(h.ms, h.gd, h.ctx(slot))
        h.ms.tick += 1


def _add(h, name: str, *, regrow: bool = False, sent: bool = True) -> int:
    side = h.ms.sides[0]
    side.round.round = 1
    return bloons.add_bloon(side, h.gd, h.ctx(0), name, sent=sent, camo=False, regrow=regrow)


def _alive(h) -> list[str]:
    b = h.ms.sides[0].bloons
    return [h.gd.bloon_order[t] for t, a in zip(b.type_idx[: b.n], b.alive[: b.n]) if a]


# ------------------------------------------------------------------------------------------- child spacing


@pytest.mark.parametrize("name,expect", [
    ("Red", 9.6), ("Blue", 10.8375), ("Green", 12.15), ("Yellow", 13.5375), ("Pink", 15.0), ("Black", 8.4375),
    ("White", 8.4375), ("Lead", 12.15), ("Zebra", 12.15), ("Rainbow", 15.0), ("Ceramic", 15.0), ("MOAB", 20.0),
    ("BFB", 20.0), ("ZOMG", 20.0)])
def test_child_spacing_is_scale_squared_half_width(rgd, name, expect):
    ctx = _Ctx()
    s = bloons.child_spacing(ctx, name, rgd, 0.0, 1.0, 1.0)
    assert s == pytest.approx(expect, abs=1e-4)
    assert not ctx.reported
    scale = rgd.bloons[name].scale or 1.0
    if not rgd.bloons[name].is_moab_class:
        a = f32(f32(scale) * f32(f32(scale) * 15.0))
        assert s == f32(f32(a - f32(-a)) * 0.5)  # the exact float32 chain at x = 0


def test_child_spacing_uses_world_x_rounding(rgd):
    # GetMaxX - GetMinX is taken on world coordinates: float32 rounding of x +- a
    s = bloons.child_spacing(_Ctx(), "Red", rgd, 1234.567, 1.0, 1.0)
    a = f32(f32(0.8) * f32(f32(0.8) * 15.0))
    assert s == f32(f32(f32(1234.567 + a) - f32(1234.567 - a)) * 0.5)


def test_child_spacing_override_dict_still_wins(rgd):
    ctx = _Ctx(UnknownsConfig(child_spacing_px={"Ceramic": 6.5}))
    assert bloons.child_spacing(ctx, "Ceramic", rgd) == 6.5
    assert bloons.child_spacing(ctx, "Zebra", rgd) == 0.0 and ctx.reported == ["child_spacing_px"]


# ------------------------------------------------------------------------------------------- sprite bounds / ray


def test_moab_damage_sprite_selection(rgd):
    assert bloons.sprite_scene(rgd, "MOAB", 200.0, 200.0) == "Moab01.json"
    assert bloons.sprite_scene(rgd, "MOAB", 150.9, 200.0) == "Moab02.json"  # trunc(150.9) = 150 >= 120
    assert bloons.sprite_scene(rgd, "MOAB", 80.0, 200.0) == "Moab03.json"
    assert bloons.sprite_scene(rgd, "MOAB", 30.0, 200.0) == "Moab04.json"  # below every threshold: the smallest
    assert bloons.sprite_scene(rgd, "MOAB", 100.0, 100.0) == "Moab01.json"  # undamaged half-health send: prototype
    assert bloons.sprite_scene(rgd, "Red", 1.0, 1.0) == "red_bloon"


@pytest.mark.parametrize("name,health,expect", [("Red", 1.0, 15.24), ("Pink", 1.0, 25.5), ("Black", 1.0, 13.03125),
                                                ("MOAB", 200.0, 89.0), ("MOAB", 100.0, 107.25)])
def test_ray_radius_is_bounds_height_minus_offset(rgd, name, health, expect):
    mh = float(rgd.bloons[name].initial_health)
    assert bloons.ray_radius(rgd, name, 100.0, health, mh) == pytest.approx(expect, abs=1e-4)


def test_true_rbe(rgd):
    assert bloons.true_rbe(rgd, "Ceramic", 10.0) == 104
    assert bloons.true_rbe(rgd, "MOAB", 200.0) == 616
    assert bloons.true_rbe(rgd, "MOAB", 400.0) == 816  # round-scaled health raises it
    assert bloons.true_rbe(rgd, "Ceramic", 38.0) == 132  # Freeplay Ceramic


# ------------------------------------------------------------------------------------------- paths


def _route():
    nodes = [PathNode(points=((0.0, 0.0), (3.0, 4.0), (3.1, 4.0)), flags=1),
             PathNode(points=((10.0, 4.0), (10.0, 11.3)), flags=0),
             PathNode(points=((10.0, 20.0), (17.7, 20.0)), flags=0)]
    rd = RouteDef(nodes=(0, 1, 2), link_flags=(3, 0x4 | 1), points=(), length=0.0)
    return nodes, rd


def test_path_cum_is_game_exact():
    nodes, rd = _route()
    r = RuntimeRoute.from_def(rd, 2, nodes=nodes, underground_span="node_only")
    # CPath::Setup: per-node cumulative + R, R += nodeLast + link (teleport link adds 0)
    n0 = [f32(0.0), f32(5.0), f32(f32(5.0) + f32(math.sqrt(float(f32(f32(3.1 - 3.0) ** 2)))))]
    link1 = f32(math.sqrt(float(f32(f32(f32(10.0) - f32(3.1)) ** 2))))
    r1 = f32(f32(0.0 + n0[-1]) + link1)
    n1 = [f32(0.0), f32(f32(11.3) - f32(4.0))]
    r2 = f32(f32(r1 + n1[-1]) + 0.0)
    n2 = [f32(0.0), f32(f32(17.7) - f32(10.0))]
    expect = [*n0, *(f32(c + r1) for c in n1), *(f32(c + r2) for c in n2)]
    assert [float(c) for c in r.cum] == [float(e) for e in expect]
    assert r.length == float(expect[-1])


def test_underground_node_only_left_open():
    nodes, rd = _route()
    r = RuntimeRoute.from_def(rd, 2, nodes=nodes, underground_span="node_only")
    lo, hi = r.underground[0]
    assert (lo, hi) == (float(r.cum[3]), float(r.cum[4]))  # node 1, entered through the Flags=3 link
    d = np.array([np.nextafter(np.float32(lo), np.float32(0)), lo, np.nextafter(np.float32(lo), np.float32(1e9)),
                  hi, np.nextafter(np.float32(hi), np.float32(1e9))], dtype=np.float32)
    assert list(r.underground_mask(d)) == [False, False, True, True, False]


def test_default_knobs_follow_the_binary():
    u = UnknownsConfig()
    assert u.underground_span == "node_only" and u.link_flag_underground_bit == 2
    assert u.regrow_timer_runs_at_spawned_type is True and u.regrow_parent_choice == "lineage"
    assert u.rbe_damage_spend == "true_rbe_pool" and u.send_cost_arithmetic == "float32"
    assert u.round_seed_source == "constant" and u.child_spacing_px is None


# ------------------------------------------------------------------------------------------- pops / overkill


def _no_status(monkeypatch):
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    monkeypatch.setattr(status, "on_pop", lambda side, pid, kids: None)


def test_rbe_pool_breadth_first_order(rharness, monkeypatch):
    _no_status(monkeypatch)
    h = rharness()
    b = h.ms.sides[0].bloons
    cid = _add(h, "Ceramic")
    b.statuses[cid] = {STATUS_FLAGS["RBEDamage"]: object()}
    bloons.mark_damage(h.ms.sides[0], b.row_of(cid), -50.0)
    _tick(h)
    rows = [i for i in range(b.n) if b.alive[i]]
    assert _alive(h) == ["Zebra"] * 4
    ids = [int(b.id[i]) for i in rows]
    assert ids == sorted(ids)
    # level 1 (two Rainbows) both popped before level 2: Rainbow 1's Zebras, then Rainbow 2's
    ds = [float(b.distance[i]) for i in rows]
    assert ds[0] < ds[1] and ds[2] < ds[3]


def test_rbe_threshold_ignores_freeplay_truncation(rharness, monkeypatch):
    _no_status(monkeypatch)
    h = rharness()
    side = h.ms.sides[0]
    b = side.bloons
    cid = _add(h, "Ceramic")
    r = b.row_of(cid)
    b.freeplay[r] = True  # one child only, but X = TrueRBE - maxH = 94 still
    b.statuses[cid] = {STATUS_FLAGS["RBEDamage"]: object()}
    bloons.mark_damage(side, r, -60.0)
    _tick(h)
    assert _alive(h) == ["Zebra"]  # the Rainbow was created, took 60, popped into one (freeplay) Zebra


@pytest.mark.parametrize("over,kids", [(94.0, True), (94.5, False)])
def test_multilayer_kill_threshold_strictly_greater(rharness, monkeypatch, over, kids):
    _no_status(monkeypatch)
    h = rharness()
    side = h.ms.sides[0]
    b = side.bloons
    cid = _add(h, "Ceramic")
    b.statuses[cid] = {0x1000: status.StatusInstance(bit=0x1000, remaining=-1, layers_left=-1,
                                                      params={"flag_0x74": True})}
    bloons.mark_damage(side, b.row_of(cid), -over)  # X = TrueRBE 104 - maxH 10 = 94
    _tick(h)
    assert bool(_alive(h)) == kids


# ------------------------------------------------------------------------------------------- regrow


def test_regrow_follows_the_lineage(rharness, monkeypatch):
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    h = rharness()
    side = h.ms.sides[0]
    b = side.bloons
    zid = _add(h, "Zebra", regrow=True)
    bloons.mark_damage(side, b.row_of(zid), 0.0)
    _tick(h)
    white = [int(b.id[i]) for i in range(b.n) if b.alive[i] and h.gd.bloon_order[b.type_idx[i]] == "White"][0]
    for i in range(b.n):
        if b.alive[i] and int(b.id[i]) != white:
            b.alive[i] = False  # keep only the White
    bloons.mark_damage(side, b.row_of(white), 0.0)
    _tick(h)
    assert _alive(h) == ["Pink", "Pink"]
    pink = [int(b.id[i]) for i in range(b.n) if b.alive[i]][0]
    zebra, wht, pnk = (h.gd.bloon_order.index(n) for n in ("Zebra", "White", "Pink"))
    assert b.regrow_history[pink] == (zebra, wht, pnk)
    for _ in range(400):
        _tick(h)
        if "White" in _alive(h):
            break
    # the graph guess ("lowest_flag") would grow a Pink under a spawned Zebra into Black
    assert "White" in _alive(h) and "Black" not in _alive(h)


def test_regrow_timer_runs_at_spawned_type_and_resets_on_regrow(rharness, monkeypatch):
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    h = rharness()
    side = h.ms.sides[0]
    b = side.bloons
    yid = _add(h, "Yellow", regrow=True)
    _tick(h, 10)
    assert b.regrow_timer[b.row_of(yid)] == pytest.approx(10 * DT, rel=1e-5)
    _tick(h, 200)  # past 3 s at the top type: the timer wrapped, nothing happened
    assert _alive(h) == ["Yellow"] and b.regrow_timer[b.row_of(yid)] < 3.0


# ------------------------------------------------------------------------------------------- rounds


def test_round_seed_is_constant_per_match(rharness):
    from bloonsim.match import rounds

    h = rharness()
    s1 = rounds._next_round_seed(h.ms, h.ctx())
    s2 = rounds._next_round_seed(h.ms, h.ctx())
    assert s1 == s2 != 0


# ------------------------------------------------------------------------------------------- sends


def _fake_ms(rnd: int = 40, towers: dict | None = None, unknowns: UnknownsConfig | None = None):
    side = SimpleNamespace(round=SimpleNamespace(round=rnd), towers=towers or {})
    return SimpleNamespace(config=SimpleNamespace(unknowns=unknowns or UnknownsConfig()), sides=[side, side],
                           players=[SimpleNamespace(send_unlock_reducers=0)] * 2)


def test_send_cost_float32_binary_order(rgd):
    from bloonsim.match import sends

    d = next(s for s in rgd.sends if not sends.is_moab_class(rgd, s.bloon))
    r = rgd.rules
    q = sends.quote(_fake_ms(), rgd, 0, d.name, True, True)
    m = f32(f32(1.0 * f32(r.camo_cost_mod)) * f32(r.regen_cost_mod))
    assert q.cost == f32(m * f32(d.cost))
    assert q.income_change == f32(f32(r.bloon_spawn_income_mul) * f32(d.income_change))


def test_send_eco_with_monkey_town(rgd):
    from bloonsim.match import sends

    d = next(s for s in rgd.sends if s.income_change > 0)
    r = rgd.rules
    town = SimpleNamespace(type_name="MonkeyVillage", upgrade_seq=[0, 0, 0])
    q = sends.quote(_fake_ms(towers={1: town}), rgd, 0, d.name, False, False)
    base, mul, mt = f32(d.income_change), f32(r.bloon_spawn_income_mul), float(r.monkey_town_income_multiplier)
    assert q.income_change == f32((1.0 + mt) * base * mul)


def test_unlock_round_formula(rgd):
    from bloonsim.match import sends

    r = rgd.rules
    for d in rgd.sends:
        v = max(int(d.unlock_round_file) + int(r.bloon_unlock_round_offset), 0)
        expect = max(0, math.trunc(f32(f32(float(v)) * f32(r.bloon_unlock_round_multiplier))))
        assert sends.unlock_round(rgd, d) == expect
