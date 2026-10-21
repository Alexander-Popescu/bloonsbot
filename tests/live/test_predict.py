"""The E5 prediction diff (``bloonsim/live/predict.py``, docs/live/G3_PLAN_2026-10-21.md §3.6).

A headless Park match (round 8, both boards a Bloonchipper and an Apprentice; we hold no cash and earn none, so the
real player never acts and every fork's reaction set is the real one) with two opponent rushes (four BlackSpaced1,
then four WhiteSpaced1) is exported every tick with ``sim_export`` (both slots), and the harness ``SearchPlayer``'s
decision log on it goes through a ``MemorySink`` into a file. The diff reads the trace and the log only.

* unplanted: the clean field-verdict rows have error 0 (the engine is its own ground truth), the row whose fork did
  not have the queued White waves is flagged, nothing is a misprediction;
* planted ``+5`` on one field fork's ``lives_lost``: exactly that row is mispredicted (none missed, none spurious);
* a planted belief interval that excludes the truth lowers containment by one row;
* an opponent rush no periodic threat fork predicted counts in the coverage; a planted matching fork covers it;
* a planted issued kill order joins its gate fork; the CLI writes the JSON and the markdown report;
* ``--guest`` reads the opponent's own client recording (the same frames as local slot 1, slot 0 a mirror) in client
  mode and aligns it on round 1; a v6 trace's ``nettick`` records (``Frame.netticks``) are the belief's truth at
  their arrivals; the session P guest recording loads in client mode (slow, when present).
"""

from __future__ import annotations

import copy
import json

import pytest

pytestmark = pytest.mark.needs_game_data

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
#: small budgets: the tests check the diff, not the verdicts
SMALL = dict(vuln_forks=6, vuln_plans=6, threat_offset_budget=1.0, kill_finder_forks=6, kill_finder_plans=32,
             vuln_fix_forks=4, threat_start_offsets="0", kill_finder_refine=2)
#: opponent sends (engine tick -> bloonset): two rushes
SENDS = {60: "BlackSpaced1", 61: "BlackSpaced1", 62: "BlackSpaced1", 63: "BlackSpaced1",
         600: "WhiteSpaced1", 601: "WhiteSpaced1", 602: "WhiteSpaced1", 603: "WhiteSpaced1"}
TICKS = 1800


def _spot(side, tower):
    from bloonsim.maps_ai.book import load_book, side_spots

    return side_spots(load_book(), "park", side)[tower][0]


def _match(gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    def board(side):
        x, y = _spot(side, "Bloonchipper")
        wx, wy = _spot(side, "MonkeyApprentice")
        return (TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,)))

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1)
    sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                  players=(PlayerSpec(cash=0.0, income=0.0, lives=150, towers=board("left")),
                           PlayerSpec(cash=6000.0, income=300.0, lives=150, towers=board("right"))))
    return Match.from_state(build_state(sc, gd), gd)


class _Sender:
    """The opponent: the planned sends, nothing else."""

    name = "sender"

    def __init__(self, sends):
        self.sends = dict(sends)

    def reset(self, info):
        pass

    def act(self, obs):
        from bloonsim.match.actions import SendBloons

        due = sorted(t for t in self.sends if t <= obs.tick)
        return [SendBloons(self.sends.pop(t)) for t in due]


#: frames before which the v6 trace carries a planted nettick record of the opponent's field (slot 1)
NETTICKS = (240, 600, 1200)


