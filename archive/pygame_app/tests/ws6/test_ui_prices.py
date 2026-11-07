"""UI prices equal what the match charges.  [CHECK]

The shop and upgrade buttons show ``Hud.shop_price`` / ``Hud.upgrade_offer``, which go through ``Hud.pricer``
(``MatchDriver.price`` -> ``Match.price`` -> ``match.tower_price``). For every shop tower and every upgrade tier the
displayed price must equal the cash the match deducts: once on a plain field and once next to a Monkey Village
(its Cost [0.9, 0] aura).
"""

from __future__ import annotations

import dataclasses
import math

import pytest
from conformance._support import scenario_match

from bloonsim.match.actions import PlaceTower, UpgradeTower
from bloonsim.match.scenario import TowerSpec

VILLAGE_AT = (140.0, 155.0)
VILLAGE_RANGE = 120.0


def _shop_towers(catalog, gd) -> list[str]:
    items = (catalog.raw("ScreenDefinitions/TowerSelectionScreen/TowerIcons.json") or {}).get("Items") or {}
    return [t for t in items if t in gd.towers and not t.startswith("TrackPower")]


@pytest.fixture(scope="module")
def ui_catalog(gd):
    from bloonsim.ui.catalog import make_catalog

    return make_catalog(gd)


@pytest.fixture(scope="module")
def shop(ui_catalog, gd):
    towers = _shop_towers(ui_catalog, gd)
    assert len(towers) >= 20, towers
    return towers


def _hud(match, catalog):
    from bloonsim.ui.app import MatchDriver
    from bloonsim.ui.hud import Hud

    drv = MatchDriver.__new__(MatchDriver)  # the driver's price method on an existing (scenario) match
    drv.match, drv.human_index = match, 0
    hud = Hud(catalog=catalog)
    hud.pricer = drv.price
    return hud


def _spot(match, gd, tower: str, near: tuple[float, float] | None, max_d: float = 1e9) -> tuple[float, float]:
    from bloonsim.engine import placement

    side = match.state.sides[0]
    cands = [(float(x), float(y)) for x in range(10, 231, 5) for y in range(10, 311, 5)]
    if near is not None:
        cands = [c for c in cands if math.dist(c, near) < max_d]
        cands.sort(key=lambda c: math.dist(c, near))
    for x, y in cands:
        if placement.can_place(side, gd, match.state.config.map_name, tower, x, y).ok:
            return x, y
    pytest.fail(f"no free spot for {tower} near {near}")


def _step_one(match, action):
    before = match.state.players[0].cash
    tick = match.tick
    match.submit(0, [action])
    match.step()
    res = [r for r in match.state.action_results if r.tick == tick and r.player == 0 and r.action == action][-1]
    return res, before - match.state.players[0].cash


def _own_view(match, tower_id):
    obs = match.observe(0)
    return obs, next(t for t in obs.my_board.towers if t.id == tower_id)


def _check_tower(match, gd, catalog, tower: str, near: tuple[float, float] | None) -> list[tuple[float, float]]:
    """Place two copies (one maxes path 1 first, the other path 2) and buy every tier the UI offers; return the
    (base, charged) list prices seen. Every displayed price must equal the cash deducted."""
    from bloonsim.ui.hud import UiState

    hud = _hud(match, catalog)
    seen: list[tuple[float, float]] = []
    tiers_bought: set[tuple[int, int]] = set()
    tdef = gd.towers[tower]
    for order in ((0, 1), (1, 0)):
        x, y = _spot(match, gd, tower, near, VILLAGE_RANGE - 15 if near else 1e9)
        obs = match.observe(0)
        ui = UiState(hover=(obs.my_board.map_side, x, y))
        shown = hud.shop_price(obs, ui, tower)
        res, paid = _step_one(match, PlaceTower(tower, x, y))
        assert res.accepted, (tower, x, y, res)
        assert shown == pytest.approx(paid, abs=1e-6), (tower, "place", shown, paid)
        seen.append((float(tdef.base_cost), shown))
        tid = int(res.info["tower_id"])
        for path in order:
            while True:
                obs, tv = _own_view(match, tid)
                offer = hud.upgrade_offer(tv, path)
                res, paid = _step_one(match, UpgradeTower(tid, path))
                if offer is None:  # the UI offers no tier: the match must refuse it as well
                    assert not res.accepted, (tower, path, tv.p1, tv.p2, res)
                    break
                tier, _name, shown, _icon = offer
                assert res.accepted, (tower, path, tier, res)
                assert shown == pytest.approx(paid, abs=1e-6), (tower, path, tier, shown, paid)
                assert shown == pytest.approx(res.info["cost"], abs=1e-9)
                tiers_bought.add((path, tier))
                seen.append((float(tdef.upgrade_prices[path][tier - 1]), shown))
    # every tier some legal combo reaches (none for RoadSpikes / the farmers: 4 zero-price tiers, no combo)
    want = {(p, k) for p in (0, 1) for k in range(1, len(tdef.upgrade_prices[p]) + 1)
            if any(c[p] >= k for c in tdef.legal_combos)}
    assert tiers_bought == want, (tower, sorted(want - tiers_bought))
    return seen


