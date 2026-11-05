"""[dec-reactions] The decision side never repeats a failed or refused action blindly (enactment overhaul A5).

E10 match 3 (``game_data/live_sessions/e10_match3``): the enactor failed all 18 placements and the decision side
re-issued the same placement at the same spot four times each (Bloonchipper (112,214) x4, MonkeyApprentice (98,112)
x4, ...) while 150 lives drained; match 2 re-issued 100 sends against a dead cell. ``decision.player.EnactMemory``
is the live player's memory of the enactor's results (fed by ``live.loop.LivePlayer``), and the line, the fixes and the
spend decision read it:

* a failed placement: the next attempt of that tower takes another spot (none within ``spot_px`` of a failed one);
* two failures of one tower type: the next placement is another loadout tower popping the same bloons;
* three: the tower is unplaceable for ``ban_decisions`` decisions (the line skips it, the fixes and the empty-board
  emergency leave it out);
* three failed placements in a row: no placement for ``pause_decisions`` decisions, the cash goes to the sends;
* an upgrade that failed: the tower is looked up in the State (gone: its steps are dropped; twice: skipped);
* a send set that failed twice: skipped (the eco picks another unlocked set) until an ok send of it;
* an unsupported kind: never again; a game-rule refusal: re-issued only once the State shows its precondition;
* ``dropped: disarmed``: nothing more; an ok placement the State never shows, or no result by the pending timeout:
  a failure; a live engine result reported in two Observations is taken once;
* the harness player (no enactor results) never activates any of it.
"""

from __future__ import annotations

import math

import pytest

from bloonsim.match.actions import PlaceTower, SendBloons, TowerCommand, UpgradeTower
from bloonsim.match.config import Loadout, MatchConfig

pytestmark = pytest.mark.needs_game_data

#: match 3's loadout (the fourth, a Mortar, from the lottery: never placed, owner rule)
MATCH3 = ("MonkeyApprentice", "BananaFarm", "Bloonchipper", "MortarTower")
OPP = ("DartMonkey", "NinjaMonkey", "MonkeyApprentice")
#: the thinks off: the line's step and the eco are the spend decision's candidates, no fork is run
QUIET = dict(think_mode="inline", kill_finder=False, attack=False, defence=False, counter_rush=False)


def _match(gd, *, towers=MATCH3, cash=3000.0, rnd=2, board=(), map_name="concrete_alley"):
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(tuple(towers)), Loadout(OPP)), seed=1,
                      lottery_tower=len(towers) > 3)
    sc = Scenario(config=cfg, round=rnd, time_into_round=1.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=150, towers=tuple(board)),
                           PlayerSpec(cash=650.0, income=250.0, lives=150)))
    return Match.from_state(build_state(sc, gd), gd)


class Driver:
    """The live player (``make_search_player``, a ``LivePlayer``) acting on a planted match, the enactor's results
    handed to it as the loop does (``note_results`` -> ``decide``); the match never applies the actions."""

    def __init__(self, gd, m, preset="default", **knobs):
        from bloonsim.live.loop import make_search_player
        from bloonsim.match.match import match_info

        self.gd, self.m = gd, m
        self.lp = make_search_player(gd, 0, match_info(m.state, gd, 0), preset_name=preset, workers=0,
                                     overrides=dict(QUIET), think_mode="inline", echo=None)
        self.p = self.lp.player
        self.p.enact.k.update(knobs)
        self.seq = 0
        self.tid = 0
        self.history: list[list] = []

    def obs(self, since=None):
        from bloonsim.live.memobs import memory_visibility
        from bloonsim.match.observation import build_observation

        tick = int(self.m.state.tick)
        return build_observation(self.m.state, self.gd, 0, memory_visibility(),
                                 max(0, tick - 1) if since is None else since)

    def decide(self):
        from bloonsim.live.loop import DecisionRequest

        self.seq += 1
        tick = int(self.m.state.tick)
        req = DecisionRequest(seq=self.seq, kind="periodic", obs=self.obs(), fork=self.m.state,
                              since=max(0, tick - 1), deadline=None, t_frame_source=0.0, t_frame_built=0.0,
                              t_dispatch=0.0, dispatch_ms=0.0)
        acts, _info = self.lp.decide(req)
        self.history.append(list(acts))
        return list(acts)

    def result(self, a, status, reason="", detail=None):
        from bloonsim.live.enact import ActionResult, Ticket

        self.tid += 1
        return ActionResult(Ticket(self.tid, a, int(self.m.state.tick), 0.0, self.seq), a, status, reason, 0.0,
                            detail=dict(detail or {}))

    def step(self, script=None, ticks=6):
        """One decision; each action's result by ``script(a)`` (status or (status, reason[, detail])); default:
        placements fail, the rest ok."""
        acts = self.decide()
        res = []
        for a in acts:
            out = script(a) if script is not None else (
                ("failed", "verify failed: tower_placed (test)") if isinstance(a, PlaceTower) else "ok")
            if isinstance(out, str):
                out = (out,)
            res.append(self.result(a, *out))
        self.lp.note_results(res)
        self.m.step(ticks)
        return acts

    def close(self):
        if self.lp.forks is not None:
            self.lp.forks.close()