@pytest.fixture(scope="module")
def run(gd, tmp_path_factory):
    """(trace path, guest trace path, decision log path, decision records, v6 nettick trace path): the match exported
    every tick; the guest trace = the same frames as the opponent's client recording (local slot 1, slot 0 a mirror:
    ``trace.diff.client_local_slot`` reads it as a client trace); the v6 trace = the same frames with a ``nettick``
    record of slot 1 (its exact cash) before the frames of :data:`NETTICKS`; the harness player's log."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.declog import JsonlWriter, MemorySink
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.trace import format as F
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    out = tmp_path_factory.mktemp("predict")
    m = _match(gd)
    sink = MemorySink()
    p = SearchPlayer(preset("default").with_(**SMALL), gd=gd, log_sink=sink)
    p.bind_match(m, 0)
    slots = (PlayerSlot(player=p, decision_period_ticks=6), PlayerSlot(player=_Sender(SENDS), decision_period_ticks=1))
    start_players(m, slots)
    ex = SimExporter(m.gd, dead=install_dead_task_recorder(m))
    trace, guest, v6 = out / "match.btrace", out / "guest.btrace", out / "nettick.btrace"
    head = ex.header_records(m.state)
    client = {"local_slot": 1, "simtype0": 1, "simtype1": 0, "online_flag": 1}  # slot 0 is the guest's mirror
    ghead = [(t, {**d, **client}) if t == F.R_MATCH else (t, d) for t, d in head]
    meta = {"index": 0, "spectating": False, "live_online": False, "source": "bloonsim"}
    with TraceWriter(trace, header_extra={"match": {**meta, "local_slot": 0}}, chunk_bytes=16384) as w, \
            TraceWriter(guest, header_extra={"match": {**meta, "local_slot": 1, "live_online": True,
                                                       "source": "planted guest"}}, chunk_bytes=16384) as wg, \
            TraceWriter(v6, header_extra={"match": {**meta, "local_slot": 0, "source": "planted v6"}},
                        chunk_bytes=16384) as wn:
        for wr in (w, wn):
            wr.records(head)
        wg.records(ghead)
        for _ in range(TICKS):
            if m.result is not None:
                break
            drive(m, slots, 1)
            frame = m.state.tick - 1
            if frame in NETTICKS:
                p1 = m.state.players[1]
                wn.records([(F.R_NETTICK, {"slot": 1, "source": 0, "local_tick": frame, "mirror_tick": frame,
                                           "wall_ns": 0, "cash": p1.cash, "income": p1.income, "process_mul": 1.0})])
            for slot in (0, 1):
                recs = ex.frame_records(m.state, slot)
                w.records(recs)
                wg.records(recs)
                wn.records(recs)
    p.log.close()
    assert [r for r in m.state.action_results if r.player == 0] == [], "the defender never acts (no cash)"
    log = out / "decisions.jsonl.gz"
    with JsonlWriter(log) as jw:
        for r in sink.records:
            jw.write(r)
    return trace, guest, log, sink.records, v6


@pytest.fixture(scope="module")
def base(gd, run):
    from bloonsim.live.predict import predict_diff

    return predict_diff(run[0], run[2], gd=gd)


@pytest.fixture(scope="module")
def frames(run):
    """slot -> {frame tick: (lives, cash)} read straight from the trace (the independent check)."""
    from bloonsim.trace.reader import Trace

    out = {0: {}, 1: {}}
    for fr in Trace.open(run[0]).frames():
        out[fr.slot][fr.tick] = (int(fr.player["lives"]), float(fr.player["cash"]))
    return out


def _planted(tmp_path, records, edit, name="planted.jsonl.gz"):
    """``records`` deep-copied, ``edit(records)`` applied, written to a log file."""
    from bloonsim.decision.declog import JsonlWriter

    recs = copy.deepcopy(records)
    edit(recs)
    path = tmp_path / name
    with JsonlWriter(path) as jw:
        for r in recs:
            jw.write(r)
    return path


def _drop(frames, slot, start, end):
    return frames[slot][start - 1][0] - frames[slot][end - 1][0]


# ------------------------------------------------------------------------------------------------------------------
# field verdicts
# ------------------------------------------------------------------------------------------------------------------

def test_field_rows_unplanted(base, run, frames):
    from bloonsim.decision.declog import typed

    rows = base.of("field")
    forks = [f for f in typed(run[3])["forks"] if f.ids["role"] == "event" and f.question["plan"]["spacing"] == "seen"]
    assert len(rows) == len(forks) >= 2, "one row per field fork (the two rush events)"
    for r in rows:
        start, end = r.window
        assert r.recorded == _drop(frames, 0, start, end), r.key()  # our lives over the fork's frames
    clean = [r for r in rows if r.clean]
    assert clean and all(r.error == 0 for r in clean), [(r.key(), r.error) for r in clean]
    assert any(r.predicted > 0 for r in clean), "a clean row that actually loses lives (not a trivial 0 = 0)"
    flagged = [r for r in rows if not r.clean]
    assert flagged, "the first event's fork did not have the White waves still queued"
    for r in flagged:
        assert r.flags == ["opponent_wave"], r.flags
        assert {w[2] for w in r.detail["other_waves"]} == {"WhiteSpaced1"}
        assert all(r.window[0] <= w[1] <= r.window[1] - 1 for w in r.detail["other_waves"])
    assert base.mispredicted == []
    s = base.summary()["field"]
    assert s["rows"] == len(rows) and s["clean"] == len(clean) and s["mispredicted"] == 0 and s["mae"] == 0.0


def test_planted_field_misprediction_found_exactly(gd, run, base, tmp_path):
    from bloonsim.live.predict import predict_diff

    clean = [r for r in base.of("field") if r.clean]
    target = clean[0].fork_id

    def plant_one(recs):
        for r in recs:
            if r.get("type") == "fork" and r["ids"]["fork_id"] == target:
                r["answer"]["lives_lost"] += 5

    rep = predict_diff(run[0], _planted(tmp_path, run[3], plant_one), gd=gd)
    assert [r.key() for r in rep.mispredicted] == [clean[0].key()]
    assert rep.mispredicted[0].error == 5
    assert rep.summary()["field"]["mispredicted"] == 1

    field_ids = {r.fork_id for r in base.of("field")}

    def plant_all(recs):
        for r in recs:
            if r.get("type") == "fork" and r["ids"]["fork_id"] in field_ids:
                r["answer"]["lives_lost"] += 5

    rep = predict_diff(run[0], _planted(tmp_path, run[3], plant_all, "all.jsonl.gz"), gd=gd)
    # every clean planted row is found, no flagged one is called a misprediction
    assert {r.key() for r in rep.mispredicted} == {r.key() for r in clean}
    assert all(r.error == 5 for r in rep.mispredicted)


# ------------------------------------------------------------------------------------------------------------------
# belief
# ------------------------------------------------------------------------------------------------------------------

def test_belief_rows_and_planted_containment(gd, run, base, frames, tmp_path):
    from bloonsim.decision.declog import typed
    from bloonsim.live.predict import predict_diff

    rows = base.of("belief")
    # every decision with an estimate whose observed frame (tick - 1) was recorded: tick 0 saw the start state
    with_est = [d for d in typed(run[3])["decisions"] if (d.state["them"] or {}).get("cash_est") and d.ids["tick"] >= 1]
    assert base.belief_source == "export" and len(rows) == len(with_est) > 10
    for r in rows:
        t = int(r.decision_id[1:])
        assert r.recorded == frames[1][t - 1][1]  # the opponent's cash in the frame the decision saw
        assert r.detail["contained"] == (r.detail["lo"] - 1e-6 <= r.recorded <= r.detail["hi"] + 1e-6)
    i = len(rows) // 2
    tick, truth = int(rows[i].decision_id[1:]), rows[i].recorded

    def interval(lo, hi):
        def edit(recs):
            for r in recs:
                if r.get("type") == "decision" and r["ids"]["tick"] == tick:
                    r["state"]["them"]["cash_est"].update(lo=lo, hi=hi, cash=(lo + hi) / 2)
        return edit

    inside = predict_diff(run[0], _planted(tmp_path, run[3], interval(truth - 10.0, truth + 10.0), "in.jsonl.gz"),
                          gd=gd)
    outside = predict_diff(run[0], _planted(tmp_path, run[3], interval(truth + 50.0, truth + 90.0), "out.jsonl.gz"),
                           gd=gd)
    n_in, n_out = inside.summary()["belief"]["contained"], outside.summary()["belief"]["contained"]
    assert n_in - n_out == 1
    assert n_out == base.summary()["belief"]["contained"] + (0 if not rows[i].detail["contained"] else -1)
    row = next(r for r in outside.of("belief") if int(r.decision_id[1:]) == tick)
    assert row.error == pytest.approx(70.0) and not row.detail["contained"]
    assert inside.containment - outside.containment == pytest.approx(1 / len(rows))


def test_v6_nettick_records_are_the_belief_truth(gd, run, frames):
    """A v6 trace's ``nettick`` records of the opponent's field (``Frame.netticks``) are the exact cash at their
    arrival; each is paired with the last decision made before it."""
    from bloonsim.decision.declog import typed
    from bloonsim.live.predict import Recorded, predict_diff
    from bloonsim.trace.reader import Trace

    v6 = run[4]
    assert Trace.open(v6).version >= 6
    rec = Recorded(v6, gd)
    assert [(n["slot"], n["local_tick"], n["frame_tick"]) for n in rec.netticks] == [(1, t, t) for t in NETTICKS]
    rep = predict_diff(v6, run[2], gd=gd)
    assert rep.belief_source == "nettick"
    rows = rep.of("belief")
    ticks = sorted(int(d.ids["tick"]) for d in typed(run[3])["decisions"] if d.state["them"].get("cash_est"))
    assert len(rows) == len(NETTICKS)
    for r, arrival in zip(rows, NETTICKS):
        before = max(t for t in ticks if t - 1 < arrival)
        assert r.decision_id == f"t{before}" and r.detail["age_ticks"] == arrival - (before - 1)
        assert r.recorded == frames[1][arrival][1]  # the opponent's cash at the arrival
        assert r.detail["contained"] == (r.detail["lo"] - 1e-6 <= r.recorded <= r.detail["hi"] + 1e-6)


# ------------------------------------------------------------------------------------------------------------------
# threats
# ------------------------------------------------------------------------------------------------------------------

def _threat_fork(fork_id, tick0, comp, purchase, lost, ticks):
    key = "+".join(f"{n}x{k}" for k, n in comp) + "|allout"
    return {"type": "fork", "kind": "vuln",
            "ids": {"fork_id": fork_id, "query_id": f"threat@{tick0}", "decision_id": f"t{tick0}", "role": "threat",
                    "match_id": "planted", "position_id": None},
            "versions": None,
            "question": {"plan": {"key": key, "composition": [list(c) for c in comp], "spacing": "allout",
                                  "purchase_ticks": list(purchase), "tick0": tick0},
                         "reaction_set": "none", "attacker_cash": 0.0},
            "answer": {"verdict": "held", "lives_lost": lost, "ticks": ticks, "reactions": []},
            "order": {}, "context": {"tick": tick0, "armed": "none", "mode": "periodic"}, "extra": {}}


def test_threat_coverage_counts_unmatched_rushes(gd, run, base, frames, tmp_path):
    from bloonsim.live.predict import predict_diff

    cov = base.coverage
    assert cov["rushes"] == 2 and cov["matched"] == 0 and cov["coverage"] == 0.0
    assert [u["composition"] for u in cov["unmatched"]] == ["4xBlackSpaced1", "4xWhiteSpaced1"]
    assert base.of("threat") == []

    def plant(recs):
        at = next(i for i, r in enumerate(recs) if r.get("type") == "summary")
        recs.insert(at, _threat_fork(9001, 30, [("BlackSpaced1", 4)], [60, 60, 61, 62], 7, 600))  # rush 1
        recs.insert(at, _threat_fork(9002, 30, [("BlackSpaced1", 3)], [60, 60, 61], 3, 600))  # wrong count
        recs.insert(at, _threat_fork(9003, 30, [("WhiteSpaced1", 4)], [60, 60, 61, 62], 3, 600))  # too early

    rep = predict_diff(run[0], _planted(tmp_path, run[3], plant), gd=gd)
    assert rep.coverage["matched"] == 1 and rep.coverage["rushes"] == 2 and rep.coverage["coverage"] == 0.5
    assert [u["composition"] for u in rep.coverage["unmatched"]] == ["4xWhiteSpaced1"]
    (row,) = rep.of("threat")
    first = cov["unmatched"][0]["first"]
    assert row.fork_id == 9001 and row.predicted == 7 and row.detail["shift"] == first - 60
    assert row.window == (30, 630 + first - 60)
    assert row.recorded == _drop(frames, 0, *row.window)
    # the rush's own waves are the plan's sends, never "other" waves of its fork
    assert all(w[2] != "BlackSpaced1" for w in row.detail.get("other_waves", []))

    # a fork whose start offset moves the plan's purchases onto the second rush covers it
    def plant_offset(recs):
        plant(recs)
        at = next(i for i, r in enumerate(recs) if r.get("type") == "summary")
        f = _threat_fork(9004, 30, [("WhiteSpaced1", 4)], [100, 100, 101, 102], 2, 900)
        f["question"]["start_offset"] = 500
        recs.insert(at, f)

    rep = predict_diff(run[0], _planted(tmp_path, run[3], plant_offset, "offset.jsonl.gz"), gd=gd)
    assert rep.coverage["matched"] == 2 and rep.coverage["unmatched"] == []
    second = cov["unmatched"][1]["first"]
    row = next(r for r in rep.of("threat") if r.fork_id == 9004)
    assert row.detail["shift"] == second - 600 and row.window == (30, 930 + second - 600)


# ------------------------------------------------------------------------------------------------------------------
# kills
# ------------------------------------------------------------------------------------------------------------------

def _kill_fork(fork_id, tick0, comp, purchase, taken, ticks):
    key = "+".join(f"{n}x{k}" for k, n in comp) + "|allout"
    return {"type": "fork", "kind": "kill",
            "ids": {"fork_id": fork_id, "query_id": f"kill@{tick0}", "decision_id": f"t{tick0}", "role": "kill",
                    "match_id": "planted", "position_id": None},
            "versions": None,
            "question": {"plan": {"key": key, "composition": [list(c) for c in comp], "spacing": "allout",
                                  "purchase_ticks": list(purchase), "tick0": tick0}},
            "answer": {"verdict": "kill", "lives_taken": taken, "death_tick": tick0 + ticks - 1, "ticks": ticks,
                       "reactions": {}},
            "order": {}, "context": {"tick": tick0}, "extra": {}}


def _option(tick, event, key, outcome, query):
    return {"event": event, "kind": "send_plan", "key": key, "tick": tick, "round": 8, "params": None,
            "gate": {"kind": "kill", "query_id": query, "verdict": "robust"}, "outcome": outcome, "cost": 100.0}


def test_issued_kill_order_joins_its_gate_fork(gd, run, frames, tmp_path):
    from bloonsim.decision.declog import read_log, typed
    from bloonsim.live.predict import Recorded, _kill_rows, predict_diff

    key = "send:2xRedGroup1|allout"

    def plant(recs):
        decs = [r for r in recs if r.get("type") == "decision"]
        d_start = next(r for r in decs if r["ids"]["tick"] >= 300)
        d_end = next(r for r in decs if r["ids"]["tick"] > d_start["ids"]["tick"])
        d_start["options"].append(_option(d_start["ids"]["tick"], "start", key, "2 sends, all-out", "kill@t300"))
        d_end["options"].append(_option(d_end["ids"]["tick"], "end", key, "issued: all 2 sends", "kill@t300"))
        d_end["options"].append(_option(d_end["ids"]["tick"], "end", "send:9xRedGroup1|allout", "expired: 1 of 9",
                                        "kill@t300"))
        at = next(i for i, r in enumerate(recs) if r.get("type") == "summary")
        recs.insert(at, _kill_fork(9101, 300, [("RedGroup1", 2)], [300, 302], 9, 400))

    path = _planted(tmp_path, run[3], plant)
    rep = predict_diff(run[0], path, gd=gd)
    (row,) = rep.of("kill")  # the expired order is no row
    assert row.plan == "2xRedGroup1|allout" and row.fork_id == 9101 and row.query_id == "kill@t300"
    assert row.predicted == 9 and row.detail["predicted_death_tick"] == 699
    assert row.window == (300, 700) and row.detail["shift"] == 0 and row.detail["first_send"] is None
    assert row.recorded == _drop(frames, 1, 300, 700)  # the opponent's lives over the fork's frames
    assert row.detail["opponent_reactions"] == []
    # the order's delay moves the window's end: our first RedGroup1 seen 25 ticks after the plan's first purchase
    from bloonsim.match.actions import SendBloons

    rec = Recorded(run[0], gd)
    rec.sends.append((325, 0, SendBloons("RedGroup1")))
    log = typed(read_log(path))
    (row2,) = _kill_rows(rec, log["decisions"], log["forks"])
    assert row2.detail["shift"] == 25 and row2.window == (300, 725) and row2.detail["first_send"] == 325


# ------------------------------------------------------------------------------------------------------------------
# report, CLI, guest
# ------------------------------------------------------------------------------------------------------------------

def test_report_json_and_versions(base, run):
    j = json.loads(json.dumps(base.to_json()))
    assert j["format"] == "bloonsim-predict-diff" and j["me"] == 0
    assert set(j["summary"]) == {"field", "kill", "threat", "belief"}
    head = run[3][0]
    for k in ("behaviour_hash", "compute_hash", "opponent_model_hash"):
        assert j["versions"][k] == head["versions"][k]
    assert j["worst"] and all(w["decision_id"] for w in j["worst"])
    assert all(w["kind"] != "belief" for w in j["worst"]) and all(w["kind"] == "belief" for w in j["worst_belief"])
    md = base.markdown()
    assert md.startswith("# Prediction diff") and "| field |" in md and "Threat coverage: 0 of 2" in md


def test_cli_writes_both_files(run, tmp_path, capsys):
    from bloonsim.live.predict import main

    out, md = tmp_path / "r.json", tmp_path / "r.md"
    assert main([str(run[0]), "--decisions", str(run[2]), "--out", str(out), "--md", str(md)]) == 0
    j = json.loads(out.read_text())
    assert j["rows"] and j["summary"]["field"]["rows"] >= 2
    assert md.read_text().startswith("# Prediction diff")
    assert "report ->" in capsys.readouterr().out


def test_guest_recording_in_client_mode(gd, run, base, tmp_path, capsys):
    """``--guest``: the opponent's own client recording (local slot 1, slot 0 its mirror) gives their exact cash,
    aligned on round 1; the same match recorded from slot 1 gives the export's rows. A recording that is not a client trace of
    the opponent's field is refused (exit 2)."""
    from bloonsim.live.predict import client_slot, guest_mode_available, main, predict_diff
    from bloonsim.trace.reader import Trace

    assert guest_mode_available()
    assert client_slot(Trace.open(run[1])) == 1 and client_slot(Trace.open(run[0])) is None
    rep = predict_diff(run[0], run[2], guest_trace=run[1], gd=gd)
    assert rep.belief_source == "guest"
    a = [(r.decision_id, r.recorded, r.detail["contained"]) for r in rep.of("belief")]
    b = [(r.decision_id, r.recorded, r.detail["contained"]) for r in base.of("belief")]
    assert a == b and len(a) > 10
    assert any("client mode (local slot 1, the guest client; host slot 0)" in n and "offset 0" in n
               for n in rep.notes), rep.notes
    # our own export as the "guest": no mirror field, not a client recording
    with pytest.raises(ValueError, match="not a client recording"):
        predict_diff(run[0], run[2], guest_trace=run[0], gd=gd)
    out = tmp_path / "g.json"
    code = main([str(run[0]), "--decisions", str(run[2]), "--guest", str(run[0]), "--out", str(out)])
    assert code == 2 and "not a client recording" in capsys.readouterr().err and not out.exists()
    code = main([str(run[0]), "--decisions", str(run[2]), "--guest", str(run[1]), "--out", str(out)])
    assert code == 0 and json.loads(out.read_text())["belief_source"] == "guest"


