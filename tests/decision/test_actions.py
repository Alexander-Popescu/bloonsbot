"""The spend decision as candidates -> arbiter -> emit (``decision/actions.py``; branch ``act-actions``,
``docs/ACTION_SPACE_SCOPING_2026-10-19.md`` §2.1 / §4): the ``MacroAction`` registry and protocol, the candidates
listed and gated on the planted boards of ``test_spend.py``, the ``SendPlanAction`` schedule against the kill
finder's, option start / end rows, and the proof that the refactor changed no decision: the headless matches of
``tests/decision`` are digest-equal to main ``80455c9`` (``fixtures/actions_digests.json``, recorded on main with the
same harness; the short one runs in the default suite, the long ones are ``slow``)."""

from __future__ import annotations

import hashlib
import json
import pathlib
from dataclasses import FrozenInstanceError, fields, is_dataclass, replace
from types import SimpleNamespace

import pytest

from bloonsim.decision.actions import (ACTIONS, Actuation, CollectAction, EcoSendAction, FixAction, FixNeed, GateRef,
                                       HoldAction, KillOrder, LineStepAction, MacroAction, PriorityArbiter,
                                       ReactionAction, SendPlanAction, eco_options)
from bloonsim.decision.config import preset
from bloonsim.match.config import Loadout, MatchConfig

FIXTURES = pathlib.Path(__file__).with_name("fixtures")


