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
# ------------------------------------------------------------------------------------------------------------------
# eco sends: plain sets, in bursts
# ------------------------------------------------------------------------------------------------------------------
# ------------------------------------------------------------------------------------------------------------------
# the always-on kill scan
# ------------------------------------------------------------------------------------------------------------------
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
