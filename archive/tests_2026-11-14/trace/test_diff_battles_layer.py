"""[a0] ROADMAP A0: the diff covers the Battles layer outside Sandbox (docs/ground_truth/PHASE_A_PLAN_2026-10-19.md
§4.2). A scripted non-Sandbox park match with the Boosts Only powers is exported as a trace; one recorded value is
then planted (re-encoded with ``writer.TraceWriter``) and ``run_diff`` must report exactly that field, at exactly that
tick, as the first divergence: cash, income timer, power tracker elapsed / uses, round-start timer elapsed and count,
sent-wave timer, round. Plus the printed Battles-layer field list, the Sandbox / spectator ignore lists, the
slot-qualified ``--ignore``, and the round-start timer list rules of ``match.rounds`` (``UnknownsConfig.round_timer_list``
"game" vs "legacy": same round starts, different listed timers). Needs the decrypted game data; no real trace."""

from __future__ import annotations

from typing import Any, Callable

import pytest

from bloonsim.constants import DT
from bloonsim.f32 import f32
from bloonsim.match import actions as A
from bloonsim.trace import diff as D
from bloonsim.trace import format as F
from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Trace
from bloonsim.trace.sim_export import export_match
from bloonsim.trace.view import SECTIONS, Names, canonical, compare
from bloonsim.trace.writer import TraceWriter

TICKS = 2000
TOWERS = ("DartMonkey", "TackTower")
#: the Tower Boost tracker's first ready frame is 901 updates after the start (ES §9.1, PHASE_A_PLAN §2.3)
BOOST_AT = 905


def _config(gd, game: bool = True, seed: int = 1):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.unknowns import UnknownsConfig

    lo = Loadout(TOWERS, tuple(gd.rules.forced_powers))
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=seed,
                       unknowns=UnknownsConfig(round_timer_list="game" if game else "legacy"))


def _boost(gd) -> str:
    return next(p for p in gd.rules.forced_powers if "Tower" in p and "Boost" in p)


def _spot(m, gd, player: int, tower: str) -> tuple[float, float]:
    from bloonsim.engine import placement

    side = m.state.sides[player]
    for y in range(40, 300, 10):
        for x in range(20, 230, 10):
            if placement.can_place(side, gd, "park", tower, float(x), float(y)).ok:
                return float(x), float(y)
    raise AssertionError("no placement spot on park")


@pytest.fixture(scope="module")
def battles_trace(gd, tmp_path_factory):
    """Exported non-Sandbox park match (round-start timers, a Tower Boost use, sends on both fields) and the inputs
    derived from it."""
    from bloonsim.match.match import Match

    if not gd.rules.forced_powers:
        pytest.skip("default ruleset forces no powers")
    m = Match.new(_config(gd), gd)
    s0, s1 = _spot(m, gd, 0, "DartMonkey"), _spot(m, gd, 1, "DartMonkey")
    script = {5: [(0, A.PlaceTower("DartMonkey", *s0))], 6: [(1, A.PlaceTower("DartMonkey", *s1))],
              BOOST_AT: [(0, A.ActivatePower(_boost(gd)))],
              1730: [(0, A.SendBloons("RedGroup1")), (1, A.SendBloons("RedGroup1"))],
              1800: [(1, A.SendBloons("BlueSpaced1"))]}

    def before(match) -> None:
        for p, act in script.get(match.tick, ()):
            match.submit(p, [act])

    path = tmp_path_factory.mktemp("battles") / "sim.btrace"
    export_match(m, path, TICKS, before_step=before)
    bad = [r for r in m.state.action_results if not r.accepted]
    assert not bad and len(m.state.action_results) == 6, bad
    tr = Trace.open(path)
    acts, _ = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd)
    return path, acts


def plant(src, dst, tick: int, slot: int, rtype: int, field: str | None, fn: Callable[[Any], Any] = lambda v: v,
          pick: Callable[[dict[str, Any]], bool] = lambda d: True) -> None:
    """Copy trace ``src`` to ``dst`` with one record of frame (``slot``, ``tick``) changed: the first record of type
    ``rtype`` that ``pick`` accepts gets ``field = fn(field)``; ``field=None`` removes that record."""
    tr = Trace.open(src)
    hdr = {k: v for k, v in tr.header.items() if k in ("match", "config")}
    cur = None
    done = False
    with TraceWriter(dst, header_extra=hdr) as w:
        for t, d in tr.records():
            if t == F.R_FRAME:
                cur = (d["slot"], d["tick"])
            elif not done and cur == (slot, tick) and t == rtype and pick(d):
                done = True
                if field is None:
                    continue
                d = dict(d)
                d[field] = fn(d[field])
            w.record(t, d)
    assert done, f"no {rtype} record to plant in frame (slot {slot}, tick {tick})"


