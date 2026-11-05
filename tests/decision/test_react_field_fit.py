"""[react-field-fit / react-scan-first] e10_match12 fix 5: a camo rush (Zebra+C+R, t16563) answered with nine Chipper
tiers while the scan's holding purchase `up:Monkey#44.1->32 $550: loses 10 vs 138` (the Ace's camo tier) queued
behind them; 132 lives lost. A reaction's purchases that cannot pop the field's camo / lead are dropped (the game
data: ``player.tower_damage``), and the scan's holding purchase goes first. Fake board, real game data, no forks."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.reactions import (Reaction, ReactionConfig, ReactionPolicy, ReactionView, field_fit,
                                         pop_props, tower_pops)
from bloonsim.match.actions import UpgradeTower

pytestmark = pytest.mark.needs_game_data

ACE, CH1, CH2 = 44, 844, 1435  # the m12 ids: Ace 1-0, two Chippers 0-0


def _ms():
    towers = {ACE: SimpleNamespace(type_name="MonkeyAce", upgrade_seq=(0,)),
              CH1: SimpleNamespace(type_name="Bloonchipper", upgrade_seq=()),
              CH2: SimpleNamespace(type_name="Bloonchipper", upgrade_seq=())}
    return SimpleNamespace(sides={1: SimpleNamespace(towers=towers)})


#: the cheapest-first chain shape of the m12 reaction (Chipper tiers around the Ace's path-2 tiers)
CHAIN = (UpgradeTower(CH1, 0), UpgradeTower(CH2, 0), UpgradeTower(ACE, 1), UpgradeTower(CH1, 1),
         UpgradeTower(CH2, 1), UpgradeTower(ACE, 1), UpgradeTower(ACE, 0))
PRICES = (300.0, 300.0, 200.0, 400.0, 400.0, 350.0, 650.0)


def _policy(gd, chain=CHAIN, prices=PRICES):
    pops = pop_props(_ms(), gd, 1, chain)
    p = ReactionPolicy(gd, 1, ReactionConfig(delay_ticks=0, min_rbe=30.0))
    p.arm([Reaction("upgrades", "upgrades", chain, 1.0, cost=sum(prices), cash_need=prices[0], prices=prices,
                    pops=pops)], 0)
    return p


def _fire(p, field):
    # 20 x PinkSpaced1 camo on the field (rbe 100 > the 30 gate)
    return p.decide(ReactionView(tick=10, lives=142, started=(100,), names=("PinkSpaced1",), field=field))


def test_data_chipper_sees_camo_only_on_path_2_and_pops_lead(gd):
    assert tower_pops(gd, "Bloonchipper", 3, 0) == (False, True)
    assert tower_pops(gd, "Bloonchipper", 0, 1)[0] is True
    assert tower_pops(gd, "MonkeyAce", 1, 1) == (False, True)
    assert tower_pops(gd, "MonkeyAce", 1, 2)[0] is True
    assert tower_pops(gd, "MonkeyAce", 2, 0) == (False, False)


def test_camo_field_first_order_is_the_ace_path_2_tier_no_chipper_path_1_tier(gd):
    out = _fire(_policy(gd), (True, False))
    assert out[0] == UpgradeTower(ACE, 1)
    assert UpgradeTower(CH1, 0) not in out and UpgradeTower(CH2, 0) not in out  # x-0 Chippers see no camo
    assert UpgradeTower(ACE, 0) not in out  # Ace 2-0 sees no camo
    assert out == [UpgradeTower(ACE, 1), UpgradeTower(CH1, 1), UpgradeTower(CH2, 1), UpgradeTower(ACE, 1)]


def test_scan_hold_goes_first_and_its_copies_leave_the_chain(gd):
    p = _policy(gd)
    p.scan_hold_actions = (UpgradeTower(ACE, 1), UpgradeTower(ACE, 1))
    out = _fire(p, (True, False))
    assert out == [UpgradeTower(ACE, 1), UpgradeTower(ACE, 1), UpgradeTower(CH1, 1), UpgradeTower(CH2, 1)]
    assert p.issued_fix == p.scan_hold_actions
    assert any("scan hold first" in e.what for e in p.log)


def test_lead_field_drops_the_ace_tier_that_cannot_pop_lead(gd):
    # the data: Chippers pop lead at every tier, so the non-lead purchase here is the Ace's 2-0
    out = _fire(_policy(gd), (False, True))
    assert UpgradeTower(ACE, 0) not in out
    assert out[:2] == [UpgradeTower(CH1, 0), UpgradeTower(CH2, 0)]


def test_plain_field_keeps_the_chain(gd):
    assert _fire(_policy(gd), (False, False)) == list(CHAIN)
    assert _fire(_policy(gd), None) == list(CHAIN)


def test_field_fit_rule():
    assert field_fit((True, False), (True, True)) and not field_fit((False, False), (True, False))
    assert field_fit(None, (True, False)) and field_fit((False, False), None)
