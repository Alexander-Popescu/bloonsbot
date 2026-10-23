"""Refused native specs (branch ``dec-native-guard``; docs/simulator/NATIVE_GAPS_2026-10-22.md §5 / §6a, DESIGN.md
"Refused native specs").

The fork pool runs only the C++ engine, which refused two tower families: Heli Pilot x/4 (its Support Chinook
aircraft, native since ``sim-heli-chinook``) and Cobra 2/x, x/2 (native since ``sim-cobra``). No loadout tier is refused
any more, so these tests refuse the Heli x/4 synthetically (``tests/fast/helpers.refuse_tiers``: its tower spec raises
``SpecUnsupported`` in ``static.ensure_spec``), the shape the guards keep for the next unported tier. Three
Python-only guards keep a think from dying on a refused tier:

1. our own upgrade candidates never step into a refused tier (``bridge.upgrade_native``: the reaction catalogue's
   ``buy:`` / ``sell_buy`` steps, ``counters.fix_candidates``, the player's defence candidates);
2. a think whose belief holds a refused tower is ``unsupported`` before any fork: no fork, no budget, the previous
   verdict kept, one log line per distinct reason;
3. a ``ForkPoolError`` of kind ``native`` from a refused spec / UpgradeTower inside a fork is a soft think error in
   ``SearchPlayer._collect`` (the act goes on); every other pool error stays hard.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from bloonsim import fast

pytestmark = [pytest.mark.needs_game_data,
              pytest.mark.skipif(not fast.available(), reason="needs the full-tick extension (tools/build_core.py)")]

ME = 0
LOADOUT = ("HeliPilot", "DartMonkey", "BananaFarm")
HELI_04 = (1, 1, 1, 1)  # purchase order: four path-2 tiers (0/4, the Support Chinook)


@pytest.fixture(autouse=True)
def refused_heli_x4(monkeypatch):
    """[sim-heli-chinook] Heli x/4 refused synthetically for each test (the ``upgrade_native`` memo emptied, so no
    verdict of another test leaks in or out)."""
    import weakref

    from bloonsim.fast import bridge
    from tests.fast.helpers import refuse_tiers

    monkeypatch.setattr(bridge, "_UPGRADE_NATIVE", weakref.WeakKeyDictionary())
    return refuse_tiers(monkeypatch, "HeliPilot", min_tier=4)


def _spots(gd, map_side: str, types, n: int):
    """``n`` valid, distinct spots for each type of ``types`` on ``park`` / ``map_side`` (the scripted spot planner)."""
    import numpy as np

    from bloonsim.players.scripted import FieldGeometry, SpotPlanner

    sp = SpotPlanner(FieldGeometry.from_game_data(gd, "park", map_side, tuple(types)), 8.0)
    out = []
    used: list[tuple[float, float]] = []
    for typ in types:
        valid = sp.valid(typ)
        got = []
        for i in np.argsort(-sp.score("farm", 0.0), kind="stable"):
            if not valid[i]:
                continue
            x, y = float(sp.cand[i, 0]), float(sp.cand[i, 1])
            if any((x - a) ** 2 + (y - b) ** 2 < 40.0 ** 2 for a, b in used):
                continue
            got.append((x, y))
            used.append((x, y))
            if len(got) >= n:
                break
        out.append(got)
    return out


def _board(gd, mine=(), theirs=(), *, cash=(8000.0, 2000.0), rnd=12):
    """A planted park board: ``mine`` / ``theirs`` = (type, upgrade_seq) per tower, placed on valid spots."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(LOADOUT), Loadout(LOADOUT)), seed=1)
    ms0 = new_state(cfg, gd)
    specs = []
    for i, towers in enumerate((mine, theirs)):
        spots = _spots(gd, ms0.sides[i].map_side, [t for t, _ in towers], 1) if towers else []
        specs.append(tuple(TowerSpec(t, *spots[k][0], upgrade_seq=tuple(seq)) for k, (t, seq) in enumerate(towers)))
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0, natural_waves="none", trust_positions=True,
                  players=(PlayerSpec(cash=cash[0], income=400.0, lives=150, towers=specs[0]),
                           PlayerSpec(cash=cash[1], income=400.0, lives=150, towers=specs[1])))
    return build_state(sc, gd)


def _ids(ms, side, type_name):
    return sorted(t.id for t in ms.sides[side].towers.values() if t.kind == "tower" and t.type_name == type_name)


def _upgrades(actions, tid):
    from bloonsim.match.actions import UpgradeTower

    return [int(a.path) for a in actions if isinstance(a, UpgradeTower) and int(a.tower_id) == tid]


