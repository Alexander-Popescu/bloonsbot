"""D9 human positions on the recorded human traces (``bloonsim/trace/humanpos.py``; the test set
``tests/decision/fixtures/d9_human_positions.jsonl`` and its labels ``d9_human_forks.jsonl.gz``, built by
``tools/d9_positions.py run``). Each test skips by registry key when its trace is absent (the traces are git-ignored).

* the builder's default traces are the registry's entries;
* per trace, the events found again from the trace (D5 extraction only, no replay) equal the stored positions (ids,
  ticks, sends, outcomes, reactions) and the stored sha256 is the trace's: the fixture is what the trace says;
* [slow] the full rebuild of a trace (one replay) gives the stored reproducibility verdicts with their causes, and its
  labels equal the stored fork records.
"""

from __future__ import annotations

import pytest

from bloonsim.trace import humanpos as H
from tests.trace_real._traces import TRACES, needs, path

pytestmark = pytest.mark.needs_game_data

_REPLAYED = ("reproducible", "divergence", "diverged_in_window", "window_divergence", "native")
KEYS = [pytest.param(k, marks=[needs(k)] + ([pytest.mark.slow] if k == "tv_swamp_speed_bananza" else []))
        for k in H.DEFAULT_TRACES]


def _fixture():
    from pathlib import Path

    p = Path(H.FIXTURE)
    if not p.exists():
        pytest.skip(f"{p} not built")
    return H.read_positions(p)


def _of(lines, key):
    return [x for x in lines if x["source"]["key"] == key]


def test_default_traces_are_the_registry_entries():
    assert {k: TRACES[k] for k in H.DEFAULT_TRACES} == H.DEFAULT_TRACES


@pytest.mark.parametrize("key", KEYS)
def test_events_from_the_trace_equal_the_stored_positions(key):
    from bloonsim.trace.dataset import sha256_file

    header, lines = _fixture()
    stored = _of(lines, key)
    assert stored, f"no stored positions for {key}"
    p = path(key)
    assert header["traces"][key]["sha256"] == sha256_file(p), "the trace changed since the test set was built"
    b = H.build_trace(p, key, rel=H.DEFAULT_TRACES[key], replay=False, sha=False)
    assert [H.position_id_of(x) for x in b.lines] == [H.position_id_of(x) for x in stored]
    for got, want in zip(b.lines, stored):
        assert {k: v for k, v in got["human"].items() if k not in _REPLAYED} == \
            {k: v for k, v in want["human"].items() if k not in _REPLAYED}, H.position_id_of(got)
        assert got["tick"] == want["tick"] and got["config"] == want["config"]


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param("private_wattle_P1", marks=needs("private_wattle_P1")),
                                 pytest.param("tv_mine_arena", marks=needs("tv_mine_arena")),
                                 # [d9-aims] reproducible again with the "off" replay / "auto" fork split
                                 pytest.param("tv_park_arena", marks=needs("tv_park_arena"))])
def test_rebuild_gives_the_stored_verdicts_and_labels(key):
    from pathlib import Path

    from bloonsim.decision.declog import read_log, strip_volatile

    _header, lines = _fixture()
    stored = _of(lines, key)
    b = H.build_trace(path(key), key, rel=H.DEFAULT_TRACES[key], sha=False)
    for got, want in zip(b.lines, stored, strict=True):
        assert {k: got["human"][k] for k in _REPLAYED} == {k: want["human"][k] for k in _REPLAYED}
    forks = Path(H.FORKS_FIXTURE)
    if not forks.exists():
        pytest.skip(f"{forks} not built")
    pids = set(b.states)
    want = [r for r in read_log(forks) if r.get("type") == "fork" and r["ids"]["position_id"] in pids]
    recs, errors = H.label_positions(b)
    assert errors == []
    assert [strip_volatile(r, versions=True) for r in recs] == [strip_volatile(r, versions=True) for r in want]


