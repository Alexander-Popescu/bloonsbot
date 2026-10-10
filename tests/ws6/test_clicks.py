"""Synthetic clicks and keys produce exactly the expected Actions (and sim-only controls produce none)."""

from __future__ import annotations

import pytest
from ws6_helpers import make_obs, pickup, tower

from bloonsim.match.actions import (ActionResult, ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower,
                                    SendBloons, SetTargeting, UpgradeTower, WithdrawBank)
from bloonsim.match.observation import PowerView
from bloonsim.ui.hud import Hud, UiState
from bloonsim.ui.human import HumanPlayer


@pytest.fixture()
def hud(catalog):
    return Hud(catalog=catalog)


def click(hud, obs, ui, key):
    b = hud.button(key, obs, ui)
    assert b is not None, key
    return hud.handle_click(b.center, obs, ui)


def field_px(hud, side, x, y):
    return hud.transform.to_screen(side, x, y)


def test_place_tower(hud, catalog):
    obs, ui = make_obs(catalog, cash=650), UiState()
    assert click(hud, obs, ui, "shop:DartMonkey") == []
    assert ui.placing == "DartMonkey"
    px = field_px(hud, "left", 130, 160)
    _, x, y = hud.transform.to_map(*px)
    assert hud.handle_click(px, obs, ui) == [PlaceTower("DartMonkey", x, y)]
    assert (x, y) == (130.0, 160.0)
    assert ui.placing is None
    # nothing more on a second click
    assert hud.handle_click(px, obs, ui) == []


def test_place_on_opponent_side_does_nothing(hud, catalog):
    obs, ui = make_obs(catalog), UiState()
    click(hud, obs, ui, "shop:DartMonkey")
    assert hud.handle_click(field_px(hud, "right", 100, 100), obs, ui) == []
    assert ui.placing == "DartMonkey"


def test_shift_keeps_placing_and_my_side_can_be_right(hud, catalog):
    obs, ui = make_obs(catalog, cash=5000, my_side="right"), UiState(shift=True)
    click(hud, obs, ui, "shop:TackTower")
    a1 = hud.handle_click(field_px(hud, "right", 50, 60), obs, ui)
    ui.shift = True
    a2 = hud.handle_click(field_px(hud, "right", 80, 60), obs, ui)
    assert a1 == [PlaceTower("TackTower", 50.0, 60.0)] and a2 == [PlaceTower("TackTower", 80.0, 60.0)]
    assert hud.handle_click(field_px(hud, "left", 80, 60), obs, ui) == []


def test_unaffordable_tower_is_greyed_but_still_placeable(hud, catalog):
    """The button greys out, but the UI never refuses: the match checks current cash."""
    obs, ui = make_obs(catalog, cash=100), UiState()
    assert not hud.button("shop:BananaFarm", obs, ui).enabled
    assert click(hud, obs, ui, "shop:BananaFarm") == []
    assert ui.placing == "BananaFarm"
    assert hud.handle_click(field_px(hud, "left", 200, 260), obs, ui) == [PlaceTower("BananaFarm", 200.0, 260.0)]


def test_stale_observation_never_blocks_an_action(hud, catalog):
    """With an Observation that says "no cash, nothing unlocked, powers on cooldown, no uses", every control
    still emits its action: the newest state may allow it, and the match's rejection drives the message."""
    t = tower(21, "DartMonkey", 130, 160, p1=4, p2=2)
    powers = (PowerView("TowerPower_Boost", 0, 25.0), PowerView("BloonPower_Boost", 3, 0.01),
              PowerView("TrackPower_RedHotSpikes", 3, 0.0))
    obs, ui = make_obs(catalog, cash=0, towers=[t], unlocked=False, powers=powers), UiState(selected_tower=21)
    assert click(hud, obs, ui, "up:0") == [UpgradeTower(21, 0)]
    assert click(hud, obs, ui, "up:1") == [UpgradeTower(21, 1)]
    assert click(hud, obs, ui, "send:ZOMGGroup1") == [SendBloons("ZOMGGroup1")]
    assert click(hud, obs, ui, "power:TowerPower_Boost") == [ActivatePower("TowerPower_Boost")]
    assert hud.handle_key("6", obs, ui) == [ActivatePower("BloonPower_Boost")]
    assert ui.messages == []  # no client-side refusal messages
    rejected = ActionResult(obs.tick, 0, 9, UpgradeTower(21, 0), False, RejectReason.MAX_TIER)
    hud.observe(obs, ui, results=[rejected])
    assert ui.messages == ["UpgradeTower: max tier"]


