"""``tools/match_reading.py`` (ROADMAP E10: read one real match and classify the loss).

Planted match: ``tests/helpers/_d9_planted.py`` (Park, a held red rush by slot 1, a natural leak of slot 1, then slot
0's 12 x BlueGroup1 rush that slot 1 dies to, 137 lives at round 4). The reading side is slot 1 (the loser). Session
folders are planted next to the trace (``summary.json`` naming the trace by a relative path, a decision log whose
states are the trace's own values at their ticks, an actuation log):

* no session: the reading follows the loser, the rounds table carries both boards, the sends and the leaked bloons
  (the round-4 and round-5 losses are exactly Blue x2 + Red x1 lives each), the bot-side sections say "no session
  logs" and the class is strategy;
* a "safe" threat think with forks in the fatal window -> verdict; plus a failed upgrade there -> actuation (earlier
  in the chain); plus a decision row whose lives differ from the trace -> perception (earliest);
* the actions table, the not-ok list with rounds, the pending-send-panel count, the CLI files;
* the sim replay of the planted match reproduces both lives timelines;
* the real session folders / Battles TV trace when present (skipped otherwise).
"""

from __future__ import annotations

import gzip
import importlib.util
import json
from pathlib import Path

import pytest

from tests.helpers import _d9_planted as P

pytestmark = pytest.mark.needs_game_data

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "match_reading.py"
_spec = importlib.util.spec_from_file_location("_t_match_reading", _TOOL)
MR = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(MR)

US = 1  # the planted loser
FATAL_THINK_TICK = 4300  # engine tick of the planted threat think (the blue rush starts at 4400)


# ------------------------------------------------------------------------------------------------------------------
# fixtures
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def planted(gd, tmp_path_factory):
    from bloonsim.trace.reader import Trace

    d = tmp_path_factory.mktemp("match_reading")
    (d / "traces").mkdir()
    path, _m = P.export(gd, d / "traces" / "btdb_planted_park_Assault_m1.btrace")
    truth = {}
    for fr in Trace.open(path).frames(US):
        truth[fr.tick] = {"lives": int(fr.player["lives"]), "cash": float(fr.player["cash"]),
                          # the perception check compares the board's length only
                          "board": [[int(t["type"]), 0, 0, t["x"], t["y"], "first"] for t in fr.towers
                                    if not t["removed"]],
                          "round": int(fr.round["round"]) if fr.round is not None else 0}
    return d, path, truth


@pytest.fixture(scope="module")
def offset(planted):
    from bloonsim.trace.dataset import open_context

    return open_context(planted[1]).offset


def _decision(tick, truth, offset, *, thinks=(), lives_delta=0):
    t = truth[tick + offset - 1]
    return {"type": "decision", "ids": {"decision_id": f"t{tick}", "tick": tick, "side": US},
            "state": {"tick": tick, "round": t["round"], "me": {"cash": t["cash"], "lives": t["lives"] + lives_delta,
                                                                "board": t["board"]},
                      "them": {}},
            "thinks": list(thinks), "candidates": [], "options": [], "events": [], "orders": [],
            "choices": {"emitted": [], "holds": [], "eco_held": "", "held": []},
            "status": {"threat_status": "safe", "need": None}}


def _think(tick, forks=6, answer="armed none; safe"):
    return {"kind": "threat", "role": "threat", "query_id": f"threat@{tick}", "tick": tick, "round": 4,
            "forks": forks, "ticks": 900, "answer": answer, "cancelled": False}


def _act(seq, tick, kind, action, *, ok=True, reason="", plan_error=False, verified=True):
    t = 1000.0 + tick / 60.0
    return {"session": "planted", "seq": seq, "decision": seq, "decision_id": f"t{tick}", "tick": tick,
            "early": False, "kind": kind, "action": action, "t_submit": t, "t_first_input": t + 0.01,
            "t_last_input": t + 0.1, "t_verified": t + 0.3 if (ok and verified) else None,
            "verify_tick": tick + 18 if (ok and verified) else None,
            "verify_source_t": t + 0.25 if (ok and verified) else None, "ok": ok, "reason": reason, "attempts": 1,
            "dry_run": False, "t_frame_source": t - 0.03, "frame_to_input_ms": 40.0,
            "frame_to_verified_ms": 280.0 if (ok and verified) else None, "plan_error": plan_error,
            "rejected": None, "effect": None}


