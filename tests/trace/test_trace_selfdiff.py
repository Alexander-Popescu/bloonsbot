"""A scripted sim run exported as a trace, with inputs re-derived from that trace and replayed, shows no divergence;
a perturbed replay is caught at the right tick / entity / field. Needs the decrypted game data."""

from __future__ import annotations

import pytest

from bloonsim.match import actions as A
from bloonsim.trace import inputs as I
from bloonsim.trace.diff import diff_traces, run_diff, sim_round_start_tick, trace_round_start_tick
from bloonsim.trace.reader import Trace
from bloonsim.trace.sim_export import export_match
from bloonsim.trace.view import Names

TICKS = 2300
TOWERS = ("DartMonkey", "TackTower")


def _config(seed: int = 1):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=seed)


def _spots(m, gd, player: int, tower: str, n: int) -> list[tuple[float, float]]:
    from bloonsim.engine import placement

    side = m.state.sides[player]
    out: list[tuple[float, float]] = []
    for y in range(30, 300, 15):
        for x in range(20, 230, 15):
            if all(abs(x - a) + abs(y - b) >= 60 for a, b in out) and \
                    placement.can_place(side, gd, "park", tower, float(x), float(y)).ok:
                out.append((float(x), float(y)))
                if len(out) == n:
                    return out
    raise AssertionError("no placement spots found on park")


def _scripted(gd):
    """Match + per-tick script of (player, action factory) covering place/upgrade/target/sell/send."""
    from bloonsim.match.match import Match, allowed_target_modes

    m = Match.new(_config(), gd)
    s0 = _spots(m, gd, 0, "DartMonkey", 2)
    s1 = _spots(m, gd, 1, "DartMonkey", 1)

    def first_tower(p: int, k: int = 0) -> int:
        return list(m.state.sides[p].towers)[k]

    def other_mode(p: int) -> A.Action:
        t = m.state.sides[p].towers[first_tower(p)]
        modes = [x for x in allowed_target_modes(m.state, gd, t) if x != t.targeting]
        return A.SetTargeting(t.id, modes[0])

    script = {
        5: [(0, lambda: A.PlaceTower("DartMonkey", *s0[0]))],
        6: [(1, lambda: A.PlaceTower("DartMonkey", *s1[0]))],
        200: [(0, lambda: A.UpgradeTower(first_tower(0), 0))],
        260: [(0, lambda: other_mode(0)), (1, lambda: A.UpgradeTower(first_tower(1), 1))],
        1730: [(0, lambda: A.SendBloons("RedGroup1")), (1, lambda: A.SendBloons("RedGroup1"))],
        1800: [(0, lambda: A.PlaceTower("TackTower", *s0[1]))],
        1850: [(1, lambda: A.SendBloons("BlueSpaced1"))],
        2100: [(0, lambda: A.SellTower(first_tower(0, 1)))],
    }

    def before_step(match) -> None:
        for p, mk in script.get(match.tick, ()):
            match.submit(p, [mk()])

    return m, before_step


@pytest.fixture(scope="module")
def sim_trace(gd, tmp_path_factory):
    m, before = _scripted(gd)
    path = tmp_path_factory.mktemp("trace") / "sim.btrace"
    export_match(m, path, TICKS, before_step=before)
    accepted = [r for r in m.state.action_results if r.accepted]
    assert len(accepted) == len(m.state.action_results) == 10, [r for r in m.state.action_results if not r.accepted]
    assert m.tick == TICKS and m.result is None
    return path, m


def test_derived_inputs_match_the_script(gd, sim_trace):
    path, m = sim_trace
    tr = Trace.open(path)
    acts, notes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    got = [(a.tick, a.player, type(a.action).__name__) for a in acts]
    want = sorted((sa.tick, sa.player, type(sa.action).__name__) for _, sa in m.action_log)
    assert got == want
    placed = [a for a in acts if isinstance(a.action, A.PlaceTower)]
    assert [(a.action.tower, a.action.x, a.action.y) for a in placed] == \
        [(sa.action.tower, sa.action.x, sa.action.y) for _, sa in m.action_log if isinstance(sa.action, A.PlaceTower)]
    ups = [a.action for a in acts if isinstance(a.action, A.UpgradeTower)]
    assert ups == [A.UpgradeTower(I.ordinal_ref(0), 0), A.UpgradeTower(I.ordinal_ref(0), 1)]
    sends = [a.action.bloonset for a in acts if isinstance(a.action, A.SendBloons)]
    assert sorted(sends) == ["BlueSpaced1", "RedGroup1", "RedGroup1"]


def test_sim_against_itself_has_no_divergence(gd, sim_trace, tmp_path):
    path, _ = sim_trace
    tr = Trace.open(path)
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    # the inputs file round-trips too
    I.save(tmp_path / "inputs.json", acts)
    acts2, ref = I.load(tmp_path / "inputs.json")
    assert acts2 == acts and ref == I.REF_ORDINAL
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(), acts2, tol=0.0)
    assert not rep.diverged, rep.format()
    assert rep.frames_compared == 2 * TICKS and not rep.rejected
    assert trace_round_start_tick(tr.frames(0)) == sim_round_start_tick(_config(), gd)


def test_dead_projectiles_listed_one_more_frame(sim_trace):
    """As the game recorder does: a projectile that dies in tick t is in frame t with dead = 1 (px = x when the
    collision killed it), and gone from frame t + 1."""
    path, _ = sim_trace
    last: dict[int, dict[int, tuple[int, dict]]] = {0: {}, 1: {}}  # slot -> id -> (tick, record)
    n_dead = 0
    for fr in Trace.open(path).frames():
        prev = last[fr.slot]
        cur = {k["id"]: (fr.tick, k) for k in fr.tasks if k["is_projectile"]}
        for pid, (_, k) in prev.items():
            if k["dead"]:
                assert pid not in cur  # listed dead exactly once
            else:
                assert pid in cur  # never vanishes without its dead frame
        n_dead += sum(1 for _, k in cur.values() if k["dead"])
        last[fr.slot] = cur
    assert n_dead > 20


def test_trace_against_itself(sim_trace):
    path, _ = sim_trace
    rep = diff_traces(Trace.open(path), Trace.open(path))
    assert not rep.diverged and rep.frames_compared == 2 * TICKS


def test_perturbed_replay_reports_first_divergence(gd, sim_trace):
    path, _ = sim_trace
    tr = Trace.open(path)
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    # delay player 0's first upgrade by 10 ticks: the first difference is that tower's ul0 at the original tick
    i = next(k for k, a in enumerate(acts) if isinstance(a.action, A.UpgradeTower))
    t0 = acts[i].tick
    acts[i] = I.TimedAction(t0 + 10, acts[i].player, acts[i].action)
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(), acts)
    assert rep.diverged and rep.tick == t0 and rep.slot == 0
    paths = [d.path for d in rep.differences]
    assert "player.cash" in paths and "towers[0].ul0" in paths
    assert rep.first.path == "player.cash"
    assert "FIRST DIVERGENCE: trace tick" in rep.format()
