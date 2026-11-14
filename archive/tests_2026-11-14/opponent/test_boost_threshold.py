"""2026-11-07 (arena_20261107T021257Z, owner: "doesn't predict opponent tower boost as rush defence"): every defender
type fires a Tower Boost it holds once the rush on its field reaches the type's fitted RBE threshold."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace as NS

from bloonsim.match.actions import ActivatePower
from bloonsim.opponent.policy import OpponentPolicy
from bloonsim.opponent.types import Menu, load_types


def _policy(dtype):
    menu = Menu(boost=ActivatePower("TowerPower_Boost"))
    return OpponentPolicy(dtype, menu, band=0, latency_ticks=0, spend_fraction=0.0, cash_now=0.0, sellable=0.0,
                          tick0=0, name="t")


def _view(tick, rbe):
    return NS(tick=tick, names=["PinkSpaced1"], started=[rbe], cash=0.0, results=(), towers=None)


def test_every_reacting_type_has_a_fitted_threshold():
    types = {t.name: t for t in load_types()}
    for name, t in types.items():
        if name.startswith("no_reaction"):
            assert t.boost_rbe is None
        else:
            assert t.boost_rbe is not None and t.boost_rbe > 0, name


def test_a_rush_above_the_threshold_draws_the_boost():
    t = next(t for t in load_types() if t.name == "upgrades_in_place")
    assert not t.boosts
    big = _policy(t).decide(_view(10, t.boost_rbe + 1.0))
    assert any(type(a).__name__ == "ActivatePower" for a in big), big
    small = _policy(t).decide(_view(10, t.boost_rbe - 1.0))
    assert not any(type(a).__name__ == "ActivatePower" for a in small), small


def test_boost_first_boosts_at_once():
    t = replace(next(t for t in load_types() if t.name == "boost_first"), boost_rbe=None)
    acts = _policy(t).decide(_view(10, 1.0))
    assert any(type(a).__name__ == "ActivatePower" for a in acts), acts