def _places(acts):
    return [a for a in acts if isinstance(a, PlaceTower)]


def _far(a, b, r):
    return math.hypot(a.x - b.x, a.y - b.y) > r


# ------------------------------------------------------------------------------------------------------------------
# placements
# ------------------------------------------------------------------------------------------------------------------
def test_failed_placement_takes_another_spot_then_another_tower(gd):
    """Match 3's shape on a planted round-2 position: attempt 1 Bloonchipper; it fails: attempt 2 the same tower at
    another spot (more than ``spot_px`` away); it fails: attempt 3 another tower of the loadout that pops the same
    bloons (the Apprentice: not the Farm, not the lottery Mortar)."""
    d = Driver(gd, _match(gd), place_streak=99)
    try:
        tries = []
        for _ in range(8):
            tries += _places(d.step())
            if len(tries) >= 3:
                break
        assert len(tries) >= 3, d.history
        a1, a2, a3 = tries[:3]
        r = float(d.p.enact.k["spot_px"])
        assert a2.tower == a1.tower == "Bloonchipper" and _far(a1, a2, r), (a1, a2)
        assert a3.tower not in (a1.tower, "BananaFarm", "MortarTower"), a3
        assert a3.tower in d.p._substitutes(a1.tower)
        assert d.p._pop_set(a3.tower) & d.p._pop_set(a1.tower), "pops some of the same bloons"
        log = "\n".join(d.p.enact.log)
        assert "failure 1 of Bloonchipper; the next attempt takes another spot" in log
        assert "failure 2 of Bloonchipper; the next placement is another tower" in log
        assert any("enact:" in o for o in d.p.orders), "the rules are in the decision log's orders"
    finally:
        d.close()


def test_three_failures_make_the_tower_unplaceable(gd):
    """The third failure of a tower type bans it for ``ban_decisions`` decisions: no PlaceTower of it, the line passes
    over its steps (``_next_step``), the fixes' new-tower candidates leave it out; afterwards it may be tried again."""
    d = Driver(gd, _match(gd), place_streak=99, ban_decisions=6)
    try:
        fails = []
        for _ in range(20):
            for a in _places(d.step()):
                fails.append(a)
            if d.p.enact.tower_fails.get("Bloonchipper", 0) >= 3 and d.p.enact.banned:
                break
        m = d.p.enact
        assert m.banned_now("Bloonchipper"), (fails, m.summary())
        assert "Bloonchipper unplaceable until decision" in "\n".join(m.log)
        obs = d.obs()
        i = d.p._next_step(obs)
        assert i is None or d.p.cfg.build[i].tower != "Bloonchipper" or d.p.cfg.build[i].kind != "place"
        cands = d.p._defence_candidates(obs, d.m.state)
        assert not any(isinstance(a, PlaceTower) and a.tower == "Bloonchipper" for c in cands for a in c.actions)
        until = m.banned["Bloonchipper"]
        while m.decision < until:
            acts = d.step()
            assert not any(a.tower == "Bloonchipper" for a in _places(acts)), acts
        assert not m.banned_now("Bloonchipper") or m.decision <= until
    finally:
        d.close()


