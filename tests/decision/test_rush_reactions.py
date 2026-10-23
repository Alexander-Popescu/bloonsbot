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


def _play(gd, ms, plan, scfg, *, seconds=10.0, executor=None, event_kills_only=False, early=None):
    """A ``SearchPlayer`` (player 0, every 6 ticks) against a ``PlanSender`` playing ``plan`` (every tick) from the
    scenario state, until ``seconds`` after the plan's first spawn. ``event_kills_only``: the base plan neither builds
    nor ecos (its cash stays for the kill) and the periodic kill timer never fires, so only a rush event's kill think
    can find a kill."""
    from dataclasses import replace

    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(scfg, gd=gd, fork_executor=executor)
    if event_kills_only:
        p.cfg = replace(p.cfg, build=(), eco_reserve=1e9)
    p.bind_match(m, ME)
    if early is not None:  # a live runner's early submission: the reaction leaves before the thinks run

        def submit(acts):
            early.append((m.tick, sum(1 for t in p.thinks if t.tick == m.tick), time.perf_counter()))
            m.submit(ME, list(acts), at_tick=m.tick)

        p.early_submit = submit
    slots = (PlayerSlot(player=p, decision_period_ticks=PERIOD), PlayerSlot(player=PlanSender(plan),
                                                                          decision_period_ticks=1))
    start_players(m, slots)
    if event_kills_only:
        p._next_kill = 1 << 40  # the periodic kill timer never fires: only a rush event's kill think can find it
    t0 = m.state.tick
    end = plan.first_spawn_tick + int(seconds * 60)
    while m.result is None and m.state.tick < end:
        drive(m, slots, 30)
    return p, t0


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


@pytest.mark.needs_game_data
@pytest.mark.parametrize("rnd,cash", [(6, 1200.0), (13, 3000.0)])
def test_planted_rush_reaction_and_think_on_the_event_tick(gd, rnd, cash, no_power_policy):
    ms = _board(gd, rnd, my_cash=600.0, opp_cash=cash)
    plan = _plan(gd, ms, cash)
    p, t0 = _play(gd, ms, plan, preset(_REACT))
    rec = _first_event(p, plan)
    ev = rec["tick"]
    # the event is the first decision after the wave's first spawn (own_field_sends lists it there)
    assert (ev - t0) % PERIOD == 0 and 0 < ev - rec["first_tick"] <= PERIOD, rec
    # the armed reaction goes out on that decision (no think is waited for)
    assert rec["armed"] != "none", rec
    assert rec["reaction_tick"] == ev, rec
    assert any(o.startswith(f"t{ev} ") and "react issue" in o for o in p.orders), p.orders[-20:]
    # the re-check against the wave on the field starts on the same decision, before any timer
    th = [t for t in p.thinks if t.kind == "threat" and t.tick == ev]
    assert th and f"[rush event t{ev}]" in th[0].outcome, [(t.tick, t.outcome) for t in p.thinks]
    v = rec["vuln"][0]
    assert v["tick"] == ev and v["ready"] == ev + p.scfg.rush_latency_ticks and v["field"] is not None
    assert v["applied"] == v["ready"]  # applied at the decision its modelled latency ends on
    assert any(t.get("plan") == "1xfield|seen" or str(t.get("plan", "")).endswith("xfield|seen")
               for t in p.vuln_trace if t.get("rush_event") == ev)


