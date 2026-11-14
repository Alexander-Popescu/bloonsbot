"""WS1: powers (WORK_BREAKDOWN §2 WS1 "Powers")."""

from __future__ import annotations

import pytest

from bloonsim.data.powers import usable_powers
from bloonsim.data.rules import compose_rules


@pytest.mark.conformance
def test_usable_powers(gd, game_data_root):
    assert len(gd.powers) == 78  # CacheList
    default_bans = compose_rules(game_data_root, "Assault", "Default").banned_powers
    assert len(usable_powers(gd.powers, default_bans)) == 65
    assert not gd.powers["BLANK"].is_assault_category and not gd.powers["TestPower"].is_assault_category
    for name in gd.rules.forced_powers:
        assert name in usable_powers(gd.powers, gd.rules.banned_powers)


@pytest.mark.conformance
def test_boosts_only_powers(gd):
    tb = gd.powers["TowerPower_Boost"]
    assert (tb.count, tb.max_cooldown, tb.min_cooldown) == (3, 30, 15)
    assert (tb.category, tb.placement_mode, tb.targeting_side) == ("Tower", "InstantUse", "Self")
    assert (tb.tower_type, tb.weapon) == ("TowerPower", "TowerPower_Boost.weapon")
    bb = gd.powers["BloonPower_Boost"]
    assert bb.min_cooldown == 10 and bb.targeting_side == "Opponent"
    rhs = gd.powers["TrackPower_RedHotSpikes"]
    assert (rhs.max_cooldown, rhs.min_cooldown, rhs.count) == (0, 0, 3)
    assert rhs.placement_mode == "Tower" and rhs.tower_type == "TrackPower_RedHotSpikes" and rhs.weapon is None
    assert ("TowerPower", "TowerPower_Boost.weapon") in gd.weapons
    assert ("TrackPower_RedHotSpikes", "TrackPower_RedHotSpikes.weapon") in gd.weapons


@pytest.mark.conformance
def test_has_initial_cooldown_only_shield_false(gd):
    assert [n for n, p in gd.powers.items() if not p.has_initial_cooldown] == ["TrackPower_Shield"]


def test_power_fields(gd):
    ss = gd.powers["TrackPower_SpikeStorm"]
    assert ss.placement_position == (120.0, 160.0)
    assert gd.powers["TrackPower_Shield"].requires_unlocked == "TrackPower_Juggerlanche"
    assert gd.powers["TrackPower_Shield"].requires_unlocked_all == ("TrackPower_Juggerlanche",)
    assert gd.powers["EconomyPower_EcoBoost"].requires_unlocked is None  # [] in the file