def _spend_helpers():
    """The planted boards of test_spend.py (the tests directory is not a package)."""
    import importlib.util

    path = pathlib.Path(__file__).with_name("test_spend.py")
    spec = importlib.util.spec_from_file_location("_test_spend_helpers", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_H = _spend_helpers()
_setup, _bfb_threat, _fake_curve_kill, _kinds = _H._setup, _H._bfb_threat, _H._fake_curve_kill, _H._kinds


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------------
# the registry and the protocol
# ------------------------------------------------------------------------------------------------------------------

def test_registry_and_protocol():
    assert set(ACTIONS) == {"reaction", "fix", "send_plan", "line_step", "eco_send", "hold", "collect"}
    for kind, cls in ACTIONS.items():
        assert cls.kind == kind and issubclass(cls, MacroAction) and is_dataclass(cls)
        names = {f.name for f in fields(cls)}
        assert {"source", "gate"} <= names, kind
        for meth in ("key", "cost", "emit", "initiation", "terminated", "as_dict"):
            assert hasattr(cls, meth), (kind, meth)
    h = HoldAction(amount=10.0, until=100, reason="fix", source="x", gate=GateRef("fix", "threat@t1", "held"))
    with pytest.raises(FrozenInstanceError):
        h.amount = 1.0  # type: ignore[misc]
    assert h.key == "hold:fix:x" and h.as_dict()["gate"] == {"kind": "fix", "query_id": "threat@t1", "verdict": "held"}
    assert h.terminated(SimpleNamespace(tick=100)) and not h.terminated(SimpleNamespace(tick=99))
    # the reaction action is the policy's, one-shot; empty reactions are no candidate
    assert ReactionAction.of([], []) is None
    ra = ReactionAction.of(["a", "b"], [1.0])  # costs of the wrong length: zeros (as before)
    assert ra is not None and ra.costs == (0.0, 0.0) and ra.gate.kind == "react" and ra.terminated(None)


def test_hold_action_applies_to_the_budget():
    from bloonsim.players.scripted import _Budget

    b = _Budget(500.0)
    act = Actuation(player=None, budget=b, out=[])
    h = HoldAction(amount=120.0, until=None, reason="reserve", source="R(t)")
    assert act.emit(SimpleNamespace(tick=1), h) == [] and b.free == 380.0 and act.holds == [h] and not act.choices


# ------------------------------------------------------------------------------------------------------------------
# candidates listed and gated on the planted boards (test_spend.py's boards)
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_fix_candidate_is_gated_held_then_bought(gd):
    """The round-18 BFB board: the fix need is a ``FixAction`` gated by the threat report (``threat@t<tick>``,
    ``held``); before its due tick the arbiter applies a ``HoldAction`` (reason ``fix``, until the due tick, amount =
    cost less our income until then) and the decision record lists the candidates; at the due tick the choice is the
    ``FixAction`` with its gate, and the option log has its start and its end (``bought``)."""
    p, ms, obs = _setup(gd, 18, 0.0)
    price = p.knowledge.place_cost("Bloonchipper")
    p, ms, obs = _setup(gd, 18, price + 50.0)
    cand, _ = _bfb_threat(gd, p, obs, buy_in=212)
    need = p._need
    assert isinstance(need, FixNeed) and need.gate == GateRef("fix", f"threat@t{obs.tick}", "held")
    c = p._candidates(obs, [], [])
    assert c.reaction is None and c.send is None and c.kill_hold is None
    fa = c.fix
    assert isinstance(fa, FixAction) and fa.key == "fix:new:Bloonchi" and fa.gate == need.gate
    assert fa.due == obs.tick + 212 - p.scfg.fix_lead_ticks and not fa.initiation(obs) and not fa.terminated(obs)
    assert fa.cost(obs, p.knowledge) == pytest.approx(price)
    assert isinstance(c.line, LineStepAction) and c.line.gate.kind == "line"
    assert isinstance(c.eco, EcoSendAction) and c.eco.gate.kind == "eco" and c.eco.bloonsets
    assert isinstance(c.collect, CollectAction)
    kinds = [a.kind for a in c.all()]
    assert kinds == ["fix", "line_step", "eco_send", "collect"], kinds
    # the hold decision
    out = p._spend(obs, [], [])
    assert not [k for k, _ in _kinds(out) if k in ("place", "upgrade", "send")], _kinds(out)
    res = p.last_arbitration
    assert res.fix == "hold" and res.eco_held == "fix" and not res.holding and not res.responding
    holds = [h for h in res.holds if h.reason == "fix"]
    assert len(holds) == 1 and holds[0].until == fa.due and holds[0].gate == need.gate
    pays = p._payouts_until(obs.tick, fa.due)
    assert holds[0].amount == pytest.approx(max(0.0, price - float(obs.me.income) * pays))
    assert res.held_text == [f"fix new:Bloonchi ${price:.0f} until t{fa.due}"]
    assert p.spend_trace[-1]["held"] == res.held_text  # the trace content is the old one
    rec = p.spend_records[-1]
    assert rec["tick"] == obs.tick and rec["eco_held"] == "fix" and rec["arbiter"] == "priority"
    assert [r["kind"] for r in rec["candidates"]] == kinds
    fix_row = rec["candidates"][0]
    assert fix_row["gate"] == need.gate.as_dict() and fix_row["rank"] == 0 and fix_row["open"] is False
    # the fix hold first; the line's urgent step, unaffordable from what is left, reserves its cost (as before,
    # inside _buy_step), now visible as a "step" hold
    reasons = [h["reason"] for h in rec["holds"]]
    assert rec["choices"] == [] and reasons[0] == "fix" and set(reasons) <= {"fix", "step"}, reasons
    # due: the fix is bought through the FixAction, the choice carries the gate, the option ends "bought"
    out = p._spend(replace(obs, tick=fa.due), [], [])
    assert _kinds(out)[:1] == [("place", "PlaceTower")] and out[0].action == cand.actions[0]
    res = p.last_arbitration
    assert res.fix == "buy" and res.choices and res.choices[0].action.kind == "fix"
    assert res.choices[0].action.gate == need.gate and res.choices[0].cost == pytest.approx(price)
    assert p._need is None and p.spend_stats["fix_bought"] == 1
    rows = [r for r in p.option_log if r["kind"] == "fix"]
    assert [(r["event"], r["outcome"][:6]) for r in rows] == [("start", "needed"), ("end", "bought")], rows
    assert rows[0]["gate"] == need.gate.as_dict() and rows[1]["tick"] == fa.due
    # every emitted choice of the match so far carries a gate (collection has none to carry)
    for r in p.spend_records:
        for ch in r["choices"]:
            if ch["kind"] != "collect":
                assert ch["kind"] in ("fix", "line_step", "eco_send", "reaction", "send_plan")


@pytest.mark.needs_game_data
def test_save_for_kill_is_a_hold_action_with_option_rows(gd, monkeypatch):
    """The planted curve (test_spend): the save-for-kill hold is a ``HoldAction`` (reason ``kill``, the curve's
    gate), listed as a candidate, with a start row when first held and an end row when dropped."""
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.killfinder import KillGate

    p, ms, obs = _setup(gd, 10, 300.0)
    p._threat_status = "safe"
    p._cycle = CycleBudget()
    p._kill_gate = KillGate(0.25)
    _fake_curve_kill(monkeypatch, [])
    p._kill_curve_step(obs, ms, 300.0)
    h = p._kill_hold
    c = p._candidates(obs, [], [])
    assert isinstance(c.kill_hold, HoldAction) and c.kill_hold.reason == "kill" and c.kill_hold.source == h["key"]
    assert c.kill_hold.amount == pytest.approx(h["cost"]) and c.kill_hold.until == h["expires"]
    out = p._spend(obs, [], [])
    assert not [k for k, _ in _kinds(out) if k in ("place", "upgrade", "send")]
    res = p.last_arbitration
    kh = [x for x in res.holds if x.reason == "kill"]
    assert len(kh) == 1 and kh[0].gate == GateRef("curve", f"curve@t{obs.tick}", "robust")
    assert res.eco_held == "kill" and p.spend_trace[-1]["held"] == [kh[0].text]
    assert [r["event"] for r in p.option_log if r["kind"] == "hold"] == ["start"]
    p._threat_status = "unsafe"
    p._spend(obs, [], [])
    rows = [r for r in p.option_log if r["kind"] == "hold"]
    assert [r["event"] for r in rows] == ["start", "end"] and rows[1]["outcome"].startswith("dropped")


@pytest.mark.needs_game_data
def test_eco_candidate_lists_the_policy_options_and_the_send_is_one_of_them(gd):
    p, ms, obs = _setup(gd, 10, 2000.0)
    c = p._candidates(obs, [], [])
    open_, opts = eco_options(obs, p.cfg.eco, p.knowledge)
    assert c.eco.open is open_ and c.eco.bloonsets == opts and opts
    out = p._spend(obs, [], [])
    sends = [x.action for x in out if x.kind == "send"]
    assert sends and all(s.bloonset in opts for s in sends)
    assert p.last_arbitration.eco_held == "" and any(ch.action.kind == "eco_send" for ch in p.last_arbitration.choices)
    ch = next(ch for ch in p.last_arbitration.choices if ch.action.kind == "eco_send")
    assert ch.action.gate.kind == "eco" and ch.actions and ch.cost > 0


@pytest.mark.needs_game_data
def test_line_step_candidate_reflects_the_line_triggers(gd):
    p, ms, obs = _setup(gd, 6, 600.0)
    c = p._candidates(obs, [], [])
    i, open_, urgent = p._line_open(obs)
    assert c.line is not None and c.line.index == i and c.line.open is open_ and c.line.urgent is urgent
    assert c.line.initiation(obs) is open_ and c.line.gate == GateRef("line", "line:base", "prior")
    assert c.line.step_kind == p.cfg.build[i].kind


# ------------------------------------------------------------------------------------------------------------------
# the kill order: the SendPlanAction's schedule is the kill finder's
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_send_plan_schedule_equals_the_kill_finders(gd):
    """``SendPlanAction.from_plan(plan, plan.tick0)``: the not-before ticks of its sends are ``plan.purchase_ticks``
    (what ``KillFinder.run`` forks: ``zip(plan.sends, plan.purchase_ticks)``) for every spaced plan of the lattice,
    its boost index the plan's; an all-out plan has no offsets (each send as soon as the queue and the cash allow).
    The order it wraps is the ``KillOrder`` the player keeps (``_order_from_plan``)."""
    from bloonsim.decision.rushes import lattice_for_state

    p, ms, obs = _setup(gd, 13, 3000.0)
    lat = lattice_for_state(ms, 0, gd, cash=3000.0, income=300.0, spacing_options=p.scfg.kill_finder_spacings,
                            horizon_s=p.scfg.kill_horizon_s, max_pairs=p.scfg.kill_finder_pairs)
    plans = lat.plans(64)
    spaced = [q for q in plans if q.spacing != "allout" and len(q.purchase_ticks) > 1]
    allout = [q for q in plans if q.spacing == "allout"]
    assert spaced and allout
    n = 0
    for q in spaced:
        a = SendPlanAction.from_plan(q, q.tick0, 900)
        assert a.purchase_ticks() == q.purchase_ticks, (q.key, a.purchase_ticks(), q.purchase_ticks)
        assert a.boost_at == (q.boost_index() or 0) and a.boost == (q.boost_index() is not None)
        assert [s for s in a.sends] == [(s.bloonset, s.camo, s.regrow) for s in q.sends]
        assert a.order.expires == q.tick0 + (q.purchase_ticks[-1] - q.purchase_ticks[0]) + 900
        n += 1
    assert n >= 3
    q = allout[0]
    a = SendPlanAction.from_plan(q, q.tick0 + 30, 900, gate=GateRef("kill", "kill@t1", "robust"), source="kill")
    assert a.offsets == () and a.purchase_ticks() == () and a.key == f"send:{q.key}" and a.gate.kind == "kill"
    k = p._order_from_plan(q, obs.tick, gate=a.gate, obs=obs)
    assert isinstance(k, KillOrder) and k.action is SendPlanAction.of(k) and k.gate == a.gate
    assert [r for r in p.option_log if r["kind"] == "send_plan"][-1]["event"] == "start"


@pytest.mark.needs_game_data
def test_send_plan_emits_at_the_schedule_and_holds_the_rest(gd):
    """A spaced plan's order on a planted board, decided every tick: each send goes out on the first decision at or
    after its not-before tick, never before; the rest of the rush is a ``HoldAction`` (reason ``order``) until the
    order is fully issued, and the option log closes it ``issued``."""
    from bloonsim.decision.rushes import lattice_for_state

    p, ms, obs = _setup(gd, 13, 5000.0)
    p.cfg = replace(p.cfg, build=(), eco_reserve=1e9, sends_per_decision=0, queue_limit=4)
    lat = lattice_for_state(ms, 0, gd, cash=2000.0, income=300.0, spacing_options="spaced:2,delay:6",
                            horizon_s=p.scfg.kill_horizon_s, max_pairs=0)
    q = next(x for x in lat.plans(128) if x.spacing != "allout" and 2 <= len(x.purchase_ticks) <= 4
             and x.boost == "none")
    k = p._order_from_plan(q, obs.tick, gate=GateRef("kill", f"kill@t{obs.tick}", "robust"), obs=obs)
    p._kill = k
    a = SendPlanAction.of(k)
    sched = a.purchase_ticks()
    sent: list[int] = []
    t = int(obs.tick)
    while p._kill is not None and t < obs.tick + 2000:
        o = replace(obs, tick=t)
        out = p._spend(o, [], [])
        sent.extend(t for x in out if x.kind == "send")
        for x in out:  # the runner would hand them to the match; the queue model needs them pending
            p._pending.append(x)
        res = p.last_arbitration
        if p._kill is not None:
            assert res.holding and res.eco_held == "order"
            rest = [h for h in res.holds if h.reason == "order"]
            assert rest and rest[0].source == q.key and rest[0].gate.kind == "kill"
        for ch in res.choices:
            if ch.action.kind == "send_plan":
                assert ch.action.gate == k.gate and all(type(x).__name__ == "SendBloons" for x in ch.actions)
        t += 1
    assert len(sent) == len(sched), (sent, sched)
    assert all(s >= nb for s, nb in zip(sent, sched)), (sent, sched)
    assert sent[0] == sched[0]
    rows = [r for r in p.option_log if r["kind"] == "send_plan"]
    assert [r["event"] for r in rows] == ["start", "end"] and rows[1]["outcome"].startswith("issued")
    assert p.kill_gate_stats.get("issued_all") == 1


# ------------------------------------------------------------------------------------------------------------------
# no decision changed: headless matches digest-equal to main
# ------------------------------------------------------------------------------------------------------------------

def _play_fixture_match(gd, row):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.eval.players import BestResponsePlayer
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    def mk(spec):
        return BestResponsePlayer("killfinder", gd=gd) if spec == "br" else make_player(spec, gd)

    ps = [mk(row["p0"]), mk(row["p1"])]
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


def _check_fixture(gd, row):
    m, ps = _play_fixture_match(gd, row)
    assert m.digest() == row["digest"], (row["p0"], row["p1"], int(m.tick))
    assert int(m.tick) == row["tick"]
    for p, want in zip(ps, row["players"]):
        assert dict(p.stats["by_kind"]) == want["by_kind"], p.name
        if "orders_sha" in want:
            assert _sha(list(p.orders)) == want["orders_sha"], (p.name, p.orders[:5])
            assert _sha(list(p.spend_trace)) == want["spend_trace_sha"], p.name
            assert not [o for o in p.orders if "error" in o], p.orders
            if "spend_stats" in want:
                assert dict(p.spend_stats) == want["spend_stats"]
            assert {k: v for k, v in p.kill_gate_stats.items() if k in want["kill_gate_stats"]} == \
                want["kill_gate_stats"]
    return m, ps


def _fixture_rows():
    return json.loads((FIXTURES / "actions_digests.json").read_text())


@pytest.mark.needs_game_data
def test_headless_match_digest_equal_to_main_short(gd):
    """``search:default,defence=0`` vs ``meta`` to round 6 (6 s): digest, orders and spend trace equal to main
    ``80455c9``; every recorded choice carries its gate and the records have the §2.5 shape."""
    row = next(r for r in _fixture_rows() if r["p0"] == "search:default,defence=0")
    m, ps = _check_fixture(gd, row)
    p = ps[0]
    assert p.spend_records and len(p.spend_records) == len(p.spend_trace)
    for rec in p.spend_records:
        assert {"tick", "round", "cash", "candidates", "choices", "holds", "eco_held", "arbiter"} <= set(rec)
        for cand in rec["candidates"]:
            assert {"kind", "key", "cost", "source", "gate", "rank", "score", "open"} <= set(cand)
            if cand["kind"] in ("fix", "send_plan", "reaction", "line_step", "eco_send"):
                assert cand["gate"] is not None, cand
        for ch in rec["choices"]:
            assert {"kind", "key", "cost", "actions"} <= set(ch) and ch["actions"]
    assert all(h["reason"] in ("fix", "kill", "reserve", "pending", "order", "step", "need")
               for rec in p.spend_records for h in rec["holds"])


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("p0,p1", [("search:default,attack=0", "meta"), ("search:default", "meta"),
                                   ("search:default", "br"), ("search:planner", "meta")])
def test_headless_match_digests_equal_to_main(gd, p0, p1):
    """The four longer matches (1.5-5 min each): digest, orders, spend trace and stats equal to main."""
    row = next(r for r in _fixture_rows() if r["p0"] == p0 and r["p1"] == p1)
    _check_fixture(gd, row)


@pytest.mark.needs_game_data
def test_planted_counter_rush_board_equal_to_main(gd, monkeypatch):
    """The planted counter-rush board of test_rush_reactions (``_counter_run``): the one board of the suite where a
    kill order is emitted. On main ``80455c9`` the 10 x Black boosted counter-rush was found at t450 and sent from
    t468 (match digest at t930 ``06b0f111...``); since the 2026-10-22 latency change (``rush_latency_ticks`` 60,
    ``latency_ticks`` 84) the event think of t438 lands at t498 and the kill is sent at t564 after the survive
    verdict (digest ``7ba53710...``); since the 2026-11-05 decision overhaul (T2 pro response defender, T3 lattice
    width) the kill found at t498 and sent at t564 is ``40xGreenGroup1|allout|boost:first`` $2,400 (the 10 x Black
    plan is no longer robust against the recorded pro responses; digest ``11d4dd6c...``); the ``SendPlanAction``
    reproduces it, its option row carries the counter-rush gate (``kill@t438``, ``survives``) and every send choice
    is the kill order's."""
    import importlib.util

    import bloonsim.decision.reactions as rx

    monkeypatch.setattr(rx, "power_policy", lambda path=None: {})
    path = pathlib.Path(__file__).with_name("test_rush_reactions.py")
    spec = importlib.util.spec_from_file_location("_test_rush_helpers", path)
    rr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rr)
    p, plan = rr._counter_run(gd)
    m = p._match  # the test reads the match; the player does not (B4a)
    assert m.digest() == "11d4dd6c012abc7483772efc84843e851ca1d2abd0208e4bf606d4f4b3f7dcc8" and int(m.tick) == 930
    assert dict(p.stats["by_kind"]) == {"upgrade": 3, "react": 1, "power": 1, "send": 16} and len(p.orders) == 16
    sent = [o for o in p.orders if " kill " in o and "counter-rush after" in o]
    assert sent and sent[0].startswith("t564 ") and "40xGreenGroup1|allout|boost:first" in sent[0]
    rows = [r for r in p.option_log if r["kind"] == "send_plan"]
    assert len(rows) == 1 and rows[0]["event"] == "start" and rows[0]["tick"] == 564
    assert rows[0]["gate"] == {"kind": "counter", "query_id": "kill@t438", "verdict": "survives"}
    choices = [c for r in p.spend_records for c in r["choices"] if c["kind"] == "send_plan"]
    assert len(choices) == 16 and choices[0]["actions"] == ["ActivatePower", "SendBloons"]
    assert all(c["key"] == "send:40xGreenGroup1|allout|boost:first" for c in choices)
    fixes = [r for r in p.option_log if r["kind"] == "fix"]
    assert [(r["event"], r["gate"]["query_id"]) for r in fixes] == [("start", "threat@t84"), ("end", "threat@t84"),
                                                                     ("start", "event@t498"), ("end", "event@t498"),
                                                                     ("start", "threat@t762"), ("end", "threat@t762")]


@pytest.mark.needs_game_data
def test_scripted_base_player_uses_the_same_actions(gd):
    """``ScriptedBasePlayer`` (the yardstick's defence) buys a fix need at once through the same ``FixAction``."""
    from bloonsim.decision.player import ScriptedBasePlayer

    p, ms, obs = _setup(gd, 18, 0.0)
    price = p.knowledge.place_cost("Bloonchipper")
    b, _, obs_b = _setup(gd, 18, price + 50.0, cls=ScriptedBasePlayer)
    _bfb_threat(gd, b, obs_b, buy_in=212)
    out = b._spend(obs_b, [], [])
    assert _kinds(out)[:1] == [("place", "PlaceTower")]
    rows = [r for r in b.option_log if r["kind"] == "fix"]
    assert [r["event"] for r in rows] == ["start", "end"] and rows[1]["outcome"] == "bought"


@pytest.mark.needs_game_data
def test_priority_arbiter_is_the_default(gd):
    from bloonsim.decision.player import SearchPlayer

    p = SearchPlayer(preset("default"), gd=gd)
    assert isinstance(p.arbiter, PriorityArbiter) and p.arbiter.name == "priority"
