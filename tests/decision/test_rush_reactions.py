"""Rush events: the SearchPlayer reacts to an opponent rush on the decision that sees it (DESIGN.md "Rush events and
reaction cadence").

Checked:

* the rush detector (the replay dataset's rush definition on ``Observation.own_field_sends``), the per-round leak
  tolerance table, the ``fork_priority="auto"`` rush rule and the policy's re-arming during a response;
* a planted rush (a ``PlanSender`` attacker on a scenario board) at round 6 and at round 13: the event is the first
  decision after the wave's first spawn, the armed reaction goes out on that decision, and the vulnerability re-check
  starts on it (ticks, not wall time); a slow fork executor changes none of these ticks;
* the event's kill think plans against the opponent's cash bound lowered by the wave it just saw;
* a counter-rush is sent only on a decision after the defence verdict on the field said "held";
* identical decisions on 0 and 2 workers.

The B3 acceptance (fork verdict == played match, reaction ticks included) is ``test_vulnfinder.py``; the B4a audits
are ``test_decision.py`` (both run with the rush events on: the default).
"""

from __future__ import annotations

import time

import pytest

from bloonsim.decision.config import SearchConfig, leak_tolerance, preset
from bloonsim.match.config import Loadout, MatchConfig

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
ME, OPP = 0, 1
PERIOD = 6


# ------------------------------------------------------------------------------------------------------------------
# units
# ------------------------------------------------------------------------------------------------------------------

def test_dataset_rush_definition_is_reused():
    from bloonsim.trace import dataset_tables as dt

    c = SearchConfig()
    assert (c.rush_min_cost, c.rush_income_mult, c.rush_gap_ticks) == (dt.RUSH_MIN_COST, dt.RUSH_INCOME_MULT,
                                                                        dt.RUSH_GAP_TICKS)
    assert c.rush_trigger == "rush" and c.counter_rush and c.react_delay_s == 0.0


def test_leak_tolerance_table():
    # the default table is decision/bounds.json's (dec-bound, 2026-10-19: the single source, "0:35,10:15,13:5,22:0";
    # this branch's local default before the merge was "0:25,10:10,13:4,22:0"); a config string overrides it
    from bloonsim.decision.bounds import tolerance_table

    t = SearchConfig().leak_tolerance_lives
    assert t is None and tolerance_table()["lives"] == "0:35,10:15,13:5,22:0"
    assert [leak_tolerance(t, r) for r in (1, 6, 9, 10, 12, 13, 21, 22, 30)] == [35, 35, 35, 15, 15, 5, 5, 0, 0]
    old = "0:25,10:10,13:4,22:0"
    assert [leak_tolerance(old, r) for r in (1, 6, 9, 10, 12, 13, 21, 22, 30)] == [25, 25, 25, 10, 10, 4, 4, 0, 0]
    assert leak_tolerance("5:3", 2) == 0 and leak_tolerance("5:3;9:1", 9) == 1


def test_rush_event_puts_the_vulnerability_think_first():
    from bloonsim.decision.forkpool import think_order

    assert think_order("auto", kill_hot=True, at_risk=False, rush_event=True) == ("threat", "kill")
    assert think_order("auto", kill_hot=True, at_risk=False) == ("kill", "threat")
    assert think_order("kill", kill_hot=False, at_risk=False, rush_event=True) == ("kill", "threat")


class _Obs:
    """The Observation fields the detector reads."""

    def __init__(self, tick, sends, rnd=6):
        from types import SimpleNamespace

        self.tick = tick
        self.round = rnd
        self.own_field_sends = tuple(sends)
        self.opponent_board = SimpleNamespace(towers=())