def test_failed_streak_pauses_placements_and_spends_on_sends(gd):
    """Three failed placements in a row: no placement for ``pause_decisions`` decisions (the match-3 replay's
    "attempt 4+ is another kind of action"), the eco sends go on meanwhile; then one placement is tried again, at a spot
    no placement failed at."""
    d = Driver(gd, _match(gd), pause_decisions=5)
    try:
        tries = []
        k = 0
        while len(tries) < 3 and k < 10:
            tries += _places(d.step())
            k += 1
        m = d.p.enact
        assert len(tries) == 3
        during = [d.step()]  # the third result applies at this act
        assert m.paused() and "3 placements failed in a row" in "\n".join(m.log)
        while m.decision < m.paused_until:  # the next act is still inside the pause
            during.append(d.step())
        assert len(during) >= 5 and not any(_places(a) for a in during), during
        assert any(isinstance(a, SendBloons) for acts in during for a in acts), during
        after = []
        for _ in range(4):
            after += _places(d.step())
            if after:
                break
        assert after, "the pause ends with one placement tried again"
        r = float(m.k["spot_px"])
        assert all(_far(after[0], t, r) for t in tries if t.tower == after[0].tower)
    finally:
        d.close()


def test_an_ok_placement_the_state_never_shows_is_a_failure(gd):
    """An ``ok`` result whose tower the State does not show ``unseen_ticks`` later counts as a failed placement (its
    spot is not tried again); a dry-run ``ok`` (no input reached the game) is no evidence; a placement whose result never
    came is a failure at the pending timeout."""
    from bloonsim.players.scripted import PENDING_TIMEOUT_TICKS

    d = Driver(gd, _match(gd), unseen_ticks=30)
    try:
        a1 = _places(d.step(lambda a: "ok", ticks=36))[0]
        d.step(lambda a: "ok", ticks=6)  # the watch looks at the State: not there 36 ticks later
        assert d.p.enact.tower_fails.get(a1.tower) == 1 and d.p.enact.near_failed(a1.tower, (a1.x, a1.y))
        assert "ok but not in the State" in "\n".join(d.p.enact.log)
    finally:
        d.close()
    d = Driver(gd, _match(gd))
    try:
        dry = lambda a: ("ok", "", {"dry_run": True})  # noqa: E731
        a1 = _places(d.step(dry, ticks=300))[0]
        d.step(dry, ticks=6)
        assert not d.p.enact.tower_fails and not d.p.enact.active, "a dry run's ok says nothing"
        d.m.step(PENDING_TIMEOUT_TICKS)
        d.step(dry)
        assert d.p.enact.tower_fails.get(a1.tower) == 1, d.p.enact.summary()
        assert "no result and not in the State" in "\n".join(d.p.enact.log)
    finally:
        d.close()