@pytest.mark.needs_game_data
def test_reaction_does_not_wait_for_a_slow_think(gd, no_power_policy):
    ms = _board(gd, 6, my_cash=600.0, opp_cash=1200.0)
    plan = _plan(gd, ms, 1200.0)
    fast, _ = _play(gd, ms, plan, preset(_REACT), seconds=4.0)
    early: list = []
    slow, _ = _play(gd, ms, plan, preset(_REACT), seconds=4.0, executor=_SlowExecutor(), early=early)
    a, b = _first_event(fast, plan), _first_event(slow, plan)
    # simulated time: the same ticks whatever the think's wall time
    assert b["reaction_tick"] == b["tick"] == a["tick"] == a["reaction_tick"]
    assert b["vuln"][0]["wall_ms"] > a["vuln"][0]["wall_ms"] + 20.0 * max(1, b["vuln"][0]["forks"]) * 0.9
    # the decisions do not depend on wall time: the slow executor alone gives the same orders, and so does the live
    # runner's early hook: the forks of the event decision start with the decision's reaction pending in both paths
    # (I2, REVIEW_CORRECTNESS_2026-10-19: the simulator stamps it into the belief state as the runner will)
    slow_plain, _ = _play(gd, ms, plan, preset(_REACT), seconds=4.0, executor=_SlowExecutor())
    assert fast.orders == slow_plain.orders
    assert fast.orders == slow.orders
    assert [{k: v for k, v in x.items() if k != "wall_s"} for x in fast.vuln_trace] == \
        [{k: v for k, v in x.items() if k != "wall_s"} for x in slow.vuln_trace]
    # wall time: with a live runner's hook the reaction leaves before any think of the event decision ran
    at_event = [e for e in early if e[0] == b["tick"]]
    assert at_event and at_event[0][1] == 0, early
    assert b["react_wall_ms"] < b["act_wall_ms"] - 20.0 * b["vuln"][0]["forks"] * 0.9, b


_COUNTER = "default,react_default=Boost,react_min_rbe=1,react_gate_frac=0,kill_min_cash=100,kill_save_payouts=0"


def _counter_run(gd, executor=None, opp_board="chip+wiz", opp_lives=10, seconds=8.0, extra=""):
    ms = _board(gd, 6, my_cash=2500.0, opp_cash=900.0, opp_lives=opp_lives, opp_board=opp_board)
    plan = _plan(gd, ms, 900.0)
    p, _ = _play(gd, ms, plan, preset(_COUNTER + extra), seconds=seconds, executor=executor, event_kills_only=True)
    return p, plan


@pytest.mark.needs_game_data
@pytest.mark.parametrize("cash_bound", ["worst_case", "lenient"])
def test_kill_think_plans_on_the_cash_lowered_by_the_send(gd, cash_bound):
    """The kill think on the event decision plans against the opponent cash after the belief saw the wave. With the
    worst-case bound (the expectation before dec-bound) that is the upper bound, lowered by the wave's price x the
    search margin. I4 (REVIEW_CORRECTNESS_2026-10-19): the kill finder's defender is funded with that upper bound
    under every cash preset (the lenient estimate is the optimistic direction for a kill); the vulnerability
    finder keeps the preset's estimate."""
    # one Bloonchipper: the belief's cash bound for that board stays above zero, so the drop is visible
    p, plan = _counter_run(gd, opp_board="chip", opp_lives=20, seconds=1.0, extra=f",cash_bound={cash_bound}")
    rec = _first_event(p, plan)
    margin = p.scfg.opp_cash_margin
    assert rec.get("kill_think_tick") == rec["tick"], rec  # the kill think ran on the event decision
    assert rec["payouts_between"] == 0 and len(rec["waves"]) == 1, rec
    assert rec["opp_cash_kill"] == pytest.approx(rec["opp_cash_hi_now"], abs=0.01), rec  # I4: the upper bound
    if cash_bound == "lenient":
        # the vulnerability finder's opponent plans use the lenient estimate (<= the bound)
        vt = [t for t in p.vuln_trace if t.get("rush_event") == rec["tick"]]
        assert vt and all(t["opp_cash"] <= rec["opp_cash_hi_now"] + 1e-6 for t in vt), vt[:2]
        return
    # the plans were enumerated against the bound after the belief saw the wave: lower by the wave's price (x the
    # search margin), less the eco the send may already have paid back (at most one payout here)
    assert rec["opp_cash_kill"] == pytest.approx(rec["opp_cash_hi_now"])
    drop = rec["opp_cash_hi_prev"] - rec["opp_cash_kill"]
    assert (1.0 + margin) * 0.9 * rec["cost"] <= drop <= (1.0 + margin) * rec["cost"] + 1e-6, rec