def _diff(gd, path, acts, max_ticks: int | None = None, ignore=()) -> D.DiffReport:
    tr = Trace.open(path)
    return D.run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, _config(gd), acts, tol=0.0, ignore=list(ignore),
                      max_ticks=max_ticks)


def _first_frame(path, slot: int, cond: Callable[[Any], bool]) -> int:
    return next(fr.tick for fr in Trace.open(path).frames(slot) if cond(fr))


# ---------------------------------------------------------------------------------------------------------------
def test_export_has_the_battles_layer(gd, battles_trace):
    path, acts = battles_trace
    boost = _boost(gd)
    assert any(isinstance(a.action, A.ActivatePower) and a.action.power == boost and a.player == 0 for a in acts)
    nm = None
    seen = {"timers": False, "uses": False, "queue": False}
    tr = Trace.open(path)
    for fr in tr.frames(0):
        nm = nm or Names.of_trace(tr)
        v = canonical(fr, nm)
        seen["timers"] |= bool(v["timers"])
        seen["uses"] |= v["powers"].get(boost, {}).get("uses", 0) == 1
        seen["queue"] |= bool(v["sent_queue"])
    assert all(seen.values()), seen
    assert SECTIONS.index("round") < SECTIONS.index("timers") < SECTIONS.index("powers")


def test_clean_export_has_no_divergence_and_notes_the_layer(gd, battles_trace):
    path, acts = battles_trace
    rep = _diff(gd, path, acts)
    assert not rep.diverged, rep.format()
    assert rep.frames_compared == 2 * TICKS
    note = next(n for n in rep.notes if n.startswith("battles layer compared:"))
    for p in D.BATTLES_LAYER:
        assert p in note
    assert "not compared" not in note


def _boost_key(gd) -> int:
    return list(gd.powers).index(_boost(gd))  # sim export: power flag = index (index mode)


PLANTS = {
    # name: (tick or None = found, record type, field, fn, pick, expected path)
    "cash": (1200, F.R_PLAYER, "cash", lambda v: v + 1.0, None, "player.cash"),
    "income_timer": (1300, F.R_PLAYER, "income_timer", lambda v: f32(v + 0.5), None, "player.income_timer"),
    "tracker_elapsed": (950, F.R_POWER, "elapsed", lambda v: f32(v - 1.0), "boost", "powers.{boost}.elapsed"),
    "tracker_uses": (960, F.R_POWER, "uses", lambda v: v + 1, "boost", "powers.{boost}.uses"),
    "timer_elapsed": (400, F.R_TIMER, "elapsed", lambda v: f32(v + 0.1), None, "timers[0].elapsed"),
    "timer_count": (1000, F.R_TIMER, None, None, None, "timers.length"),
    "sent_wave_timer": (None, F.R_WAVE, "timer", lambda v: f32(v + DT), None, "sent_queue[0].timer"),
    "round": (1900, F.R_ROUND, "round", lambda v: v + 1, None, "round.round"),
}


@pytest.mark.parametrize("name", sorted(PLANTS))
def test_planted_error_is_the_first_divergence(gd, battles_trace, tmp_path, name):
    path, acts = battles_trace
    tick, rtype, field, fn, pick, want = PLANTS[name]
    if tick is None:  # the first frame where slot 0's sent queue is not empty
        tick = _first_frame(path, 0, lambda fr: any(w["queue"] == 0 for w in fr.waves)) + 5
    key = _boost_key(gd)
    sel = (lambda d: d["key"] == key) if pick == "boost" else (lambda d: True)
    dst = tmp_path / f"{name}.btrace"
    plant(path, dst, tick, 0, rtype, field, fn or (lambda v: v), sel)
    rep = _diff(gd, dst, acts, max_ticks=tick + 3)
    assert rep.diverged, rep.format()
    assert (rep.tick, rep.slot) == (tick, 0), rep.format()
    assert rep.first.path == want.format(boost=_boost(gd)), rep.format()
    assert len(rep.differences) == 1, rep.format()