#: [d9-aims] park: player 1 places its first Dartling Gun at engine tick 2655 and aims it from 2658 on (602 recorded
#: SetAimPoints); the fork tick is after the first aims, before the second Dartling (7797)
PARK_FORK_TICK = 3000


@pytest.mark.slow
@needs("tv_park_arena")
def test_park_replay_keeps_the_recorded_dartling_aims_and_the_fork_auto_aims_the_bots_own(monkeypatch):
    """[d9-aims] The D9 replay runs hand_aim "off" (``humanpos.REPLAY_CONFIG``): park no longer diverges at trace
    frame 2657 (the "auto" stand-in aimed the Dartling in the ticks between its placement and the first recorded
    aim). The fork base (``fork_state``: "auto") keeps the human's last recorded aim (``flags["hand_aimed"]``) while
    a Dartling the bot places in the fork is auto-aimed."""
    import dataclasses

    from bloonsim.match import actions as A
    from bloonsim.match.match import Match
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I

    p = path("tv_park_arena")
    ctx = DS.open_context(p)
    _rec, inputs_json = DS.extract(p, ctx)
    actions, _ = I.from_json(inputs_json)
    S = PARK_FORK_TICK
    until = S + int(ctx.offset) + 600
    # the replay with the stand-in (the pre-fix configuration) diverges at 2657 ...
    with monkeypatch.context() as mp:
        mp.setattr(H, "REPLAY_CONFIG", {})
        auto = H.replay_snapshots(ctx, actions, [], until_frame=until)
    assert auto.diverged and auto.frame == 2657, auto.divergence()
    # ... the D9 replay does not
    rr = H.replay_snapshots(ctx, actions, [S], until_frame=until)
    assert not rr.diverged, rr.divergence()
    aims = [a for a in actions if isinstance(a.action, A.SetAimPoint) and a.tick < S]
    assert aims and {a.player for a in aims} == {1}
    last = aims[-1].action
    fs = H.fork_state(rr.states[S])
    assert fs.config.hand_aim == "auto"
    side = fs.sides[1]
    human = [t for t in side.towers.values() if t.type_name == "DartlingGun"]
    assert len(human) == 1 and human[0].flags.get("hand_aimed") is True
    hid = human[0].id
    want = (human[0].aim_point[0], human[0].aim_point[1])
    assert want == pytest.approx((last.x, last.y), abs=1e-3)
    fs.players[1].cash = 100000.0
    fs.config = dataclasses.replace(fs.config, core="py")
    f = Match.from_state(fs, ctx.gd)
    spot = _free_spot(ctx.gd, f.state.sides[1], human[0].x, human[0].y)
    f.submit(1, [A.PlaceTower("DartlingGun", *spot)])
    f.step(240)
    towers = f.state.sides[1].towers
    assert (towers[hid].aim_point[0], towers[hid].aim_point[1]) == want, "the fork re-aimed the human's Dartling"
    bot = [t for t in towers.values() if t.type_name == "DartlingGun" and t.id != hid]
    assert len(bot) == 1, [r for r in f.state.action_results if not r.accepted]
    assert "hand_aimed" not in bot[0].flags
    assert (bot[0].aim_point[0], bot[0].aim_point[1]) != (bot[0].x + 1.0, bot[0].y), "the bot's Dartling un-aimed"


def _free_spot(gd, side, x0, y0):
    """A free Dartling spot near (x0, y0) on ``side`` (deterministic scan)."""
    from bloonsim.engine.placement import can_place

    for r in range(24, 120, 4):
        for dx, dy in ((r, 0), (0, r), (0, -r), (-r, 0), (r, r), (r, -r)):
            if can_place(side, gd, side.map_name, "DartlingGun", x0 + dx, y0 + dy).ok:
                return (float(x0 + dx), float(y0 + dy))
    raise AssertionError("no free Dartling spot")