@pytest.mark.needs_game_data
def test_counter_rush_waits_for_the_verdict(gd):
    p, plan = _counter_run(gd)
    # counter-rush: sent on a decision after a held (or survive) field verdict for its event, never before
    sent = [o for o in p.orders if "counter-rush after opponent send" in o]
    assert sent, [o for o in p.orders if "counter" in o or "rush" in o]
    for o in sent:
        tick = int(o.split()[0][1:])
        t_send = int(o.rsplit("tick ", 1)[1].split()[0])
        recs = [r for r in p.rush_events if r["first_tick"] == t_send and r.get("counter_tick") == tick]
        assert recs, (o, p.rush_events)
        held = [v for v in recs[0].get("vuln", []) if v["safe"] and v.get("applied") is not None]
        assert held and min(v["applied"] for v in held) < tick, recs[0]
        assert recs[0]["kill_ready"] <= tick


@pytest.mark.needs_game_data
def test_kill_orders_rechecked_for_affordability(gd):
    """I3 (REVIEW_CORRECTNESS_2026-10-19): the kill think's cash leaves this decision's reaction purchases out (a
    buy reaction issued in the same act is not pending yet), and a verified counter-rush whose funding a purchase
    issued since its think took (the event's fix) is dropped and re-thought, never sent as a trickle."""
    from types import SimpleNamespace

    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.killfinder import GateCheck
    from bloonsim.match.observation import build_observation

    p, plan = _counter_run(gd, seconds=1.0)
    ms = p._match.state
    obs = build_observation(ms, gd, ME, ms.config.visibility[ME], ms.tick)
    seen: list = []
    p._kill_gate_check = lambda o, b, cash: (seen.append(cash), GateCheck(False, "cash"))[1]
    p._cycle = CycleBudget()
    p._kill, p._kill_busy, p._next_kill, p._pending, p._counter = None, False, 0, [], None
    p._react_spend = 200.0
    p._kill_step(obs)
    assert seen and seen[0] == pytest.approx(float(obs.me.cash) - 200.0)

    assert plan.boost_index() is None
    res = SimpleNamespace(tick=obs.tick - 30, best=SimpleNamespace(plan=plan, cost=plan.cost), kill=True,
                          funding={"avail_now": plan.cost + 50.0, "cash": plan.cost + 50.0})

    def counter():
        return {"res": res, "event": SimpleNamespace(first_tick=obs.tick - 60, tick=obs.tick - 30), "rec": None,
                "expires": obs.tick + 600, "verified": True, "verified_at": obs.tick - 6, "mode": "held",
                "lives_left": 100}

    p._spend_log = [(obs.tick - 12, 300.0, "upgrade")]  # a fix bought after the kill think
    p._kill, p._counter = None, counter()
    p._counter_step(obs)
    assert p._kill is None and p._counter is None and "kill dropped" in p.orders[-1], p.orders[-3:]
    p._spend_log = []
    p._counter = counter()
    p._counter_step(obs)
    assert p._kill is not None and p._kill.label == plan.key, p.orders[-3:]


def _no_tolerance(gd, my_lives, defended):
    """No leak tolerance (and no fix buys within reach): the field is never held within the tolerance."""
    ms = _board(gd, 6, my_cash=2500.0, opp_cash=900.0, opp_lives=10, defended=defended, opp_board="chip+wiz",
                my_lives=my_lives)
    plan = _plan(gd, ms, 900.0)
    p, _ = _play(gd, ms, plan, preset(_COUNTER + ",leak_tolerance_lives=0:0,fix_candidates=1,fix_cash_payouts=0"),
                 seconds=6.0, event_kills_only=True)
    return p, plan