@pytest.mark.needs_game_data
def test_rush_detector_clusters_and_thresholds(gd):
    from bloonsim.decision.reactions import RushDetector

    det = RushDetector(gd, min_cost=250.0, income_mult=1.0, gap_ticks=180)
    price = det._price(_Obs(0, ()), "PinkGroup1")
    assert price > 0
    n = int(250.0 // price) + 1  # waves to reach the threshold
    tick, events = 100, []
    for k in range(n + 1):
        det.observe(_Obs(tick, [(tick - 1, "PinkGroup1", "Pink", 1, 1, True)]), income=100.0)
        ev = det.take(tick)
        events.append(ev)
        tick += 12  # back to back: within the gap
    hits = [k for k, e in enumerate(events) if e is not None]
    assert hits and hits[0] == n - 1, (hits, price)
    e = events[hits[0]]
    assert e.reason == "rush" and e.cost >= 250.0 and e.first_tick == 99 and len(e.waves) == n
    # a wave after a long gap starts a new cluster; the income raises the threshold
    tick += 10_000
    det.observe(_Obs(tick, [(tick - 1, "PinkGroup1", "Pink", 1, 1, True)]), income=1e6)
    assert det.take(tick) is None and det.threshold == 1e6 and len(det.cluster) == 1
    # the policy's trigger makes the current cluster an event once
    assert det.take(tick + 6, triggered=True).reason == "trigger"
    assert det.take(tick + 12, triggered=True) is None
    # "any": every decision with a new wave; "off": nothing
    anyd = RushDetector(gd, mode="any")
    anyd.observe(_Obs(50, [(49, "RedGroup1", "Red", 1, 1, True)]))
    assert anyd.take(54).reason == "any" and anyd.take(60) is None
    off = RushDetector(gd, mode="off")
    off.observe(_Obs(50, [(49, "RedGroup1", "Red", 1, 1, True)]))
    assert off.take(54, triggered=True) is None


@pytest.mark.needs_game_data
def test_rearming_during_a_response_keeps_the_trigger_and_skips_fired_reactions(gd):
    from bloonsim.decision.reactions import Reaction, ReactionConfig, ReactionPolicy, ReactionView
    from bloonsim.match.actions import ActivatePower, UpgradeTower

    boost = Reaction("Boost", "power", (ActivatePower("TowerPower_Boost"),), 10.0, power="TowerPower_Boost")
    up = Reaction("buy:up", "buy", (UpgradeTower(7, 0),), 22.0, cost=200.0)
    pol = ReactionPolicy(gd, ME, ReactionConfig(min_rbe=10.0, delay_ticks=0, on_leak=False))
    pol.arm((boost,), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,))) == [boost.actions[0]]  # trigger + fire at once
    # the event think's result arrives during the response: the upgrade goes out at the next decision, the boost
    # (already fired) is not issued again
    pol.arm((boost, up), 112, 10.0)
    assert pol.triggered_at == 100
    assert pol.decide(ReactionView(112, 150)) == [up.actions[0]]
    assert pol.decide(ReactionView(118, 150)) == []
    # a fork copy carries the response (same rule in the forks)
    cp = pol.fork_copy((boost, up), 124, 10.0)
    assert cp.decide(ReactionView(124, 150)) == []
    # outside the response window a re-arming needs a new trigger and may fire everything again
    pol.arm((boost,), 100 + 9 * 60)
    assert pol.triggered_at is None and pol.fired_keys == frozenset()


# ------------------------------------------------------------------------------------------------------------------
# planted rushes on scenario boards
# ------------------------------------------------------------------------------------------------------------------

def _spot(side, tower, k=0):
    from bloonsim.maps_ai.book import load_book, side_spots

    return side_spots(load_book(), "park", side)[tower][k]


def _board(gd, rnd, *, my_cash, opp_cash, opp_lives=150, my_income=300.0, defended=True, opp_board="chip00",
           my_lives=150):
    from bloonsim.match import powers as mp
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    mine = []
    if defended:
        x, y = _spot("left", "Bloonchipper")
        wx, wy = _spot("left", "MonkeyApprentice")
        mine = [TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,))]
    theirs = []
    x, y = _spot("right", "Bloonchipper")
    wx, wy = _spot("right", "MonkeyApprentice")
    if opp_board == "chip":
        theirs = [TowerSpec("Bloonchipper", x, y, ())]
    elif opp_board == "chip00":
        theirs = [TowerSpec("Bloonchipper", x, y, (0, 0))]
    elif opp_board == "chip+wiz":
        theirs = [TowerSpec("Bloonchipper", x, y, (0, 0)), TowerSpec("MonkeyApprentice", wx, wy, (1,))]
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1, core="cpp_full")
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=my_cash, income=my_income, lives=my_lives, towers=tuple(mine)),
                           PlayerSpec(cash=opp_cash, income=300.0, lives=opp_lives, towers=tuple(theirs))),
                  natural_waves="none")
    ms = build_state(sc, gd)
    for t in ms.players[ME].powers:  # our powers ready (a scenario starts them on their initial cooldown)
        t.elapsed = max(float(t.elapsed), float(mp.cooldown_of(ms, gd, ME, t.power)))
    return ms


def _plan(gd, ms, cash, delay_s=6):
    from bloonsim.decision.rushes import lattice_for_state

    plans = lattice_for_state(ms, OPP, gd, cash=cash, max_variants=6, max_pairs=0,
                              spacing_options=f"delay:{delay_s}").plans(64)
    return next(p for p in plans if p.boost == "none" and len(p.composition) == 1 and p.spacing.startswith("delay"))


class _SlowExecutor:
    """In-process forks, each 20 ms slower (wall time only: the decisions must not change)."""

    workers = 0

    def __init__(self):
        from bloonsim.decision.forkpool import InProcessExecutor

        self.inner = InProcessExecutor()
        self.stats = self.inner.stats

    def open(self, forker):
        s = self.inner.open(forker)
        real = s.result

        def slow(job):
            time.sleep(0.02)
            return real(job)

        s.result = slow
        return s

    def close(self):
        pass


_REACT = "default,attack=0,react_default=Boost,react_min_rbe=1,react_gate_frac=0"


@pytest.fixture
def no_power_policy(monkeypatch):
    """The insurance arming (``react_default=Boost``) on the first wave, as before ``dec-powers``: the power gate
    (bounds.json ``power_policy``) would hold Tower Boost until the planted rush's price shows, and these tests time
    the reaction path, not the power policy (``test_power_scarcity`` / ``test_eco_forks`` test that)."""
    import bloonsim.decision.reactions as rx

    monkeypatch.setattr(rx, "power_policy", lambda path=None: {})


def _first_event(p, plan):
    evs = [r for r in p.rush_events if r["first_tick"] >= plan.first_spawn_tick - 2]
    assert evs, (p.rush_events, p.orders[-20:])
    return evs[0]


_COUNTER = "default,react_default=Boost,react_min_rbe=1,react_gate_frac=0,kill_min_cash=100,kill_save_payouts=0"


