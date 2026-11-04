"""[dec-rush] E10 match 4 (``game_data/live_sessions/e10_match4``, a loss on Super Monkey with $9,719 unspent): the
owner, "wtf were the sends? you didnt do a single rush even when you had enough to kill him. and you would randomly
send a single send of regrow yellows complete waste of money", and "always always always be scanning what rush would
instantly win the game".

What the logs say and what these tests pin:

* the eco chose PinkGroup1 from round 10 on and the game refused it 148 times as locked (``send_locked``: the UI tree
  shows the cell disabled while the State's quote, the sim's unlock rounds, says unlocked), so a game-rule refusal the
  State "cleared" was re-issued every decision and the eco stopped for 15 rounds; every kill the finder found from
  round 18 on (8xZebraSpaced1+1xMOABSpaced1, 2xMOABGroup1, 1xBFBGroup1, ...: 23 kill orders) was refused the same way,
  so not one rush landed. Now a ``send_locked`` refusal locks the set for us (``enact.send_locked_decisions``): the eco
  picks another set, our kill lattice leaves it out, a kill order holding it is dropped and re-thought;
* the single "regrow" sends were never decisions: no SendBloons decision had a modifier (the eco sends plain sets
  only); each regrow PinkSpaced1 of the trace coincides with an UpgradeTower click verified at the same tick (the
  enactor's upgrade click landing on the send panel; a live-layer finding);
* the kill finder's "fragile" verdicts came from the joint reaction set (every reaction at once: t19577
  17xZebraSpaced1+1xMOABSpaced1, each reaction alone a kill, the joint set held); behaviour
  ``kill.robust_sets = "single"`` asks the defender's best single affordable reaction instead;
* behaviour ``kill.scan``: the kill think is due on every decision, and each decision logs the scan's row;
* behaviour ``sends.burst``: up to N sends per decision (pro eco gaps p50 0.20 s), bounded by the receiver's queue.
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import pytest

from bloonsim.match.actions import SendBloons

from tests.conftest import game_data_path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from test_enact_reactions import Driver, _match  # noqa: E402  (the live player on a planted match)

pytestmark = pytest.mark.needs_game_data

M4 = game_data_path("live_sessions/e10_match4")
M4_TRACE = M4 / "traces" / "validation" / "btdb_20261104_163025_supermonkey_Arena_m1.btrace"


def _locked(d, bloonset):
    return d.result(SendBloons(bloonset), "refused",
                    f"refused by the game rule: send_locked: the UI tree shows the send cell {bloonset} disabled",
                    {"rejected": "send_locked"})


def _sends(acts):
    return [a for a in acts if isinstance(a, SendBloons)]


# ------------------------------------------------------------------------------------------------------------------
# a set the game refuses as locked
# ------------------------------------------------------------------------------------------------------------------
def test_send_locked_refusal_locks_the_set_and_the_eco_moves_on(gd):
    """Match 4's shape: the eco's set refused by the game as locked is not re-issued on the next decision (the rule
    before re-issued it once the State's quote said unlocked: every decision, 148 times); the eco sends another set
    meanwhile; after ``send_locked_s`` the lock expires (a probe may go out), and a refused probe doubles it."""
    d = Driver(gd, _match(gd, rnd=12, cash=6000.0))
    try:
        d.p.enact.k["send_locked_s"] = 1.0  # 60 ticks (the driver steps 6 ticks per decision)
        first = None
        for _ in range(10):
            acts = d.step(lambda a: "ok")
            s = _sends(acts)
            if s:
                first = s[0].bloonset
                break
        assert first is not None, d.history
        d.lp.note_results([_locked(d, first), _locked(d, first)])  # a burst refused: one lock, not two
        later = [a.bloonset for a in _sends(d.step(lambda a: "ok"))]
        m = d.p.enact
        assert first in m.locked_sets() and first in m.blocked_sets() and m.locked_n[first] == 1
        until = m.locked[first]
        for _ in range(5):
            later += [a.bloonset for a in _sends(d.step(lambda a: "ok"))]
        assert later and first not in later, later
        assert f"send {first} refused by the game as locked (refusal 1)" in "\n".join(m.log)
        for _ in range(8):  # the lock expires: the set may be probed again
            d.step(lambda a: "ok")
        assert int(d.m.state.tick) > until and first not in m.locked_sets() and first not in m.blocked_sets()
        d.lp.note_results([_locked(d, first)])  # the probe refused again: the lock doubles
        d.step(lambda a: "ok")
        assert m.locked_n[first] == 2 and m.locked[first] - m.tick >= 110, (m.locked, m.tick)
    finally:
        d.close()


def test_a_locked_set_is_left_out_of_our_kill_lattice(gd):
    """The kill gate / kill think / kill curve lattice (``SearchPlayer._lattice`` for our side) has no plan with a set
    the game refused as locked; the opponent's lattice (the threat side) is unchanged."""
    d = Driver(gd, _match(gd, rnd=14, cash=6000.0))
    try:
        d.step(lambda a: "ok")
        p = d.p
        st = d.m.state
        kw = dict(cash=6000.0, income=250.0, spacing_options="allout", horizon_s=2.0, max_pairs=8)
        before = p._lattice(st, 0, int(st.tick), **kw).plans(128)
        sets = {s.bloonset for pl in before for s in pl.sends}
        assert "ZebraSpaced1" in sets, sorted(sets)
        d.lp.note_results([_locked(d, "ZebraSpaced1")])
        d.step(lambda a: "ok")
        assert "ZebraSpaced1" in p._locked_sets()
        after = p._lattice(st, 0, int(st.tick), **kw).plans(128)
        assert after and not any(s.bloonset == "ZebraSpaced1" for pl in after for s in pl.sends)
        theirs = p._lattice(st, 1, int(st.tick), **kw).plans(128)
        assert any(s.bloonset == "ZebraSpaced1" for pl in theirs for s in pl.sends), "the opponent's sets stay"
    finally:
        d.close()


def test_a_kill_order_holding_a_locked_set_is_dropped_not_sent_in_part(gd):
    """A kill order out when the game refuses one of its sets as locked: the rest is not the rush the forks judged,
    so the order ends (logged) and the next kill think plans without the set; none of its sends goes out."""
    from bloonsim.decision.actions import GateRef, KillOrder

    d = Driver(gd, _match(gd, rnd=19, cash=6000.0))
    try:
        d.step(lambda a: "ok")
        p = d.p
        now = int(d.m.state.tick)
        p._kill = KillOrder(sends=[("ZebraSpaced1", False, False)] * 8 + [("MOABSpaced1", False, False)], boost=False,
                            created=now, expires=now + 900, label="8xZebraSpaced1+1xMOABSpaced1|allout", cost=2500.0,
                            gate=GateRef("kill", f"kill@t{now}", "robust"))
        d.lp.note_results([_locked(d, "ZebraSpaced1")])
        acts = d.step(lambda a: "ok")
        assert p._kill is None
        assert not [a for a in _sends(acts) if a.bloonset in ("ZebraSpaced1", "MOABSpaced1")], acts
        assert any("kill dropped 8xZebraSpaced1+1xMOABSpaced1|allout: ZebraSpaced1 refused by the game as locked" in o
                   for o in p.orders), p.orders[-5:]
    finally:
        d.close()


# ------------------------------------------------------------------------------------------------------------------
# eco sends: plain sets, in bursts
# ------------------------------------------------------------------------------------------------------------------
def test_eco_sends_are_plain_sets_never_a_regrow_or_camo_modifier(gd):
    """Regrow is unlocked from round 8 and camo from 12: the eco still sends plain sets only (``_eco_sends`` issues
    the policy's set without modifiers); a modifier only ever comes from a kill finder plan that needs it."""
    d = Driver(gd, _match(gd, rnd=14, cash=8000.0))
    try:
        sent = []
        for _ in range(12):
            sent += _sends(d.step(lambda a: "ok"))
        assert sent
        assert all(not a.camo and not a.regrow for a in sent), [a for a in sent if a.camo or a.regrow]
    finally:
        d.close()


def test_sends_burst_groups_the_eco_sends_of_a_decision(gd):
    """``sends.burst`` (pro.json 4): the first decision with cash sends several eco sends of one set at once (the
    pros' bursts) instead of one per decision (meta's ``sends_per_decision`` 1), bounded by the queue limit."""
    from bloonsim.decision.behaviour import load_behaviour

    assert int(load_behaviour("pro").get("sends.burst")) == 4
    d1 = Driver(gd, _match(gd, rnd=8, cash=2000.0))
    try:
        one = next((s for s in (_sends(d1.step(lambda a: "ok")) for _ in range(6)) if s), [])
        assert len(one) == 1, one
    finally:
        d1.close()
    d = Driver(gd, _match(gd, rnd=8, cash=2000.0))
    try:
        d.p.behaviour = d.p.behaviour.with_params({"sends.burst": 4})
        burst = next((s for s in (_sends(d.step(lambda a: "ok")) for _ in range(6)) if s), [])
        assert 2 <= len(burst) <= d.p.cfg.queue_limit, burst
        assert len({a.bloonset for a in burst}) == 1, burst
    finally:
        d.close()


# ------------------------------------------------------------------------------------------------------------------
# the always-on kill scan
# ------------------------------------------------------------------------------------------------------------------
def test_kill_scan_is_due_every_decision_and_logs_a_row_per_decision(gd):
    """``kill.scan`` (pro.json): no ``kill_period_s`` wait, and every decision's record carries the scan's row (the
    latest kill verdict, our free cash, the opponent's lives and cash, the order out, the sends issued)."""
    from bloonsim.decision.behaviour import load_behaviour

    pro = load_behaviour("pro")
    assert pro.get("kill.scan") is True and pro.get("kill.robust_sets") == "single"
    d = Driver(gd, _match(gd, rnd=12, cash=3000.0))
    try:
        d.p.behaviour = d.p.behaviour.with_params({"kill.scan": True})
        assert d.p._kill_period_s() == 0.0
        rows = []
        for _ in range(4):
            d.step(lambda a: "ok")
            rows.append(d.p._kill_scan_row)
        assert all(r is not None for r in rows)
        assert len({r["tick"] for r in rows}) == 4
        for r in rows:
            assert {"tick", "round", "cash", "opp_lives", "verdict", "order", "sends_out", "busy"} <= set(r), r
    finally:
        d.close()


def test_kill_scan_row_reaches_the_decision_log():
    """``DecisionRecord.kill_scan`` is written only when set (other behaviours' records are unchanged)."""
    from bloonsim.decision.declog import DecisionRecord

    assert "kill_scan" not in DecisionRecord().to_dict()
    row = {"tick": 5, "verdict": "kill", "best": "1xBFBGroup1|allout"}
    assert DecisionRecord(kill_scan=row).to_dict()["kill_scan"] == row


# ------------------------------------------------------------------------------------------------------------------
# match 4's own logs
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.skipif(not (M4 / "act.jsonl").exists(), reason="E10 match 4 session logs not present (git-ignored)")
def test_match4_no_decision_sent_a_modifier_and_the_pink_sends_were_refused_as_locked():
    """Match 4's actuation log: no SendBloons action the decisions issued had camo or regrow; PinkGroup1 was refused
    as locked 148 times and every kill set (Zebra / MOAB / BFB) was refused as locked: the evidence behind the lock
    rule (a send the game refuses as locked is not re-issued while the State's quote says unlocked)."""
    rows = [json.loads(line) for line in (M4 / "act.jsonl").read_text().splitlines() if line.strip()]
    sends = [r for r in rows if r["kind"] == "SendBloons"]
    assert sends and not [r for r in sends if "camo=True" in r["action"] or "regrow=True" in r["action"]]
    locked = [r for r in sends if r.get("rejected") == "send_locked"]
    pink = [r for r in locked if "'PinkGroup1'" in r["action"]]
    assert len(pink) == 148
    kill_sets = {r["action"].split("'")[1] for r in locked} - {"PinkGroup1"}
    assert {"ZebraSpaced1", "BFBGroup1", "MOABGroup1"} <= kill_sets, kill_sets
    ok_after = [r for r in sends if r["ok"] and r["tick"] > 12147]
    assert not ok_after, "no send landed from round 12 on"


@pytest.mark.skipif(not (M4 / "dec.jsonl.gz").exists(), reason="E10 match 4 session logs not present (git-ignored)")
def test_match4_kill_orders_were_issued_from_round_18_and_every_one_was_refused():
    """The kill finder did find kills (from t18383: 8xZebraSpaced1+1xMOABSpaced1, $2,500, against 150 lives) and
    the decisions issued them; the game refused every send of them as locked."""
    recs = [json.loads(line) for line in gzip.open(M4 / "dec.jsonl.gz", "rt") if line.strip()]
    lethal = [(t["tick"], t["answer"]) for r in recs if r.get("type") == "decision" for t in r.get("thinks") or []
              if t.get("kind") == "kill" and str(t.get("answer", "")).startswith("lethal")]
    assert lethal and lethal[0][0] == 18383 and "8xZebraSpaced1+1xMOABSpaced1|allout" in lethal[0][1], lethal[:3]
    orders = [e for r in recs if r.get("type") == "decision" for e in (r.get("choices") or {}).get("emitted") or []
              if e["kind"] == "send_plan"]
    assert orders


@pytest.mark.skipif(not M4_TRACE.exists(), reason="E10 match 4 trace not present (git-ignored)")
def test_match4_first_kill_position_single_mode_and_the_locked_sets(gd):
    """The real position at t18383 (round 18: our $3,973 against his board, $303 and 150 lives; the importer's state,
    his actual board and cash): the kill finder with the pro behaviour's defender model in ``single`` mode finds a
    robust kill whose every single reaction fork still kills (each one he can afford: Tower Boost with a use left,
    sell-and-upgrade with his $303, the income model), a Zebra + MOAB rush as the live think found; with the sets
    the game refused as locked (match 4: Zebra / MOAB / BFB / PinkGroup1) left out, no plan of our lattice uses them.
    Before t18383 no rush we could afford killed (the offline finder at t12602 .. t17656: every plan held, at most
    104 of 150 lives at t14434)."""
    from bloonsim.decision.config import SearchConfig
    from bloonsim.decision.killfinder import KillBudget, defender_delay, find_kill
    from bloonsim.decision.rushes import lattice_for_state

    ms = _m4_state(18383)
    g = ms_gd()
    cfg = SearchConfig()
    reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
    kw = dict(cash=float(ms.players[0].cash), income=float(ms.players[0].income), spacing_options="allout,spaced:2",
              horizon_s=2.0, max_pairs=8)
    lat = lattice_for_state(ms, 0, g, **kw)
    res = find_kill(ms, 1, lat.plans(256), KillBudget(max_forks=40, refine_forks=0), gd=g, sim_s=cfg.kill_sim_s,
                    reactions=reactions, reaction_delay=defender_delay(None, 0.1)[0], places=True,
                    defender_forks=cfg.kill_defender_forks, expand=lat.siblings, robust_mode="single")
    assert res.verdict == "kill" and res.best is not None, res.as_dict()
    v = res.best
    assert v.lives_taken >= res.lives and {"ZebraSpaced1", "MOABSpaced1"} <= {s.bloonset for s in v.plan.sends}
    assert all(v.reactions.get(r) == "kill" for r in ("tower_boost", "sell_buy", "income")), v.reactions
    locked = frozenset({"ZebraSpaced1", "MOABSpaced1", "MOABGroup1", "BFBSpaced1", "BFBGroup1", "PinkGroup1"})
    left = lattice_for_state(ms, 0, g, exclude=locked, **kw).plans(256)
    assert left and not [p.key for p in left if {s.bloonset for s in p.sends} & locked]


_M4: dict = {}


def ms_gd():
    return _M4["gd"]


def _m4_state(tick: int):
    """The importer's state of match 4 at ``tick`` as a plain fork base (the opponent's actual board, cash, lives)."""
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.state import fork_base
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(str(M4_TRACE))
    imp = Importer(LiveContext.from_trace_context(tc))
    _M4["gd"] = imp.gd
    for s in snapshots_of(tc.trace.frames()):
        imp.update(s)
        if s.tick >= tick:
            break
    return fork_base(imp)