@pytest.mark.needs_game_data
def test_counter_rush_over_tolerance_but_surviving(gd):
    """The field loses more than the (zero) tolerance but leaves far more than ``counter_rush_min_lives``: the robust
    kill goes out one decision after the survival verdict applies, with the lives margin in its reason."""
    p, plan = _no_tolerance(gd, 150, True)
    rec = _first_event(p, plan)
    assert rec["vuln"][0]["mode"] == "hold" and not rec["vuln"][0]["safe"], rec  # not held within the tolerance
    sent = [o for o in p.orders if "counter-rush after opponent send" in o]
    assert sent and "defence survives, worst case" in sent[0] and "margin 20" in sent[0], sent
    tick = int(sent[0].split()[0][1:])
    surv = [v for v in rec["vuln"] if v["mode"] == "survive" and v["safe"]]
    assert surv and surv[0]["applied"] < tick and surv[0]["lives_left"] >= 20, rec
    assert not [v for v in rec["vuln"] if v["mode"] == "hold" and v["safe"]]  # it never became "held"
    assert rec["counter_tick"] == tick and rec["counter_mode"] == "survives"
    # I1: the survive forks run the live policy as armed (no catalogue, no candidate sets)
    st = [t for t in p.vuln_trace if t.get("mode") == "survive"]
    assert st and all(t["set"] == "live:" + t["armed"] for t in st), st[:3]


@pytest.mark.needs_game_data
def test_no_counter_rush_while_the_field_would_kill_us(gd):
    """Eight lives left and an undefended field that takes them: no survival verdict, no kill (neither the event's
    nor a periodic think's), the counter-rush is dropped."""
    p, plan = _no_tolerance(gd, 8, False)
    rec = _first_event(p, plan)
    assert rec["vuln"] and not any(v["safe"] for v in rec["vuln"]), rec
    assert any(v["mode"] == "survive" for v in rec["vuln"]), rec
    found = [o for o in p.orders if "counter-rush found" in o]
    assert found and all("waiting for a survive verdict" in o for o in found), found
    assert any("counter-rush dropped" in o for o in p.orders)
    assert not [o for o in p.orders if o.split()[2:3] == ["kill"]], [o for o in p.orders if "kill" in o]


