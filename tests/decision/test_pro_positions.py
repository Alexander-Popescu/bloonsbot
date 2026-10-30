"""The pro yardstick (``bloonsim.trace.propos``, ``tools/pro_positions.py``) on synthetic data only: a replay-kind
record made by playing the planted D9 script (``tests/decision/_d9_planted.py``) in the simulator, and the committed
fixture of three made-up positions (``fixtures/pro_positions_synthetic.jsonl``). No real match data.

* build: the synthetic record's positions (the held Red rush, the lethal Blue rush, the placements) are rebuilt by the
  forward replay of both players' inputs and agree with the record's samples (high fidelity, natively forkable);
* the fidelity flag: a record whose lives samples disagree with the replay, and one whose inputs the simulator refuses
  (an unaffordable placement), flag the positions after the difference as low fidelity, not the ones before;
* the scores of planted positions with a known answer: the kill finder calls the 12 x Blue rush lethal (the defender
  died in the record) and the 14 x Red rush held; the vulnerability finder agrees with "no leak" on the held rush;
* the subset choice and the metrics / report on the committed fixture.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

from bloonsim.trace import propos as P
from tests.decision import _d9_planted as D9

pytestmark = pytest.mark.needs_game_data

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "decision" / "fixtures" / "pro_positions_synthetic.jsonl"
SERIES_EVERY = 120


def _stub() -> dict:
    return {"match_id": "SYNTH", "kind": "battles_tv_replay", "map": "park", "sides": ["left", "right"],
            "mode": "Assault", "ruleset": "FreePowerups_BoostsOnly", "tick_offset": 0, "spectating": None,
            "lottery_tower": False, "sends_attributed": True, "room": {"name": "ZOMG", "crc": 0, "icon": ""},
            "players": [{"slot": s, "side": ("left", "right")[s], "towers": list(D9.TOWERS), "powers": [],
                         "powers_sim": [], "lottery": None, "name": f"synthetic {s}", "rank": None}
                        for s in (0, 1)]}


def make_record(script: dict | None = None) -> tuple[dict, list]:
    """Play the planted script and write it down as a replay-kind dataset record: actions, sends, lives at every
    change, (cash, income, lives) every 120 ticks, round starts; returns (record, timed inputs)."""
    from bloonsim.match import actions as A
    from bloonsim.match.match import Match
    from bloonsim.trace.inputs import TimedAction

    rec = _stub()
    gd = P.game_data(rec)
    m = Match.new(P.record_config(rec, gd, resync=False), gd)  # the planted match itself: a participant match
    ms = m.state
    sc = D9.script() if script is None else script
    defs = {s.name: s for s in gd.sends}
    timed, actions, sends = [], [], []
    lives = {s: [[0, int(ms.players[s].lives)]] for s in (0, 1)}
    series: dict = {"0": [], "1": []}
    starts: dict[int, int] = {}
    placed = [0, 0]
    while ms.result is None and ms.tick < D9.TICKS:
        t = ms.tick
        cur = int(ms.round.current)
        if cur >= 1 and cur not in starts:
            starts[cur] = t
        r = max([k for k in starts if starts[k] <= t], default=0)
        dt = t - starts.get(r, 0)
        if t % SERIES_EVERY == 0:
            for s in (0, 1):
                p = ms.players[s]
                series[str(s)].append([t, round(p.cash, 2), round(p.income, 2), int(p.lives)])
        for p, a in sc.get(t, ()):
            m.submit(p, [a], at_tick=t)
            timed.append(TimedAction(t, p, a))
            e = {"tick": t, "p": p, "r": r, "dt": dt, "type": type(a).__name__}
            if isinstance(a, A.PlaceTower):
                e.update(tower=placed[p], tower_type=a.tower, x=round(a.x, 2), y=round(a.y, 2))
                placed[p] += 1
            else:
                sd = defs[a.bloonset]
                e.update(bloonset=a.bloonset, camo=False, regen=False, bloon=sd.bloon, count=int(sd.quantity),
                         cost=float(sd.cost), eco=float(sd.income_change))
                sends.append({"tick": t, "p": p, "r": r, "dt": dt, "bloonset": a.bloonset, "bloon": sd.bloon,
                              "count": int(sd.quantity), "interval": None, "camo": False, "regen": False,
                              "cost": float(sd.cost), "eco": float(sd.income_change), "arrive": None, "head": None,
                              "end": None, "queue_pos": None})
            actions.append(e)
        m.step()
        for s in (0, 1):
            if int(ms.players[s].lives) != lives[s][-1][1]:
                lives[s].append([int(ms.tick), int(ms.players[s].lives)])
    rec.update(ticks=[0, int(ms.tick)], actions=actions, sends=sends, lives={str(s): lives[s] for s in (0, 1)},
               series=series, rounds=[{"round": k, "start": [v, v]} for k, v in sorted(starts.items())],
               result={"winner": ms.result.winner if ms.result else None, "final_lives": [lives[0][-1][1],
                                                                                        lives[1][-1][1]]})
    return rec, timed


@pytest.fixture(scope="module")
def synth():
    return make_record()


@pytest.fixture(scope="module")
def built(synth):
    rec, timed = synth
    return P.build_record(rec, timed, per_match=4)


def _by_id(lines):
    return {x["id"]: x for x in lines}


def test_synthetic_record_is_a_match(synth):
    rec, _ = synth
    assert rec["lives"]["1"][-1][1] <= 0  # player 1 dies to the Blue rush (_d9_planted)
    assert P.is_pro(rec)
    sel, _ = P.select_records([rec, {**rec, "match_id": "X", "room": {"name": "Ceramic"}}])
    assert [r["match_id"] for r in sel] == ["SYNTH"]
    sel, _ = P.select_records([rec, {**rec, "match_id": "X", "room": {"name": "Ceramic"}}], "ceramic")
    assert [r["match_id"] for r in sel] == ["X"]


def test_build_positions_high_fidelity(built):
    lines, info = built
    kinds = sorted({x["kind"] for x in lines})
    assert kinds == ["leak", "place", "rush"]  # (no upgrade in the planted script)
    rushes = [x for x in lines if x["kind"] == "rush"]
    assert [(x["actor"], x["defender"]) for x in rushes] == [(1, 0), (0, 1)]
    assert [x["event"]["outcome"]["died"] for x in rushes] == [False, True]
    assert all(x["low_fidelity"] is False for x in lines), [x["fidelity"] for x in lines]
    assert all(x["native"] is None for x in lines)
    assert info["rejected_core"] == 0 and info["first_bad_sample"] is None
    pl = [x for x in lines if x["kind"] == "place"]
    assert len(pl) == 4 and all(x["action"]["tower_type"] for x in pl)
    # the state summary is the state before the action: the placing player does not hold the new tower yet
    p0 = pl[0]
    assert all(t[2:] != [round(p0["action"]["x"], 1), round(p0["action"]["y"], 1)]
               for t in p0["players"][p0["actor"]]["towers"])
    # the replay of the recorded inputs loses what the record lost (the same engine wrote the record; [resync] the
    # spectator replay counts the field's own leaks, a few lives of timing off the participant match)
    lethal = rushes[1]
    assert info["resync"] is True
    assert abs(lethal["sim_outcome"]["event"][1] - lethal["event"]["outcome"]["lives_lost"]) <= P.LIVES_TOL


def test_build_participant_mode_is_exact(synth):
    """``resync=False`` (``--no-resync``): the participant replay of the planted record is the record itself."""
    rec, timed = synth
    lines, info = P.build_record(rec, timed, per_match=4, resync=False)
    assert info["resync"] is False and info["rejected_core"] == 0 and info["first_bad_sample"] is None
    assert all(x["low_fidelity"] is False for x in lines), [x["fidelity"] for x in lines]
    lethal = [x for x in lines if x["kind"] == "rush"][1]
    assert lethal["sim_outcome"]["event"][1] == lethal["event"]["outcome"]["lives_lost"]


def test_resync_mirror_inputs_and_leak_check(synth):
    """[resync] A replay record replays as a spectator with its mirror inputs: the lives are the record's (SetLives),
    the cash is reset at every sample (SetCash), and the check is the field's own leaks against the record's losses
    over the LEAK_WINDOW_S seconds before S. A record that says player 0 lost 20 lives at tick 2000 (its samples
    agreeing) while the sim's field leaks nothing there flags exactly the positions inside that window."""
    rec, timed = synth
    gd = P.game_data(rec)
    recon = P.replay_record(rec, timed, gd, [3000], resync=True)
    assert recon.resync and len(recon.leaked) >= 3000
    ms = recon.states[3000]
    assert ms.config.spectator
    lv0 = [v for t, v in rec["lives"]["0"] if t <= 3000][-1]
    assert int(ms.players[0].lives) == lv0  # SetLives
    row = [r for r in rec["series"]["1"] if r[0] <= 3000][-1]
    assert abs(float(ms.players[1].cash) - float(row[1])) <= P.CASH_TOL_ABS  # SetCash at the last sample
    bad = copy.deepcopy(rec)
    cut, lost = 2000, 20
    lv = bad["lives"]["0"]
    before = [x for x in lv if x[0] < cut]
    bad["lives"]["0"] = before + [[cut, before[-1][1] - lost]] + [[t, v - lost] for t, v in lv if t >= cut]
    for r in bad["series"]["0"]:
        if r[0] >= cut:
            r[3] = int(r[3]) - lost
    lines, info = P.build_record(bad, timed, per_match=4, resync=True)
    w = P.LEAK_WINDOW_S * 60
    for x in lines:
        inside = cut < x["tick"] <= cut + w
        flagged = any("player 0 leaked" in r for r in x["fidelity"]["reasons"])
        assert flagged is inside, (x["id"], x["tick"], x["fidelity"])


