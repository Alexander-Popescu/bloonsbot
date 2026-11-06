"""[kill.power_bait] A fragile kill held only by a power set he still holds: bait it when its cost is within the pro
rush cost quantile of the round or our economy per round (bloonsim/decision/power_bait.py).

E10 match 17 t7565 (r6): ``11xBlackSpaced1+5xPinkSpaced1|human|boost:exit`` $870, fragile, the deciding set
``tower_boost`` alone (146 of 150); his powers ``[[TowerPower_Boost, 3, 0.0], [BloonPower_Boost, 3, 0.0],
[TrackPower_RedHotSpikes, 3, 0.0]]``, our economy $769/round, pro r6 rush p50 $780 / p75 $1,320.
E10 match 18 t13769 (r13): ``7xZebraGroup1|human|boost:exit`` $1,540, reactions income / sell_buy / tower_boost held:
no bait (non-power sets hold it)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import power_bait as PB
from tests.conftest import game_data_path

M17_KEY = "11xBlackSpaced1+5xPinkSpaced1|human|boost:exit"
M17_THEM = [["TowerPower_Boost", 3, 0.0], ["BloonPower_Boost", 3, 0.0], ["TrackPower_RedHotSpikes", 3, 0.0]]
M17_DECIDING = {"tower_boost": "held", "red_hot_spikes": "kill", "income": "kill", "sell_buy": "kill"}
M18_REACTIONS = {"income": "held", "red_hot_spikes": "kill", "sell_buy": "held", "tower_boost": "held"}
M18_THEM = [["TowerPower_Boost", 3, 0.0], ["BloonPower_Boost", 2, 0.0], ["TrackPower_RedHotSpikes", 2, 0.0]]


# ---- (a)-(c) classify ----
def test_classify_m17_deciding_tower_boost_is_bait():
    c = PB.classify(M17_DECIDING, M17_THEM)
    assert c["bait"] and not c["robust_truth"]
    assert c["powers"] == [("TowerPower_Boost", 3)] and c["held"] == ["tower_boost"]


def test_classify_m18_non_power_sets_held_no_bait():
    c = PB.classify(M18_REACTIONS, M18_THEM)
    assert not c["bait"] and not c["robust_truth"]
    assert "income" in c["reason"] and "sell_buy" in c["reason"]


def test_classify_power_combos_and_unaffordable():
    # save+tower_boost / up1+tower_boost are power sets; a set the finder dropped as unaffordable does not hold
    r = {"save+tower_boost": "held", "up1+tower_boost": "unresolved", "income": "held:unaffordable",
         "red_hot_spikes": "kill"}
    c = PB.classify(r, M17_THEM)
    assert c["bait"] and c["held"] == ["save+tower_boost", "up1+tower_boost"]
    assert not PB.classify({"all": "held"}, M17_THEM)["bait"]  # the joint set is not a power set
    assert not PB.classify({"pro:0+income": "held", "tower_boost": "held"}, M17_THEM)["bait"]
    assert PB.classify({"tower_boost": "kill"}, M17_THEM)["reason"] == "no held reaction set"


def test_classify_boost_spent_is_robust_in_truth():
    spent = [["TowerPower_Boost", 0, 0.0], ["TrackPower_RedHotSpikes", 2, 0.0]]
    c = PB.classify(M17_DECIDING, spent)
    assert not c["bait"] and c["robust_truth"] and "TowerPower_Boost spent" in c["reason"]
    cooling = [["TowerPower_Boost", 1, 12.0]]
    c = PB.classify(M17_DECIDING, cooling)
    assert c["robust_truth"] and "cooling" in c["reason"]
    # one held power ready, the other spent: bait on the ready one
    both = {"tower_boost": "held", "red_hot_spikes": "held"}
    c = PB.classify(both, [["TowerPower_Boost", 0, 0.0], ["TrackPower_RedHotSpikes", 2, 0.0]])
    assert c["bait"] and c["powers"] == [("TrackPower_RedHotSpikes", 2)]
    assert PB.classify(M17_DECIDING, [])["reason"] == "his powers unknown"


# ---- (d) the cost bound from rush_profile.json ----
@pytest.mark.parametrize("rnd,q,want", [(6, "p25", 420.0), (6, "p50", 780.0), (6, "p75", 1320.0),
                                        (8, "p25", 750.0), (8, "p50", 1410.0), (8, "p75", 2025.0),
                                        (13, "p25", 1112.0), (13, "p50", 1980.0), (13, "p75", 3382.0)])
def test_pro_rush_cost_quantiles(rnd, q, want):
    pro, r = PB.pro_rush_cost(rnd, q)
    assert r == rnd and pro == pytest.approx(want, abs=1.0)


def test_cost_bound_is_max_of_quantile_and_economy():
    b, pro, r = PB.cost_bound(6, 769.0)
    assert (b, r) == (pytest.approx(780.0, abs=1.0), 6)
    b, _, _ = PB.cost_bound(6, 2000.0)
    assert b == 2000.0
    b, _, _ = PB.cost_bound(6, 769.0, "p75")
    assert b == pytest.approx(1320.0, abs=1.0)


def test_knob_follows_resend():
    assert PB.power_bait_on({"kill.resend": True}) and not PB.power_bait_on({})
    assert not PB.power_bait_on({"kill.resend": True, "kill.power_bait": False})
    assert PB.power_bait_on({"kill.power_bait": True})


# ---- the adapter on a stub player (m17 t7565) ----
class _Stub:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self._kill = None
        self._kill_pending = None
        self._pending = []
        self.orders = []
        self.spend_stats = {}
        self.started = []

    def _my_towers(self, obs):
        return []

    def _gd_(self):
        return None

    def _start_kill(self, obs, res):
        self.started.append(res)
        self._kill = SimpleNamespace(label=res.best.plan.key, created=int(obs.tick))


def _m17(monkeypatch, q=None, reactions=M17_DECIDING, them=M17_THEM, cash=975.8):
    from bloonsim.decision import econ as E

    monkeypatch.setattr(E, "economy_parts", lambda *a, **k: {"total": 769.0})
    b = {"kill.resend": True}
    if q:
        b["kill.power_bait_q"] = q
    p = _Stub(b)
    v = SimpleNamespace(plan=SimpleNamespace(key=M17_KEY), cost=870.0, lives_taken=150, reactions=dict(reactions))
    from bloonsim.decision.killfinder import KillResult

    res = KillResult(verdict="fragile", best=None, evaluated=[v], tick=7444, side=1, lives=150, fragile=v)
    obs = SimpleNamespace(tick=7565, round=6, me=SimpleNamespace(cash=cash, income=300.0),
                          opponent=SimpleNamespace(lives=150, powers=[SimpleNamespace(power=n, uses_left=u, ready_in=c)
                                                                      for n, u, c in them]))
    return p, obs, res


def test_consider_m17_p50_held_over_bound(monkeypatch):
    p, obs, res = _m17(monkeypatch)
    assert not PB.consider(p, obs, res) and not p.started
    assert p.orders == [f"t7565 r6 kill.power_bait: {M17_KEY} $870 fragile only to his Boost (3 left) held: cost "
                        f"above pro p50 rush $780 at r6 and economy $769/round"]
    PB.consider(p, obs, res)  # once per plan key per round
    assert len(p.orders) == 1


def test_consider_m17_p75_fires(monkeypatch):
    p, obs, res = _m17(monkeypatch, q="p75")
    assert PB.consider(p, obs, res)
    assert len(p.started) == 1 and p.started[0].best is res.fragile and p.started[0].verdict == "kill"
    assert p.orders == [f"t7565 r6 kill.power_bait: sent {M17_KEY} $870 fragile only to his Boost (3 left): cost <= "
                        f"pro p75 rush $1,320 at r6 / economy $769/round; p(power answer) ~0.24"]
    assert (M17_KEY, 7565) in p._kill_rechecked


def test_consider_declines(monkeypatch):
    p, obs, res = _m17(monkeypatch, q="p75", cash=800.0)  # not affordable now
    assert not PB.consider(p, obs, res) and not p.orders
    p, obs, res = _m17(monkeypatch, q="p75", reactions=M18_REACTIONS)  # non-power sets held
    assert not PB.consider(p, obs, res) and not p.orders
    p, obs, res = _m17(monkeypatch, q="p75", them=[("TowerPower_Boost", 0, 0.0)])  # spent: report only
    assert not PB.consider(p, obs, res) and not p.started
    assert p.orders == [f"t7565 r6 kill.power_bait: {M17_KEY} robust in truth: his TowerPower_Boost spent"]
    p, obs, res = _m17(monkeypatch, q="p75")
    p.behaviour = {}  # knob absent without kill.resend: off
    assert not PB.consider(p, obs, res) and not p.orders


# ---- the logged real rows (git-ignored sessions) ----
def _scan_at(session: str, tick: int):
    from bloonsim.decision.declog import read_log, typed

    path = game_data_path("live_sessions") / session / "dec.jsonl.gz"
    if not path.is_file():
        pytest.skip(f"{session} session absent (git-ignored)")
    best = None
    for d in typed(read_log(path))["decisions"]:
        t = int(str((d.ids or {}).get("decision_id", "t-1"))[1:])
        if t <= tick and (getattr(d, "kill_scan", None) or {}):
            best = dict(d.kill_scan)
    return best


def test_logged_m18_t13769_no_bait():
    ks = _scan_at("e10_match18_ceramic", 13769)
    assert ks["verdict"] == "fragile" and ks["reactions"] == M18_REACTIONS
    c = PB.classify(ks["reactions"], ks["powers"]["them"])
    assert not c["bait"] and not c["robust_truth"]


def test_logged_m17_t7565_report_loop_income_blocks():
    # the logged row carries the report loop's single 'income: held' fork: as logged, no bait (module docstring)
    ks = _scan_at("e10_match17_ceramic", 7565)
    assert ks["best"] == M17_KEY and ks["powers"]["them"] == M17_THEM
    assert not PB.classify(ks["reactions"], ks["powers"]["them"])["bait"]
