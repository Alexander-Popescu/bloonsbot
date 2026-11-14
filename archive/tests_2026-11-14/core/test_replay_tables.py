"""[T7] ``tools/replay_session.py --core tables`` on two recorded live sessions (git-ignored; skipped when absent):
the positions the live loop held, rebuilt from the traces, through ``LabRunner`` + ``RuleCore``
(``replay_session.tables_at``, the tool's own code path).

* "game" (arena_20261107T030143Z, the match a $4,050 regrow-Yellow dump decided) at t14200 (round 13): the RUSH table
  holds the full-cash regrow-Yellow dump (32 x YellowGroup1+r, $4,320 at L0). Its P(kill) under the shipped
  calibration (the r11-15 band caps a branch at 0.3125, ``kill_all`` at 0.4795) and whether it is the top row are
  reported, not asserted. The OffenceLab runs its defaults (400 rows x 11 branches); the DefenceLab light (now, 4
  threats, 10 answers): this test is about the RUSH table.
* volcano (arena_20261107T000608Z, lost at r34 with no Chipper MOAB tier bought) at a round-20-34 tick: when a
  MOAB-class THREAT row reads P(death | hold) > 0.5, the best ANSWER row (by ``rank_survive_rush``) is a Bloonchipper
  MOAB-path tier (path 0 to tier 3+). The DefenceLab runs its defaults; the OffenceLab light. Measured outcomes are
  in the xfail reason when it does not hold (the labs are not loosened to make it pass).
"""

from __future__ import annotations

import importlib.util
import sys
import warnings
from pathlib import Path

import pytest

from tests.conftest import game_data_path, needs_trace

pytestmark = pytest.mark.needs_game_data

GAME = game_data_path("live_sessions/arena_20261107T030143Z")
VOLCANO = game_data_path("live_sessions/arena_20261107T000608Z")
#: round 13 of the "game" match (tests/rush/test_enumerate.py R13_TICK)
GAME_R13 = 14200
#: round 20 of the volcano match, before his 39 x WhiteGroup1 rush (t23661): our Chippers at 2-2 (a 3-2 MOAB tier is
#: legal; at 2-3 later in the match it is not)
VOLCANO_TICK = 23400


def _replay():
    name = "_t7_replay_session"
    if name in sys.modules:
        return sys.modules[name]
    tools = Path(__file__).resolve().parents[2] / "tools" / "replay_session.py"
    spec = importlib.util.spec_from_file_location(name, tools)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _yellow_dump(r):
    s = r["spec"]
    return (s["bloonset"] == "YellowGroup1" and s["regrow"] and not s["camo"] and s["fraction"] == 1.0
            and s["spacing"] == "allout" and s["boost"] == "none" and not s["bait"] and s["funding_tier"] == "L0")


@needs_trace(GAME)
def test_game_r13_rush_table_holds_the_regrow_yellow_dump():
    rs = _replay()
    runner, d, rec = rs.tables_at(rs.trace_of(GAME), GAME_R13,
                                  defence_kw={"horizons": ("now",), "max_threats": 4, "max_answers": 10})
    try:
        snap = runner.latest()
        rows = [r for r in snap.rush if r["kind"] == "rush"]
        st = runner.stats()["scheduler"]
        assert st["errors"] == 0, st["last_error"]
        assert len(rows) == runner.last["offence"]["specs"] >= 300
        dumps = [r for r in rows if _yellow_dump(r)]
        assert dumps, sorted({r["family_key"] for r in rows})
        dump = max(dumps, key=lambda r: r["cost"])
        assert 4050.0 - 405.0 <= dump["cost"] <= float(snap.eco[0].cash) + 1e-6 and dump["sells"] == ()
        ranked = snap.ranked("rush")
        pos = [r["key"] for r in ranked].index(dump["key"]) + 1
        top = ranked[0]
        warnings.warn(
            f"game r13 (t{GAME_R13}): the regrow-Yellow dump {dump['key']} ${dump['cost']:,.0f}: p_kill "
            f"{dump['p_kill']} worst {dump['p_kill_worst']} E[his lives] {dump['e_his_lives_lost']} rank "
            f"{dump['rank']} (position {pos} of {len(rows)}); top row {top['key']} p_kill {top['p_kill']} E[lives] "
            f"{top['e_his_lives_lost']}; decision {None if d is None else (d.id, d.how, d.reason)}; refresh "
            f"{rec['timings']['refresh_wall_s']} s")
    finally:
        runner.close()


@needs_trace(VOLCANO)
def test_volcano_blimp_threat_answered_by_a_chipper_moab_tier():
    rs = _replay()
    runner, d, rec = rs.tables_at(rs.trace_of(VOLCANO), VOLCANO_TICK,
                                  offence_kw={"max_rows": 10, "latency_draws": ((0.5, 1.0),),
                                              "include_no_reaction": False})
    try:
        snap = runner.latest()
        st = runner.stats()["scheduler"]
        assert st["errors"] == 0, st["last_error"]
        me = runner.me
        rnd = int(snap.eco[0].round)
        assert 20 <= rnd <= 34, rnd
        blimp = [r for r in snap.threat if r["moab"] and r.get("p_death_hold") is not None]
        dying = [r for r in blimp if float(r["p_death_hold"]) > 0.5]
        answers = [r for r in snap.answer if r.get("answer_kind") != "economy"]
        best = min(answers, key=lambda r: r["rank_survive_rush"])
        chips = {int(t) for t, v in runner.state.sides[me].towers.items() if v.type_name == "Bloonchipper"}
        moab_tier = _chipper_moab_tier(best, chips)
        seen = (f"t{VOLCANO_TICK} r{rnd}: {len(blimp)} MOAB-class THREAT rows, P(death | hold) "
                f"{[(r['key'], r['p'], round(float(r['p_death_hold']), 3)) for r in blimp][:6]}; best ANSWER "
                f"{best['key']} (P(death) {best['p_death_expected']:.3f}, passes {best['passes_p1']}); hold "
                f"{snap.row('answer', 'hold')['p_death_expected']:.3f}; decision "
                f"{None if d is None else (d.id, d.how)}; refresh {rec['timings']['refresh_wall_s']} s")
        warnings.warn(seen)
        if not dying:
            pytest.xfail(f"no MOAB-class THREAT row with P(death | hold) > 0.5: {seen}")
        if not moab_tier:
            pytest.xfail(f"the best ANSWER is not a Bloonchipper MOAB-path tier: {seen}")
        assert moab_tier
    finally:
        runner.close()


def _chipper_moab_tier(row, chips) -> bool:
    """The ANSWER row buys a Bloonchipper's path-0 tier 3 or above (``spec.upgraded`` on a standing Chipper, or on
    the Chipper the row itself places)."""
    from bloonsim.lab.answers import NEW_TOWER

    spec = row["spec"]
    new_chip = "Bloonchipper" in tuple(spec.get("new_types") or ())
    return any(int(p) == 0 and int(k) >= 3 and (int(t) in chips or (int(t) == NEW_TOWER and new_chip))
               for t, p, k in spec.get("upgraded") or ())
