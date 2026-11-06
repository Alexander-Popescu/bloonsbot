"""[lottery] The arena's random fourth tower under the fix table (``SearchPlayer._lottery_filter``,
``vulnfinder.lottery_check``; data docs/decision/LOADOUT_META_2026-11-05.md section 2).

E10: every fourth-tower placement came from the scan / threat / kill fixes as the cheapest marginal defence and bought
copies; the four matches with over 40 % of the tower spend in it lost (m4 six Ninjas $10.9k 45 %, m6 five Darts,
m8 Sub 60 %, m9b a Bomb pile $14.5k 43 %), the four at 17-28 % with one upgraded copy won. Rule: one copy, a second
only once the line's main defence stands at its line tier, never a third; its spend under 25 % of the tower spend
while the line is open; its tiers on the type's pro path; a skipped type never a candidate.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.vulnfinder import lottery_box, lottery_check, lottery_tower
from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

LINE = ("BananaFarm", "Bloonchipper", "MonkeyAce")
LINE_FILE = (Path(__file__).resolve().parents[2] / "bloonsim" / "decision" / "plans" / "pro" / "riverside"
             / "BananaFarm+Bloonchipper+MonkeyAce.json")
NINJA_PRICES = ((300.0, 350.0, 850.0, 2750.0), (250.0, 400.0, 1200.0, 5000.0))


def _gd():
    td = SimpleNamespace(base_cost=500.0, upgrade_prices=NINJA_PRICES)
    return SimpleNamespace(rules=SimpleNamespace(price_modifier=1.0), towers={"NinjaMonkey": td})


class _Beh:
    def __init__(self, **over):
        self.p = {"lottery.on": True, "lottery.take": ("NinjaMonkey", "BombTower"),
                  "lottery.skip": ("SniperMonkey", "DartMonkey"), "lottery.copies": 2, "lottery.spend_share": 0.25,
                  "lottery.paths.NinjaMonkey": ([4, 2],), "lottery.paths.BombTower": ([3, 0], [4, 2])}
        self.p.update(over)

    def get(self, key, default=None):
        return self.p.get(key, default)


class _P:
    _lottery = SearchPlayer._lottery
    _lottery_filter = SearchPlayer._lottery_filter
    _lottery_main_done = SearchPlayer._lottery_main_done
    _lottery_line_open = SearchPlayer._lottery_line_open
    _lottery_second_copy = staticmethod(SearchPlayer._lottery_second_copy)

    def __init__(self, fourth="NinjaMonkey", **beh):
        self.info = SimpleNamespace(my_towers=LINE + (fourth,))
        # the line: farm, Chipper 0-0 -> 2-0 (the main defence: most upgrade steps), Ace
        build = (SimpleNamespace(kind="place", tower="BananaFarm", ref="t0"),
                 SimpleNamespace(kind="place", tower="Bloonchipper", ref="t1"),
                 SimpleNamespace(kind="upgrade", ref="t1", path=0),
                 SimpleNamespace(kind="upgrade", ref="t1", path=0),
                 SimpleNamespace(kind="place", tower="MonkeyAce", ref="t2"))
        self.cfg = SimpleNamespace(towers=LINE, build=build,
                                   defence=SimpleNamespace(economy_towers=("BananaFarm",)))
        self.behaviour = _Beh(**beh)
        self._step_done = [False] * len(build)
        self._step_skipped = [False] * len(build)
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.log: list[str] = []
        self.gd = _gd()

    def _gd_(self):
        return self.gd

    def _note(self, s):
        self.log.append(s)


def _tower(tid, typ, p1=0, p2=0, spent=0.0):
    return SimpleNamespace(id=tid, type_name=typ, kind="tower", p1=p1, p2=p2, total_spent=spent)


def _belief(*towers):
    return SimpleNamespace(sides=[SimpleNamespace(towers={t.id: t for t in towers})])


def _obs(tick=1000, rnd=8):
    return SimpleNamespace(tick=tick, round=rnd, player=0)


def _c(label, actions, cost):
    return SimpleNamespace(label=label, actions=tuple(actions), cost=float(cost))


NEW = _c("new:NinjaMon", [PlaceTower("NinjaMonkey", 100.0, 100.0)], 500)
#: a big tower spend so the budget never bites in the copy tests
BIG = [_tower(1, "BananaFarm", 2, 0, spent=9000.0), _tower(2, "Bloonchipper", 0, 0, spent=600.0)]


def test_lottery_tower_is_the_loadout_tower_the_line_leaves_out():
    assert lottery_tower(LINE + ("NinjaMonkey",), LINE, ("BananaFarm",)) == "NinjaMonkey"
    assert lottery_tower(LINE, LINE) == ""  # a harness player: no fourth
    assert lottery_box(([3, 0], [4, 2]), 0, 0) == (3, 0) and lottery_box(([3, 0], [4, 2]), 3, 0) == (4, 2)


def test_one_copy_then_a_second_after_the_main_defence_line_tier_never_a_third():
    p = _P()
    obs = _obs()
    assert [c.label for c in p._lottery_filter(obs, _belief(*BIG), [NEW])] == ["new:NinjaMon"]
    one = _belief(*BIG, _tower(3, "NinjaMonkey", spent=500.0))
    assert p._lottery_filter(obs, one, [NEW]) == []  # the Chipper's 2-0 line steps are open
    assert any("lottery.copies: new:NinjaMon dropped: 1 NinjaMonkey standing" in o for o in p.orders)
    p._step_done[:4] = [True] * 4  # the farm and the Chipper's place + both tiers: the main defence stands
    assert [c.label for c in p._lottery_filter(obs, one, [NEW])] == ["new:NinjaMon"]
    two = _belief(*BIG, _tower(3, "NinjaMonkey", spent=500.0), _tower(4, "NinjaMonkey", spent=500.0))
    assert p._lottery_filter(obs, two, [NEW]) == []  # never a third
    # a sale of a copy frees its slot (sell + rebuy of the same copy count)
    swap = _c("sell:3+new:NinjaMon", [SellTower(3), PlaceTower("NinjaMonkey", 90.0, 90.0)], 150)
    assert [c.label for c in p._lottery_filter(obs, two, [swap])] == ["sell:3+new:NinjaMon"]
    assert any(o.split(" ", 2)[2].startswith("lottery: fourth tower NinjaMonkey: taken by the fixes only")
               for o in p.orders)


def test_first_copy_and_its_tiers_are_exempt_from_the_share_cap():
    """An empty board: the scan's $500 Ninja is 100 % of the tower spend and allowed (the first copy); its tiers
    along 4-2 too (an upgraded single copy is the winning pattern); the budget line names the exemption."""
    p = _P()
    obs = _obs()
    assert [c.label for c in p._lottery_filter(obs, _belief(), [NEW])] == ["new:NinjaMon"]
    assert any("lottery.budget: new:NinjaMon allowed (first copy or its pro-path tiers, exempt)" in o
               for o in p.orders), p.orders
    p2 = _P()
    ninja = _belief(_tower(1, "BananaFarm", spent=1100.0), _tower(3, "NinjaMonkey", 1, 0, spent=800.0))
    up = _c("up:NinjaM#3.0->20", [UpgradeTower(3, 0)], 350)  # 1,150 / 2,250 = 51 %: allowed
    assert [c.label for c in p2._lottery_filter(obs, ninja, [up])] == ["up:NinjaM#3.0->20"]


def test_spend_share_cap_drops_a_second_copy_with_a_line():
    p = _P()
    p._step_done[:4] = [True] * 4  # the main defence at its line tier (a second copy allowed by count); line open
    obs = _obs()
    b = _belief(_tower(1, "BananaFarm", spent=1500.0), _tower(2, "Bloonchipper", 2, 0, spent=800.0),
                _tower(3, "NinjaMonkey", spent=500.0))
    other = _c("up:Bloonc#2.0->30", [UpgradeTower(2, 0)], 300)
    # a second Ninja: 1,000 / 3,300 = 30 % > 25 %
    assert [c.label for c in p._lottery_filter(obs, b, [NEW, other])] == ["up:Bloonc#2.0->30"]
    line = [o for o in p.orders if "lottery.budget" in o]
    assert line and "new:NinjaMon dropped (second copy): NinjaMonkey spend $500 + $500 = 30% of $3300" in line[0], \
        p.orders
    # the line closed (every step done): no budget
    p._step_done = [True] * len(p._step_done)
    assert [c.label for c in p._lottery_filter(obs, b, [NEW])] == ["new:NinjaMon"]


def test_a_skipped_sniper_fourth_is_never_a_candidate():
    p = _P(fourth="SniperMonkey")
    obs = _obs()
    snipe = _c("new:SniperMo", [PlaceTower("SniperMonkey", 100.0, 100.0)], 350)
    keep = _c("up:Bloonc#2.0->10", [UpgradeTower(2, 0)], 300)
    assert [c.label for c in p._lottery_filter(obs, _belief(*BIG), [snipe, keep])] == ["up:Bloonc#2.0->10"]
    assert any("fourth tower SniperMonkey: skipped (lottery.skip: never placed), never a candidate" in o
               for o in p.orders)
    # a type outside lottery.take is skipped the same way
    assert _P(fourth="SuperMonkey", **{"lottery.skip": ()})._lottery(obs).allowed is False


@pytest.mark.needs_game_data
def test_real_player_offers_one_ninja_copy(gd):
    """The pro-behaviour SearchPlayer on riverside (line Farm + Chipper + Ace, the fourth a Ninja; the
    test_farm_first_m16 setup): the fix table offers ``new:NinjaMon`` on an empty board, not with a Ninja standing
    while the Chipper's line tiers are open."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import load_line
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    us = ("BananaFarm", "Bloonchipper", "MonkeyAce", "NinjaMonkey")
    them = ("Bloonchipper", "MonkeyApprentice", "SuperMonkey", "NinjaMonkey")

    def state(towers):
        cfg = MatchConfig(map_name="riverside", loadouts=(Loadout(us), Loadout(them)), seed=1, sandbox=True)
        sc = Scenario(config=cfg, round=8, time_into_round=0.0,
                      players=(PlayerSpec(cash=3000.0, income=250.0, lives=150,
                                          towers=tuple(TowerSpec(t, x, y) for t, x, y in towers)),
                               PlayerSpec(cash=900.0, income=250.0, lives=150)),
                      natural_waves="none", trust_positions=True)
        return build_state(sc, gd)

    def labels(ms):
        p = SearchPlayer(preset("default,behaviour=pro"), gd=gd)
        p.set_line(load_line(LINE_FILE))
        p.reset(match_info(ms, gd, 0))
        p.model = None
        obs = Match.from_state(ms, gd).observe(0)
        assert p._lottery(obs).tower == "NinjaMonkey"
        return [c.label for c in p._defence_candidates(obs, ms, cap=3000.0, limit=64)], p

    # an empty board: the $500 Ninja is 100 % of the tower spend, allowed as the first copy
    got, p = labels(state(()))
    assert "new:NinjaMon" in got, got
    assert any("lottery.budget: new:NinjaMon allowed (first copy" in o for o in p.orders), p.orders
    base = (("BananaFarm", 20.39, 20.62), ("MonkeyAce", 143.76, 102.31))
    got, p = labels(state(base + (("NinjaMonkey", 63.45, 98.69),)))
    assert "new:NinjaMon" not in got, got
    assert any("lottery.copies" in o for o in p.orders), p.orders


