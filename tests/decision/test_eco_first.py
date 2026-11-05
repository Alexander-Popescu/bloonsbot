"""[eco-first] E10 match 9b: the scan's early leak tolerance, the react-reserve threat fix (pro.json knobs)."""

from types import SimpleNamespace

from bloonsim.decision.behaviour import load_behaviour
from bloonsim.decision.player import SearchPlayer
from bloonsim.decision.threats import ThreatInputs, human_react_ticks, react_window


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