def test_guest_mode_missing_module(run, monkeypatch):
    """Only a checkout without ``bloonsim.match.client`` refuses ``--guest`` as unavailable."""
    from bloonsim.live import predict as P

    monkeypatch.setattr(P, "guest_mode_available", lambda: False)
    with pytest.raises(P.GuestModeUnavailable, match="bloonsim.match.client"):
        P.predict_diff(run[0], run[2], guest_trace=run[1])


@pytest.mark.slow
def test_guest_loader_on_session_p(gd, run):
    """The recorded guest trace of session P (``private_wattle_P1``, an online private match, local slot 1, no host
    trace): read in client mode, its local slot is 1 and its round-1 frame is found, so it aligns. (It is not a guest of
    our synthetic match: only the loader is checked.)"""
    from tests.trace_real._traces import path, path_of

    p = path_of("private_wattle_P1")
    if p is None or not p.exists():
        pytest.skip(f"trace private_wattle_P1 not present: {path('private_wattle_P1')}")
    from bloonsim.live.predict import Recorded, _load_guest
    from bloonsim.trace.reader import Trace

    rec = Recorded(run[0], gd)  # our side: slot 0, so the opponent's field is slot 1 = P's local slot
    guest, notes = _load_guest(p, rec)
    assert guest.slot == 1 and guest.cash
    from bloonsim.trace.diff import trace_round_start_tick

    rg = trace_round_start_tick(Trace.open(p).frames(1))
    assert guest.offset == rg - trace_round_start_tick(Trace.open(run[0]).frames(0))
    assert "the guest client; host slot 0" in notes[0]