def test_slot_qualified_ignore(gd, battles_trace, tmp_path):
    path, acts = battles_trace
    dst = tmp_path / "s1cash.btrace"
    plant(path, dst, 1200, 1, F.R_PLAYER, "cash", lambda v: v + 1.0)
    rep = _diff(gd, dst, acts, max_ticks=1203)
    assert rep.diverged and (rep.tick, rep.slot, rep.first.path) == (1200, 1, "player.cash")
    assert not _diff(gd, dst, acts, max_ticks=1203, ignore=["s1:player.cash"]).diverged
    assert _diff(gd, dst, acts, max_ticks=1203, ignore=["s0:player.cash"]).diverged
    assert not _diff(gd, dst, acts, max_ticks=1203, ignore=["s1:player"]).diverged


def test_split_ignore():
    glob, per = D.split_ignore(["bloons", "s1:player.*", "s0:timers", "s1:round"])
    assert glob == ["bloons"] and per == {1: ["player.*", "round"], 0: ["timers"]}
    assert D.ignore_for_slot(["bloons", "s1:player.*"], 1) == ["bloons", "player.*"]
    assert D.ignore_for_slot(["bloons", "s1:player.*"], 0) == ["bloons"]


def test_battles_layer_note_lists_fields():
    full = D.battles_layer_note([])
    assert full == "battles layer compared: " + " ".join(D.BATTLES_LAYER)
    assert "timers" in full and "powers" in full and "player.income_timer" in full
    sb = D.battles_layer_note(list(D.SANDBOX_IGNORE))
    assert "not compared: player.cash player.income timers powers" in sb
    assert sb.split(";")[0].split(": ")[1].split() == ["player.income_mult", "player.income_timer", "player.lives",
                                                       "player.global_cd", "round.round", "round.active",
                                                       "round.window", "sent_queue"]
    one = D.battles_layer_note(["s1:player.*", "s1:round.*"])
    assert one.startswith("battles layer compared: player.cash")
    assert "slot 1 not compared: player.cash" in one and "round.window" in one.split("slot 1")[1]


def test_sandbox_and_spectator_ignore_timers():
    assert "timers" in D.SANDBOX_IGNORE and "timers" in D.SPECTATOR_IGNORE
    real = {"timers": [{"round": 2, "threshold": 22.525, "elapsed": 0.0}]}
    sim = {"timers": []}
    assert [d.generic for d in compare(real, sim)] == ["timers.length"]
    assert list(compare(real, sim, ignore=D.SPECTATOR_IGNORE)) == []
    assert list(compare(real, sim, ignore=D.SANDBOX_IGNORE)) == []


def test_timer_view_is_sorted_and_labelled():
    from bloonsim.trace.reader import Frame

    fr = Frame(slot=0, tick=1, frame={}, timers=[{"round": 2, "threshold": 22.675, "elapsed": 1.0},
                                                {"round": 2, "threshold": 2.0, "elapsed": 0.5}])
    v = canonical(fr, Names([], []))
    assert [t["threshold"] for t in v["timers"]] == [2.0, 22.675]
    other = canonical(Frame(slot=0, tick=1, frame={}, timers=[{"round": 2, "threshold": 2.0, "elapsed": 0.25},
                                                              {"round": 2, "threshold": 22.675, "elapsed": 1.0}]),
                      Names([], []))
    d = list(compare(v, other))
    assert [x.path for x in d] == ["timers[0].elapsed"] and d[0].label == "round timer #0 (round 2)"


