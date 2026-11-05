"""[eco-first] E10 match 9b: the scan's early leak tolerance, the react-reserve threat fix (pro.json knobs)."""

from types import SimpleNamespace

from bloonsim.decision.behaviour import load_behaviour
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.threats import ThreatInputs, human_react_ticks, react_window
from tests.decision._live_positions import position, requires


class _B(dict):
    def get(self, k, d=None):  # noqa: D401 - behaviour stub
        return dict.get(self, k, d)


def _stub(**params):
    p = SimpleNamespace(behaviour=_B(params), threat_reserve=None, spend_stats={}, orders=[])
    p._scan_param = lambda k, d: SearchPlayer._scan_param(p, k, d)
    return p


def test_pro_behaviour_loads_the_knobs():
    b = load_behaviour("pro")
    assert b.get("scan.max_loss_by_round")
    assert b.get("threat.react_reserve") is True


def test_round1_forecast_of_16_is_tolerated():
    p = _stub(**{"scan.max_loss": 10, "scan.max_loss_by_round": "1:20,5:15,9:10"})
    ml = SearchPlayer._scan_max_loss(p, 1)
    assert ml == 20 and not (16 > ml)  # FieldScan.failing: lost > max_loss -> a 16-life forecast buys nothing
    assert SearchPlayer._scan_max_loss(p, 6) == 15
    assert SearchPlayer._scan_max_loss(p, 30) == 10
    assert SearchPlayer._scan_max_loss(_stub(**{"scan.max_loss": 10}), 1) == 10  # other behaviours unchanged


def _vuln(first_spawn, leak):
    return SimpleNamespace(plan=SimpleNamespace(first_spawn_tick=first_spawn),
                           base=SimpleNamespace(leak_tick=leak, offset=0))


def test_react_window_uses_human_reaction_time():
    rt = human_react_ticks(0.5, 3.5, 0.7, 3)
    assert rt == 366
    inp = ThreatInputs(round_=3, now=0, opp_cash=900.0, opp_income=300.0, react_ticks=rt)
    w, travel = react_window(_vuln(100, 100 + 600), inp)
    assert travel == 600 and w == 600 - 366 and w >= 0  # in time: react
    w2, _ = react_window(_vuln(100, 100 + 300), inp)
    assert w2 < 0  # cannot land in time: pre-empt


@requires("m6:t17834")
def test_path_chains_reach_tier4_when_the_budget_pays():
    from bloonsim.decision import vulnfinder as V

    pos = position("m6:t17834")
    st, me, gd = pos.state, pos.player, pos.gd
    tiers = lambda c: V._max_tier(st, me, c)  # noqa: E731
    three = V.path_chains(st, me, gd, cap=1e6, exclude=("BananaFarm",), max_steps=3)
    four = V.path_chains(st, me, gd, cap=1e6, exclude=("BananaFarm",), max_steps=4)
    assert any(tiers(c) >= 4 for c in four)
    assert len(four) >= len(three)


def _tw(tid, name, p1, p2):
    return SimpleNamespace(id=tid, type_name=name, p1=p1, p2=p2, kind="tower")


class _K:
    prices = {"DartMonkey": [[100, 200, 300, 1000], [100, 200, 300, 1200]], "BananaFarm": [[300, 300, 300, 3000],
                                                                                            [300, 300, 300, 3000]]}

    def place_cost(self, t):
        return {"DartMonkey": 200, "BananaFarm": 1000}[t]

    def upgrade_cost(self, t, path, tier):
        pr = self.prices[t][path]
        return pr[tier] if tier < len(pr) else None


def test_tier4_continuation_targets_the_main_defence_tower():
    from bloonsim.decision.lines import tier4_target

    towers = [_tw(1, "BananaFarm", 2, 0), _tw(2, "DartMonkey", 0, 3), _tw(3, "DartMonkey", 0, 0)]
    assert tier4_target(towers, _K(), ("BananaFarm",)) == (2, 1, 1200.0, 1200.0)  # 0-3 -> 0-4 next
    assert tier4_target([_tw(3, "DartMonkey", 0, 1)], _K(), ()) == (3, 1, 200.0, 1200.0)
    assert tier4_target([_tw(2, "DartMonkey", 2, 4)], _K(), ()) is None  # path 1 done, path 0 past 2 not legal


def test_scan_prefers_the_lines_next_non_eco_place_step():
    p = _stub(**{"scan.prefer_line": True})
    p.cfg = SimpleNamespace(build=[SimpleNamespace(kind="place", tower="BananaFarm"),
                                   SimpleNamespace(kind="place", tower="Bloonchipper")])
    p._next_step = lambda obs: 0
    assert SearchPlayer._scan_prefer(p, SimpleNamespace()) == "Bloonchipper"
    assert SearchPlayer._scan_prefer(_stub(), SimpleNamespace()) is None


def test_react_reserve_survives_a_later_threat_think():
    p = _stub(**{"threat.react_reserve": True})
    obs = SimpleNamespace(tick=1200, round=3)
    cand = SimpleNamespace(cost=550.0, label="place:BombTower")
    SearchPlayer._react_reserve(p, obs, cand, ["plan_a"])
    p._need = SimpleNamespace(state="react", cand=cand)
    small = SimpleNamespace(amount=300.0, plan="t6", round_=4)
    assert SearchPlayer._merge_react_reserve(p, None, 3).amount == 550.0  # a T6 clear keeps the react reserve
    assert SearchPlayer._merge_react_reserve(p, small, 3).amount == 550.0  # the max of the two
    big = SimpleNamespace(amount=900.0, plan="t6", round_=4)
    assert SearchPlayer._merge_react_reserve(p, big, 3) is big
    p._need = SimpleNamespace(state="buy", cand=cand)  # bought: the react reserve ends
    assert SearchPlayer._merge_react_reserve(p, None, 3) is None


def test_react_fix_becomes_a_reserve_not_a_purchase():
    p = _stub(**{"threat.react_reserve": True})
    obs = SimpleNamespace(tick=1200, round=3)
    cand = SimpleNamespace(cost=550.0, label="place:BombTower")
    SearchPlayer._react_reserve(p, obs, cand, ["plan_a"])
    tr = p.threat_reserve
    assert tr is not None and tr.amount == 550.0 and tr.round_ == 3 and tr.defence == "place:BombTower"
    off = _stub()
    SearchPlayer._react_reserve(off, obs, cand, ["plan_a"])
    assert off.threat_reserve is None
