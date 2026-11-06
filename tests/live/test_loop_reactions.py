"""[dec-reactions] The loop's reaction to the enactor's results (enactment overhaul A5).

* every result (every status) reaches the player (``LivePlayer.note_results`` -> ``SearchPlayer.enact_results``
  before its next act): the decision side's failure memory (``decision.player.EnactMemory``,
  tests/decision/test_enact_reactions.py) picks the alternative;
* the loop submits nothing once the enactor is disarmed (a ``dropped: disarmed`` result or its ``disarmed``), the
  match is over, our lives or the opponent's are 0, or ``stop_fn`` holds (the opponent-disconnected dialog): the row's
  ``stopped``, one note per cause;
* E10 match 3 (``game_data/live_sessions/e10_match3``, skipped when the session data is absent): its observations
  replayed with a fake enactor that fails every placement: attempt 1 Bloonchipper at (112,214) as live, attempt 2 the
  same tower at another spot, attempt 3 another tower, then sends (not the same click) before any further placement;
  no (tower, spot) twice; no decision error (the threat thinks on, deferred). Live, the same spot was clicked four
  times per tower;
* the dry chain (``live.run replay``) on match 3: its placements never land in the trace; no (tower, spot) is emitted
  more than twice (the dry-run ok is no evidence, the pending timeout without the tower in the State is a failure).
"""

from __future__ import annotations

import collections
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.live import enact as E
from bloonsim.match import actions as A
from tests.live.test_loop import _feed, export  # noqa: F401 - the synthetic park trace (module fixture)

MATCH3 = (Path(__file__).resolve().parents[2] / "game_data" / "live_sessions" / "e10_match3" / "traces" / "validation"
          / "btdb_20261103_231025_concrete_alley_Arena_m1.btrace")
if not MATCH3.is_file():  # a worktree: the session data lives in the main checkout only
    MATCH3 = Path(__file__).resolve().parents[4] / MATCH3.relative_to(Path(__file__).resolve().parents[2])
#: the live preset of match 3 (its decision log's header: preset default, behaviour pro)
LIVE_PRESET = "default,behaviour=pro"


def _stamped(req, actions):
    """``actions`` stamped with a plan token of decision ``req.seq`` (the planner's; the loop's enactor guard)."""
    from bloonsim.decision.plan import invariants as inv

    acts = list(actions)
    inv.stamp(acts, inv.make_token(int(req.seq), "scripted", acts))
    return acts


class _Scripted:
    """A decision side that issues ``actions(req)`` every decision and records the results handed to it."""

    def __init__(self, actions):
        self.actions = actions
        self.reqs = []
        self.noted = []

    def decide(self, req):
        self.reqs.append(req)
        return list(self.actions(req)), {}

    def note_results(self, results):
        self.noted.extend(results)


def _loop(gd, export, player, enactor, **kw):
    from bloonsim.live.loop import LiveLoop

    feed, clock = _feed(gd, export, fast=True, speed=2.0)
    if isinstance(enactor, E.FakeEnactor):
        enactor.clock = clock
    return LiveLoop(feed, player, enactor, clock, realtime=False, warm_up=False, screen_probe=False, **kw)


@pytest.mark.needs_game_data
def test_every_result_reaches_the_player(gd, export):
    fake = E.FakeEnactor({"SendBloons": ("failed", "verify failed: send_queued"),
                          "UseAbility": ("refused", "pending: layout 'arena': button 'ability' is pending")},
                         threaded=False)
    player = _Scripted(lambda req: _stamped(req, [A.SendBloons("GreenGroup1"),
                                                  A.PlaceTower("Bloonchipper", 60.0, 100.0), A.UseAbility(3)]))
    loop = _loop(gd, export, player, fake)
    loop.run(max_ticks=60)
    assert len(player.noted) == len(loop.results) == len(fake.submitted)
    assert {r.status for r in player.noted} == {"ok", "failed", "refused"}
    assert [r.ticket.id for r in player.noted] == [r.ticket.id for r in loop.results]