def test_a_late_result_of_a_timed_out_placement_is_not_counted_twice():
    """E10 match 5: a placement failed by the pending timeout ("no result and not in the State") was counted again
    when its late result came (MonkeyAce (74,146), MonkeySub (194,54)). Deduped by ticket: a ticket issued before the
    timeout fired is that placement's; a re-issue after it counts."""
    from bloonsim.decision.player import EnactMemory
    from bloonsim.live.enact import ActionResult, Ticket

    m = EnactMemory()
    a = PlaceTower("MonkeyAce", 74.0, 146.0)
    m.place_failed(a, "no result and not in the State 400 ticks after it was issued", 1000, timeout=True)
    assert m.tower_fails.get("MonkeyAce") == 1
    late = ActionResult(Ticket(1, a, 600, 0.0, 1), a, "failed", "verify failed: tower_placed (late)", 0.0)
    m.record(late, 1010)
    assert m.tower_fails.get("MonkeyAce") == 1 and m.place_streak == 1, m.summary()
    assert "not counted again" in "\n".join(m.log)
    m.record(late, 1020)  # used up: a second identical result is a new failure
    assert m.tower_fails.get("MonkeyAce") == 2
    b = PlaceTower("MonkeySub", 194.0, 54.0)
    m.place_failed(b, "no result and not in the State 400 ticks after it was issued", 2000, timeout=True)
    m.record(ActionResult(Ticket(2, b, 2100, 0.0, 2), b, "failed", "verify failed (re-issued)", 0.0), 2110)
    assert m.tower_fails.get("MonkeySub") == 2, "a re-issue after the timeout is its own failure"
    c = PlaceTower("Bloonchipper", 100.0, 100.0)
    m.place_failed(c, "no result and not in the State 400 ticks after it was issued", 3000, timeout=True)
    m.record(ActionResult(Ticket(3, c, 2600, 0.0, 3), c, "ok", "", 0.0), 3010)
    assert not any(w[0] is c for w in m.watch), "a late ok is not watched into a second failure"
    assert m.tower_fails.get("Bloonchipper") == 1


def test_fix_need_moves_off_a_failed_spot_substitutes_and_drops(gd):
    """The fix need's placement against the memory (``_enact_patch_need``): a failed spot -> the next-best spot of the
    tower; the tower to substitute -> the fix table's next tower that pops the same bloons; placements paused -> the
    need is dropped (no cash held for a purchase that cannot happen)."""
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate

    d = Driver(gd, _match(gd), place_streak=99)
    try:
        p, m = d.p, d.p.enact
        obs = d.obs()
        spot = p._enact_spot(obs, "Bloonchipper")
        a = PlaceTower("Bloonchipper", *spot)

        def need():
            c = DefenceCandidate(actions=(a,), cost=float(p.knowledge.place_cost("Bloonchipper")), label="new:Bloonchi")
            p._need = FixNeed(cand=c, created=0, expires=int(obs.tick) + 1200, needed_by=int(obs.tick))

        need()
        m.place_failed(a, "test", int(obs.tick))
        p._enact_patch_need(obs)
        b = p._need.cand.actions[0]
        assert b.tower == "Bloonchipper" and _far(a, b, float(m.k["spot_px"])) and p._need.cand.label == "new:Bloonchi"
        need()
        m.place_failed(PlaceTower("Bloonchipper", 1.0, 1.0), "test", int(obs.tick))  # the second failure
        assert "Bloonchipper" in m.substitute
        p._enact_patch_need(obs)
        c = p._need.cand.actions[0]
        assert c.tower == p._substitutes("Bloonchipper")[0] != "Bloonchipper"
        assert p._need.cand.cost == pytest.approx(float(p.knowledge.place_cost(c.tower)))
        need()
        m.paused_until = m.decision + 3
        p._enact_patch_need(obs)
        assert p._need is None and m.stats["fix_dropped"] == 1
    finally:
        d.close()


def test_empty_board_emergency_skips_an_unplaceable_tower(gd):
    """[dec-empty-board] still buys on an empty board, the cheapest covering tower that is not unplaceable: match 1's
    threat@2652 bought the Sniper ($350); with the Sniper unplaceable, the next covering candidate."""
    from tests.decision.test_empty_board import TABLE_2652, _cands, _decide, _no_fix, _report, _setup

    p, obs = _setup(gd, 2400.0)
    p.enact.k["place_streak"] = 99
    for k in range(3):
        p.enact.place_failed(PlaceTower("SniperMonkey", 10.0 * k, 5.0), "test", int(obs.tick))
    assert p.enact.banned_now("SniperMonkey")
    cands = _cands(p)
    out = _decide(gd, p, obs, _report(gd, int(obs.tick)), _no_fix(cands, TABLE_2652), cands)
    assert "[empty-board: empty board" in out and "SniperMo" not in out.split("->")[1], out
    assert p._need is not None and p._need.cand.actions[0].tower != "SniperMonkey"