@pytest.mark.needs_game_data
def test_early_defence_rule(gd):
    """DIAG_BR fix 5 (DESIGN.md "Early defence rule"): before ``early_defence_round`` a fix is bought only for a
    failing plan beyond the leak tolerance (dead / broken) that the opponent's cash estimate affords now plus one
    payout; the rush on the field always qualifies; a report whose every failing plan is skipped buys nothing and
    pauses no eco; a held base-plan step is preferred over a cheaper catalogue purchase; from the round on (or with
    the rule off) nothing changes."""
    from dataclasses import replace
    from types import SimpleNamespace

    from bloonsim.decision.player import _Due
    from bloonsim.decision.search import DefenceCandidate, FixReport
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport

    p, plan = _counter_run(gd, seconds=1.0)
    cash, income = p._opp_estimate(0.0)
    assert cash >= 0 and income > 0
    t = int(p._match.state.tick)
    obs = SimpleNamespace(tick=t, round=6, me=SimpleNamespace(lives=150))
    # bought after the next payout (2 payout periods ahead): affordable with the estimate + one payout
    ok = replace(plan, cost=cash + 0.5 * income, purchase_ticks=(t + 1200,), composition=(("RedGroup1", 1),))
    dear = replace(plan, cost=cash + income + 500.0, purchase_ticks=(t,), composition=(("BlueGroup1", 2),))
    late = replace(plan, cost=cash + income + 500.0, purchase_ticks=(t + 6000,), composition=(("GreenGroup1", 3),))
    unres = replace(plan, cost=1.0, purchase_ticks=(t,), composition=(("PinkGroup1", 4),))
    field = replace(plan, cost=cash * 10 + 1000.0, spacing="seen", composition=(("field", 1),))
    held = replace(plan, cost=1.0, purchase_ticks=(t,), composition=(("YellowGroup1", 5),))

    def vuln(pl, verdict):
        return RushVuln(plan=pl, base=ForkOutcome(verdict=verdict, set_key="none", lives_before=150, lives_lost=40),
                        verdict=verdict)

    rep = VulnReport(tick=t, me=ME, tolerance=5, armed=(), plans_total=6,
                     vulns=[vuln(field, "broken"), vuln(ok, "dead"), vuln(dear, "broken"), vuln(late, "broken"),
                            vuln(unres, "unresolved"), vuln(held, "held")])
    early = p._early_defence(obs, rep, cash)
    assert early is not None
    assert [v.plan.key for v in early["rep"].failing] == [field.key, ok.key]
    assert {k for k, _ in early["skipped"]} == {dear.key, late.key, unres.key}, early["skipped"]
    assert any("payout" in why for k, why in early["skipped"] if k == late.key)  # now + one payout at most
    assert [v.plan.key for v in early["rep"].vulns if v.held] == [held.key]
    rep2 = replace(rep, vulns=[vuln(dear, "broken"), vuln(unres, "unresolved")])
    assert p._early_defence(obs, rep2, cash)["rep"] is None
    assert p._early_defence(SimpleNamespace(tick=t, round=15), rep, cash) is None  # from the round on: off
    p.scfg = p.scfg.with_(early_defence_round="0")
    assert p._early_defence(obs, rep, cash) is None  # rule off
    p.scfg = p.scfg.with_(early_defence_round=None)
    # every failing plan skipped: no fix need, no eco pause (danger), even though the report is unsafe
    p._need, p._danger_until, p._due = None, -1, [_Due(t, "vuln", (rep2, None, None, 5, True))]
    p._apply_due(SimpleNamespace(tick=t, round=6, me=SimpleNamespace(lives=150)))
    assert p._need is None and p._danger_until == -1 and p._threat_status == "accept"
    p._due = [_Due(t, "vuln", (rep2, None, None, 5, False))]
    p._apply_due(SimpleNamespace(tick=t, round=6, me=SimpleNamespace(lives=150)))
    assert p._danger_until > t and p._threat_status == "unsafe"  # the old rule: no fix, eco paused
    # the preference for a held base-plan step
    c_plan = DefenceCandidate(actions=(), cost=400.0, label="plan:3", kind="plan", steps=(3,))
    c_up = DefenceCandidate(actions=(), cost=150.0, label="up:Bloonc#1.0->10")
    fix = FixReport(choice=c_up, held_all=True, lives_lost=0, baseline_lost=40,
                    table=[("plan:3", 400.0, True, 0), ("up:Bloonc#1.0->10", 150.0, True, 0)])
    f2, switched = p._prefer_plan_step(fix, [c_plan, c_up])
    assert switched and f2.choice is c_plan and f2.held_all
    f3, switched = p._prefer_plan_step(replace(fix, table=[("plan:3", 400.0, False, 9), fix.table[1]]),
                                       [c_plan, c_up])
    assert not switched and f3.choice is c_up  # the plan step did not hold: the catalogue purchase stays