def _blue_fork():
    """The threat fork of the planted think: the blue rush exactly as sent, judged held (0 lives lost) over 1600
    ticks (the match lost 137 there)."""
    _p, bs, t0, n, gap = P.RUSHES[1]
    return {"type": "fork", "kind": "vuln",
            "ids": {"fork_id": 1, "query_id": f"threat@{FATAL_THINK_TICK}", "decision_id": f"t{FATAL_THINK_TICK}",
                    "role": "threat", "match_id": "planted", "position_id": None},
            "versions": None,
            "question": {"plan": {"key": f"{n}x{bs}|allout", "composition": [[bs, n]], "spacing": "allout",
                                  "purchase_ticks": [t0 + k * gap for k in range(n)], "tick0": FATAL_THINK_TICK},
                         "reaction_set": "none", "attacker_cash": 0.0},
            "answer": {"verdict": "held", "lives_lost": 0, "ticks": 1600, "reactions": []},
            "order": {}, "context": {"tick": FATAL_THINK_TICK, "armed": "none", "mode": "periodic"}, "extra": {}}


def _session(planted, offset, name, *, failed=False, mismatch=False, think=True, fork=False):
    d, path, truth = planted
    sd = d / "sessions" / name
    sd.mkdir(parents=True)
    ticks = [1000, 2000, 3000, FATAL_THINK_TICK, 4800, 5400]
    dec = [{"type": "header", "schema": 1, "session": "planted", "match": {"side": US, "map": "park"}}]
    for t in ticks:
        th = [_think(t)] if (think and t == FATAL_THINK_TICK) else []
        if fork and t == FATAL_THINK_TICK:
            dec.append(_blue_fork())
        dec.append(_decision(t, truth, offset, thinks=th, lives_delta=20 if (mismatch and t == 4800) else 0))
    dec.append({"type": "summary", "session": "planted", "rush_events": [{"first_tick": 4401, "tick": 4405}]})
    with gzip.open(sd / "dec.jsonl.gz", "wt", encoding="utf-8") as fh:
        for r in dec:
            fh.write(json.dumps(r) + "\n")
    act = [_act(1, 1000, "PlaceTower", "PlaceTower(tower='MonkeyApprentice', x=1.0, y=2.0)"),
           _act(2, 3000, "SendBloons", "SendBloons(bloonset='RedGroup1')", ok=False, plan_error=True,
                reason="plan: layout 'arena' has no 'send_panel' button (pending)"),
           _act(3, 3001, "SendBloons", "SendBloons(bloonset='RedGroup1')", ok=False, plan_error=True,
                reason="plan: layout 'arena' has no 'send_panel' button (pending)")]
    if failed:
        act.append(_act(4, 4500, "UpgradeTower", "UpgradeTower(tower_id=0, path=0)", ok=False,
                        reason="verify failed: no tower_upgraded event"))
    (sd / "act.jsonl").write_text("".join(json.dumps(r) + "\n" for r in act), encoding="utf-8")
    (sd / "lat.jsonl").write_text("", encoding="utf-8")
    summ = {"trace": "traces/" + path.name, "armed": True, "actuator": {"dry_run": False},
            "session": {"id": "planted", "cmd": "match", "slot": US, "stop": "lives", "replay_id": None,
                        "logs": {"latency": "lat.jsonl", "decision": "dec.jsonl.gz", "actuation": "act.jsonl",
                                 "summary": "summary.json"}}}
    (sd / "summary.json").write_text(json.dumps(summ), encoding="utf-8")
    return sd