# ---------------------------------------------------------------------------------------------------------------
# match.rounds timer list (UnknownsConfig.round_timer_list)
# ---------------------------------------------------------------------------------------------------------------
def test_add_timer_drop_is_strict(gd):
    from bloonsim.match.match import Match
    from bloonsim.match.rounds import add_timer
    from bloonsim.match.state import RoundTimer

    for game in (True, False):
        ms = Match.new(_config(gd, game=game), gd).state
        ms.round.timers = [RoundTimer(threshold=f32(4.5), elapsed=f32(0.5), round=2, reason="host_complete")]
        assert add_timer(ms, RoundTimer(threshold=f32(4.0), elapsed=0.0, round=2, reason="tie"))  # 4.0 == 4.0: kept
        assert add_timer(ms, RoundTimer(threshold=f32(4.25), elapsed=0.0, round=2, reason="later")) is not game
        assert add_timer(ms, RoundTimer(threshold=f32(2.0), elapsed=0.0, round=2, reason="earlier"))
        assert add_timer(ms, RoundTimer(threshold=f32(9.0), elapsed=0.0, round=3, reason="other round"))
        reasons = [t.reason for t in ms.round.timers]
        want = ["host_complete", "tie", "earlier", "other round"]
        assert reasons == (want if game else want[:2] + ["later"] + want[2:])


def _round_flow(gd, game: bool, until_round: int = 3):
    """(round start ticks, {tick: [(round, threshold, elapsed)]}) for an idle park match in which, 60 ticks after each
    round start, a host-completion timer (+4.5 s) and then a late guest timer (+4.0 s, 40 ticks later: more time left
    than the 4.5 s one, so ``AddTimer`` drops it) are added for the next round. Idle rounds otherwise start from the
    fail-safe (round 2 at tick 1721), which leaves no stale timer."""
    from bloonsim.match.match import Match
    from bloonsim.match.rounds import add_timer
    from bloonsim.match.state import RoundTimer

    m = Match.new(_config(gd, game=game), gd)
    starts: dict[int, int] = {}
    lists: dict[int, list[tuple[int, float, float]]] = {}
    while m.state.round.current < until_round + 1 and m.tick < 8000:
        before = m.state.round.current
        nxt = before + 1
        if before >= 1 and m.tick == starts[before] + 60:
            add_timer(m.state, RoundTimer(threshold=f32(4.5), elapsed=0.0, round=nxt, reason="host_complete"))
        if before >= 1 and m.tick == starts[before] + 100:
            add_timer(m.state, RoundTimer(threshold=f32(4.0), elapsed=0.0, round=nxt, reason="guest_complete"))
        m.step()
        rs = m.state.round
        lists[m.tick] = [(t.round, t.threshold, t.elapsed) for t in rs.timers]
        if rs.current != before:
            starts[rs.current] = m.tick
    return starts, lists


def test_game_timer_list_keeps_the_stale_timer_one_tick(gd):
    """Training trace btdb_20261017_163257 frames 2191 / 2192: the non-due fail-safe of the round that just started
    is still listed in the start frame, beside the new fail-safe, and gone in the next frame. The round start ticks do
    not depend on the timer list rule."""
    g_starts, g = _round_flow(gd, True)
    l_starts, leg = _round_flow(gd, False)
    assert g_starts == l_starts and set(g_starts) >= {1, 2, 3}
    stale_seen = 0
    for r in (2, 3):
        t = g_starts[r]
        assert all(x[0] == r + 1 for x in leg[t])  # legacy: only the next round's timers
        assert g[t][-1][0] == r + 1 and g[t][-1][2] == 0.0  # game: the new fail-safe is appended last, not advanced
        assert all(x[0] == r + 1 for x in g[t + 1])  # ... and the stale ones are gone one tick later
        stale = [x for x in g[t] if x[0] == r]
        assert all(x[2] < x[1] for x in stale)  # (advanced in the start tick, not due)
        stale_seen += len(stale)
    assert stale_seen >= 1  # at least one round started from a completion timer with the fail-safe pending


def test_game_timer_list_never_lists_a_later_timer_for_a_round(gd):
    """With the AddTimer drop, the timers listed for a round have non-increasing time left in list order (a new
    timer is kept only when it has no more time left than every existing one); legacy keeps more timers."""
    _, g = _round_flow(gd, True)
    for tick, lst in g.items():
        left: dict[int, list[float]] = {}
        for r, thr, el in lst:
            left.setdefault(r, []).append(f32(thr - el))
        for r, v in left.items():
            assert all(a >= b for a, b in zip(v, v[1:])), (tick, r, lst)
    _, leg = _round_flow(gd, False)
    assert sum(len(v) for v in leg.values()) > sum(len(v) for v in g.values())  # the late 4.0 s timers were dropped
