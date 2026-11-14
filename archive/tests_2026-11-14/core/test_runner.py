"""[T7] LabRunner (``bloonsim/decision_core/runner.py``) end to end on the T5 synthetic round-13 Park board
(``tests/lab/test_offence.py``: our 2-0 and 1-0 farms, a 2-2 Dart, $4,050; his light defence) with the in-process
executor: the ECO pair, the RUSH / THREAT / ANSWER tables (the economy moves forked as answers) populated, RuleCore's
decision back within 60 s, the ``tables/1`` record round-tripping through a gzip log.

The labs run lighter than their defaults so the whole refresh fits a unit test: one latency draw (q 0.5) per belief
type plus the instant responder, at most 60 RUSH rows; the threats at ``now`` and ``+1``, at most 6, at most 40
answers. The measured wall is reported as a warning."""

from __future__ import annotations

import time
import warnings

import pytest

pytestmark = pytest.mark.needs_game_data

LOADOUT = ("DartMonkey", "TackTower", "BananaFarm")
OFFENCE = {"latency_draws": ((0.5, 1.0),), "include_no_reaction": False, "max_rows": 60}
DEFENCE = {"horizons": ("now", "+1"), "max_threats": 6, "max_answers": 40}
_RUN: dict[str, object] = {}


def _run(gd):
    if "out" not in _RUN:
        from bloonsim.decision_core.rules import RuleCore
        from bloonsim.decision_core.runner import LabRunner
        from bloonsim.opponent.belief import Belief
        from bloonsim.opponent.types import load_types
        from tests.lab.test_offence import board

        st = board(gd, "weak")
        belief = Belief(tuple(load_types()))
        runner = LabRunner(gd, loadout=LOADOUT, offence_kw=OFFENCE, defence_kw=DEFENCE)
        t0 = time.perf_counter()
        runner.on_state(st, 0, int(st.tick), belief)
        stats = runner.run_until_idle(timeout_s=170.0)
        t1 = time.perf_counter()
        d = RuleCore().decide(runner.latest(), eco=runner.latest().eco, belief=belief, obs=None, state=st, me=0,
                              tick=int(st.tick), ctx=runner.context())
        t2 = time.perf_counter()
        _RUN["out"] = (runner, st, belief, d, stats, t1 - t0, t2 - t1)
    return _RUN["out"]


def test_tables_populated(gd):
    runner, st, _b, _d, stats, refresh, _dec = _run(gd)
    snap = runner.latest()
    assert snap.eco[0] is not None and snap.eco[1] is not None and snap.eco[0].side == 0
    assert stats["scheduler"]["errors"] == 0, stats["scheduler"]["last_error"]
    rush = [r for r in snap.rush if r["kind"] == "rush"]
    assert rush and len(rush) == runner.last["offence"]["specs"]
    assert snap.threat and all(r["kind"] == "threat" for r in snap.threat)
    hold = snap.row("answer", "hold")
    assert hold is not None and hold["p_death_expected"] is not None
    eco = [r for r in snap.answer if r.get("answer_kind") == "economy"]
    affordable = [m for m in runner.economy_moves if m.net_cash <= float(st.players[0].cash)]
    assert affordable and {r["key"] for r in eco} == {m.key for m in affordable}
    assert all(r["confidence"]["forks"] >= 1 for r in eco)
    assert stats["defence"]["done"] and stats["defence"]["pending"] == 0
    warnings.warn(f"LabRunner r13 weak board in process: refresh {refresh:.1f} s, {len(rush)} RUSH rows, "
                  f"{len(snap.threat)} THREAT, {len(snap.answer)} ANSWER ({len(eco)} economy), "
                  f"{stats['scheduler']['forks_run']} forks, timings {stats['timings']}")


def test_decision_within_a_minute(gd):
    _runner, _st, _b, d, _stats, refresh, dec = _run(gd)
    assert d is not None
    assert refresh + dec < 60.0, (refresh, dec)
    assert d.kind in ("hold", "answer", "rush", "economy") and d.reason
    assert d.tables_version == _runner.latest().version
    if d.kind != "hold":
        assert d.actions and d.actions[0][0] == 0 and d.keys[d.kind] is not None
    warnings.warn(f"RuleCore on the r13 board: {d.id} ({d.how}): {d.reason}; P1 {dict(d.p1)}; P3 "
                  f"{ {k: v for k, v in d.p3.items() if k != 'best_p_kill'} } best {d.p3.get('best_p_kill')}; "
                  f"decide {dec * 1000:.1f} ms")


def test_record_round_trips(gd, tmp_path):
    from bloonsim.decision_core.record import SCHEMA, line, read, record, write

    runner, st, belief, d, stats, refresh, dec = _run(gd)
    rec = record(d, runner.latest(), state=st, me=0, tick=int(st.tick), belief=belief,
                 economy_moves=runner.economy_moves, eco_row=runner.latest().eco[0],
                 timings={"refresh_wall_s": refresh, "decide_wall_s": dec}, lab_stats=stats, seq=1)
    assert rec["schema"] == SCHEMA == "tables/1" and rec["type"] == "tables"
    assert rec["decision"]["id"] == d.id and rec["decision"]["table_versions"] == rec["tables"]["table_versions"]
    assert len(rec["tables"]["rush"]) == min(20, len(runner.latest().rush))
    assert rec["hold"]["key"] == "hold" and rec["economy_moves"]
    p = tmp_path / "tables.jsonl.gz"
    assert write([rec, rec], p) == 2
    back = read(p)
    assert len(back) == 2 and back[0] == back[1]
    from bloonsim.live.declog import canonical_json, clean

    assert canonical_json(back[0]) == canonical_json(clean(rec))
    assert line(back[0]).startswith(f"tables t{int(st.tick)} r13: {d.id}")