def _race_run(gd, extra=""):
    """Both sides die (DIAG_BR fix 6): 150 undefended lives against 15 x BlackSpaced1 sent 10 s apart (and the
    opponent's remaining lattice), the opponent at 2 lives; the survive re-check fails (every judged plan takes us
    under 20 lives) while the event's kill lands before the earliest death of ours.

    fix_lead_ticks=600 buys the threat fix at the first think (t510) instead of at the latest safe moment: the
    belief's estimate of the opponent's first purchase is later than the planted plan's first send, so the held fix
    would come too late for this board (D 1870 < K 1931). Before the 2026-10-22 latency change the first kill
    (10 x Black, t702) was race-lost (1734 vs 1787) and the re-found kill sent (1931 vs 2009); with
    ``rush_latency_ticks`` 60 the event's kill lands at t738, after the fix, and wins the race outright (K 1830 <
    D 1936 - 60, D a lower bound from the failing plans' break ticks: no re-fork)."""
    ms = _board(gd, 6, my_cash=2500.0, opp_cash=900.0, opp_lives=2, defended=False, opp_board="chip+wiz",
                my_lives=150)
    plan = _plan(gd, ms, 900.0, delay_s=10)
    p, _ = _play(gd, ms, plan, preset(_COUNTER + ",leak_tolerance_lives=0:0,fix_candidates=1,fix_cash_payouts=0"
                                      + ",fix_lead_ticks=600" + extra), seconds=6.0, event_kills_only=True)
    return p, plan


@pytest.mark.needs_game_data
def test_counter_rush_race_sends_when_the_kill_lands_first(gd):
    """No survive verdict, but the kill's fork kills the opponent at K < D - 60 (D: our earliest death in the
    survive forks, re-forked to it without tolerance): the kill goes out, logged with both ticks; a race with
    K >= D - margin is logged as lost and nothing is sent."""
    import re

    p, plan = _race_run(gd)
    rec = _first_event(p, plan)
    assert not any(v["safe"] for v in rec["vuln"]), rec  # never held, never survives
    sent = [o for o in p.orders if "counter-rush after opponent send" in o]
    assert sent and "counter-rush race: they die at" in sent[0], [o for o in p.orders if "counter" in o]
    m = re.search(r"they die at (\d+), we die at (\d+)", sent[0])
    assert m and int(m.group(1)) < int(m.group(2)) - 60, sent[0]
    assert rec["counter_mode"] == "race" and rec["counter_race"]["K"] == int(m.group(1)), rec
    assert p.spend_stats["race_sent"] == 1 and p.spend_stats["race_checks"] == 1, p.spend_stats
    assert p.spend_stats["race_won"] == 1 and p.spend_stats["race_lost"] == 0, p.spend_stats
    assert not rec["counter_race"]["exact"]  # D from the break ticks: the lost path is the check below
    # the same board with a margin no kill clears: K > D - margin, nothing sent
    q, _ = _race_run(gd, ",counter_rush_race_margin_ticks=100000")
    assert not [o for o in q.orders if o.split()[2:3] == ["kill"]], [o for o in q.orders if "kill" in o]
    assert any("counter-rush race lost" in o for o in q.orders) and q.spend_stats["race_won"] == 0
    # the rule off: the old no-send rule
    r, _ = _race_run(gd, ",counter_rush_race=0")
    assert not [o for o in r.orders if o.split()[2:3] == ["kill"]] and r.spend_stats["race_checks"] == 0


@pytest.mark.needs_game_data
def test_rush_events_identical_on_0_and_2_workers(gd):
    from bloonsim.decision.forkpool import ForkPool

    def strip(recs):
        out = []
        for r in recs:
            r = {k: v for k, v in r.items() if not k.endswith("_ms")}
            r["vuln"] = [{k: v for k, v in x.items() if not k.endswith("_ms")} for x in r.get("vuln", [])]
            out.append(r)
        return out

    a, _ = _counter_run(gd)
    pool = ForkPool(gd, 2)
    try:
        b, _ = _counter_run(gd, executor=pool)
    finally:
        pool.close()
    assert a.orders == b.orders
    assert strip(a.rush_events) == strip(b.rush_events)
    assert [(t.kind, t.tick, t.forks, t.ticks, t.outcome) for t in a.thinks] == \
        [(t.kind, t.tick, t.forks, t.ticks, t.outcome) for t in b.thinks]
    assert a.kill_trace == b.kill_trace
    assert [{k: v for k, v in x.items() if k != "wall_s"} for x in a.vuln_trace] == \
        [{k: v for k, v in x.items() if k != "wall_s"} for x in b.vuln_trace]
