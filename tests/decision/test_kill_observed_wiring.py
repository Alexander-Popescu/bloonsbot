"""[kill.observed_profile] The live player's wiring of the observed rush response profile: SearchPlayer feeds every
Observation to its ``opponent.ResponseProfile`` (``_profile_step``), ``_defender_model`` hands ``ResponseProfile.kw``
to every kill finder (the kill scan through ``queries._KILL_KW``, the send-time ``recheck_order``), and one rule line
is logged when the profile reaches ``min_windows`` and when its shown kinds change. Stubs only (no fork): fast."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import killfinder
from bloonsim.decision.opponent import ResponseProfile
from bloonsim.decision.player import SearchPlayer
from bloonsim.match.actions import SendBloons


def _obs(tick: int, *, cost: float = 0.0, towers=(), rnd: int = 9) -> SimpleNamespace:  # noqa: ANN001
    res = tuple(SimpleNamespace(action=SendBloons("WhiteSpaced1", regrow=True), accepted=True, player=0,
                                info={"cost": cost / 5}) for _ in range(5)) if cost else ()
    tv = tuple(SimpleNamespace(id=i, p1=p1, p2=p2, kind="tower", type_name="Bloonchipper") for i, p1, p2 in towers)
    return SimpleNamespace(tick=tick, round=rnd, player=0, action_results=res, send_menu=(), events=(),
                           opponent=SimpleNamespace(loadout_towers=("Bloonchipper", "BananaFarm")),
                           opponent_board=SimpleNamespace(towers=tv, incoming_sends=None))


#: three $600 sends windows of 600 ticks: he buys in the first two (a new tower, a tier), sells in the third
FEED = (_obs(100, cost=600.0, towers=[(1, 0, 0)]), _obs(300, towers=[(1, 0, 0), (2, 0, 0)]),
        _obs(800, towers=[(1, 0, 0), (2, 0, 0)]), _obs(900, cost=600.0, towers=[(1, 0, 0), (2, 0, 0)]),
        _obs(1000, towers=[(1, 1, 0), (2, 0, 0)]), _obs(1600, towers=[(1, 1, 0), (2, 0, 0)]),
        _obs(1700, cost=600.0, towers=[(1, 1, 0), (2, 0, 0)]), _obs(1800, towers=[(1, 1, 0)]),
        _obs(2400, towers=[(1, 1, 0)]))


def _player() -> SimpleNamespace:
    prof = ResponseProfile.from_knob(0, {"min_windows": 2, "window_ticks": 600, "min_cost": 500, "keep": ["sell_buy"]})
    return SimpleNamespace(
        _obs_profile=prof, _obs_profile_shown=None, orders=[], spend_stats={}, priors=None, behaviour={},
        scfg=SimpleNamespace(kill_defender_delay_q=-1, kill_defender_places=True, kill_defender_forks=0))


def test_profile_kw_reaches_defender_model_and_rule_lines() -> None:
    me = _player()
    assert SearchPlayer._defender_model(me, FEED[0])["observed_profile"]["windows"] == 0
    for o in FEED[:6]:
        SearchPlayer._profile_step(me, o)
    kw = SearchPlayer._defender_model(me, FEED[5])["observed_profile"]
    assert kw["windows"] == 2 and kw["shown"] == ("buy",) and kw["keep"] == ("sell_buy",)
    lines = [o for o in me.orders if "kill.observed_profile:" in o]
    assert lines == ["t1600 r9 kill.observed_profile: 2 rush windows, shown buy, 1.0 buys/window: the kill finder's "
                     "robust sets follow his shown kinds"]
    for o in FEED[6:]:
        SearchPlayer._profile_step(me, o)
    lines = [o for o in me.orders if "kill.observed_profile:" in o]
    assert len(lines) == 2 and "3 rush windows, shown buy,sell" in lines[1]
    assert "shown kinds changed from buy" in lines[1]
    SearchPlayer._profile_step(me, _obs(2500, towers=[(1, 1, 0)]))  # same kinds: no further line
    assert len([o for o in me.orders if "kill.observed_profile:" in o]) == 2
    assert me.spend_stats["kill.observed_profile"] == 2


def test_eco_stream_and_farm_buys_never_reach_min_windows() -> None:
    """Our pure eco stream (plain GreenGroup1, RBE under the classifier's 620 cap) with his farm tiers bought in it:
    no rush window, no rule line, the kill finder keeps the pro prior (windows 0)."""
    me = _player()
    me._obs_profile = ResponseProfile.from_knob(0, {"min_windows": 2}, eco_max_rbe=620.0)
    me._obs_profile.rbe_of = lambda name: 18.0
    for i in range(4):
        t0 = 100 + 700 * i
        green = tuple(SimpleNamespace(action=SendBloons("GreenGroup1"), accepted=True, player=0, info={"cost": 60.0})
                      for _ in range(12))
        o = _obs(t0, towers=[(1, i, 0)])
        o.action_results = green
        o.opponent_board = SimpleNamespace(incoming_sends=None, towers=(
            SimpleNamespace(id=1, p1=i, p2=0, kind="tower", type_name="BananaFarm"),))
        SearchPlayer._profile_step(me, o)
        o2 = _obs(t0 + 300)
        o2.opponent_board = SimpleNamespace(incoming_sends=None, towers=(
            SimpleNamespace(id=1, p1=i + 1, p2=0, kind="tower", type_name="BananaFarm"),))
        SearchPlayer._profile_step(me, o2)
    kw = SearchPlayer._defender_model(me, FEED[0])["observed_profile"]
    assert kw["windows"] == 0 and kw["eco_windows"] == 3 and not me.orders


def test_knob_off_no_profile_key() -> None:
    me = _player()
    me._obs_profile = None
    SearchPlayer._profile_step(me, FEED[0])
    assert "observed_profile" not in SearchPlayer._defender_model(me, FEED[0]) and not me.orders


@pytest.mark.needs_game_data
def test_pro_player_reset_and_act_keep_a_profile(gd) -> None:  # noqa: ANN001
    """The real player on the pro behaviour: reset builds the profile from ``kill.observed_profile``, act feeds it
    (one Observation each), _defender_model carries its kw."""
    from bloonsim.decision.config import preset
    from bloonsim.match.match import Match, match_info
    from tests.decision.test_sell_gate import _state

    ms = _state(gd, 600.0)
    m = Match.from_state(ms, gd)
    p = SearchPlayer(preset("default,behaviour=pro"), gd=gd)
    p.reset(match_info(m.state, gd, 0))
    prof = p._obs_profile
    assert isinstance(prof, ResponseProfile) and prof.me == 0
    assert (prof.min_windows, prof.window_ticks, prof.min_cost, prof.keep) == (2, 600, 500.0, ("sell_buy",))
    # the reaction classifier's eco-stream rule: power_policy.eco_stream_max_rbe and the game data's send RBE
    assert prof.eco_max_rbe == 620.0 and prof.rbe_of("GreenGroup1") > 0
    obs = m.observe(0)
    p.act(obs)
    assert prof._board is not None  # the act fed the Observation (his board seen)
    got = dict(p._defender_model(obs)["observed_profile"])
    assert got.pop("cash", None) is not None  # 18e9ce9: his unspent cash seeds the profile's affordability
    assert got == prof.kw()


def test_kill_scan_keywords_carry_the_profile() -> None:
    from bloonsim.decision import queries

    assert "observed_profile" in queries._KILL_KW


def test_recheck_order_gets_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    from bloonsim.decision.actions import KillOrder

    seen: dict = {}

    def fake(*a, **k):  # noqa: ANN002, ANN003
        seen.update(k)
        return False, "income", 123, 149

    monkeypatch.setattr(killfinder, "recheck_order", fake)
    me = _player()
    for o in FEED[:6]:
        SearchPlayer._profile_step(me, o)
    k = KillOrder(sends=[("WhiteSpaced1", False, True)] * 5, boost=False, created=1600, expires=10_000,
                  label="5xWhiteSpaced1+r", cost=810.0)
    me.__dict__.update(
        _kill=k, _kill_cancelled={}, kill_gate_stats={}, behaviour={"kill.recheck": True}, spec=None,
        _locked_sets=lambda: set(), _kill_reactions=lambda: ("income",), _belief=lambda c="vuln": None,
        _gd_=lambda: None, _option_row=lambda *a: None, _kill_sig=None, _next_kill=0)
    me.scfg.__dict__.update(kill_sim_s=60.0, kill_finder_margin=0.0, kill_finder_assume_ready=False,
                            strip_other=False)
    me._defender_model = lambda obs: SearchPlayer._defender_model(me, obs)

    class Act:
        def emit(self, obs, a):  # noqa: ANN001
            raise AssertionError("a send went out after a failed re-check")

    assert SearchPlayer._kill_orders(me, FEED[5], Act()) is False
    assert seen["observed_profile"]["windows"] == 2 and seen["observed_profile"]["shown"] == ("buy",)
