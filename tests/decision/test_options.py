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


@pytest.mark.needs_game_data
def test_gate_refuses_a_planted_unsafe_build(gd):
    """The B3 ``rhs`` board (``test_vulnfinder``): 6 x regrow White Spaced is held only with Red Hot Spikes armed.
    A report that holds it with that set: the GATE query with no purchase holds (ok); with a planted option that
    sells our defence at the fork point (the post-option state cannot hold the plan) it refuses with the plan's
    verdict, within the fork budget."""
    import importlib.util
    import pathlib

    from bloonsim.decision.queries import Budget, Query, QuerySpec
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport
    from bloonsim.match.actions import SellTower

    path = pathlib.Path(__file__).with_name("test_vulnfinder.py")
    spec = importlib.util.spec_from_file_location("_test_vf_helpers", path)
    vf_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vf_mod)
    ms, pol, vf, cat = vf_mod.setup(gd, "rhs", 1100.0, track_fraction=vf_mod.RHS_TRACK)
    vf.close()
    me = vf_mod.ME
    plan, _ = vf_mod.plan_named(gd, ms, 1100.0, "6xWhiteSpaced1+r|allout")
    rs = (cat["RedHotSpikes"],)
    held = RushVuln(plan=plan, outcome=ForkOutcome(verdict="held", set_key="RedHotSpikes"), held_by="RedHotSpikes",
                    verdict="held")
    rep = VulnReport(tick=int(ms.tick), me=me, tolerance=0, armed=rs, vulns=[held], plans_total=1,
                     opp_cash=1100.0, gate_rbe=float(pol.cfg.min_rbe))
    assert rep.complete and rep.safe

    def gate(actions):
        params = dict(me=me, report=rep, policy=pol, actions=tuple(actions), plans=[plan], opp_cash=1100.0,
                      next_decision=int(ms.tick), period=vf_mod.PERIOD, armed_from=int(ms.tick))
        return Query.run(ms, QuerySpec("GATE", params, Budget(4, None), query_id=f"GATE@{ms.tick}"), gd=gd)

    ok = gate(())
    assert ok.answer.ok and ok.complete and ok.answer.rows[0][:2] == (plan.key, "held") and ok.forks == 1
    defence = [t.id for t in ms.sides[me].towers.values() if t.kind == "tower" and t.type_name == "Bloonchipper"]
    assert defence
    bad = gate([SellTower(i) for i in defence])
    assert not bad.answer.ok and bad.answer.rows[0][0] == plan.key and bad.answer.rows[0][1] != "held"
    assert bad.answer.reason.startswith(plan.key) and bad.forks == 1 and bad.fork_records[0].ids["role"] == "gate"


@pytest.mark.needs_game_data
def test_margin_refusal_takes_the_next_option(gd, monkeypatch):
    """A planted policy that prefers ``build:*``: the gate refuses it (planted verdict), the refusal is in the
    margin record with its gate row (query id, reason), the next valid option is taken, and the option row starts."""
    from bloonsim.decision.actions import MarginArbiter
    from bloonsim.decision.options import GateVerdict, Option

    p, ms, obs = _A._setup(gd, 10, 2000.0)
    p.arbiter = MarginArbiter()
    p.behaviour = p.behaviour.with_params({"arbiter.kind": "margin", "arbiter.margin_mode": "act"})
    p._threat_status = "safe"
    build = Option(kind="build", key="build:up:test", cost=100.0, actions=("x",), label="up:test")
    monkeypatch.setattr(p, "_margin_builds", lambda o: [build])
    monkeypatch.setattr(p, "_gate_check", lambda o, opt: GateVerdict(False, "planted: 6xWhite broken", "GATE@1", 2))

    class PreferBuild:
        name, model_hash = "planted", "h"

        def score(self, x, ox, mask):
            from bloonsim.decision.options import KIND_INDEX

            lg = np.where(mask, 0.0, -np.inf).astype(np.float32)
            lg[(ox[:, KIND_INDEX["build"]] > 0.5) & mask] = 5.0
            lg[(ox[:, KIND_INDEX["bank"]] > 0.5) & mask] = 1.0
            return lg, None

    p.arbiter.set_policy(PreferBuild())
    p._spend(obs, [], [])
    mg = p.last_arbitration.margin
    assert mg is not None and mg["refused"] == ["build:up:test"] and mg["choice"] == "bank:1"
    row = next(o for o in mg["options"] if o["key"] == "build:up:test")
    assert row["gate"] == {"ok": False, "reason": "planted: 6xWhite broken", "query_id": "GATE@1", "forks": 2}
    assert mg["policy"] == {"name": "planted", "model_hash": "h"}
    starts = [r for r in p.option_log if r["kind"] == "margin" and r["event"] == "start"]
    assert starts and starts[-1]["key"] == "bank:1"
    # bank holds the free cash: nothing bought
    assert not [x for x in p.last_arbitration.choices if x.action.kind != "collect"]