def test_participant_replay_retries_a_queue_race(synth):
    """[queue-race] Six RedGroup1 bought on six consecutive ticks: the sixth finds the receiver's queue full (5) in
    the sim; the game took it (a replay stamp is a few ticks off the sender's clock), so the participant replay
    submits it again each tick until the queue frees (the head's last bloon), within QUEUE_RETRY_TICKS: not a
    rejection."""
    from bloonsim.match.actions import SendBloons
    from bloonsim.trace.inputs import TimedAction

    rec, timed = synth
    gd = P.game_data(rec)
    t0 = int(rec["rounds"][3]["start"][0]) + 30  # round 4: RedGroup1 unlocked
    t = t0 + 5
    extra = [TimedAction(t0 + i, 0, SendBloons("RedGroup1")) for i in range(6)]
    acts = sorted(list(timed) + extra, key=lambda a: a.tick)
    recon = P.replay_record(rec, acts, gd, [], until=t + 200, resync=False)
    assert not any(r["reason"] == "queue_full" for r in recon.rejected), recon.rejected
    races = [x for x in recon.retried if x[0] == t]
    assert races and all(x[1] is not None and t < x[1] <= t + P.QUEUE_RETRY_TICKS for x in races), recon.retried
    # without the retry window the same send is a queue_full rejection
    old = P.QUEUE_RETRY_TICKS
    P.QUEUE_RETRY_TICKS = 0
    try:
        recon0 = P.replay_record(rec, acts, gd, [], until=t + 200, resync=False)
    finally:
        P.QUEUE_RETRY_TICKS = old
    assert any(r["reason"] == "queue_full" and r["tick"] == t for r in recon0.rejected)