@pytest.mark.needs_game_data
def test_disarmed_enactor_stops_the_submissions(gd, export):
    """The first ``dropped: disarmed`` result: nothing is submitted after it (every later row ``stopped``, one note)."""
    fake = E.FakeEnactor({"SendBloons": ("dropped", "disarmed: stop file")}, threaded=False)
    player = _Scripted(lambda req: _stamped(req, [A.SendBloons("GreenGroup1")]))
    loop = _loop(gd, export, player, fake)
    summ = loop.run(max_ticks=90)
    rows = loop.log.rows
    assert len(fake.submitted) == 1 and len(rows) >= 10
    assert rows[0]["stopped"] is None and all(r["stopped"].startswith("the enactor is disarmed") for r in rows[1:])
    assert summ["enact"]["stopped"] == ["the enactor is disarmed: disarmed: stop file"]
    assert summ["enact"]["stopped_actions"] == len(rows) - 1
    assert sum(1 for n in loop.result_notes if "stopped submitting" in n) == 1


@pytest.mark.needs_game_data
def test_stop_hook_holds_every_submission(gd, export):
    fake = E.FakeEnactor(threaded=False)
    held = {"on": True}
    player = _Scripted(lambda req: _stamped(req, [A.SendBloons("GreenGroup1")]))
    loop = _loop(gd, export, player, fake, stop_fn=lambda: "opponent disconnected dialog" if held["on"] else None)
    loop.run(max_ticks=30)
    assert fake.submitted == [] and all(r["stopped"] == "stop hook: opponent disconnected dialog"
                                        for r in loop.log.rows)
    held["on"] = False
    loop2 = _loop(gd, export, _Scripted(lambda req: _stamped(req, [A.SendBloons("GreenGroup1")])), fake,
                  stop_fn=lambda: None)
    loop2.run(max_ticks=30)
    assert fake.submitted and all(r["stopped"] is None for r in loop2.log.rows)


def test_stop_reason_lives_and_match_over():
    from bloonsim.live.loop import LiveLoop

    loop = LiveLoop(SimpleNamespace(clock=lambda: 0.0), SimpleNamespace(), E.FakeEnactor(threaded=False),
                    realtime=False, warm_up=False, screen_probe=False)

    def obs(me=150, opp=150, over=False):
        return SimpleNamespace(match_over=over, me=SimpleNamespace(lives=me), opponent=SimpleNamespace(lives=opp))

    assert loop._stop_reason(obs()) is None
    assert loop._stop_reason(obs(me=0)) == "our lives are 0"
    assert loop._stop_reason(obs(opp=0)) == "the opponent's lives are 0"
    assert loop._stop_reason(obs(over=True)) == "the match is over"
    assert loop._stop_reason(obs(opp=None)) is None, "hidden opponent lives: no stop"
    loop.enactor.disarmed = "rate cap"
    assert loop._stop_reason(obs()) == "the enactor is disarmed: rate cap"


def test_a_collect_refusal_blocks_neither_the_kind_nor_the_spot():
    """[e10_match11] a CollectAt refused "not taken after 3 hovers" put ("CollectAt", None) in the loop's hold (every
    collect of the match held back ~11 decisions, 9 times) and the decision side blocked the spot ~15 decisions;
    two failures in a row at a spot (t13618) blocked it 20. The cap is per pickup id in the actuator: a new pickup at
    the same spot is collectable at once. Other kinds keep the hold."""
    from bloonsim.decision.player import EnactMemory, enact_key
    from bloonsim.live.loop import LiveLoop

    loop = LiveLoop(SimpleNamespace(clock=lambda: 0.0), SimpleNamespace(), E.FakeEnactor(threaded=False),
                    realtime=False, warm_up=False, screen_probe=False)
    col = A.CollectAt(x=31.236175537109375, y=144.01351928710938)
    place = A.PlaceTower("BananaFarm", 70.0, 98.0)
    refused = E.ActionResult(E.Ticket(1, col, 17305, 0.0, 404), col, "refused",
                             "refused: collect: pickup 4294967566 not taken after 3 hovers", 0.0)
    loop.on_results([refused, E.ActionResult(E.Ticket(2, place, 17305, 0.0, 404), place, "refused",
                                             "pending: shop card", 0.0)])
    assert not loop._held_back(A.CollectAt(x=31.2, y=144.0), loop._seq + 1)
    assert not loop._held_back(col, loop._seq + 1)
    assert loop._held_back(place, loop._seq + 1), "other kinds keep the hold"
    m = EnactMemory()
    m.record(refused, 17305)
    failed = E.ActionResult(E.Ticket(3, col, 17400, 0.0, 405), col, "failed",
                            "skipped: no own pickup within 40 of 31.2,144.0 (collected since)", 0.0)
    m.record(failed, 17400)
    m.record(failed, 17460)
    assert not m.is_blocked(enact_key(col)) and not m.log, m.log


