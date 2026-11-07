"""Margin options: the option rows, the mask on planted cash levels, the
payout clock, the priority policy; the arbiter split and the margin arbiter digest-equal on the headless matches;
the GATE refusal on a planted unsafe build; the ``selfplay`` preset's thinks; the feature vectors."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.behaviour.options import (KIND_INDEX, MAX_OPTIONS, OPTION_KINDS, MarginInputs, Option, PriorityPolicy,
                                        argmax_choice, enumerate_options, log_softmax, option_end, option_mask,
                                        payout_after)


# ------------------------------------------------------------------------------------------------------------------
# options, mask, clock, priority policy (pure)
# ------------------------------------------------------------------------------------------------------------------

def _menu():
    def so(bs, cost, inc):
        return SimpleNamespace(bloonset=bs, cost=cost, income_change=inc, unlocked=True, camo_cost=None,
                               regrow_cost=None)
    return (so("GrouppedReds", 25.0, 1.0), so("GrouppedBlues", 40.0, 1.5), so("GrouppedGreens", 60.0, 2.0),
            so("GrouppedYellows", 100.0, 3.0))


class _Line:
    index = 4
    urgent = False

    def cost(self, obs, knowledge):
        return 350.0


def _cands(with_line=True):
    eco = SimpleNamespace(bloonsets=("GrouppedReds", "GrouppedBlues", "GrouppedGreens", "GrouppedYellows"))
    return SimpleNamespace(line=_Line() if with_line else None, eco=eco)


def _build(label, cost):
    return Option(kind="build", key=f"build:{label}", cost=cost, actions=("a",), label=label)


def test_enumeration_slots_and_cap():
    obs = SimpleNamespace(send_menu=_menu())
    opts = enumerate_options(obs, _cands(), knowledge=SimpleNamespace(send_occupancy_s={}),
                             builds=[_build("b1", 100.0), _build("b2", 200.0), _build("b3", 300.0)])
    assert [o.key for o in opts] == ["line_eco", "line:4", "eco:GrouppedReds", "eco:GrouppedBlues",
                                     "eco:GrouppedGreens", "build:b1", "build:b2", "build:b3", "bank:1", "bank:3"]
    assert len(opts) == MAX_OPTIONS and opts[1].cost == 350.0 and opts[2].cost == 25.0
    save = SimpleNamespace(source="10xBlack|allout", amount=900.0)
    opts = enumerate_options(obs, _cands(), save=save, knowledge=None,
                             builds=[_build("b1", 100.0), _build("b2", 200.0), _build("b3", 300.0)])
    keys = [o.key for o in opts]
    assert keys[:2] == ["line_eco", "save:10xBlack|allout"] and "build:b3" not in keys
    assert keys[-2:] == ["bank:1", "bank:3"] and len(opts) == MAX_OPTIONS
    assert OPTION_KINDS == ("line_eco", "eco", "line", "build", "bank", "save")


@pytest.mark.parametrize("free,eco_free,want", [
    (0.0, 0.0, [1, 1, 0, 0, 0, 0, 0, 1, 1]),  # ``line`` holds until its step is affordable: valid at 0
    (50.0, 30.0, [1, 1, 1, 0, 0, 0, 0, 1, 1]),
    (150.0, 45.0, [1, 1, 1, 1, 0, 1, 0, 1, 1]),
    (500.0, 500.0, [1, 1, 1, 1, 1, 1, 1, 1, 1]),
])
def test_mask_on_planted_cash_levels(free, eco_free, want):
    obs = SimpleNamespace(send_menu=_menu())
    opts = enumerate_options(obs, _cands(), knowledge=None, builds=[_build("b1", 100.0), _build("b2", 200.0)])
    m = option_mask(opts, MarginInputs(free=free, eco_free=eco_free, queue_cap=2, eco_licence=True, eco_open=True,
                                       line_open=True))
    assert m.shape == (MAX_OPTIONS,) and m.dtype == bool
    assert [int(x) for x in m[:len(opts)]] == want and not m[len(opts):].any()


def test_mask_eco_licence_queue_and_line():
    obs = SimpleNamespace(send_menu=_menu())
    opts = enumerate_options(obs, _cands(), knowledge=None)
    base = dict(free=1000.0, eco_free=1000.0, queue_cap=2, eco_licence=True, eco_open=True, line_open=True)
    eco = [i for i, o in enumerate(opts) if o.kind == "eco"]
    for k, v in (("eco_licence", False), ("eco_open", False), ("queue_cap", 0)):
        m = option_mask(opts, MarginInputs(**{**base, k: v}))
        assert not m[eco].any() and m[0], k
    m = option_mask(opts, MarginInputs(**{**base, "line_open": False}))
    assert not m[[i for i, o in enumerate(opts) if o.kind == "line"]].any()


def test_payout_clock():
    pays = (360, 720, 1080, 1440)
    assert payout_after(pays, 100) == 360 and payout_after(pays, 360) == 720 and payout_after(pays, 100, 3) == 1080
    assert payout_after(pays, 1400, 3) == 1440 + 2 * 360 and payout_after((), 100, 2) == 820
    assert option_end(Option("line_eco", "line_eco"), pays, 10) == 360
    assert option_end(Option("bank", "bank:3", payouts=3), pays, 10) == 1080
    assert option_end(Option("build", "build:x"), pays, 10) == 720
    assert option_end(Option("save", "save:x"), pays, 10) is None


def test_priority_policy_and_choice():
    k = MAX_OPTIONS
    ox = np.zeros((k, 24), dtype=np.float32)
    kinds = ["line_eco", "save", "line", "eco", "bank", "bank"]
    for i, kd in enumerate(kinds):
        ox[i, KIND_INDEX[kd]] = 1.0
    mask = np.zeros(k, dtype=bool)
    mask[: len(kinds)] = True
    pol = PriorityPolicy()
    logits, value = pol.score(np.zeros(8, np.float32), ox, mask)
    assert value is None and logits.dtype == np.float32 and argmax_choice(logits, mask) == 1
    assert np.isneginf(logits[len(kinds):]).all() and logits[0] == -1.0
    mask[1] = False  # no save: line_eco
    logits, _ = pol.score(np.zeros(8, np.float32), ox, mask)
    assert argmax_choice(logits, mask) == 0 and logits[0] == 0.0
    lp = log_softmax(logits, mask)
    assert np.isneginf(lp[~mask]).all() and abs(float(np.exp(lp[mask].astype(np.float64)).sum()) - 1.0) < 1e-5


# ------------------------------------------------------------------------------------------------------------------
# the arbiter split and the margin arbiter: digest-equal on the headless matches of tests/decision
# ------------------------------------------------------------------------------------------------------------------

def _actions_helpers():
    import importlib.util
    import pathlib

    path = pathlib.Path(__file__).with_name("test_actions.py")
    spec = importlib.util.spec_from_file_location("_test_actions_helpers", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_A = _actions_helpers()


PINNED_NAMES_SHA = "fe3c3c87e7f2eb9d"  # s1 + o1 names; a change is a new FEATURES_VERSION / OPTION_FEATURES_VERSION
