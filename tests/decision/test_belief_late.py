"""A late-started opponent belief (branch ``train-belief-start``, G4_PLAN §3.1, FEATURE_QUEUE §6).

A belief whose first Observation comes after the first payout tick with the opponent's cash hidden used to run its
ledger from tick 0 at the initial income, subtract the whole visible board and clip to ``hi = 0`` (every threat
fork then ran with ``attacker_cash`` 0). It now starts from the reachable range (``late_start_bounds``: the most
cash and income any eco line can hold at that tick having bought nothing).

The watcher (player 0) plays meta and feeds Observations (one per tick, as ``test_belief.py``) to

* a belief started at tick 0: its ``(cash lo, cash hi, income lo, income hi)`` at every tick is hashed and must
  equal the digest recorded on main before this branch (byte-equal for every early start);
* one belief per attach round, first updated at that round's first Observation: for three rounds, at every income
  tick, the true cash is in ``[lo, hi]``, ``hi > 0``, the interval is not 0-width and the lenient estimate is > 0.

The test alone reads the true match state.
"""

from __future__ import annotations

import hashlib
import struct

import pytest

from bloonsim.analysis.eco import payout_ticks

PAYOUTS = set(payout_ticks(0.0, 0, 200_000))
LATE_ROUNDS = (6, 10, 14, 18, 22)
WATCH_ROUNDS = 3  # rounds checked after a late start

#: tick-0 belief digests recorded on main 9b3696c before this branch: name -> (observations, sha256 of the packed
#: ``<q4d`` rows (tick, cash lo, cash hi, income lo, income hi) at every observation)
TICK0 = {
    "short": (13275, "deeae06bd0997d8ad9f63cf22dd2124dc32966e4b20196ab440d48b60311a269"),
    "bank_farmer": (23123, "06ff2300ef13b0030d6c525674cf51be0ca5bf4b0e777dda8ade766b5105fabb"),
    "greedy_farm": (10798, "572cdc4718762320d42079d682dd9df2671a8ce038c9d843405e7ba8d3d53fe5"),
    "send_eco": (17883, "d2157010052ce76bc8badea00d413c86664101b618545d5dfd2396ae0e0ddd06"),
    "late_meta": (34474, "82d1a71d87a0147a921ce70a1d3df48f7a7519b3d87751dbb81c13cba9431072"),
    "late_eco_greedy": (34646, "12f5214a371ec95183aded3ef108cdd0de412159e7225b7044bfeb0cd8d0c25e"),
    "late_pool_greedy_farm": (36053, "09157f232d516dacafc0e1f7fba393da8ed14c746f54389d9fb7916765b8ad9e"),
    "late_bank_farmer": (35364, "b0bd346ca483717aba2132ee94da4517084f12cb147fc34f11957ff0ae5dc7a7"),
}


class Watcher:
    """Plays ``inner``; keeps a tick-0 belief (hashed), late beliefs per attach round (checked) and, with
    ``jump_round``, a belief fed the tick-0 Observation and then nothing until that round (today's early-start path
    across a gap)."""

    name = "watch"

    def __init__(self, inner, gd, ref, attach_rounds=(), jump_round=None, keep_alive=False):
        self.inner, self.gd, self.ref = inner, gd, ref
        self.attach_rounds = tuple(attach_rounds)
        self.jump_round = jump_round
        self.keep_alive = keep_alive
        self.h = hashlib.sha256()
        self.n = 0
        self.late: dict[int, object] = {}
        self.first: dict[int, tuple] = {}  # round -> (tick, lo, hi, true) at the attach observation
        self.checks: dict[int, int] = {}
        self.bad: list[tuple] = []
        self.jump = None
        self.jump_first = None

    def reset(self, info):
        from bloonsim.decision.belief import OpponentBelief

        self.inner.reset(info)
        self.info = info
        self.belief = OpponentBelief(self.gd, info.player, map_name=info.map_name, map_side=info.my_map_side)
        if self.jump_round is not None:
            self.jump = OpponentBelief(self.gd, info.player, map_name=info.map_name, map_side=info.my_map_side)

    def _new(self):
        from bloonsim.decision.belief import OpponentBelief

        i = self.info
        return OpponentBelief(self.gd, i.player, map_name=i.map_name, map_side=i.my_map_side)

    def act(self, obs):
        from bloonsim.decision.bounds import OpponentCashModel

        b = self.belief
        b.update(obs)
        c, inc = b.cash(), b.income()
        self.h.update(struct.pack("<q4d", int(obs.tick), c.lo, c.hi, inc.lo, inc.hi))
        self.n += 1
        ms = self.ref[0].state
        if self.keep_alive:  # test plant: neither side dies, so the line plays its economy to the last round
            for p in ms.players:
                p.lives = max(int(p.lives), KEEP_LIVES)
        true = float(ms.players[1 - self.info.player].cash)
        if self.jump is not None:
            if obs.tick == 0:
                self.jump.update(obs)
            elif self.jump_first is None and obs.round >= self.jump_round:
                self.jump.update(obs)
                jc = self.jump.cash()
                self.jump_first = (int(obs.tick), jc.lo, jc.hi, true)
        rnd = int(obs.round)
        for r in self.attach_rounds:
            lb = self.late.get(r)
            if lb is None:
                if rnd < r or rnd >= r + WATCH_ROUNDS:
                    continue
                lb = self.late[r] = self._new()
                lb.update(obs)
                lc = lb.cash()
                self.first[r] = (int(obs.tick), lc.lo, lc.hi, true)
            elif rnd < r + WATCH_ROUNDS:
                lb.update(obs)
            else:
                continue
            if (obs.tick - 1) in PAYOUTS or r not in self.checks:
                lc = lb.cash()
                est = OpponentCashModel.preset("lenient").estimate(lb).cash
                self.checks[r] = self.checks.get(r, 0) + 1
                if not (lc.lo - 1e-6 <= true <= lc.hi + 1e-6 and lc.hi > 0 and lc.hi > lc.lo and est > 0):
                    self.bad.append((r, int(obs.tick), rnd, lc.lo, lc.hi, true, est))
        return self.inner.act(obs)


