"""[react-eco] E10 match 9b fix 4: his eco groups are not a rush. $11,200 of reaction upgrades went out in rounds 5-20
on the rbe>=60 trigger against his Blue / Green / Yellow / Pink eco groups (he never rushed). A window made only of
the plain eco groups below ``ReactionConfig.eco_stream_max_rbe`` arms targeting only; a spaced set, a window at the
cap or a leak then fires the skipped purchases at once (they never counted as fired)."""

from __future__ import annotations

import pytest

from bloonsim.decision.reactions import Reaction, ReactionConfig, ReactionPolicy, ReactionView
from bloonsim.match.actions import SetTargeting, UpgradeTower

pytestmark = pytest.mark.needs_game_data

TGT = SetTargeting(1, "Strong")
UP = UpgradeTower(2, 0)


def _policy(gd, cap: float) -> ReactionPolicy:
    p = ReactionPolicy(gd, 1, ReactionConfig(eco_stream_max_rbe=cap, delay_ticks=0))
    p.arm([Reaction("target:1", "target", (TGT,), 0.0), Reaction("up:2", "upgrades", (UP,), 1.0, cost=300.0)], 0)
    return p


def test_an_eco_group_window_arms_targeting_only_then_a_spaced_set_fires_the_purchase(gd):
    p = _policy(gd, 600.0)
    assert p.decide(ReactionView(tick=10, lives=150, started=(100,), names=("PinkGroup1",))) == [TGT]
    assert p.eco_only and "up:2" not in p.fired_keys
    assert p.decide(ReactionView(tick=20, lives=150, started=(40,), names=("BlueGroup1",))) == []
    # the window turns into a rush (a spaced set): the skipped upgrade goes out at once, the targeting not again
    assert p.decide(ReactionView(tick=30, lives=150, started=(90,), names=("PinkSpaced1",))) == [UP]
    assert not p.eco_only and "up:2" in p.fired_keys


def test_a_leak_during_the_eco_stream_fires_the_full_reaction(gd):
    p = _policy(gd, 600.0)
    assert p.decide(ReactionView(tick=10, lives=150, started=(100,), names=("YellowGroup1",))) == [TGT]
    assert p.decide(ReactionView(tick=20, lives=149)) == [UP]


def test_an_eco_window_at_the_cap_is_a_rush(gd):
    p = _policy(gd, 600.0)
    assert p.decide(ReactionView(tick=10, lives=150, started=(700,), names=("PinkGroup1",))) == [TGT, UP]


def test_cap_off_keeps_the_old_rule(gd):
    p = _policy(gd, 0.0)
    assert p.decide(ReactionView(tick=10, lives=150, started=(100,), names=("PinkGroup1",))) == [TGT, UP]