def test_fidelity_flag_lives(synth):
    rec, timed = synth
    bad = copy.deepcopy(rec)
    cut = 2000
    for row in bad["series"]["0"]:
        if row[0] >= cut:
            row[3] = int(row[3]) + 10  # the record says player 0 had 10 more lives from tick 2000 on
    lines, info = P.build_record(bad, timed, per_match=4)
    for x in lines:
        before = x["tick"] < cut
        assert x["low_fidelity"] is (not before), (x["id"], x["tick"], x["fidelity"])
        if not before:
            assert any("player 0 lives" in r for r in x["fidelity"]["reasons"])
    assert info["first_bad_sample"]["tick"] == cut + (-cut) % SERIES_EVERY


def test_fidelity_flag_rejected_input(synth):
    from bloonsim.match.actions import PlaceTower
    from bloonsim.trace.inputs import TimedAction

    rec, timed = synth
    bad = copy.deepcopy(rec)
    extra = TimedAction(1000, 1, PlaceTower("Bloonchipper", -500.0, -500.0))  # off the map: refused
    lines, info = P.build_record(bad, sorted(list(timed) + [extra], key=lambda a: a.tick), per_match=4)
    assert info["rejected_core"] >= 1
    for x in lines:
        assert x["low_fidelity"] is (x["tick"] > 1000), (x["id"], x["tick"])
        if x["tick"] > 1000:
            assert any("rejected" in r for r in x["fidelity"]["reasons"])


def test_fill_waves_queue_model(synth):
    rec, _ = synth
    gd = P.game_data(rec)
    sd = gd.send("RedGroup1")
    span = int(round((sd.quantity - 1) * sd.interval * 60)) + 1
    rows = P.fill_waves([{"tick": 100, "bloonset": "RedGroup1"}, {"tick": 101, "bloonset": "RedGroup1"},
                         {"tick": 5000, "bloonset": "RedGroup1", "head": 5003, "end": 5100}], gd)
    assert (rows[0]["head"], rows[0]["end"]) == (101, 101 + span)
    assert (rows[1]["head"], rows[1]["end"]) == (101 + span, 101 + 2 * span)  # queued behind the first wave
    assert (rows[2]["head"], rows[2]["end"]) == (5003, 5100) and "estimated" not in rows[2]