# ------------------------------------------------------------------------------------------------------------------
# upgrades, sends, refusals, disarm
# ------------------------------------------------------------------------------------------------------------------
def test_failed_upgrade_rechecks_the_tower(gd):
    """A failed upgrade of a tower the State no longer holds drops the steps on it (its ref is dead); of a standing
    tower, two failures in a row skip that upgrade (the other path stays allowed)."""
    from bloonsim.match.scenario import TowerSpec

    d = Driver(gd, _match(gd, board=(TowerSpec("Bloonchipper", 124.0, 214.0),)))
    try:
        p = d.p
        obs = d.obs()
        tid = p._my_towers(obs)[0].id
        p._refs["ghost"] = 999
        d.lp.note_results([d.result(UpgradeTower(999, 0), "failed", "verify failed: tower_upgraded")])
        d.step()
        assert p._dead_refs.get("ghost") and "tower 999 is not in the State: its steps are dropped" in \
            "\n".join(p.enact.log)
        up = UpgradeTower(tid, 0)
        d.lp.note_results([d.result(up, "failed", "verify failed: tower_upgraded")])
        d.step()
        assert not p.enact.is_blocked(("UpgradeTower", (tid, 0))), "one failure: retried once"
        d.lp.note_results([d.result(up, "failed", "verify failed: tower_upgraded")])
        d.step()
        obs = d.obs()
        assert p._enact_block(obs, up) is not None and p._enact_block(obs, UpgradeTower(tid, 1)) is None
    finally:
        d.close()


def test_a_send_set_failing_twice_is_skipped_until_an_ok(gd):
    """Two failed sends of one set: the eco picks among the other unlocked sets (the spend decision's menu shows it
    locked) until an ok send of it clears it."""
    d = Driver(gd, _match(gd, rnd=6, cash=4000.0))
    try:
        first = []
        k = 0
        while k < 12 and len(first) < 2:
            acts = d.step(lambda a: ("failed", "verify failed: send_queued") if isinstance(a, SendBloons) else "ok")
            first += [a.bloonset for a in acts if isinstance(a, SendBloons)]
            k += 1
        assert len(first) >= 2 and first[0] == first[1], first
        bs = first[0]
        later = [a.bloonset for a in d.step(lambda a: "ok") if isinstance(a, SendBloons)]  # the results apply here
        assert bs in d.p.enact.blocked_sets() and f"send {bs} failed 2 times" in "\n".join(d.p.enact.log)
        for _ in range(8):
            later += [a.bloonset for a in d.step(lambda a: "ok") if isinstance(a, SendBloons)]
        assert later and bs not in later, later
        d.lp.note_results([d.result(SendBloons(bs), "ok")])
        d.step(lambda a: "ok")
        assert bs not in d.p.enact.blocked_sets(), "an ok send of it clears the set"
    finally:
        d.close()


def test_unsupported_kind_is_never_emitted_again(gd):
    d = Driver(gd, _match(gd))
    try:
        tc = TowerCommand(5, "redeploy")
        d.lp.note_results([d.result(tc, "refused", "unsupported: TowerCommand (the client's input for it is unknown)")])
        d.step()
        obs = d.obs()
        assert "TowerCommand" in d.p.enact.unsupported
        assert d.p._enact_block(obs, TowerCommand(7, "other")).startswith("unsupported")
        from bloonsim.players.scripted import _Pending

        kept = d.p._enact_guard(obs, [_Pending(tc, int(obs.tick), "react"), _Pending(SendBloons("RedGroup1"),
                                                                                     int(obs.tick), "send")])
        assert [type(p.action).__name__ for p in kept] == ["SendBloons"]
    finally:
        d.close()