@pytest.fixture(scope="module")
def alone(planted):
    return MR.read_match(planted[1], sim=False)


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def test_helpers():
    assert MR.clock(3600) == "1:00" and MR.clock(None) == "-"
    assert MR.act_status({"ok": True}) == "ok"
    assert MR.act_status({"ok": False, "plan_error": True, "seq": 1}) == "plan error"
    assert MR.act_status({"ok": False, "seq": None, "reason": "disarmed: stop file"}) == "refused"
    assert MR.act_status({"ok": False, "seq": 3, "rejected": "power_not_ready"}) == "refused"
    assert MR.act_status({"ok": False, "seq": 3, "reason": "verify failed: x"}) == "failed"
    # the E10 match 1 form of a send the layout cannot make: no plan_error flag, a "pending:" reason
    assert MR.act_status({"ok": False, "seq": 7, "plan_error": False,
                          "reason": "pending: layout 'tablet': button 'send_panel' is pending (not measured yet)"}) \
        == "plan error"
    t = MR.think_line({"tick": 9, "role": "event", "forks": 4,
                       "answer": "armed tb; break:4xBlackSpaced1|allout:broken (2 failing) -> fix place:Tack $400 "
                                 "held=True [rush event t9]"})
    assert (t["verdict"], t["plan"], t["plan_verdict"], t["failing"]) == ("break", "4xBlackSpaced1|allout", "broken", 2)
    assert t["fix"] == "fix place:Tack $400 held=True"
    assert MR.think_line({"answer": "armed none; safe", "forks": 0})["verdict"] == "safe"
    assert MR.qs([1, 2, 3, 4]) == {"n": 4, "p50": 2.0, "p90": 4.0, "max": 4.0}


# ------------------------------------------------------------------------------------------------------------------
# a trace alone
# ------------------------------------------------------------------------------------------------------------------

def test_trace_alone_reads_the_loser(alone):
    R = alone
    assert R["slot"] == US and R["result"] == "loss" and R["session"] is None
    assert [m["id"] for m in R["moments"]] == ["leak00", "rush01"] and R["fatal"]["id"] == "rush01"
    assert R["fatal"]["died"] and R["fatal"]["lives_lost"] == 137
    rows = {r["round"]: r for r in R["rounds"]}
    assert sorted(rows) == [1, 2, 3, 4, 5]
    r4, r5 = rows[4]["p"][US], rows[5]["p"][US]
    # every lost life is a leaked Blue (2 lives) or Red (1 life)
    for r in (r4, r5):
        assert r["lost"] == 2 * r["leaked"].get("Blue", 0) + r["leaked"].get("Red", 0) > 0
    assert r5["lives"] == 0 and r4["lost"] + r5["lost"] + rows[3]["p"][US]["lost"] == 150
    assert dict(rows[4]["p"][0]["sends"]) == {"BlueGroup1": 12} and dict(rows[2]["p"][US]["sends"]) == {"RedGroup1": 14}
    assert rows[2]["p"][0]["towers"].count("Bloonchipper 0-0") == 2 and rows[1]["p"][US]["towers"] == \
        ["MonkeyApprentice 0-0"]
    C = R["classification"]
    assert C["class"] == "strategy" and C["fatal"] == "rush01"
    assert all("no session logs" in C["checked"][c] for c in ("perception", "actuation", "verdict"))
    md = MR.markdown(R)
    for s in ("## 1. Match", "## 2. Round by round", "## 3. The bot's actions", "## 4. The moments that mattered",
              "## 5. The sim's view", "## 6. Classification", "No session logs", "**loss**", "rush01 (fatal)",
              "Blue x"):
        assert s in md, s


def test_sim_replay_reproduces_the_planted_lives(planted):
    R = MR.read_match(planted[1], sim=True)
    S = R["sim"]
    assert S["frames"] > 0 and S["lives"] == {} and S["first"] == {}, S
    assert "lives timeline: reproduced" in MR.markdown(R)


# ------------------------------------------------------------------------------------------------------------------
# with a session
# ------------------------------------------------------------------------------------------------------------------