def test_ninja_tiers_follow_the_pro_path_4_2():
    gd = _gd()
    at22 = {3: _tower(3, "NinjaMonkey", 2, 2)}
    assert lottery_check([UpgradeTower(3, 0)], at22, gd, "NinjaMonkey", stages=((4, 2),)) == ("", 850.0)
    assert lottery_check([UpgradeTower(3, 1)], at22, gd, "NinjaMonkey", stages=((4, 2),))[0] == "path"  # 2-3
    p = _P()
    obs = _obs()
    b = _belief(*BIG, _tower(3, "NinjaMonkey", 2, 2, spent=1800.0))
    c0 = _c("up:NinjaM#3.0->32", [UpgradeTower(3, 0)], 850)
    c1 = _c("up:NinjaM#3.1->23", [UpgradeTower(3, 1)], 1200)
    assert [c.label for c in p._lottery_filter(obs, b, [c0, c1])] == ["up:NinjaM#3.0->32"]
    # a new-tower chain names the fork's id for its tiers: 0-4 is off the 4-2 path, 4-0 on it
    chain = [PlaceTower("NinjaMonkey", 1.0, 1.0)] + [UpgradeTower(99, 1)] * 3
    assert lottery_check(chain, {}, gd, "NinjaMonkey", copies_max=1, stages=((4, 2),))[0] == "path"
    why, spend = lottery_check([PlaceTower("NinjaMonkey", 1.0, 1.0)] + [UpgradeTower(99, 0)] * 4, {}, gd,
                               "NinjaMonkey", copies_max=1, stages=((4, 2),))
    assert (why, spend) == ("", 500.0 + sum(NINJA_PRICES[0]))