def test_game_rule_refusal_waits_for_its_precondition(gd):
    """A placement refused by the game rule ``insufficient_cash`` is re-issued only once a newer State shows the cash
    for it (no spam), then once (a new refusal records it again)."""
    d = Driver(gd, _match(gd, cash=200.0))
    try:
        p = d.p
        a = PlaceTower("Bloonchipper", 112.0, 214.0)
        d.lp.note_results([d.result(a, "refused", "refused by the game rule: insufficient_cash",
                                    {"rejected": "insufficient_cash"})])
        d.step()
        obs = d.obs()
        assert p._enact_block(obs, a).startswith("rule: insufficient_cash")
        d.m.state.players[0].cash = 5000.0
        d.m.step(6)
        rich = d.obs()
        assert p._enact_block(rich, a) is None
        from bloonsim.players.scripted import _Pending

        assert len(p._enact_guard(rich, [_Pending(a, int(rich.tick), "place")])) == 1
        assert ("PlaceTower", "Bloonchipper") not in p.enact.rule, "re-armed: a new refusal records it again"
    finally:
        d.close()


def test_disarmed_enactor_stops_every_emission(gd):
    d = Driver(gd, _match(gd))
    try:
        d.lp.note_results([d.result(SendBloons("RedGroup1"), "dropped", "disarmed: stop file")])
        for _ in range(4):
            assert d.step() == []
        log = [x for x in d.p.enact.log if "the enactor is disarmed" in x]
        assert len(log) == 1 and d.p.enact.stopped.startswith("disarmed")
        assert d.p.enact.stats["guard:stopped"] >= 4 and not any(p.kind == "place" for p in d.p._pending)
    finally:
        d.close()


def test_a_live_engine_result_reported_twice_is_taken_once(gd):
    """The live executor's engine result (``info["live"]``) stamped with a newer frame's tick shows in two
    Observations (``r.tick >= since_tick``); match 3 re-issued a placement while its first try was in flight. Taken
    once: the second report does not release the next identical purchase."""
    from dataclasses import replace

    from bloonsim.match.actions import ActionResult as EngineResult
    from bloonsim.players.scripted import _Pending

    d = Driver(gd, _match(gd))
    try:
        p = d.p
        p.enact.live = True
        a = SendBloons("RedGroup1")
        p._pending[:] = [_Pending(a, 0, "send"), _Pending(a, 6, "send")]
        r = EngineResult(tick=6, player=0, seq=3, action=a, accepted=False, reason=None, info={"live": "verify failed"})
        obs = replace(d.obs(), action_results=(r,))
        p._ingest(obs)
        p._ingest(obs)
        assert len(p._pending) == 1, "the duplicate did not release the second send"
        q = SendBloons("BlueGroup1")
        p._pending[:] = [_Pending(q, 0, "send"), _Pending(q, 6, "send")]
        harness = EngineResult(tick=6, player=0, seq=4, action=q, accepted=False, reason=None, info={})
        hobs = replace(d.obs(), action_results=(harness,))
        p._ingest(hobs)
        p._ingest(hobs)
        assert p._pending == [], "an engine result without the live tag: the scripted rule as before"
    finally:
        d.close()


# ------------------------------------------------------------------------------------------------------------------
# the harness is unchanged
# ------------------------------------------------------------------------------------------------------------------
def test_harness_player_never_activates_the_memory(gd):
    """A harness player (built by the Decider, no ``LivePlayer``) gets no enactor result: its memory stays inactive and
    its line / spot choices are the base rules exactly."""
    from bloonsim.decision.decider import Decider
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.players.scripted import ScriptedPlayer

    m = _match(gd)
    p = Decider.from_preset("default", overrides=dict(QUIET), workers=0).build(gd)
    p.reset(match_info(m.state, gd, 0))
    for _ in range(5):
        obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, int(m.state.tick) - 1))
        acts = p.act(obs)
        m.submit(0, list(acts))
        m.step(6)
    assert not p.enact.live and not p.enact.active and not p.enact.log
    obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, int(m.state.tick) - 1))
    assert p._next_step(obs) == ScriptedPlayer._next_step(p, obs)
    s = p.cfg.build[0]
    if s.kind == "place":
        assert p._choose_spot(obs, s) == ScriptedPlayer._choose_spot(p, obs, s)