def test_verdict_when_a_forked_think_judged_the_fatal_window_safe(planted, offset):
    sd = _session(planted, offset, "verdict")
    R = MR.read_match(session=sd, sim=False)
    assert Path(R["session"]["trace"]).resolve() == Path(planted[1]).resolve() and R["slot"] == US
    assert R["perception"]["rows"] == 6 and R["perception"]["mismatch"] == []
    assert R["missed_rushes"] == [] and R["rush_events_seen"] == 1
    C = R["classification"]
    assert C["class"] == "verdict", C
    assert any(f"t{FATAL_THINK_TICK} threat think (6 forks)" in e for e in C["evidence"]["verdict"])
    d = R["fatal"]["decisions"]
    assert [t["tick"] for t in d["thinks"]] == [FATAL_THINK_TICK] and d["decisions"] == 4
    A = R["actions"]
    assert A["kinds"] == {"PlaceTower": {"ok": 1}, "SendBloons": {"plan error": 2}}
    assert A["sends_not_made"] == 2 and A["click_to_verified_ms"]["n"] == 1
    assert [(x["tick"], x["kind"], x["status"]) for x in A["not_ok"]] == [(3000, "SendBloons", "plan error"),
                                                                          (3001, "SendBloons", "plan error")]
    md = MR.markdown(R)
    assert "Class: **verdict**" in md and "could not make (SendBloons plan errors" in md and ": 2 (" in md


def test_the_bots_fork_at_the_fatal_rush_against_the_match(planted, offset):
    """A logged threat fork of the blue rush that predicted 0 lives lost: ``predict_diff``'s row over the fatal
    moment is a verdict evidence line and section 5 prints it."""
    R = MR.read_match(session=_session(planted, offset, "fork", think=False, fork=True), sim=False)
    fa = R["fork_agreement"]
    assert fa is not None and fa["coverage"]["matched"] == 1, fa
    (row,) = [r for r in fa["rows"] if r["kind"] == "threat"]
    assert row["predicted"] == 0 and row["recorded"] > 0 and row["clean"], row
    C = R["classification"]
    assert C["class"] == "verdict" and any("the fork predicted 0" in e for e in C["evidence"]["verdict"]), C
    assert R["fatal"]["decisions"]["forks"] == 1 and R["fatal"]["decisions"]["fork_verdicts"] == {"held": 1}
    assert "predicted 0 lives lost, recorded" in MR.markdown(R)


def test_actuation_precedes_verdict(planted, offset):
    R = MR.read_match(session=_session(planted, offset, "actuation", failed=True), sim=False)
    C = R["classification"]
    assert C["class"] == "actuation" and C["evidence"]["verdict"], C
    assert C["evidence"]["actuation"][0].startswith("t4500 UpgradeTower failed: verify failed")
    bad = [x for x in R["actions"]["not_ok"] if x["kind"] == "UpgradeTower"]
    assert len(bad) == 1 and bad[0]["round"] == 4 and bad[0]["status"] == "failed"
    assert R["fatal"]["decisions"]["defensive_not_ok"]


def test_perception_precedes_everything(planted, offset):
    R = MR.read_match(session=_session(planted, offset, "perception", failed=True, mismatch=True), sim=False)
    C = R["classification"]
    assert C["class"] == "perception", C
    assert len(R["perception"]["mismatch"]) == 1 and "lives logged" in C["evidence"]["perception"][0]
    assert C["evidence"]["actuation"] and C["evidence"]["verdict"]


def test_no_think_no_failure_is_strategy(planted, offset):
    R = MR.read_match(session=_session(planted, offset, "strategy", think=False), sim=False)
    assert R["classification"]["class"] == "strategy"
    assert "6 of 6 decision rows emitted nothing" in R["classification"]["evidence"]["strategy"]


def test_cli_writes_markdown_and_json(planted, offset, tmp_path):
    sd = _session(planted, offset, "cli")
    md, js = tmp_path / "r.md", tmp_path / "r.json"
    lines = []
    assert MR.main(["--session", str(sd), "--no-sim", "--md", str(md), "--json", str(js)], out=lines.append) == 0
    assert md.read_text().startswith("# Match reading: btdb_planted_park_Assault_m1")
    j = json.loads(js.read_text())
    assert j["classification"]["class"] == "verdict" and j["record"]["map"] == "park" and j["slot"] == US
    assert MR.main(["--trace", str(tmp_path / "missing.btrace"), "--no-sim"], out=lines.append) == 2


