"""The reaction policy's cash and arming gates (branch dec-react-cash, 2026-10-31;
``docs/strategy/results/react_cash_2026-10-31.md``).

The 3-round proline smoke game (``tests/eval/test_proline.py``, Arena rules) had ten refused reactions in one game
(nine ``insufficient_cash``, one ``invalid_placement``) and one ``power_locked`` in the other. One test per cause:

* a ``buy`` armed while the cash was there (spent since by a line step) fired anyway and was refused, then re-issued
  unchanged at every decision: with our cash in the view it waits whole until the cash covers ``cash_need``, a refusal
  for cash is re-issued only once the cash covers the engine's price, and a re-arming that drops the reaction drops
  what waits (it was bought later by the next arming's batch, after the re-judging had dropped it);
* a ``sell_buy`` / ``buy`` with sells never sells when the cash after the sale does not cover its purchases;
* results shown in an observation between two decisions were lost (the action stayed ``waiting``: never retried, the
  response never ended); ``observe`` keeps them for the next decision;
* two powers issued at once under the rules' global power cooldown (Arena): the second was refused ``power_locked``;
  it now waits out the cooldown;
* one think armed ``buy:<label>`` and set the fix need ``<label>``: the reaction bought it, the fix rung placed it
  again (``invalid_placement``); the player drops the need the reaction bought (and the reaction a need is buying).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision.reactions import Reaction, ReactionConfig, ReactionPolicy, ReactionView
from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, UpgradeTower

ME = 0


def _gd(cooldown: float = 0.0) -> SimpleNamespace:
    """The game data the policy's gates read: the rules' global power cooldown and price modifier (no towers)."""
    return SimpleNamespace(rules=SimpleNamespace(power_global_cooldown=cooldown, price_modifier=1.0), towers={})


def _policy(cooldown: float = 0.0, **kw) -> ReactionPolicy:
    return ReactionPolicy(_gd(cooldown), ME, ReactionConfig(min_rbe=10.0, delay_ticks=0, on_leak=False, **kw))


BOOM = PlaceTower("BoomerangThrower", 122.0, 190.0)


def _buy(need: float = 400.0, key: str = "buy:new:Boomerang", acts=(BOOM,)) -> Reaction:
    return Reaction(key, "buy", tuple(acts), 24.0, cost=400.0, cash_need=need)


# ------------------------------------------------------------------------------------------------- (b) cash gates

def test_a_buy_the_cash_does_not_cover_waits_instead_of_being_refused() -> None:
    pol = _policy()
    pol.arm((_buy(),), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,), cash=210.0)) == []  # trigger: the cash is not there
    assert [r.key for r, _ in pol.cash_wait] == ["buy:new:Boomerang"] and pol.responding_at(100)
    assert pol.decide(ReactionView(107, 150, cash=390.0)) == []
    assert pol.decide(ReactionView(114, 150, cash=400.0)) == [BOOM]  # issued once the cash covers it
    assert not pol.cash_wait and pol.issued_keys == ("buy:new:Boomerang",)
    # the cash wait is bounded (``retries`` decisions), then dropped
    pol = _policy(retries=2)
    pol.arm((_buy(),), 0)
    for t in (100, 107, 114, 121):
        assert pol.decide(ReactionView(t, 150, started=(40,) if t == 100 else (), cash=0.0)) == []
    assert not pol.cash_wait and any("cash wait expired" in e.what for e in pol.log)
    # without the cash in the view (cash=None) the rule before 2026-10-31: issued at the trigger
    pol = _policy()
    pol.arm((_buy(),), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,))) == [BOOM]


def test_a_cash_refusal_is_not_reissued_unchanged() -> None:
    pol = _policy()
    pol.arm((_buy(need=0.0),), 0)  # judged affordable (cash_need 0): issued, then refused by the engine
    assert pol.decide(ReactionView(100, 150, started=(40,), cash=500.0)) == [BOOM]
    refused = ((BOOM, False, "insufficient_cash", 400.0),)
    assert pol.decide(ReactionView(107, 150, results=refused, cash=210.0)) == []  # before: re-issued every decision
    assert pol.decide(ReactionView(114, 150, cash=210.0)) == []
    assert pol.decide(ReactionView(121, 150, cash=405.0)) == [BOOM]  # the engine's price is there: once more
    # no cash in the view: re-issued at the next decision (the forks' rule before 2026-10-31)
    pol = _policy()
    pol.arm((_buy(need=0.0),), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,))) == [BOOM]
    assert pol.decide(ReactionView(107, 150, results=((BOOM, False, "insufficient_cash"),))) == [BOOM]


def test_a_rearming_rejudges_what_waits_for_cash() -> None:
    boom = _buy()
    pol = _policy()
    pol.arm((boom,), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,), cash=210.0)) == []
    pol.arm((), 163)  # the next think: no reaction needed (the smoke game's t1619 "arm none"): dropped
    assert not pol.cash_wait
    pol.arm((_buy(key="buy:new:Ninja", acts=(PlaceTower("NinjaMonkey", 142.0, 98.0),), need=0.0),), 300, 10.0)
    out = pol.decide(ReactionView(300, 150, started=(40,), cash=900.0))
    assert out == [PlaceTower("NinjaMonkey", 142.0, 98.0)]  # before: the dropped Boomerang went out with it
    # during a response a re-arming that keeps the reaction keeps it waiting (as the new set's copy)
    pol = _policy()
    pol.arm((boom,), 0)
    pol.decide(ReactionView(100, 150, started=(40,), cash=210.0))
    boom2 = _buy(acts=(PlaceTower("BoomerangThrower", 98.0, 214.0),))
    pol.arm((boom2,), 120, 10.0)
    assert [r for r, _ in pol.cash_wait] == [boom2]
    assert pol.decide(ReactionView(127, 150, cash=450.0)) == list(boom2.actions)
    # a refused-for-cash retry is dropped by a re-arming that leaves its reaction out
    pol = _policy()
    pol.arm((_buy(need=0.0),), 0)
    pol.decide(ReactionView(100, 150, started=(40,), cash=500.0))
    pol.decide(ReactionView(107, 150, results=((BOOM, False, "insufficient_cash", 400.0),), cash=0.0))
    assert [i.cash_wait for i in pol.queue] == [True]
    pol.arm((), 114)
    assert not pol.queue


def test_forget_drops_a_buy_the_fix_need_is_buying() -> None:
    pol = _policy()
    pol.arm((_buy(),), 0)
    pol.decide(ReactionView(100, 150, started=(40,), cash=0.0))
    assert pol.forget("buy:new:Boomerang", 107, "the fix need buys it") and not pol.cash_wait
    assert pol.decide(ReactionView(114, 150, cash=900.0)) == []
    pol = _policy()
    pol.arm((_buy(),), 0)
    assert pol.forget("buy:new:Boomerang", 50)  # armed, not fired yet: it will not fire
    assert pol.decide(ReactionView(100, 150, started=(40,), cash=900.0)) == []


# ------------------------------------------------------------------------------------------------- (c) sell_buy

def test_a_sell_buy_never_sells_when_the_purchase_is_not_affordable_after_the_sale() -> None:
    sb = Reaction("sell_buy", "sell_buy", (SellTower(3), UpgradeTower(7, 0), UpgradeTower(7, 0)), 51.0,
                  cost=900.0, cash_need=150.0)  # upgrades 850, the farm sells for 700
    pol = _policy()
    pol.arm((sb,), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,), cash=100.0)) == []  # no sale
    assert pol.decide(ReactionView(107, 150, cash=160.0)) == list(sb.actions)  # sale and upgrades together


@pytest.mark.needs_game_data
def test_the_catalogue_prices_cash_need(gd) -> None:
    """``cash_need`` of the catalogue's buy (its price less the eco sells it carries) and sell_buy (its upgrades
    less the sell values) on a planted board: a farm, a dart, 100 cash."""
    from bloonsim.decision.reactions import reaction_catalogue, sell_buy_actions, sell_values
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    towers = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    dx, dy = side_spots(load_book(), "park", "left")["Bloonchipper"][0]
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(towers), Loadout(towers)), seed=1, core="cpp_full")
    sc = Scenario(config=cfg, round=6, time_into_round=0.0,
                  players=(PlayerSpec(cash=100.0, income=300.0, lives=150,
                                      towers=(TowerSpec("BananaFarm", 50.0, 30.0, ()),
                                              TowerSpec("Bloonchipper", dx, dy, ()))),
                           PlayerSpec(cash=100.0, income=300.0, lives=150, towers=())),
                  natural_waves="none")
    ms = build_state(sc, gd)
    sv = sell_values(ms, gd, ME)
    assert len(sv) == 1 and sv[0][1] > 0.0
    sells, ups, prices = sell_buy_actions(ms, gd, ME, with_cost=True)
    assert sell_buy_actions(ms, gd, ME) == (sells, ups) and ups and len(prices) == len(ups)  # default unchanged
    cand_cheap = SimpleNamespace(label="cheap", cost=60.0, actions=(UpgradeTower(ups[0].tower_id, 0),))
    cand_dear = SimpleNamespace(label="dear", cost=100.0 + sv[0][1] - 1.0,
                                actions=(PlaceTower("BoomerangThrower", 10.0, 10.0),))
    cat = {r.key: r for r in reaction_catalogue(ms, gd, ME, ReactionConfig(), candidates=(cand_cheap, cand_dear))}
    # sell_buy: the sale must at least buy its first upgrade
    assert cat["sell_buy"].cash_need == pytest.approx(max(0.0, prices[0] - sv[0][1]))
    assert cat["buy:cheap"].cash_need == pytest.approx(60.0) and not any(
        isinstance(a, SellTower) for a in cat["buy:cheap"].actions)
    # the farm's sale funds all but 99 of it: 99 must be on hand when it fires
    assert isinstance(cat["buy:dear"].actions[0], SellTower) and cat["buy:dear"].cash_need == pytest.approx(99.0)


# ------------------------------------------------------------------------------------------------- results between decisions

def _obs(tick: int, results=(), lives: int = 150):
    return SimpleNamespace(tick=tick, own_field_sends=(), action_results=tuple(results),
                           me=SimpleNamespace(lives=lives))


def _res(action, ok=True, why=None, cost=None):
    return SimpleNamespace(action=action, accepted=ok, reason=SimpleNamespace(value=why) if why else None,
                           info={"cost": cost} if cost is not None else {})


def test_results_between_two_decisions_reach_the_next_decision() -> None:
    boost = Reaction("Boost", "power", (ActivatePower("TowerPower_Boost"),), 10.0, power="TowerPower_Boost")
    pol = _policy()
    pol.arm((boost,), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,))) == list(boost.actions)
    pol._obs_tick = 100
    pol.observe(_obs(104, [_res(boost.actions[0], False, "power_not_ready")]))  # an observation between decisions
    assert pol.live(_obs(108)) == list(boost.actions)  # before: never seen, never retried, still waiting
    pol.observe(_obs(112, [_res(boost.actions[0])]))
    assert pol.live(_obs(116)) == [] and not pol.waiting and pol.idle


# ------------------------------------------------------------------------------------------------- (a) Arena rules

def test_a_second_power_waits_out_the_global_power_cooldown() -> None:
    boost = Reaction("Boost", "power", (ActivatePower("TowerPower_Boost"),), 10.0, power="TowerPower_Boost")
    rhs = Reaction("RedHotSpikes", "power", (ActivatePower("TrackPower_RedHotSpikes", x=51.0, y=215.0),), 11.0,
                   power="TrackPower_RedHotSpikes")
    pol = _policy(cooldown=4.0)
    pol.arm((boost, rhs), 0)
    gap = pol._power_gap()
    assert gap == 241
    assert pol.decide(ReactionView(100, 150, started=(40,))) == list(boost.actions)  # before: both, RHS refused
    assert pol.decide(ReactionView(100 + gap - 1, 150)) == []
    assert pol.decide(ReactionView(100 + gap, 150)) == list(rhs.actions)
    pol = _policy(cooldown=0.0)  # Boosts Only: no global cooldown, both at once (unchanged)
    pol.arm((boost, rhs), 0)
    assert pol.decide(ReactionView(100, 150, started=(40,))) == list(boost.actions) + list(rhs.actions)


@pytest.mark.needs_game_data
def test_the_rules_global_power_cooldown(gd) -> None:
    from bloonsim.eval.harness import game_data_for

    arena = ReactionPolicy(game_data_for(gd, "Arena", "Default"), ME)
    assert arena._power_gap() > 0
    assert ReactionPolicy(game_data_for(gd, "Assault", "FreePowerups_BoostsOnly"), ME)._power_gap() == 0


# ------------------------------------------------------------------------------------------------- the fix need

class _Player:
    """What ``SearchPlayer._react`` reads (the reaction policy, the fix need, the pending purchases)."""

    def __init__(self, pol: ReactionPolicy, label: str) -> None:
        from bloonsim.decision.actions import FixNeed

        self.reactions = pol
        self._need = FixNeed(cand=SimpleNamespace(label=label, cost=500.0), created=0, expires=10_000,
                             needed_by=200)
        self._pending = []
        self._dec_last = None
        self._dec_period = 6
        self.orders: list[str] = []
        self.rush_events: list[dict] = []
        self.scfg = SimpleNamespace(react_window_s=8.0)
        self.dropped: list[str] = []

    def _dt(self) -> float:
        return 1.0 / 60.0

    def _drop_need(self, obs, why: str) -> None:
        self.dropped.append(why)
        self._need = None

    def _farm_scan_feed(self, obs) -> None:  # the scan feed to the sell gate (bdfb92d): nothing here
        return None

    def _react_natural_leak(self, obs) -> None:  # the natural-leak scan launch (1da8e24): nothing here
        return None

    def _react_deadline_tick(self, obs):
        return None


def test_the_player_drops_the_fix_need_its_reaction_bought() -> None:
    from bloonsim.decision.player import SearchPlayer

    ninja = PlaceTower("NinjaMonkey", 142.0, 98.0)
    pol = _policy()
    pol.arm((_buy(key="buy:new:NinjaMonkey", acts=(SellTower(57), ninja), need=0.0),), 0)
    p = _Player(pol, "new:NinjaMonkey")
    obs = SimpleNamespace(tick=100, round=2, own_field_sends=(), action_results=(),
                          me=SimpleNamespace(lives=140, cash=472.0))
    pol.observe(obs)
    pol._pending = [(40, "")]  # the wave the policy saw on our track
    assert SearchPlayer._react(p, obs) == [SellTower(57), ninja]
    assert p._need is None and p.dropped == ["bought by the reaction buy:new:NinjaMonkey"]
    # the other way round: a need being bought (a part issued) makes the policy forget the same buy
    pol = _policy()
    pol.arm((_buy(key="buy:new:NinjaMonkey", acts=(ninja,), need=0.0),), 0)
    p = _Player(pol, "new:NinjaMonkey")
    p._need.done = 1
    pol.observe(obs)
    pol._pending = [(40, "")]
    assert SearchPlayer._react(p, obs) == [] and p.dropped == []