def test_select_upgrade_sell_target(hud, catalog):
    t = tower(7, "DartMonkey", 130, 160, targeting="First")
    obs, ui = make_obs(catalog, cash=5000, towers=[t]), UiState()
    assert hud.handle_click(field_px(hud, "left", 132, 158), obs, ui) == []
    assert ui.selected_tower == 7
    assert click(hud, obs, ui, "up:0") == [UpgradeTower(7, 0)]
    assert click(hud, obs, ui, "up:1") == [UpgradeTower(7, 1)]
    assert click(hud, obs, ui, "target") == [SetTargeting(7, "Last")]
    assert click(hud, obs, ui, "sell") == [SellTower(7)]
    assert ui.selected_tower is None
    # clicking empty grass deselects
    hud.handle_click(field_px(hud, "left", 132, 158), obs, ui)
    assert hud.handle_click(field_px(hud, "left", 20, 20), obs, ui) == [] and ui.selected_tower is None


def test_upgrade_buttons_grey_out_without_cash_or_path(hud, catalog):
    t = tower(3, "DartMonkey", 130, 160, p1=4, p2=2)
    obs, ui = make_obs(catalog, cash=50, towers=[t]), UiState(selected_tower=3)
    assert not hud.button("up:0", obs, ui).enabled  # path 1 maxed
    assert not hud.button("up:1", obs, ui).enabled  # 4/3 is not a legal combo
    t2 = tower(4, "DartMonkey", 130, 160)
    obs2, ui2 = make_obs(catalog, cash=50, towers=[t2]), UiState(selected_tower=4)
    assert not hud.button("up:0", obs2, ui2).enabled  # $90 > $50
    assert hud.button("up:0", make_obs(catalog, cash=90, towers=[t2]), ui2).enabled


def test_withdraw_button_only_with_a_bank(hud, catalog):
    farm = tower(5, "BananaFarm", 200, 260, p1=0, p2=3, targeting=None)
    obs, ui = make_obs(catalog, cash=0, towers=[farm]), UiState(selected_tower=5)
    assert hud.button("target", obs, ui) is None
    assert click(hud, obs, ui, "withdraw") == [WithdrawBank(5)]
    plain = tower(6, "BananaFarm", 200, 260, targeting=None)
    obs2 = make_obs(catalog, towers=[plain])
    assert hud.button("withdraw", obs2, UiState(selected_tower=6)) is None


def test_sends_with_camo_and_regrow(hud, catalog):
    obs, ui = make_obs(catalog, cash=10000), UiState()
    assert click(hud, obs, ui, "send:RedGroup1") == [SendBloons("RedGroup1", camo=False, regrow=False)]
    assert click(hud, obs, ui, "toggle:camo") == [] and ui.camo_toggle
    assert click(hud, obs, ui, "send:BlueGroup1") == [SendBloons("BlueGroup1", camo=True, regrow=False)]
    click(hud, obs, ui, "toggle:regrow")
    assert click(hud, obs, ui, "send:PinkSpaced1") == [SendBloons("PinkSpaced1", camo=True, regrow=True)]
    # MOAB-class has no camo/regrow: greyed while a toggle is on (the match decides)
    assert not hud.button("send:MOABGroup1", obs, ui).enabled


def test_sends_locked_or_unaffordable_are_greyed(hud, catalog):
    obs, ui = make_obs(catalog, cash=10000, unlocked=False), UiState()
    assert not hud.button("send:RedGroup1", obs, ui).enabled
    obs2 = make_obs(catalog, cash=10)
    assert not hud.button("send:RedGroup1", obs2, UiState()).enabled
    assert hud.button("send:RedGroup1", make_obs(catalog, cash=25), UiState()).enabled


def test_send_menu_has_every_send_in_two_rows(hud, catalog):
    obs, ui = make_obs(catalog), UiState()
    keys = [b.key for b in hud.buttons(obs, ui) if b.key.startswith("send:")]
    assert len(keys) == len(obs.send_menu) == 25
    ys = sorted({b.rect[1] for b in hud.buttons(obs, ui) if b.key.startswith("send:")})
    assert len(ys) == 2


def test_powers_instant_and_placed(hud, catalog):
    obs, ui = make_obs(catalog), UiState()
    assert click(hud, obs, ui, "power:TowerPower_Boost") == [ActivatePower("TowerPower_Boost")]
    assert click(hud, obs, ui, "power:BloonPower_Boost") == [ActivatePower("BloonPower_Boost")]
    assert click(hud, obs, ui, "power:TrackPower_RedHotSpikes") == []
    assert ui.placing_power == "TrackPower_RedHotSpikes"
    assert hud.handle_click(field_px(hud, "left", 208, 20), obs, ui) == [
        ActivatePower("TrackPower_RedHotSpikes", x=208.0, y=20.0)]
    assert ui.placing_power is None