def test_score_planted_rushes(synth, built):
    """Known answers on the planted record (its outcomes come from the same engine, so the replay agrees with them):
    the Red rush is held (no life lost), the Blue rush kills player 1 at the end of a long leak. The kill finder
    holds the Red rush and agrees; on the Blue rush its no-reaction fork takes the lives the record lost up to the
    fork's end (the horizon: last estimated spawn + the crossing tail) but ends before the death: a disagreement whose
    cause the yardstick names (``horizon_cut``). The vulnerability finder agrees on both (no leak / a break)."""
    rec, timed = synth
    lines, _ = built
    rushes = [x for x in lines if x["kind"] == "rush"]
    gd = P.game_data(rec)
    recon = P.replay_record(rec, timed, gd, [x["tick"] for x in rushes])
    held, lethal = rushes
    s_l = P.score_position(lethal, recon.states[lethal["tick"]], gd)
    assert "error" not in s_l, s_l.get("traceback")
    k = s_l["kill"]
    assert k["recorded"]["died"] is True and abs(k["replay_lost"] - k["recorded"]["lives_lost"]) <= P.LIVES_TOL
    assert k["fork_leak"] is not None and abs(int(k["fork_leak"]) - int(lethal["event"]["outcome"]["leak_tick"])) <= 30
    assert abs(k["lives_error"]) <= 10 and k["lives_taken"] >= 100
    assert k["predicted_lethal"] is False and k["status"] == "disagree" and k["horizon_cut"] is True
    assert s_l["vuln"]["predicted_leak"] is True and s_l["vuln"]["status"] == "agree"
    s_h = P.score_position(held, recon.states[held["tick"]], gd)
    assert s_h["kill"]["predicted_lethal"] is False and s_h["kill"]["status"] == "agree"
    assert s_h["vuln"]["status"] == "agree" and s_h["vuln"]["predicted_leak"] is False
    m = P.metrics([s_l, s_h])
    assert m["kill"]["lethal"] == {"n": 2, "tp": 0, "fp": 0, "fn": 1, "tn": 1, "precision": None, "recall": 0.0,
                                   "accuracy": 0.5}
    assert m["kill"]["horizon_cut"] == 1
    sys.path.insert(0, str(ROOT / "tools"))
    import pro_positions as T

    assert "horizon" in T.cause_of(s_l, lethal)


def test_state_check_detects_a_stale_summary(synth, built):
    rec, timed = synth
    lines, _ = built
    x = next(x for x in lines if x["kind"] == "place")
    gd = P.game_data(rec)
    ms = P.replay_record(rec, timed, gd, [x["tick"]]).states[x["tick"]]
    assert P.state_check(x, ms) == []
    y = copy.deepcopy(x)
    y["players"][0]["cash"] += 5
    assert P.state_check(y, ms) == [f"player 0 cash {x['players'][0]['cash']} != {y['players'][0]['cash']}"]


def test_fixture_choose_metrics_and_report():
    sys.path.insert(0, str(ROOT / "tools"))
    import pro_positions as T

    header, lines = P.read_positions(FIXTURE)
    assert header["schema"] == P.SCHEMA and len(lines) == 3
    chosen = P.choose(lines, 10)
    assert [x["pid"] for x in chosen] == ["SYN1:place00", "SYN1:rush00"]  # the low-fidelity leak is left out
    assert [x["pid"] for x in P.choose(lines, 1)] == ["SYN1:rush00"]
    rows = [{"pid": "SYN1:rush00", "kind": "rush",
             "kill": {"status": "disagree", "predicted_lethal": True, "lives_taken": 150, "lives_error": 150,
                      "recorded": {"died": False, "lives_lost": 0, "lives_before": 150}, "replay_lost": 0},
             "vuln": {"status": "agree", "predicted_leak": False, "predicted_leak_bare": False, "lives_error": 0,
                      "recorded": {"leaked": False, "lives_lost": 0, "died": False}}},
            {"pid": "SYN1:place00", "kind": "place",
             "decision": {"human": {"kind": "place", "tower": "Bloonchipper", "x": 100.0, "y": 120.0, "tick": 900},
                          "bot": {"kind": "place", "tower": "Bloonchipper", "x": 103.0, "y": 124.0, "tick": 960},
                          "same_kind": True, "same_tower": True, "timing_delta_s": 1.0, "spot_px": 5.0,
                          "in_candidates": True, "candidate_rank": 0, "status": "agree",
                          "candidates_first": [{"kind": "line_step", "key": "line:0:place:Bloonchipper"}]}}]
    m = P.metrics(rows)
    assert m["kill"]["lethal"]["fp"] == 1 and m["kill"]["lives_mae"] == 150.0
    assert m["vuln"]["with_reactions"]["tn"] == 1
    assert m["place"]["same_tower"] == {"n": 1, "rate": 1.0} and m["place"]["spot_px_median"] == 5.0
    line_of = {x["pid"]: x for x in lines}
    rep = T.report(rows, line_of, lines, header=header, behaviour="default", wall_s=1.0, workers=0, max_positions=10,
                   commit=None)
    assert rep["fidelity"]["low_fidelity"] == 1 and rep["per_room"]["ZOMG"]["kill"]["lethal"]["n"] == 1
    assert rep["disagreements"][0]["pid"] == "SYN1:rush00"
    md = T.markdown(rep)
    assert "Kill finder" in md and "SYN1:rush00" in md
