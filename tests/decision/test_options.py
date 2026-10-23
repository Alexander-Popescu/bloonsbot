"""Margin options (branch ``train-macro``; G4 plan §3.7): the option rows, the mask on planted cash levels, the
payout clock, the priority policy; the arbiter split and the margin arbiter digest-equal on the headless matches;
the GATE refusal on a planted unsafe build; the ``selfplay`` preset's thinks; the feature vectors."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.decision.options import (KIND_INDEX, MAX_OPTIONS, OPTION_KINDS, MarginInputs, Option, PriorityPolicy,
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
#: the variants: behaviour overrides of the default (``margin_mode`` is not a key of ``default.json``: §4.2, read with
#: ``.get``; a ``b:`` preset override needs an existing key, so the variants are built with ``with_params``)
MARGIN = {"arbiter.kind": "margin"}
ACT = {"arbiter.kind": "margin", "arbiter.margin_mode": "act"}


def _play_variant(gd, row, overrides):
    """``test_actions._play_fixture_match`` with p0's behaviour = default + ``overrides``."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.behaviour import behaviour_for
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.eval.players import BestResponsePlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    scfg = preset(row["p0"].split(":", 1)[1])
    p0 = SearchPlayer(scfg, gd=gd, behaviour=behaviour_for(scfg).with_params(overrides))
    p1 = BestResponsePlayer("killfinder", gd=gd) if row["p1"] == "br" else make_player(row["p1"], gd)
    ps = [p0, p1]
    cfg = MatchConfig(map_name="park", seed=row["seed"], core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    for i, p in enumerate(ps):
        if hasattr(p, "bind_match") and (i == 0 or row["p1"] == "br"):
            p.bind_match(m, i)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < row["until_round"]:
        drive(m, slots, 600)
    return m, ps


def _summary(m, ps):
    out = {"digest": m.digest(), "tick": int(m.tick)}
    for i, p in enumerate(ps):
        out[f"p{i}"] = {"by_kind": dict(p.stats["by_kind"])}
        if hasattr(p, "spend_trace"):
            out[f"p{i}"].update(orders=_A._sha(list(p.orders)), trace=_A._sha(list(p.spend_trace)),
                                stats=dict(p.spend_stats), gate=dict(p.kill_gate_stats),
                                records=_A._sha([{k: v for k, v in r.items() if k != "margin" and k != "arbiter"}
                                                 for r in p.spend_records]))
    return out


def _margin_runs(gd, row, variants):
    """The fixture match with p0 as given and with each variant suffix: the summaries and the players."""
    m, ps = _A._play_fixture_match(gd, row)
    base = _summary(m, ps)
    if row["p0"] == "search:default,defence=0":
        # the short fixture match is pinned; the four long ones are compared with the priority run of this process
        # only (in a fresh worktree their priority digests already differ from actions_digests.json on the base
        # commit: an environment difference, not this branch, see docs/training/MACRO.md)
        assert base["digest"] == row["digest"] and base["tick"] == row["tick"]
    outs = []
    for ov in variants:
        mv, pv = _play_variant(gd, row, ov)
        outs.append((_summary(mv, pv), pv))
    return base, outs


def _check_margin(gd, row):
    base, outs = _margin_runs(gd, row, (MARGIN, ACT))
    (shadow, ps), (act, pa) = outs
    assert shadow == base and act == base  # emitted actions, orders, traces, stats: the priority path
    for players, mode in ((ps, "shadow"), (pa, "act")):
        p = players[0]
        assert p.arbiter.name == "margin"
        margins = [r["margin"] for r in p.spend_records if "margin" in r]
        assert margins, mode
        for mg in margins:
            assert mg["mode"] == mode and mg["policy"] == {"name": "priority", "model_hash": ""}
            assert mg["choice"] == mg["priority_choice"] and mg["options"][0]["key"] == "line_eco"
            assert mg["boundary"] in ("start", "terminated", "preempted", "rush_event", "kill_hold",
                                      "threat_status", "invalid")
        # boundary records only: far fewer than the decisions
        assert len(margins) < len(p.spend_records)
    return pa[0]


@pytest.mark.needs_game_data
def test_margin_shadow_and_act_digest_equal_short(gd):
    """``search:default,defence=0`` vs ``meta`` to round 6: ``arbiter.kind=margin`` in ``shadow`` and in ``act``
    with the priority policy emit the priority actions (digest, orders, spend trace, spend stats and records equal
    to the priority arbiter's run in this process; the digest equal to ``actions_digests.json``); the ``margin``
    group is on boundary records only."""
    row = next(r for r in _A._fixture_rows() if r["p0"] == "search:default,defence=0")
    p = _check_margin(gd, row)
    rows = [r for r in p.option_log if r["kind"] == "margin"]
    assert rows and {r["event"] for r in rows} <= {"start", "end"}


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("p0,p1", [("search:default,attack=0", "meta"), ("search:default", "meta"),
                                   ("search:default", "br"), ("search:planner", "meta")])
def test_margin_shadow_and_act_digest_equal(gd, p0, p1):
    row = next(r for r in _A._fixture_rows() if r["p0"] == p0 and r["p1"] == p1)
    _check_margin(gd, row)