# ------------------------------------------------------------------------------------------------------------------
# 1. the candidate filter
# ------------------------------------------------------------------------------------------------------------------

def test_upgrade_native_matches_the_refused_tiers(gd):
    """``bridge.upgrade_native``: False exactly into the refused tiers (Heli x/3 -> x/4, refused synthetically here;
    [sim-cobra] every Cobra tier is native), True for a native tier and for an illegal upgrade (rejected natively, not
    refused)."""
    from bloonsim.fast.bridge import upgrade_native

    assert upgrade_native(gd, "HeliPilot", (1, 1, 1), 1) is False  # 0/3 -> 0/4
    assert upgrade_native(gd, "HeliPilot", (0, 1, 1, 1), 1) is False  # 1/3 -> 1/4
    assert upgrade_native(gd, "HeliPilot", (1, 1), 1) is True  # 0/2 -> 0/3
    assert upgrade_native(gd, "HeliPilot", (1, 1, 1), 0) is True  # 0/3 -> 1/3
    assert upgrade_native(gd, "CobraMonkey", (0,), 0) is True  # 1/0 -> 2/0 ([sim-cobra] BloonAdjustment native)
    assert upgrade_native(gd, "CobraMonkey", (0, 0, 0), 0) is True  # 3/0 -> 4/0 (BoostReducer BloonRound)
    assert upgrade_native(gd, "CobraMonkey", (0,), 1) is True  # 1/0 -> 1/1
    assert upgrade_native(gd, "DartMonkey", (0, 0, 0), 0) is True
    assert upgrade_native(gd, "DartMonkey", (0, 0, 1, 1), 1) is True  # 2/2 -> 2/3: illegal, not refused


def test_reaction_catalogue_offers_no_refused_upgrade(gd):
    """Our Heli 0/3 with the cash for 0/4: neither the ``buy:`` reaction of a 0/4 candidate nor ``sell_buy``'s
    cheapest-first loop steps into 0/4; the native tiers (the Heli's 1/3, the second Heli's 0/3, the Dart's) stay."""
    from bloonsim.decision.reactions import ReactionConfig, reaction_catalogue, sell_buy_actions
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import UpgradeTower

    ms = _board(gd, mine=(("HeliPilot", (1, 1, 1)), ("HeliPilot", (1, 1)), ("DartMonkey", ()),
                          ("BananaFarm", (0, 0))), cash=(30000.0, 2000.0))
    h3, h2 = _ids(ms, ME, "HeliPilot")
    dart = _ids(ms, ME, "DartMonkey")[0]
    cands = [DefenceCandidate(actions=(UpgradeTower(h3, 1),), cost=7500.0, label="up:heli3.1", kind="extra"),
             DefenceCandidate(actions=(UpgradeTower(h3, 0),), cost=500.0, label="up:heli3.0", kind="extra"),
             DefenceCandidate(actions=(UpgradeTower(h2, 1), UpgradeTower(h2, 1)), cost=9000.0, label="up2:heli2.1",
                              kind="extra"),
             DefenceCandidate(actions=(UpgradeTower(h2, 1),), cost=1500.0, label="up:heli2.1", kind="extra")]
    cat = reaction_catalogue(ms, gd, ME, ReactionConfig(), candidates=cands)
    keys = {r.key for r in cat}
    assert "buy:up:heli3.1" not in keys and "buy:up2:heli2.1" not in keys, keys
    assert {"buy:up:heli3.0", "buy:up:heli2.1"} <= keys, keys
    sells, ups = sell_buy_actions(ms, gd, ME)
    assert sells and ups
    assert 1 not in _upgrades(ups, h3), ups  # never 0/3 -> 0/4
    assert _upgrades(ups, h2).count(1) <= 1, ups  # 0/2 -> 0/3 at most, never on to 0/4
    assert _upgrades(ups, dart) and _upgrades(ups, h3), ups  # the native tiers are still bought
    sb = next(r for r in cat if r.key == "sell_buy")
    assert 1 not in _upgrades(sb.actions, h3)