# ------------------------------------------------------------------------------------------------------------------
# E10 match 3
# ------------------------------------------------------------------------------------------------------------------
def _match3_replay(gd, *, max_ticks):
    from bloonsim.live.loop import LiveLoop, make_search_player, replay_feed
    from bloonsim.match.match import match_info
    from bloonsim.players.scripted import SPOT_MARGIN_PX

    feed, clock, slot = replay_feed(str(MATCH3), fast=True)
    ov = {"react_stamp_ticks": int(feed.decision_kwargs()["react_stamp_ticks"])}
    said: list[str] = []
    lp = make_search_player(feed.importer.gd, slot, match_info(feed.importer.ms, feed.importer.gd, slot),
                            preset_name=LIVE_PRESET, workers=0, clock=clock, overrides=ov, think_mode="deferred",
                            spot_margin=SPOT_MARGIN_PX, echo=said.append)
    fake = E.FakeEnactor(lambda a: ("failed", "verify failed: tower_placed (fake)")
                         if isinstance(a, A.PlaceTower) else "ok", clock=clock, threaded=False)
    loop = LiveLoop(feed, lp, fake, clock, realtime=False, period_ticks=60, screen_probe=False)  # live: ~1 s
    try:
        summ = loop.run(max_ticks=max_ticks)
    finally:
        if lp.forks is not None:
            lp.forks.close()
    return [t.action for t in fake.submitted], summ, lp, said


@pytest.mark.needs_game_data
def test_match3_replay_never_repeats_the_failed_click(gd):
    if not MATCH3.is_file():
        pytest.skip(f"{MATCH3} not present (live session data is git-ignored)")
    acts, summ, lp, said = _match3_replay(gd, max_ticks=2400)
    # the farm goes first since bc72fc6 / 3673b21 (farms first: the line's defence steps wait for farm #1), so the
    # replay's placements are farm, farm retry, Chipper; the rule under test: no failed click is ever repeated, a
    # retry of the same tower takes another spot. (The original pins "the live first click = Chipper", "attempt 3:
    # another tower" and "attempt 4+: sends" described the pre-farms-first decision side.)
    places = [(i, a) for i, a in enumerate(acts) if isinstance(a, A.PlaceTower)]
    assert len(places) >= 2, acts
    r = float(lp.player.enact.k["spot_px"])
    first = places[0][1]
    retry = next((a for _, a in places[1:] if a.tower == first.tower), None)
    if retry is not None:
        assert math.hypot(retry.x - first.x, retry.y - first.y) > r, "the retry takes another spot"
    same = collections.Counter((a.tower, round(a.x, 1), round(a.y, 1)) for _, a in places)
    assert max(same.values()) == 1, same
    assert summ["errors"] == 0, summ.get("first_errors")
    assert not any("search_error" in o or "search failed" in o for o in lp.player.orders + lp.player.notes)
    assert summ["thinks"] > 0, "the threat thinks ran (the fork drop of unmodelled towers, no error)"
    rea = summ["reactions"]
    # the placements fail in this replay (no enactment): the failures are counted per tower and the pause fires
    # after three in a row, whichever towers they were (farm, farm, Chipper since farms first)
    assert sum(int(v) for v in rea["tower_fails"].values()) >= 3 and rea["pauses"] >= 1
    assert any("3 placements failed in a row" in s for s in said), said


@pytest.mark.needs_game_data
def test_match3_dry_chain_never_emits_a_click_more_than_twice(gd, tmp_path):
    if not MATCH3.is_file():
        pytest.skip(f"{MATCH3} not present (live session data is git-ignored)")
    from bloonsim.live import run as R

    act = tmp_path / "act.jsonl"
    code = R.main(["replay", str(MATCH3), "--calib", "synthetic", "--fast", "--preset",
                   LIVE_PRESET + ",kill_finder=0,attack=0,counter_rush=0", "--actuation-log", str(act),
                   "--max-ticks", "2600"], out=lambda s: None)
    assert code == 0
    rows = [json.loads(x) for x in act.read_text().splitlines() if x.strip()]
    places = [r["action"] for r in rows if r["kind"] == "PlaceTower"]
    assert len(places) >= 3, rows
    same = collections.Counter(places)
    assert max(same.values()) <= 2, same
