"""The fork order prior (``behaviour/forkprior.py``; ``decision/forkprior.py`` until 2026-11-07).

Checked:

* default byte-equal: the default behaviour's ``PlanPrior`` is main's (fields, repr, hash of the behaviour);
* ``context_features``: 24 named floats, hand-checked on the B3 ``base`` board;
* ``learned_order``: the floor keeps its slots, the rest by score, ties by the cheap rank.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2] / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

ME = 1
DEFAULT_HASH = "a4dba4d0be6a2d4275e085e050090e6123c5013e6e4d65301f9bb416c4f48c8f"


def test_default_prior_is_mains():
    from bloonsim.behaviour.spec import PlanPrior, load_behaviour
    from bloonsim.rush.lattice import DEFAULT_PRIOR

    d = load_behaviour("default")
    assert d.hash == DEFAULT_HASH
    pp = d.plan_prior
    assert pp == PlanPrior() == DEFAULT_PRIOR and hash(pp) == hash(PlanPrior())
    assert (pp.mode, pp.floor, pp.ctx, pp.net, pp.fn) == ("formula", "tags", None, None, None)
    assert repr(pp) == "PlanPrior(speed_w=0.25, boost_mult=1.15, fn_hash='')"  # main's repr
    assert pp.bind((1.0,) * 24) is pp  # a formula prior ignores the context


@pytest.mark.needs_game_data
def test_context_features_by_hand_on_b3_base(gd):
    from tests.fork import test_vulnfinder as tv

    from bloonsim.analysis._core import TOWER_BOOST
    from bloonsim.behaviour import forkprior as fp
    from bloonsim.decision.reactions import RED_HOT_SPIKES
    from bloonsim.match import powers as mp

    assert (fp.TOWER_BOOST, fp.RED_HOT_SPIKES) == (TOWER_BOOST, RED_HOT_SPIKES)
    assert len(fp.CONTEXT_NAMES) == fp.N_CONTEXT == 24 and fp.N_FEATURES == 32
    ms = tv.board(gd, "base")
    for side in (0, 1):
        c = fp.context_features(ms, side, gd)
        assert len(c) == 24 and all(isinstance(x, float) for x in c)
        f = dict(zip(fp.CONTEXT_NAMES, c))
        assert f["round"] == pytest.approx(ms.sides[side].round.round / 30.0)
        assert f["lives"] == pytest.approx(ms.players[side].lives / 150.0)
        assert f["cash"] == pytest.approx(ms.players[side].cash / 5000.0, rel=1e-6)
        towers = [t for t in ms.sides[side].towers.values() if t.kind == "tower"]
        assert f["farms"] == pytest.approx(sum(t.type_name == "BananaFarm" for t in towers) / 4.0)
        chips = [t for t in towers if t.type_name == "Bloonchipper"]
        assert chips, "the meta board has a Bloonchipper"
        assert f["Bloonchipper.count"] == pytest.approx(len(chips) / 4.0)
        assert f["Bloonchipper.max_tier"] == pytest.approx(max(max(t.p1, t.p2) for t in chips) / 4.0)
        t = mp.tracker(ms, side, TOWER_BOOST)
        assert f["tb_uses_left"] == pytest.approx(min(3, t.max_uses - t.uses) / 3.0)
        assert f["tb_ready"] == (1.0 if mp.is_ready(ms, gd, side, TOWER_BOOST) else 0.0)
    rhs = tv.board(gd, "rhs")  # the Tower Boost uses exhausted on our side
    assert dict(zip(fp.CONTEXT_NAMES, fp.context_features(rhs, ME, gd)))["tb_uses_left"] == 0.0


def test_learned_order_floor_and_ties():
    from types import SimpleNamespace as N

    from bloonsim.behaviour.forkprior import floor_slots, learned_order

    a, b, c = frozenset({"camo"}), frozenset(), frozenset({"regrow"})
    plans = [N(k="p0", level=0, tags=b), N(k="p1", level=0, tags=a), N(k="p2", level=0, tags=c),
             N(k="p3", level=0, tags=b), N(k="p4", level=1, tags=a), N(k="p5", level=1, tags=frozenset({"x"})),
             N(k="p6", level=0, tags=a)]
    assert floor_slots(plans, "tags") == [0, 1, 2]  # the first of every tag set at level 0
    assert floor_slots(plans, "2") == [0, 1] and floor_slots(plans, 0) == [] and floor_slots(plans, "99") == list(
        range(7))
    with pytest.raises(ValueError):
        floor_slots(plans, "most")
    s = [0.0, 0.0, 0.0, 1.0, 5.0, 5.0, 3.0]
    assert [p.k for p in learned_order(plans, s, "tags")] == ["p0", "p1", "p2", "p4", "p5", "p6", "p3"]
    assert [p.k for p in learned_order(plans, s, "0")] == ["p4", "p5", "p6", "p3", "p0", "p1", "p2"]
    assert [p.k for p in learned_order(plans, [1.0] * 7, "0")] == [p.k for p in plans]  # ties: the cheap rank
    with pytest.raises(ValueError):
        learned_order(plans, s[:3])