def test_live_run_end_of_session_reading(planted, offset):
    """``bloonsim.live.run``'s end-of-session reading with this tool: the newest trace of
    ``<session>/traces/validation/`` read with the session's logs into ``<session>/reading.md``."""
    import shutil

    from bloonsim.live import run as RUN

    sd = _session(planted, offset, "live_end")
    v = sd / "traces" / "validation"
    v.mkdir(parents=True)
    shutil.copyfile(planted[1], v / planted[1].name)
    res = RUN.write_reading(sd, session="planted", sim=False)
    assert res["error"] is None and res["class"] == "verdict" and res["trace"] == str(v / planted[1].name), res
    text = (sd / "reading.md").read_text()
    assert f"with the trace `{planted[1].name}`" in text and "Class: **verdict**" in text
    assert "# Match reading: btdb_planted_park_Assault_m1" in text
    assert RUN.reading_line(res).startswith(f"reading: {sd / 'reading.md'} (class verdict; first fix: rebuild")


# ------------------------------------------------------------------------------------------------------------------
# a session without its trace (the logs alone)
# ------------------------------------------------------------------------------------------------------------------

def _drop_trace(sd):
    """The session's summary names a trace that is not there (the recorder left none)."""
    summ = json.loads((sd / "summary.json").read_text())
    summ["trace"] = "traces/validation/missing_patch_Arena_m1.btrace"
    (sd / "summary.json").write_text(json.dumps(summ), encoding="utf-8")
    return sd


def test_without_its_trace_the_session_is_read_from_its_logs(planted, offset):
    sd = _drop_trace(_session(planted, offset, "notrace_actuation", failed=True))
    assert MR.load_session(sd)["trace"] is None
    R = MR.read_match(session=sd, sim=False)
    # the planted decision rows end at t5400 with 125 lives: the logs do not see the death
    assert R["logs_only"] and R["trace"] is None and R["slot"] == US and R["result"] == "unknown"
    assert R["actions"]["kinds"] == {"PlaceTower": {"ok": 1}, "SendBloons": {"plan error": 2},
                                     "UpgradeTower": {"failed": 1}}
    # the moments: the lives drops of the decision rows (150 -> 138 -> 137) and the bot's rush event (t4401)
    assert [(m["id"], m["tick"], m["lives_lost"]) for m in R["moments"]] == [("leak00", 4000, 13),
                                                                            ("rush00", 4401, 13)]
    assert R["fatal"]["id"] == "leak00"
    C = R["classification"]
    assert C["class"] == "actuation" and C["logs_only"], C
    assert C["evidence"]["actuation"][0].startswith("t4500 UpgradeTower failed: verify failed")
    assert "no trace" in C["checked"]["perception"]
    md = MR.markdown(R)
    for s in ("# Match reading: session planted (logs only)", "## 3. The bot's actions", "| UpgradeTower | 0 | 1 |",
              "Class: **actuation** (from logs only).", "* Decision loop (0 lat.jsonl rows",
              "missing_patch_Arena_m1.btrace` was not found"):
        assert s in md, s
    for sec in ("## 2. Round by round", "## 5. The sim's view"):  # the trace's sections: one "no trace" line each
        body = md.split(sec, 1)[1].split("##", 1)[0].strip()
        assert body.startswith("No trace:") and "\n" not in body, (sec, body)
    assert "The opponent's board and loadout: no trace." in md
    assert MR.to_json(R)["classification"]["class"] == "actuation"


def test_without_its_trace_a_safe_think_is_still_a_verdict(planted, offset):
    R = MR.read_match(session=_drop_trace(_session(planted, offset, "notrace_verdict")), sim=False)
    C = R["classification"]
    assert C["class"] == "verdict" and C["logs_only"], C
    assert any(f"t{FATAL_THINK_TICK} threat think (6 forks)" in e for e in C["evidence"]["verdict"])


