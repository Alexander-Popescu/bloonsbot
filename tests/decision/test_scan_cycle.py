"""[scan.cycle] owner 2026-11-05: "have that as a defence option, quickly selling and rebuying the tower to refresh
ability. mainly for big things like ace bomb. make sure there are slight position changes and timing randomness on
each sell / rebuy." A planted Ace 0-4 whose Ground Zero (aircraft slot 5) is on cooldown: the scan's cycle row sells
it, places it again at least ``min_shift`` away, tiers it to 0-4 and fires slot 5; a loadout without an ability tower
has no row; the live plan of two cycles draws different spots and different gaps."""

from __future__ import annotations

import math
import random

from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower, UseAbility
from bloonsim.match.match import Match

ME = 0


def _fired(gd, towers, loadout):  # noqa: ANN001, ANN202
    from tests.fast.zoos import Zoo, zoo_state

    m = Match.from_state(zoo_state(gd, Zoo(towers, 0, 25, "park", loadout=loadout, lives=1000, cash=60000.0)), gd)
    for t in list(m.state.sides[ME].towers.values()):
        if t.type_name == "MonkeyAce" and t.kind == "tower":
            m.submit(ME, [UseAbility(int(t.id), 5)])
    m.step(1)
    return m.state


def test_ace_cycle_row(gd) -> None:  # noqa: ANN001
    from bloonsim.decision.vulnfinder import cycle_ability, cycle_candidates

    assert cycle_ability(gd, "MonkeyAce") == (1, 4, 5)
    assert cycle_ability(gd, "MonkeyBuccaneer") == (1, 4, 3)
    assert cycle_ability(gd, "DartMonkey") is None
    ms = _fired(gd, ("MonkeyAce@0/4", "DartMonkey"), ("MonkeyAce", "DartMonkey"))
    ace = next(t for t in ms.sides[ME].towers.values() if t.type_name == "MonkeyAce" and t.kind == "tower")
    rows = cycle_candidates(ms, ME, gd, cap=60000.0, rng=random.Random(3), min_shift=12.0, max_shift=40.0)
    assert rows and rows[0].label.startswith("cycle:Ace#")
    acts = rows[0].actions
    assert acts[0] == SellTower(int(ace.id))
    assert isinstance(acts[1], PlaceTower)
    assert math.hypot(acts[1].x - ace.x, acts[1].y - ace.y) >= 12.0 - 1e-6
    ups = [a for a in acts if isinstance(a, UpgradeTower)]
    assert len(ups) == 4 and all(a.path == 1 for a in ups)
    assert isinstance(acts[-1], UseAbility) and acts[-1].slot == 5
    # the fork runs it: the rebuilt Ace's Ground Zero fires
    m = Match.from_state(ms, gd)
    n0 = len(m.state.action_results)
    m.submit(ME, list(acts))
    m.step(2)
    assert all(r.accepted for r in m.state.action_results[n0:]), [(r.accepted, r.reason) for r in
                                                                   m.state.action_results[n0:]]


def test_no_ability_tower_no_cycle(gd) -> None:  # noqa: ANN001
    from bloonsim.decision.vulnfinder import cycle_candidates

    ms = _fired(gd, ("DartMonkey",), ("DartMonkey", "TackTower"))
    assert cycle_candidates(ms, ME, gd, cap=60000.0, loadout=("DartMonkey", "TackTower")) == []


def test_live_cycle_pacing_differs() -> None:
    from bloonsim.screen.actuator import HumanGaps

    h = HumanGaps.load(rng=random.Random(11))
    acts = (SellTower(7), PlaceTower("MonkeyAce", 300.0, 200.0), UpgradeTower(9, 1), UseAbility(9, 5))
    a1, g1 = h.cycle_plan(acts, sold_xy=(300.0, 200.0), min_shift=12.0, max_shift=40.0)
    a2, g2 = h.cycle_plan(acts, sold_xy=(300.0, 200.0), min_shift=12.0, max_shift=40.0)
    p1, p2 = a1[1], a2[1]
    for p in (p1, p2):
        assert 12.0 - 1e-6 <= math.hypot(p.x - 300.0, p.y - 200.0) <= 40.0 + 1e-6
    assert (p1.x, p1.y) != (p2.x, p2.y)
    assert len(g1) == len(acts) and g1 != g2 and all(g > 0 for g in g1)
