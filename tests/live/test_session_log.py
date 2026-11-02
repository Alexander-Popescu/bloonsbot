"""The session log of ``bloonsim.live.run`` and ``tools/live_session_report.py`` (docs/live/ACCOUNT_SAFETY_2026-11-01.md
§4.6, §2.4; docs/io/LIVE_CALIBRATION.md §7b "Session log and timing report").

* the dry-run ``replay`` on the synthetic trace and the dry-run ``probe`` on the planted Training trace (the fixtures
  of ``test_run.py``): one session id per invocation, in every latency / actuation row, the decision log's header
  and summary records and the summary's ``session`` block (map, mode, live_online, slot, times, actions, stop, the
  recorder log's path and byte range); the report runs on those logs;
* a planted log set with known values: the reaction-delay, action-gap and hold quantiles, the pro numbers next to
  them (``human_reactions.json`` pooled and per class, a planted ``human_timing.json``) and the below-p10 flags.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.match.actions import SendBloons

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
ROOT = HERE.parents[1]

from test_run import _small_preset, _training_opener, no_quartz, training  # noqa: E402,F401

SID = re.compile(r"^session (\d{8}T\d{6}Z-[0-9a-f]{6})$")


def _tool():
    spec = importlib.util.spec_from_file_location("_t_live_session_report", ROOT / "tools" / "live_session_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def _sid(lines):
    ids = [m.group(1) for m in (SID.match(s) for s in lines if isinstance(s, str)) if m]
    assert len(ids) == 1, lines[:5]
    return ids[0]


def test_session_id_shape_and_uniqueness():
    from bloonsim.live.run import new_session_id

    a, b = new_session_id(0.0), new_session_id(0.0)
    assert a.startswith("19700101T000000Z-") and SID.match(f"session {a}") and a != b


# ------------------------------------------------------------------------------------------------------------------
# the dry runs
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.needs_game_data
def test_replay_dry_run_logs_carry_the_session(no_quartz, gd, tmp_path):  # noqa: F811
    import test_loop as tl

    from bloonsim.decision.declog import read_log
    from bloonsim.trace.sim_export import export_match

    m = tl._match(gd)
    k = [0]

    def before(match):
        if k[0] in tl.SENDS:
            match.submit(1, [SendBloons(tl.SENDS[k[0]])], at_tick=match.state.tick)
        k[0] += 1

    path = export_match(m, tmp_path / "synthetic.btrace", tl.TICKS, before_step=before)
    lines = []
    rc = no_quartz.main(["replay", str(path), "--calib", "synthetic", "--fast", "--workers", "0", "--preset",
                         _small_preset(), "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log",
                         str(tmp_path / "lat.jsonl"), "--decision-log", str(tmp_path / "dec.jsonl"), "--summary",
                         str(tmp_path / "sum.json")], out=lines.append)
    assert rc == 0, lines
    sid = _sid(lines)
    lat, act, dec = _rows(tmp_path / "lat.jsonl"), _rows(tmp_path / "act.jsonl"), read_log(tmp_path / "dec.jsonl")
    assert lat and act and dec
    assert all(r["session"] == sid for r in lat + act)
    assert [r["session"] for r in dec if r.get("type") in ("header", "summary")] == [sid, sid]
    rep = json.loads((tmp_path / "sum.json").read_text())
    s = rep["session"]
    assert s["id"] == sid and s["cmd"] == "replay" and s["map"] == rep["map"] and s["mode"] == rep["mode"]
    assert s["slot"] == rep["player"] and s["actions"] == rep["actions"] == len(act)
    assert s["by_kind"] == rep["by_kind"] and s["stop"] == "end of trace" and s["recorder_log"] is None
    assert s["start_unix"] <= s["end_unix"] and s["start_utc"].endswith("Z") and s["argv"][0] == "replay"
    assert s["logs"]["actuation"] == str(tmp_path / "act.jsonl")
    assert "mode_file" in s and set(s["trace_header"]) >= {"format", "game", "uuid", "unix_time"}

    # the report on the summary
    out = []
    assert _tool().main([str(tmp_path / "sum.json"), "--md", str(tmp_path / "rep.md")], gd=gd, out=out.append) == 0
    text = out[0]
    assert f"## Session `{sid}`" in text and "| reaction delay (all rushes) | ticks |" in text
    assert "| action gap | s |" in text and "| hold | s | not logged |" in text
    assert (tmp_path / "rep.md").read_text() == text
    n_rows = sum(int(m.group(1)) for m in re.finditer(r"^\| all \| (\d+) \|", text, re.M))
    assert n_rows == len(act)


@pytest.mark.needs_game_data
def test_probe_dry_run_logs_carry_the_session(no_quartz, gd, training, tmp_path):  # noqa: F811
    (tmp_path / "recorder.log").write_text("2026-11-01 10:00:00 recorder: armed\n")
    lines = []
    rc = no_quartz.main(["probe", "--calib", "synthetic", "--trace-dir", str(tmp_path), "--count", "2", "--actions",
                         "target", "--interval-s", "0.2", "--idle-s", "2", "--actuation-log",
                         str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"), "--summary",
                         str(tmp_path / "sum.json"), "--quiet"],
                        opener=_training_opener(gd, training, []), out=lines.append)
    assert rc == 0, lines
    sid = _sid(lines)
    lat, act = _rows(tmp_path / "lat.jsonl"), _rows(tmp_path / "act.jsonl")
    assert len(act) == 2 and lat and all(r["session"] == sid for r in lat + act)
    summ = json.loads((tmp_path / "sum.json").read_text())
    s = summ["session"]
    assert s["id"] == sid and s["cmd"] == "probe" and s["map"] == "park" and s["mode"] and s["slot"] == 0
    assert s["live_online"] is False and s["match"]["index"] == 1 and s["replay_id"] is None
    assert s["stop"] == summ["ended"] == "probe done" and s["actions"] == 2 and s["by_kind"] == {"SetTargeting": 2}
    rl = s["recorder_log"]
    assert rl["path"] == str(tmp_path / "recorder.log") and rl["size_at_start"] == rl["size_at_end"] > 0
    out = []
    assert _tool().main([str(tmp_path), "--no-classes"], out=out.append) == 0
    assert f"## Session `{sid}`" in out[0] and "| SetTargeting | 2 | 2 |" in out[0]


def test_a_refused_run_still_writes_the_session_block(no_quartz, tmp_path):  # noqa: F811
    from test_run import _live_args, _planted_header, _planted_opener

    p = _planted_header(tmp_path / "online.btrace")
    lines = []
    assert no_quartz.main(_live_args(tmp_path, "--armed"), opener=_planted_opener(p), out=lines.append) == 3
    s = json.loads((tmp_path / "sum.json").read_text())["session"]
    assert s["id"] == _sid(lines) and s["stop"] == "refused" and s["live_online"] is True and s["actions"] == 0
    assert s["map"] is None and s["slot"] == 0


# ------------------------------------------------------------------------------------------------------------------
# the planted log set
# ------------------------------------------------------------------------------------------------------------------
DELAYS = (6, 12, 18, 30, 60)  # ticks from first spawn to the first spend, one per rush
FIRST = (1000, 3000, 5000, 7000, 9000)


def _act_row(sid, seq, tick, kind, action, **kw):
    t = tick / 60.0
    row = {"session": sid, "seq": seq, "decision": seq, "decision_id": f"t{tick}", "tick": tick, "early": False,
           "kind": kind, "action": action, "t_submit": t, "t_first_input": t, "t_last_input": t, "t_verified": None,
           "verify_tick": None, "verify_source_t": None, "ok": True, "reason": "", "attempts": 1, "dry_run": True,
           "t_frame_source": t, "frame_to_input_ms": 0.0, "frame_to_verified_ms": None, "plan_error": False,
           "rejected": None, "effect": None}
    row.update(kw)
    return row


def _plant(d, sid="20261101T000000Z-abcdef"):
    d.mkdir(parents=True, exist_ok=True)
    act, seq = [], 0
    for f, dl in zip(FIRST, DELAYS):
        for tick, kind, action, kw in ((f + 1, "SetTargeting", "SetTargeting(tower_id=1, mode='Strong')", {}),
                                       (f + 2, "ActivatePower", "ActivatePower(power='BloonPower_Boost')", {}),
                                       (f + dl, "PlaceTower", "PlaceTower(tower='DartMonkey', x=1.0, y=2.0)",
                                        {"hold_ms": [80.0]})):
            seq += 1
            act.append(_act_row(sid, seq, tick, kind, action, **kw))
    # neither a plan error nor a refused row is an action that went out
    act.append(_act_row(sid, None, FIRST[0] + 3, "UpgradeTower", "UpgradeTower(1, 0)", ok=False, reason="disarmed"))
    act.append(_act_row(sid, 99, FIRST[0] + 4, "UpgradeTower", "UpgradeTower(1, 0)", plan_error=True, ok=False))
    events = [{"tick": f + 3, "first_tick": f, "wave_tick": f, "waves": ["CeramicSet"], "cost": 300.0, "rbe": 1,
               "reason": "rush", "round": 10} for f in FIRST]
    # a second event of the first cluster (it grew): still one rush
    events.append(dict(events[0], tick=FIRST[0] + 40, wave_tick=FIRST[0] + 30, cost=600.0))
    dec = [{"type": "header", "schema": 1, "session": sid, "match": {"map": "park"}},
           {"type": "decision", "events": events[:1]},
           {"type": "summary", "session": sid, "rush_events": events}]
    lat = [{"session": sid, "seq": i, "kind": "periodic"} for i in range(3)]
    for name, rows in (("act.jsonl", act), ("dec.jsonl", dec), ("lat.jsonl", lat)):
        (d / name).write_text("".join(json.dumps(r) + "\n" for r in rows))
    return sid


def _fake_gd():
    return SimpleNamespace(send=lambda b: SimpleNamespace(bloon="Ceramic" if "Ceramic" in b else "Red", cost=100.0))


def test_report_on_a_planted_log_set(tmp_path):
    from bloonsim.decision.humanreact import load_model

    T = _tool()
    sid = _plant(tmp_path / "logs")
    (tmp_path / "timing.json").write_text(json.dumps({
        "meta": {"unit": "s", "keys": "action_gap.all: seconds between consecutive actions"},
        "action_gap": {"all": {"n": 100, "p10": 0.3, "p50": 1.2, "p90": 4.0}}}))
    model = load_model()
    sessions = T.load_sessions(tmp_path / "logs")  # no summary: grouped by the rows' session id
    assert [s["id"] for s in sessions] == [sid]
    timing, meta = T.load_human_timing(tmp_path / "timing.json")
    rep = T.session_report(sessions[0], model, timing, _fake_gd())
    assert rep["actions"] == 17 and rep["sent"] == 15
    assert rep["by_kind"] == {"SetTargeting": {"rows": 5, "sent": 5}, "ActivatePower": {"rows": 5, "sent": 5},
                              "PlaceTower": {"rows": 5, "sent": 5}, "UpgradeTower": {"rows": 2, "sent": 0}}
    assert [r["first_tick"] for r in rep["rushes"]] == list(FIRST)
    assert [r["delay"] for r in rep["rushes"]] == list(DELAYS), "SetTargeting and a Bloon power are not spends"
    lines = {ln["metric"]: ln for ln in rep["lines"]}
    rx = lines["reaction delay (all rushes)"]
    assert rx["bot"] == {"n": 5, "p10": 6.0, "p50": 18.0, "p90": 60.0}
    pro = {q: float(model.delay(None, v)) for q, v in (("p10", 0.1), ("p50", 0.5), ("p90", 0.9))}
    assert {k: rx["pro"][k] for k in pro} == pro and rx["pro"]["n"] == model.data["all"]["n"]
    assert 18.0 < pro["p10"] < 60.0, "the planted values straddle the pro p10"
    assert rx["below_pro_p10"] == ["p10", "p50"]
    cer = lines["reaction delay (Ceramic)"]
    assert cer["bot"]["n"] == 5 and cer["pro"]["p10"] == float(model.delay("Ceramic", 0.1))
    gap = lines["action gap"]
    assert gap["bot"]["n"] == 14
    assert gap["bot"]["p10"] == pytest.approx(1 / 60, abs=1e-5)
    assert gap["bot"]["p50"] == pytest.approx(10 / 60, abs=1e-5)
    assert gap["bot"]["p90"] == pytest.approx(1989 / 60, abs=1e-5)
    assert gap["pro"]["p10"] == 0.3 and gap["below_pro_p10"] == ["p10", "p50"]
    hold = lines["hold"]
    assert hold["bot"] == {"n": 5, "p10": pytest.approx(0.08), "p50": pytest.approx(0.08), "p90": pytest.approx(0.08)}
    assert hold["pro"] is None and hold["below_pro_p10"] == []
    cer_flags = [k for k in ("p10", "p50", "p90") if cer["bot"][k] < cer["pro"]["p10"]]
    assert cer["below_pro_p10"] == cer_flags
    assert rep["flags"] == (["reaction delay (all rushes) p10", "reaction delay (all rushes) p50"]
                            + [f"reaction delay (Ceramic) {k}" for k in cer_flags]
                            + ["action gap p10", "action gap p50"])
    # the CLI prints the same numbers and the flags
    out = []
    assert T.main([str(tmp_path / "logs"), "--human-timing", str(tmp_path / "timing.json")], gd=_fake_gd(),
                  out=out.append) == 0
    text = out[0]
    p10 = pro["p10"]
    assert f"| reaction delay (all rushes) | ticks | 5 | 6 (0.10 s) | 18 (0.30 s) | 60 (1.00 s) |" in text
    assert f"| {p10:.0f} ({p10 / 60:.2f} s) |" in text and "**below pro p10: p10, p50**" in text
    assert "| action gap | s | 14 | 0.017 | 0.167 | 33.150 | 100 | 0.300 | 1.200 | 4.000 |" in text
    assert "human_timing.json meta:" in text and "flags: reaction delay (all rushes) p10" in text


def test_human_timing_read_defensively(tmp_path):
    T = _tool()
    assert T.load_human_timing(tmp_path / "missing.json") == ({}, None)
    (tmp_path / "bad.json").write_text("{not json")
    assert T.load_human_timing(tmp_path / "bad.json") == ({}, None)
    refs = T.timing_refs({"meta": {"n_matches": 3}, "click": {"hold_ms": {"p10": 50, "p50": 90, "p90": 150}},
                          "gaps": {"by_class": {"Blimp": {"samples": [1, 2, 3]}}, "all": {"samples": [0.5, 1.0]}},
                          "reaction": {"p10": 1, "p50": 2, "p90": 3}})
    assert refs["hold"]["path"] == "click.hold_ms" and refs["hold"]["p50"] == pytest.approx(0.09)
    assert refs["gap"]["path"] == "gaps.all" and refs["gap"]["scale"] is None and refs["gap"]["p90"] == 1.0
    assert refs["reaction"]["scale"] is None
    # a block of unknown unit is shown but not compared (no flag)
    ln = T._line("action gap", "s", T.dist([0.01, 0.02]), refs["gap"], "x")
    assert not ln["comparable"] and ln["below_pro_p10"] == []