def play_watch(gd, map_name, obs_spec, opp, max_round, attach_rounds=(), jump_round=None, keep_alive=False):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ref = [None]
    me = Watcher(make_player(obs_spec, gd), gd, ref, attach_rounds, jump_round, keep_alive)
    if isinstance(opp, str):
        opp = make_player(opp, gd)
    cfg = MatchConfig(map_name=map_name, seed=1, max_round=max_round,
                      loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg, gd)
    ref[0] = m
    slots = (PlayerSlot(player=me, decision_period_ticks=1), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    return m, me


def _eco_greedy(gd):
    from bloonsim.decision.lines import LinePlayer, eco_greedy_line

    return LinePlayer(eco_greedy_line(), gd=gd)


KEEP_LIVES = 5000

#: name -> (map, observer spec, opponent spec or factory, max round, attach rounds, jump round, keep alive); the
#: greedy farm line dies to meta at round 5 and the bank farmer at round 23 when played out, so those two are
#: kept alive (lives topped up by the test) to reach round 25
MATCHES = {
    "short": ("park", "meta", "meta", 11, (6, 8), 8, False),
    "bank_farmer": ("park", "meta", "bank_farmer", 19, (), None, False),
    "greedy_farm": ("offside", "easy", "pool:greedy_farm", 12, (), None, False),
    "send_eco": ("the_rift", "meta", "meta", 16, (), None, False),
    "late_meta": ("park", "meta", "meta", 25, LATE_ROUNDS, None, False),
    "late_eco_greedy": ("park", "meta", _eco_greedy, 25, LATE_ROUNDS, None, False),
    "late_pool_greedy_farm": ("park", "meta", "pool:greedy_farm", 25, LATE_ROUNDS, None, True),
    "late_bank_farmer": ("park", "meta", "bank_farmer", 25, LATE_ROUNDS, None, True),
}

_PLAYED: dict[str, tuple] = {}


def played(gd, name):
    if name not in _PLAYED:
        map_name, obs_spec, opp, max_round, rounds, jump, keep = MATCHES[name]
        if callable(opp):
            opp = opp(gd)
        _PLAYED[name] = play_watch(gd, map_name, obs_spec, opp, max_round, rounds, jump, keep)
    return _PLAYED[name]


def digest(watch):
    return watch.n, watch.h.hexdigest()


def _check_late(m, w, rounds):
    reached = int(m.state.round.current)
    for r in rounds:
        if r + WATCH_ROUNDS <= reached:  # the match ran three rounds past the attach
            assert r in w.late, (r, reached)
            b = w.late[r]
            assert b.late_start and b.history_from_tick == w.first[r][0]
            assert w.checks.get(r, 0) >= 2 * WATCH_ROUNDS, (r, w.checks)  # several income ticks per round
            assert w.first[r][2] > 0, w.first[r]
    assert not w.bad, w.bad[:5]
    assert any(r + WATCH_ROUNDS <= reached for r in rounds), reached


# ------------------------------------------------------------------------------------------------------------------
# fast: one short match (park meta vs meta to round 11)
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_short_tick0_digest_unchanged(gd):
    _, w = played(gd, "short")
    assert TICK0["short"] is not None and digest(w) == tuple(TICK0["short"])


@pytest.mark.needs_game_data
def test_short_late_starts_contain_true_cash(gd):
    m, w = played(gd, "short")
    _check_late(m, w, (6, 8))


@pytest.mark.needs_game_data
def test_feature_queue_6_regression(gd):
    """FEATURE_QUEUE §6: a round-8 start with hidden cash. Main ran the ledger from tick 0 at the initial income
    (no eco seen, the whole board subtracted): the interval did not hold the true cash (``hi = 0`` on a big board;
    here meta vs meta on Park, round 8: [1705.7, 3264.5] with the true cash 11.5, the eco they bought is missing).
    Now ``lo <= true <= hi`` and ``hi > 0``. The same jump from a belief first updated at tick 0 (before the first
    payout) keeps main's ledger exactly (no late start), so it still reads main's wrong interval."""
    _, w = played(gd, "short")
    tick, lo, hi, true = w.first[8]
    assert hi >= true and hi > 0 and lo <= true, w.first[8]
    assert not w.jump.late_start and w.jump.history_from_tick == 0
    jtick, jlo, jhi, jtrue = w.jump_first
    assert jtick == tick and jtrue == true
    assert jhi == 0.0 or not jlo <= jtrue <= jhi, w.jump_first  # main's reading, kept for a tick-0 start
    assert (round(jlo, 1), round(jhi, 1)) == (1705.7, 3264.5), w.jump_first


@pytest.mark.needs_game_data
def test_late_start_bounds_pure(gd):
    from bloonsim.analysis.eco import payout_ticks
    from bloonsim.decision.belief import late_start_bounds

    pays = payout_ticks(0.0, 0, 60 * 3600, period=float(gd.rules.give_cash_timer))
    a = late_start_bounds(gd, 4000, 8, pays, monkey_town=False, max_income=float(gd.rules.max_give_cash_amount))
    b = late_start_bounds(gd, 4000, 8, pays, monkey_town=False, max_income=float(gd.rules.max_give_cash_amount))
    assert a == b and a[0] > float(gd.rules.initial_cash) and a[1] >= float(gd.rules.initial_income)
    mt = late_start_bounds(gd, 4000, 8, pays, monkey_town=True, max_income=float(gd.rules.max_give_cash_amount))
    assert mt[0] >= a[0] and mt[1] >= a[1]
    later = late_start_bounds(gd, 8000, 14, pays, monkey_town=False, max_income=float(gd.rules.max_give_cash_amount))
    assert later[0] + later[1] * 20 >= a[0] + a[1] * 20


@pytest.mark.needs_game_data
def test_b3_board_belief_starts_late(gd):
    """The B3 boards (test_vulnfinder.board: meta vs meta on Park at round 10, hidden cash) bind the player mid-match:
    its belief starts late and reads a positive interval that holds the attacker's true cash."""
    import sys
    from pathlib import Path

    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.bounds import OpponentCashModel
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation

    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import test_vulnfinder as tv

    ms = tv.board(gd, "base")
    info = match_info(ms, gd, 1)
    b = OpponentBelief(gd, 1, map_name=info.map_name, map_side=info.my_map_side)
    obs = build_observation(ms, gd, 1, ms.config.visibility[1], ms.tick)
    assert obs.opponent.cash is None  # hidden: the default visibility
    b.update(obs)
    c = b.cash()
    assert b.late_start and b.history_from_tick == ms.tick
    assert c.lo <= float(ms.players[0].cash) <= c.hi and c.hi > 0
    assert OpponentCashModel.preset("lenient").estimate(b).cash > 0
    assert b.payouts_observed() == 0
    s = b.error_summary()
    assert s == {}  # no audit samples yet
    b.audit(ms)
    s = b.error_summary()
    assert s["late_start"] is True and s["history_from_tick"] == ms.tick


# ------------------------------------------------------------------------------------------------------------------
# slow: the test_belief.py matches (tick-0 digests) and the four opponent lines attached at rounds 6-22
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("name", ["bank_farmer", "greedy_farm", "send_eco"])
def test_belief_matches_tick0_digest_unchanged(gd, name):
    _, w = played(gd, name)
    assert TICK0[name] is not None and digest(w) == tuple(TICK0[name])


@pytest.mark.slow
@pytest.mark.needs_game_data
@pytest.mark.parametrize("name", ["late_meta", "late_eco_greedy", "late_pool_greedy_farm", "late_bank_farmer"])
def test_late_starts_contain_true_cash(gd, name):
    m, w = played(gd, name)
    assert TICK0[name] is not None and digest(w) == tuple(TICK0[name])
    _check_late(m, w, LATE_ROUNDS)
    print(name, "reached", m.state.round.current, {r: (w.first[r], w.checks[r]) for r in w.late})


def record_digests(names=None):
    """Print the tick-0 digests of :data:`MATCHES` (run on main before a belief change to refresh :data:`TICK0`)."""
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    out = {}
    for name in names or MATCHES:
        m, w = played(gd, name)
        out[name] = digest(w)
        print(f"    {name!r}: {out[name]!r},  # reached round {m.state.round.current}", flush=True)
    return out