def _village_spot(gd, tower: str) -> tuple[float, float]:
    """A free village spot 30-70 px from some spot where ``tower`` can stand (water / farm land differ)."""
    from bloonsim.engine import placement

    m0 = scenario_match(gd, round=0)
    side = m0.state.sides[0]
    grid = [(float(x), float(y)) for x in range(20, 221, 10) for y in range(20, 301, 10)]
    villages = [c for c in grid if placement.can_place(side, gd, "park", "MonkeyVillage", *c).ok]
    for c in grid:
        if not placement.can_place(side, gd, "park", tower, *c).ok:
            continue
        for v in sorted(villages, key=lambda v: math.dist(v, c)):
            if 30 <= math.dist(v, c) <= 70:
                return v
    pytest.fail(f"no village spot for {tower}")


def _match(gd, tower: str, village: tuple[float, float] | None = None):
    lo = (tower,) if tower == "MonkeyVillage" else (tower, "MonkeyVillage")
    towers = ((TowerSpec("MonkeyVillage", *village),), ()) if village else ((), ())
    m = scenario_match(gd, towers=towers, loadout=lo, cash=(1e8, 1e8), income=(0.0, 0.0), round=0)
    if village:
        m.step(5)  # the village's aura weapon fires
    return m


def _r5(v: float) -> float:
    """[merge] CGameRules::CalculateTowerBuyPrice / CalculateUpgradePrice end with int(roundf(p / 5) * 5)."""
    from bloonsim.match.match import _roundf

    return _roundf(v / 5.0) * 5.0


def test_ui_prices_plain(gd, ui_catalog, shop):
    for tower in shop:
        m = _match(gd, tower)
        seen = _check_tower(m, gd, ui_catalog, tower, None)
        if tower != "MonkeyVillage":  # (a placed village discounts the second copy of itself)
            # RoadSpikes (BaseCost 1) rounds to 0 like every price: roundf(0.2) * 5
            assert all(c == pytest.approx(_r5(b * gd.rules.price_modifier)) for b, c in seen), (tower, seen)


def test_ui_prices_next_to_village(gd, ui_catalog, shop):
    from bloonsim.engine import modifiers

    for tower in shop:
        v = _village_spot(gd, tower)
        m = _match(gd, tower, village=v)
        assert modifiers.live_auras(m.state.sides[0]), "village aura not active"
        seen = _check_tower(m, gd, ui_catalog, tower, v)
        # the discount really applies (else this test would not check the multiplier); every price is a multiple
        # of 5, so a small listed price can round back up to itself (10 * 0.9 = 9 -> 10)
        assert all(c <= b * gd.rules.price_modifier for b, c in seen), (tower, seen)
        assert all(c % 5 == 0 for _b, c in seen), (tower, seen)
        if any(b >= 50 for b, _c in seen):  # (RoadSpikes: list price 1 only)
            assert any(c < b * gd.rules.price_modifier for b, c in seen if b >= 50), (tower, seen)


def test_buttons_follow_charged_price(gd, ui_catalog):
    """Enabled state: affordable at the discounted price next to a village, not affordable away from it."""
    from bloonsim.ui.hud import UiState

    m = _match(gd, "DartMonkey", village=VILLAGE_AT)
    hud = _hud(m, ui_catalog)
    obs = m.observe(0)
    near = _spot(m, gd, "DartMonkey", VILLAGE_AT, VILLAGE_RANGE - 15)
    far = _spot(m, gd, "DartMonkey", (230.0, 310.0), 1e9)
    assert math.dist(far, VILLAGE_AT) > VILLAGE_RANGE + 20
    side = obs.my_board.map_side
    list_price = gd.towers["DartMonkey"].base_cost * gd.rules.price_modifier
    near_ui, far_ui = UiState(hover=(side, *near)), UiState(hover=(side, *far))
    assert hud.shop_price(obs, far_ui, "DartMonkey") == pytest.approx(list_price)
    assert hud.shop_price(obs, UiState(), "DartMonkey") == pytest.approx(list_price)  # cursor off the field
    discounted = hud.shop_price(obs, near_ui, "DartMonkey")
    assert discounted < list_price
    poor = dataclasses.replace(obs, me=dataclasses.replace(obs.me, cash=discounted))
    assert hud.button("shop:DartMonkey", poor, near_ui).enabled
    assert not hud.button("shop:DartMonkey", poor, far_ui).enabled


def test_run_ui_wires_the_pricer(pg, gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.players.idle import IdlePlayer
    from bloonsim.ui.app import UiOptions, run_ui

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",))), seed=1)
    got = {}

    def script(frame, app):
        got["pricer"] = app.hud.pricer
        got["driver"] = app.driver

    run_ui(cfg, IdlePlayer(), gd, UiOptions(scale=1.0), max_frames=1, script=script)
    assert got["pricer"] == got["driver"].price