def test_powers_not_ready_or_used_up_are_greyed(hud, catalog):
    powers = (PowerView("TowerPower_Boost", 3, 12.0), PowerView("BloonPower_Boost", 0, 0.0),
              PowerView("TrackPower_RedHotSpikes", 3, 0.0))
    obs, ui = make_obs(catalog, powers=powers), UiState()
    assert not hud.button("power:TowerPower_Boost", obs, ui).enabled
    assert not hud.button("power:BloonPower_Boost", obs, ui).enabled
    assert hud.button("power:TrackPower_RedHotSpikes", obs, ui).enabled


def test_hotkeys(hud, catalog):
    t = tower(9, "DartMonkey", 130, 160, targeting="Strong")
    obs, ui = make_obs(catalog, cash=5000, towers=[t]), UiState()
    assert hud.handle_key("5", obs, ui) == [ActivatePower("TowerPower_Boost")]
    assert hud.handle_key("6", obs, ui) == [ActivatePower("BloonPower_Boost")]
    assert hud.handle_key("7", obs, ui) == [] and ui.placing_power == "TrackPower_RedHotSpikes"
    assert hud.handle_key("escape", obs, ui) == [] and ui.placing_power is None
    assert hud.handle_key("2", obs, ui) == [] and ui.placing == "TackTower"
    assert hud.handle_key("escape", obs, ui) == [] and ui.placing is None
    ui.selected_tower = 9
    assert hud.handle_key(",", obs, ui) == [UpgradeTower(9, 0)]
    assert hud.handle_key(".", obs, ui) == [UpgradeTower(9, 1)]
    assert hud.handle_key("tab", obs, ui) == [SetTargeting(9, "First")]  # Strong wraps to First
    assert hud.handle_key("backspace", obs, ui) == [SellTower(9)]


def test_sim_controls_emit_no_actions(hud, catalog):
    obs, ui = make_obs(catalog), UiState()
    assert click(hud, obs, ui, "speed:4") == [] and ui.speed == 4.0 and not ui.paused
    assert click(hud, obs, ui, "speed:0") == [] and ui.paused
    assert hud.handle_key("space", obs, ui) == [] and not ui.paused
    assert hud.handle_key("]", obs, ui) == [] and ui.speed == 8.0
    assert hud.handle_key("]", obs, ui) == [] and ui.speed == 8.0
    assert hud.handle_key("[", obs, ui) == [] and ui.speed == 4.0


def test_match_over_blocks_actions(hud, catalog):
    obs, ui = make_obs(catalog, match_over=True), UiState()
    assert click(hud, obs, ui, "send:RedGroup1") == []
    assert click(hud, obs, ui, "power:TowerPower_Boost") == []


def test_purchase_order_and_rejections_from_results(hud, catalog):
    t = tower(11, "DartMonkey", 130, 160)
    res = (ActionResult(100, 0, 1, PlaceTower("DartMonkey", 130, 160), True, None, {"tower_id": 11}),
           ActionResult(101, 0, 2, UpgradeTower(11, 1), True),
           ActionResult(102, 0, 3, UpgradeTower(11, 0), True),
           ActionResult(103, 0, 4, SendBloons("ZOMGGroup1"), False, RejectReason.SEND_LOCKED))
    obs, ui = make_obs(catalog, towers=[t], action_results=res), UiState()
    hud.observe(obs, ui)
    hud.observe(obs, ui)  # same tick: folded once
    assert ui.upgrade_orders == {11: [1, 0]}
    assert ui.messages == ["SendBloons: send locked"]


def test_hover_collects_bananas_once_per_position(catalog):
    obs = make_obs(catalog, pickups=[pickup(40, 100.0, 100.0)])
    h = HumanPlayer()
    assert h.hover(("left", 104.0, 98.0), obs) == CollectAt(104.0, 98.0)
    assert h.hover(("left", 104.0, 98.0), obs) is None  # same spot: no repeat
    assert h.hover(("left", 101.0, 99.0), obs) == CollectAt(101.0, 99.0)  # pointer moved over it again
    assert h.hover(("left", 150.0, 150.0), obs) is None  # not over a pickup
    assert h.hover(("right", 100.0, 100.0), obs) is None  # opponent side
    assert h.act(obs) == (CollectAt(104.0, 98.0), CollectAt(101.0, 99.0))
    assert h.act(obs) == ()