def test_fix_candidates_offer_no_refused_upgrade(gd):
    """``counters.fix_candidates`` on our Heli 0/3 and Heli 0/2: no ``up`` / ``up2`` into 0/4; 0/2 -> 0/3 and the
    path-1 tiers stay; ``resolve_fix`` of a label into 0/4 is None."""
    from bloonsim.decision import counters as C

    ms = _board(gd, mine=(("HeliPilot", (1, 1, 1)), ("HeliPilot", (1, 1)), ("DartMonkey", ()),
                          ("BananaFarm", (0, 0))), cash=(30000.0, 2000.0))
    labels = {c.label for c in C.fix_candidates(ms, ME, gd, max_n=100)}
    assert "up:HeliPilot:03.1" not in labels and "up2:HeliPilot:02.1" not in labels, labels
    assert {"up:HeliPilot:03.0", "up:HeliPilot:02.1", "up2:HeliPilot:03.0", "up:DartMonkey:00.0"} <= labels, labels
    assert C.resolve_fix("up:HeliPilot:03.1", ms, ME, gd) is None
    assert C.resolve_fix("up:HeliPilot:02.1", ms, ME, gd) is not None


def test_player_defence_candidates_offer_no_refused_upgrade(gd):
    """The player's ``_defence_candidates`` step 2 (one upgrade of a defence tower): no Heli 0/3 -> 0/4."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation

    ms = _board(gd, mine=(("HeliPilot", (1, 1, 1)), ("DartMonkey", ()), ("BananaFarm", (0, 0))),
                cash=(9000.0, 2000.0))
    h3 = _ids(ms, ME, "HeliPilot")[0]
    p = SearchPlayer(replace(preset("default"), fix_candidates=50), gd=gd)
    p.reset(match_info(ms, gd, ME))
    obs = build_observation(ms, gd, ME, ms.config.visibility[ME], ms.tick)
    labels = [c.label for c in p._defence_candidates(obs, ms)]
    assert not any(lb.startswith(f"up:HeliPi#{h3}.1") for lb in labels), labels
    assert any(lb.startswith(f"up:HeliPi#{h3}.0") for lb in labels), labels


# ------------------------------------------------------------------------------------------------------------------
# 2. the think-level unsupported outcome
# ------------------------------------------------------------------------------------------------------------------

def _bound_player(gd, ms):
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import CycleBudget, executor_for
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(clone_state(ms), gd)
    p = SearchPlayer(preset("default"), gd=gd, fork_executor=executor_for(0, gd))
    p.bind_match(m, ME)
    p.reset(match_info(m.state, gd, ME))
    obs = build_observation(m.state, gd, ME, m.state.config.visibility[ME], m.state.tick)
    p.model.update(obs)
    if p.reactions is not None:
        p.reactions.observe(obs)
    p._cycle = CycleBudget()
    return p, obs


def _unsupported_lines(p):
    return [o for o in p.orders if "think unsupported" in o]


def test_think_on_a_refused_board_is_unsupported(gd):
    """An opponent Heli 0/4 on the board: the threat and kill thinks are ``unsupported`` before any fork (no query
    beyond the belief, no fork, no budget, no ``_Due``), the previous verdict is kept, one log line per distinct
    reason; the same board with a Heli 0/3 is native (the check does not fire)."""
    ms = _board(gd, mine=(("DartMonkey", (0, 0)), ("BananaFarm", (0, 0))),
                theirs=(("HeliPilot", HELI_04), ("DartMonkey", ())))
    p, obs = _bound_player(gd, ms)
    why = p._native_refusal(p._belief())
    assert why is not None and why.kind == "spec" and "HeliPilot" in why.detail, why
    p._threat_safe, p._threat_status = True, "safe"  # the previous verdict
    assert p._vuln_think(obs) is False
    assert p._vuln_think(obs) is False
    p._kill_step(obs)
    assert p.think_unsupported == {"threat": 2, "kill": 1}
    assert not p.thinks and not p._due and not p._cycle.spent, (p.thinks, p._due, p._cycle.spent)
    assert not [q for q in p.queries if q["kind"] in ("THREAT", "KILL", "LATTICE", "CASH_PROJECTION")], p.queries
    assert p._threat_safe is True and p._threat_status == "safe" and not p._threat_busy and not p._kill_busy
    assert p._next_kill > obs.tick
    lines = _unsupported_lines(p)
    assert len(lines) == 1 and "spec: HeliPilot" in lines[0], p.orders
    rep = p.report()["thinks"]["unsupported"]
    assert rep["n"] == 3 and rep["by_kind"] == {"kill": 1, "threat": 2} and rep["soft_errors"] == 0
    # the native control: a Heli 0/3 on their board
    ok = _board(gd, mine=(("DartMonkey", (0, 0)), ("BananaFarm", (0, 0))),
                theirs=(("HeliPilot", (1, 1, 1)), ("DartMonkey", ())))
    q, _ = _bound_player(gd, ok)
    assert q._native_refusal(q._belief()) is None


def test_pending_refused_upgrade_is_unsupported(gd):
    """Our own pending UpgradeTower 0/3 -> 0/4 in the belief (the fork's first due action would be refused): an
    ``action`` reason before any fork."""
    from bloonsim.match.actions import UpgradeTower

    ms = _board(gd, mine=(("HeliPilot", (1, 1, 1)), ("BananaFarm", (0, 0))), theirs=(("DartMonkey", ()),))
    p, obs = _bound_player(gd, ms)
    h3 = _ids(ms, ME, "HeliPilot")[0]
    assert p._native_refusal(p._belief()) is None
    p._react_now = ((int(obs.tick) + 1, UpgradeTower(h3, 1)),)  # this decision's reaction, stamped in the belief
    belief = p._belief()
    assert any(isinstance(sa.action, UpgradeTower) for sa in belief.pending_actions)
    why = p._native_refusal(belief)
    assert why is not None and why.kind == "action" and "UpgradeTower HeliPilot" in why.detail, why


# ------------------------------------------------------------------------------------------------------------------
# 3. the soft think error
# ------------------------------------------------------------------------------------------------------------------

def _deferred_player(gd):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.thinks import InlineRunner

    p = SearchPlayer(replace(preset("default"), think_mode="deferred"), gd=gd)
    p.think_runner = InlineRunner(deferred=True)
    return p


def _fail_think(p, kind, tick, exc):
    from bloonsim.decision.thinks import ticket

    tk = ticket(kind, tick, tick + 30)

    def boom(_stop):
        raise exc

    def finish(*_a):  # never reached: the run failed
        raise AssertionError("finish of a failed think")

    p._think_pending[tk.query_id] = (tk, None, finish)
    p.think_runner.submit(tk, boom)
    return tk


SPEC_MSG = ("NativeRequired: native C++ engine required at tick 3821, but spec: HeliPilot(1, 1, 1, 1) aircraft: "
            "task:ChangeSubtaskEnabled (tower 1566)")
ACTION_MSG = ("NativeRequired: native C++ engine required at tick 3515, but action: UpgradeTower (the upgraded spec "
              "does not compile or its lifecycle is not native)")


def test_soft_native_error_classifier():
    from bloonsim.decision.forkpool import ForkPoolError
    from bloonsim.decision.thinks import soft_native_error

    assert soft_native_error(ForkPoolError("native", SPEC_MSG)).startswith("spec: HeliPilot")
    assert soft_native_error(ForkPoolError("native", ACTION_MSG)).startswith("action: UpgradeTower")
    assert soft_native_error(ForkPoolError("native", "NativeRequired: native C++ engine required at tick 9, but "
                                                     "tower_state: tower store")) is None
    assert soft_native_error(ForkPoolError("crash", "spec: x")) is None
    assert soft_native_error(RuntimeError("spec: x")) is None


def test_collect_drops_a_refused_spec_error_and_keeps_others_hard(gd):
    """``_collect``: a ``native`` ForkPoolError of a refused spec / UpgradeTower is dropped (counted, one log line, the
    busy flag reset, the act alive); a ``crash`` or a ``tower_state`` native error still raises."""
    from bloonsim.decision.forkpool import ForkPoolError

    p = _deferred_player(gd)
    obs = SimpleNamespace(tick=200, round=5)
    p._threat_busy = p._kill_busy = True
    _fail_think(p, "threat", 100, ForkPoolError("native", SPEC_MSG))
    _fail_think(p, "kill", 110, ForkPoolError("native", ACTION_MSG))
    _fail_think(p, "threat", 120, ForkPoolError("native", SPEC_MSG.replace("1566", "1658")))
    p._collect(obs)  # no raise
    assert p.think_soft_errors == {"threat": 2, "kill": 1}
    assert not p._threat_busy and not p._kill_busy and not p._think_pending
    soft = [o for o in p.orders if "soft error" in o]
    assert len(soft) == 2, p.orders  # one per distinct reason (tower ids left out)
    assert len(p.act_finished) == 3
    assert p.report()["thinks"]["unsupported"]["soft_errors"] == 3
    for exc in (ForkPoolError("crash", "worker died"),
                ForkPoolError("native", "NativeRequired: native C++ engine required at tick 9, but tower_state: "
                                        "tower store")):
        q = _deferred_player(gd)
        _fail_think(q, "threat", 100, exc)
        with pytest.raises(ForkPoolError):
            q._collect(obs)
