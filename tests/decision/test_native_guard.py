"""Refused native specs (docs/simulator/NATIVE_GAPS_2026-10-22.md §5 / §6a).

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
    from bloonsim.opponent import counters as C

    ms = _board(gd, mine=(("HeliPilot", (1, 1, 1)), ("HeliPilot", (1, 1)), ("DartMonkey", ()),
                          ("BananaFarm", (0, 0))), cash=(30000.0, 2000.0))
    labels = {c.label for c in C.fix_candidates(ms, ME, gd, max_n=100)}
    assert "up:HeliPilot:03.1" not in labels and "up2:HeliPilot:02.1" not in labels, labels
    assert {"up:HeliPilot:03.0", "up:HeliPilot:02.1", "up2:HeliPilot:03.0", "up:DartMonkey:00.0"} <= labels, labels
    assert C.resolve_fix("up:HeliPilot:03.1", ms, ME, gd) is None
    assert C.resolve_fix("up:HeliPilot:02.1", ms, ME, gd) is not None


# ------------------------------------------------------------------------------------------------------------------
# 2. the think-level unsupported outcome
# ------------------------------------------------------------------------------------------------------------------


def _unsupported_lines(p):
    return [o for o in p.orders if "think unsupported" in o]


# ------------------------------------------------------------------------------------------------------------------
# 3. the soft think error
# ------------------------------------------------------------------------------------------------------------------


SPEC_MSG = ("NativeRequired: native C++ engine required at tick 3821, but spec: HeliPilot(1, 1, 1, 1) aircraft: "
            "task:ChangeSubtaskEnabled (tower 1566)")
ACTION_MSG = ("NativeRequired: native C++ engine required at tick 3515, but action: UpgradeTower (the upgraded spec "
              "does not compile or its lifecycle is not native)")