def test_no_trace_flag_and_the_live_runs_reading(planted, offset):
    """``--no-trace`` reads the logs although the trace is there; ``bloonsim.live.run.write_reading`` with no trace in
    the session folder writes a reading with a class instead of a failure line."""
    from bloonsim.live import run as RUN

    sd = _session(planted, offset, "notrace_cli", failed=True)
    lines: list[str] = []
    assert MR.main(["--session", str(sd), "--no-sim", "--no-trace"], out=lines.append) == 0
    assert "Class: **actuation** (from logs only)." in lines[-1]
    sd2 = _drop_trace(_session(planted, offset, "notrace_live", failed=True))
    res = RUN.write_reading(sd2, session="planted", sim=False)
    assert res["error"] is None and res["trace"] is None and res["class"] == "actuation", res
    text = (sd2 / "reading.md").read_text()
    assert "Class: **actuation** (from logs only)." in text and "## 3. The bot's actions" in text


def test_a_tables_decision_log_is_read_without_its_decision_rows(planted, offset):
    """The live default core writes ``tables/1`` rows, not ``search/1`` decision rows: the reading (with the trace and
    from the logs alone, through ``live.run.write_reading``) does not fail and says so in one line."""
    import shutil

    from bloonsim.live import run as RUN

    def tables_log(sd):
        rows = [{"type": "header", "schema": "tables/1", "player": "tables", "match": {"side": US, "map": "park"}}]
        rows += [{"type": "tables", "schema": "tables/1", "tick": t, "round": 2, "seq": i, "cash": 500.0,
                  "income": 250.0, "lives": [150, 150], "belief": None, "tables": {}, "hold": None,
                  "decision": None, "economy_moves": [], "timings": {}, "lab": {}}
                 for i, t in enumerate((1000, 2000, 3000))]
        with gzip.open(sd / "dec.jsonl.gz", "wt", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return sd

    sd = tables_log(_session(planted, offset, "tables_trace"))
    v = sd / "traces" / "validation"
    v.mkdir(parents=True)
    shutil.copyfile(planted[1], v / planted[1].name)
    res = RUN.write_reading(sd, session="planted", sim=False)
    assert res["error"] is None, res
    assert "3 `tables/1` rows (the table core)" in (sd / "reading.md").read_text()
    sd2 = tables_log(_drop_trace(_session(planted, offset, "tables_logs_only")))
    res2 = RUN.write_reading(sd2, session="planted", sim=False)
    assert res2["error"] is None, res2
    assert "3 `tables/1` rows (the table core)" in (sd2 / "reading.md").read_text()


# ------------------------------------------------------------------------------------------------------------------
# real folders (skipped when absent)
# ------------------------------------------------------------------------------------------------------------------

def _game_data_dir(*parts):
    from bloonsim.trace.dataset import repo_roots

    for r in repo_roots(_TOOL):
        p = r.joinpath("game_data", *parts)
        if p.exists():
            return p
    return None


def test_real_practice_session_e4_armed2():
    sd = _game_data_dir("live_sessions", "e4_armed2")
    if sd is None or not (sd / "summary.json").is_file():
        pytest.skip("game_data/live_sessions/e4_armed2 not present")
    if MR.load_session(sd)["trace"] is None:
        pytest.skip("its trace is not present")
    R = MR.read_match(session=sd, sim=False)
    assert R["result"] == "loss" and R["actions"]["rows"] == 0 and R["slot"] == 0
    C = R["classification"]
    assert C["class"] == "strategy" and "opening" in C["fix"]
    assert R["perception"]["mismatch"] == []


def test_real_battles_tv_trace_alone():
    p = _game_data_dir("traces", "battles_tv", "btdb_20261017_163720_mine_Arena_m1.btrace")
    if p is None:
        pytest.skip("the Battles TV mine trace is not present")
    R = MR.read_match(p, sim=False)
    assert R["session"] is None and R["record"]["kind"] == "battles_tv" and len(R["rounds"]) == 19
    assert R["classification"]["class"] == "strategy" and "No session logs" in MR.markdown(R)


def test_real_e10_first_match_when_present():
    sd = _game_data_dir("live_sessions", "e10_match1")
    if sd is None or not (sd / "summary.json").is_file():
        pytest.skip("game_data/live_sessions/e10_match1 not present yet")
    R = MR.read_match(session=sd, sim=False)
    C = R["classification"]
    assert C["class"] in (None, *MR.CLASSES)
    # no evidence line is a send the layout cannot make (those are counted in section 4)
    assert not any("send_panel" in e for e in C["evidence"]["actuation"])
    # the logs alone give the same class (the failed BombTower placements)
    L = MR.read_match(session=sd, sim=False, no_trace=True)
    assert L["logs_only"] and L["classification"]["class"] == C["class"]
    assert "(from logs only)" in MR.markdown(L)


# ---------------------------------------------------------------------------------------------- 7. verdicts vs reality
def _drow(tick: int, orders: list[str], *, ks: dict | None = None, emitted: list[dict] | None = None) -> dict:
    return {"type": "decision", "ids": {"decision_id": f"t{tick}", "tick": tick}, "orders": orders,
            "kill_scan": ks or {}, "choices": {"emitted": emitted or []}, "status": {}}


def _send(did: int, tick: int, bloonset: str, *, ok: bool = True, t: float = 0.0, reason: str = "",
          price: float = 60.0) -> dict:
    return {"kind": "SendBloons", "decision_id": f"t{did}", "tick": tick, "verify_tick": tick + 10 if ok else None,
            "action": f"SendBloons(bloonset='{bloonset}', camo=False, regrow=False)", "ok": ok, "dropped": not ok,
            "reason": reason, "t_first_input": t if ok else None, "effect": {"price": price} if ok else None,
            "gaps": []}


def _kill(tick: int, label: str, cost: int, taken: int) -> dict:
    return _drow(tick, [f"t{tick} r5 kill {label} ${cost} (kill_pending from t{tick}: cash there)"],
                 ks={"best": label, "lives_taken": taken,
                     "order": {"label": label, "schedule": [[tick, "send", "x"], [tick + 60, "send", "x"]]}},
                 emitted=[{"kind": "send_plan", "key": f"send:{label}"}])


def test_verdicts_vs_reality_on_a_synthetic_log():
    dec = [{"type": "header", "compute": {}},
           _kill(100, "2xBlackSpaced1|human", 120, 20),       # his lives 100 -> 85: 15 >= 50 % of 20 -> true kill
           _kill(3000, "3xWhiteSpaced1|human", 150, 30),      # one lands, he loses nothing -> false kill
           _kill(6000, "4xZebraSpaced1|human", 400, 40),      # the executor cancelled the burst -> cancelled
           _drow(8000, ["t8000 r10 scan: field 3 bloons RBE 3; the board loses 40 of 100 lives [forecast t8000, 600 "
                        "ticks] -> holds"]),                  # we lose 20 in its window -> true forecast
           _drow(9000, ["t9000 r11 scan: field 2 bloons RBE 2; the board loses 30 of 80 lives [forecast t9000, 600 "
                        "ticks] -> holds"]),                  # nothing lost, nothing bought -> false alarm
           _drow(9100, [], emitted=[{"kind": "eco_send", "key": "eco:PinkGroup1"}])]
    act = [_send(100, 100, "BlackSpaced1", t=1.0), _send(100, 160, "BlackSpaced1", t=2.5),
           _send(3000, 3000, "WhiteSpaced1", t=50.0), _send(3000, 3010, "WhiteSpaced1", ok=False,
                                                            reason="dropped: superseded by decision 9"),
           _send(6000, 6000, "ZebraSpaced1", ok=False, reason="burst cancelled: slip 7.5 s"),
           _send(9100, 9100, "PinkGroup1", price=90.0), _send(9100, 9200, "PinkGroup1", price=90.0)]
    rec = {"kind": "session logs", "tick_offset": 1, "rounds": [{"round": 1, "start": [0, 0]}],
           "lives": {"0": [[0, 100], [8300, 80]], "1": [[0, 100], [500, 85]]}, "actions": []}
    R = {"session": {"decision": dec, "actuation": act, "summary": {}}, "record": rec, "slot": 0}
    V = MR.verdicts(R)
    assert [o["verdict"] for o in V["kills"]] == ["true kill", "false kill", "cancelled"]
    k = V["kills"]
    assert (k[0]["predicted"], k[0]["recorded"], k[0]["landed"], k[0]["first_to_last_s"]) == (20, 15, 2, 1.5)
    assert k[1]["dropped"] == {"superseded": 1} and k[1]["his_inputs"] is None   # logs only: no trace inputs
    assert k[2]["dropped"] == {"burst cancelled": 1} and k[2]["landed"] == 0
    assert [(x["tick"], x["verdict"]) for x in V["forecasts"]] == [(8000, "true forecast"), (9000, "false alarm")]
    assert [(e["tick"], e["spent"]) for e in V["eco"]] == [(9100, 90.0), (9200, 90.0)]
    S = V["summary"]
    assert (S["kill_orders"], S["true_kill"], S["false_kill"], S["unsent"], S["cancelled"]) == (3, 1, 1, 0, 1)
    assert S["kill_sends_dropped_superseded_stale"] == 1
    assert (S["forecasts"], S["true_forecast"], S["false_alarm"], S["miss"]) == (2, 1, 1, 0)
    assert S["eco_in_danger"] == 180.0 and S["ace_coverage"] == "not logged"
    L: list[str] = []
    MR._md_verdicts({"verdicts": V}, L)
    md = "\n".join(L)
    assert "## 7. Verdicts vs reality" in md and "**false kill**" in md and "| total | | 2 sends | $180 |" in md


def test_real_e10_match6_verdicts_when_present():
    from tests.conftest import game_data_path

    sd = game_data_path("live_sessions/e10_match6")
    if not (sd / "summary.json").is_file():
        pytest.skip("game_data/live_sessions/e10_match6 not present")
    R = MR.read_match(session=sd, sim=False)
    V = R["verdicts"]
    r9 = next(o for o in V["kills"] if o["label"] == "20xBlackSpaced1+4xWhiteSpaced1|human|boost:first")
    assert r9["verdict"] == "false kill" and r9["predicted"] == 111 and r9["recorded"] < 0.5 * 111
    assert r9["cost"] == 1560 and r9["his_inputs"]
    f = next(x for x in V["forecasts"] if x["tick"] == 19209)
    assert f["verdict"] == "true forecast" and f["failing"] and f["recorded"] > 0
    assert V["summary"]["eco_in_danger"] > 0
    assert "## 7. Verdicts vs reality" in MR.markdown(R)


def test_economy_columns_and_the_econ_think_line():
    """[econ] the per-round economy (income x payouts + farm bananas, ``economy.ledger.economy_rate``) from the
    reading's board strings, and the econ think's line (best move, margins, both economies)."""
    from bloonsim.economy import ledger as E
    from bloonsim.economy.opponent_ledger import _farm_value_per_round

    MR.economy_of([], 0.0, 10)  # loads the game data once
    gd = MR._GD[0]
    two = MR.economy_of(["BananaFarm 2-0", "BananaFarm 2-0", "DartMonkey 2-2"], 300.0, 10)
    want = 300.0 * E.round_ticks(gd, 10) / (float(gd.rules.give_cash_timer) * 60.0) \
        + 2 * _farm_value_per_round(id(gd), gd, "BananaFarm", 2, 0)
    assert two is not None and abs(two - want) < 1e-2  # DT is the engine's float tick, not exactly 1/60
    assert MR.economy_of(["BananaFarm 2-0"], None, 10) is None
    t = MR.think_line({"kind": "econ", "role": "econ", "tick": 13860, "forks": 6, "answer": "farm:up:7:0 9000 | ...",
                       "verdict": "best:farm:up:7:0", "margin_eco": 420.0, "margin_hold": 900.0,
                       "economy_us": 612.0, "economy_them": 1580.0})
    assert t["verdict"] == "econ" and t["best"] == "farm:up:7:0" and t["economy_them"] == 1580.0