@pytest.mark.needs_game_data
def test_feature_names_pinned_and_values(gd):
    from bloonsim.decision.features import (F, FEATURES_VERSION, G, OPTION_FEATURE_NAMES, OPTION_FEATURES_VERSION,
                                            STATE_FEATURE_NAMES, TOWER_TYPES_V1, option_features, state_features)

    assert (FEATURES_VERSION, OPTION_FEATURES_VERSION, F, G) == ("s1", "o1", 206, 24)
    assert len(set(STATE_FEATURE_NAMES)) == F and STATE_FEATURE_NAMES[:3] == ("round", "phase_pre_game", "phase_round")
    assert STATE_FEATURE_NAMES[-3:] == ("kill_hold", "counter_hit_me", "counter_hit_opp") and len(TOWER_TYPES_V1) == 23
    assert OPTION_FEATURE_NAMES[:6] == ("kind_line_eco", "kind_eco", "kind_line", "kind_build", "kind_bank",
                                        "kind_save")
    import hashlib

    assert hashlib.sha256(",".join(STATE_FEATURE_NAMES + OPTION_FEATURE_NAMES).encode()).hexdigest()[:16] == \
        PINNED_NAMES_SHA
    p, ms, obs = _A._setup(gd, 10, 2000.0)
    x = state_features(obs, None, map_name="park", side=0, threat_status="unsafe", kill_hold=True)
    v = dict(zip(STATE_FEATURE_NAMES, x.tolist()))
    assert x.dtype == np.float32 and x.shape == (F,)
    assert v["round"] == pytest.approx(10 / 30) and v["me_cash_lin"] == pytest.approx(0.2)
    assert v["me_cash_log"] == pytest.approx(np.log1p(2000.0) / 10, rel=1e-6)
    assert v["me_income"] == pytest.approx(0.3) and v["me_lives"] == pytest.approx(1.0)
    assert v["opp_cash_lin"] == 0.0  # the scenario's default visibility hides the opponent's cash (None -> 0)
    assert v["opp_lives"] == pytest.approx(1.0) and v["map_park"] == 1.0 and v["map_other"] == 0.0
    assert v["threat_unheld"] == 1.0 and v["threat_safe"] == 0.0 and v["kill_hold"] == 1.0 and v["side"] == 0.0
    o = option_features(Option(kind="eco", key="eco:x", cost=50.0, income=2.0, occupancy_s=3.0), obs)
    assert o[1] == 1.0 and o[6] == pytest.approx(50 / 2000) and o[8] == pytest.approx(0.02)
    assert o[9] == pytest.approx(0.4) and o[10] == pytest.approx(0.3) and o.sum() == pytest.approx(
        1 + 50 / 2000 + 0.05 + 0.02 + 0.4 + 0.3)


PINNED_NAMES_SHA = "fe3c3c87e7f2eb9d"  # s1 + o1 names; a change is a new FEATURES_VERSION / OPTION_FEATURES_VERSION


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("p0,p1", [("search:default,attack=0", "meta"), ("search:default", "meta"),
                                   ("search:default", "br"), ("search:planner", "meta")])
def test_margin_shadow_and_act_digest_equal(gd, p0, p1):
    row = next(r for r in _A._fixture_rows() if r["p0"] == p0 and r["p1"] == p1)
    _check_margin(gd, row)
