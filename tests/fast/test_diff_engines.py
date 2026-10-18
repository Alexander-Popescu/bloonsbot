"""[C2/C6] ``tools/diff_engines.py``: engine vs engine (Python reference vs the full-tick C++ engine) on the same
inputs, first divergent tick / entity / field. A divergence is planted by patching one Python phase function (the C++
engine does not call it on a native field), and the tool must name the exact tick and field however coarse its
checks are. Also: the action-log replay used for bot-generated streams reproduces a scripted match on Python."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_TOOL = Path(__file__).resolve().parents[2] / "tools" / "diff_engines.py"
#: the planted tick: player 0 gets one extra cash in the INCOME phase of this tick (state.tick T + 1 differs)
PLANT_TICK = 137


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("_diff_engines_tool", _TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def planted(monkeypatch):
    """Patch the Python INCOME phase: +1 cash for player 0 in tick PLANT_TICK (bound by every Match built after)."""
    from bloonsim.match import economy

    orig = economy.process_income

    def income(ms, gd, ctx):
        orig(ms, gd, ctx)
        if ctx.tick == PLANT_TICK and ctx.slot == 0:
            ms.players[0].cash += 1.0

    monkeypatch.setattr(economy, "process_income", income)
    return income


@pytest.mark.parametrize("every", [1, 60, 600])
def test_planted_divergence_exact_tick_and_field(gd, cfull, tool, planted, every):
    inp = tool.inputs_from_zoo(gd, "idle_boost", ticks=400)
    rep = tool.diff_engines(inp, gd, every=every)
    assert rep.diverged and rep.tick == PLANT_TICK + 1 and rep.slot == 0
    f = rep.first
    assert f.path == "player.cash" and f.real - f.sim == pytest.approx(1.0)
    assert [d.path for d in rep.differences] == ["player.cash"] and 1 not in rep.view
    assert rep.state[0][0] == "players[0].cash" and rep.state[0][1] - rep.state[0][2] == 1.0
    assert rep.python_ticks == 0  # the C++ side never ran the patched Python phase
    text = rep.format()
    assert f"FIRST DIVERGENCE: state.tick {PLANT_TICK + 1}" in text and "real(py)=" in text and "sim(cpp)=" in text
    assert "players[0].cash" in text


def test_ignore_and_scan(gd, cfull, tool, planted):
    inp = tool.inputs_from_zoo(gd, "idle", ticks=300)
    # the extra cash also reaches the 2 s net_tick message and the opponent's synced copy
    rep = tool.diff_engines(inp, gd, every=60, ignore=["player.cash", "players.*.cash", "network.*.payload",
                                                       "players.*.synced_opponent_cash"])
    assert not rep.diverged and rep.last_tick == inp.end_tick
    rep = tool.diff_engines(inp, gd, every=60, scan=True)
    assert rep.diverged and rep.tick == PLANT_TICK + 1
    e = rep.scan[(0, "player.cash", ())]
    assert e.tick == PLANT_TICK + 1 and e.count >= 3 and e.last == inp.end_tick
    assert (-1, "players.*.cash", ()) in rep.scan
    assert "scan:" in rep.format()


def test_no_divergence_and_fallback_report(gd, cfull, tool):
    inp = tool.inputs_from_zoo(gd, "idle_boost", ticks=600)
    rep = tool.diff_engines(inp, gd, every=100)
    assert not rep.diverged and rep.python_ticks == 0 and "NO DIVERGENCE" in rep.format()
    # towers outside the native set: the C++ side runs those ticks on Python and says why
    z = tool.inputs_from_zoo(gd, "stage2a_park", ticks=90)
    rep = tool.diff_engines(z, gd, every=30, native_towers="none")
    assert not rep.diverged and rep.python_ticks == 90
    assert {r.kind for r in rep.fallback} == {"tower_type"} and "90 on Python" in rep.format()
    rep = tool.diff_engines(z, gd, every=30, native_towers="none", strict=True)
    assert "tower_type" in rep.strict_error and "STRICT" in rep.format()


def test_action_log_replay_reproduces_python(gd, tool, tmp_path):
    """C6 groundwork: a scripted match's action log replayed on Python gives the recorded state, digest for digest
    (directly and through a saved replay file)."""
    from bloonsim.match.snapshot import state_digest
    from bloonsim.players.replay import ReplayLog

    m = tool.record_match(gd, "park", "meta", "easy", rounds=3, seed=21)
    assert len(m.action_log) > 10 and m.result is not None
    want = state_digest(m.state)
    inp = tool.inputs_from_match(m, "test")
    lane = tool._Lane(tool.PyEngine(inp.state, gd), inp.actions)
    lane.advance(inp.end_tick)
    assert lane.eng.tick == m.tick and state_digest(lane.eng.state) == want
    p = tmp_path / "run.json"
    ReplayLog.from_match(m).save(p)
    inp2 = tool.inputs_from_log(ReplayLog.load(p), gd)
    lane = tool._Lane(tool.PyEngine(inp2.state, gd), inp2.actions)
    lane.advance(inp2.end_tick)
    assert state_digest(lane.eng.state) == want


def test_cli(gd, cfull, tool, capsys, tmp_path):
    assert tool.main(["--list-zoos"]) == 0
    assert "stage2a_park" in capsys.readouterr().out
    out = tmp_path / "d.json"
    assert tool.main(["--zoo", "idle", "--ticks", "1200", "--sample-digests", "--digests-out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "NO DIVERGENCE" in text and "digest samples: 2 compared, 0 differ" in text
    assert sorted(int(k) for k in __import__("json").loads(out.read_text())) == [600, 1200]
    assert tool.main(["--zoo", "nope"]) == 2
