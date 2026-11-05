"""A line's target steps fire once (E10 match 11: the pro line BananaFarm+Bloonchipper+MonkeyAce has three target
steps on the Chipper t3, indexes 5 / 6 / 7: Strong -> Close -> Strong, the pro cycling the button; live they cost
three SetTargeting inputs at t10903 / t10983 / t11286, 4-5 s of executor time each)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from bloonsim.decision.lines import LinePlayer, load_line
from bloonsim.match.actions import SetTargeting
from bloonsim.players.scripted import _Budget

LINE = (Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "plans" / "pro" / "_pool"
        / "BananaFarm+Bloonchipper+MonkeyAce.json")


def _player(mode: str = "First"):
    line = load_line(LINE)
    p = LinePlayer(line)
    p._target_fired = set()
    kinds = [s.kind for s in p.cfg.build]
    assert kinds[5:8] == ["target", "target", "target"]  # the recorded cycle
    chipper = SimpleNamespace(id=7, type_name="Bloonchipper", targeting=mode, p1=0, p2=0, x=100.0, y=100.0,
                              kind="tower")
    p._refs.update({"t0": 1, "t2": 2, "t3": 7})
    p._my_towers = lambda obs: [chipper]
    for i in range(5):  # the farm, its tiers, the Ace and the Chipper stand
        p._step_done[i] = True
    return p, chipper


def _decide(p, tick: int, seen: list[int]) -> list:
    obs = SimpleNamespace(tick=tick, round=6)
    i = p._next_step(obs)
    if i is not None:
        seen.append(i)
    out: list = []
    p._line_step(obs, _Budget(0.0), out)  # no cash: the farm step 8 waits for its min_cash
    p._pending.extend(out)
    return [q.action for q in out if isinstance(q.action, SetTargeting)]


def test_one_set_targeting_per_target_run_and_no_revert_after_a_scan_change():
    p, chipper = _player("First")
    seen: list[int] = []
    sets = _decide(p, 100, seen)
    assert sets == [SetTargeting(7, "Strong")]  # the run's last mode, once (steps 5 and 6 superseded)
    assert _decide(p, 106, seen) == []  # pending: not again
    p._pending.clear()  # the SetTargeting landed
    chipper.targeting = "Strong"
    assert _decide(p, 112, seen) == []
    chipper.targeting = "First"  # the scan's targeting candidates switch it
    for t in range(118, 200, 6):
        assert _decide(p, t, seen) == []  # the line never reverts it
    assert all(i < len(p.cfg.build) for i in seen)
    assert p._step_done[5] and p._step_done[6] and p._step_done[7]
    assert seen[-1] == 8  # the line goes on to the farm step


def test_a_target_step_that_never_landed_fires_once():
    p, chipper = _player("First")
    seen: list[int] = []
    assert _decide(p, 100, seen) == [SetTargeting(7, "Strong")]
    p._pending.clear()  # timed out / dropped by the executor; the mode never read Strong
    total = 0
    for t in range(106, 200, 6):
        total += len(_decide(p, t, seen))
    assert total == 0 and chipper.targeting == "First"
    assert all(i < len(p.cfg.build) for i in seen)


def test_a_target_step_whose_mode_already_matches_fires_nothing():
    p, _ = _player("Strong")
    seen: list[int] = []
    for t in range(100, 160, 6):
        assert _decide(p, t, seen) == []
    assert seen and set(seen) == {8}
