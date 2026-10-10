"""BotPlayer / BotEnv / SimBackend pieces that run without the engine.  [WS7]"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import ws7_helpers as h
from bloonsim.match.actions import SendBloons
from bloonsim.match.config import Loadout, MatchConfig, Visibility, VisibilityConfig
from bloonsim.match.parallel import WhatIfResult
from bloonsim.match.scenario import Scenario, TowerSpec
from bloonsim.players.base import Player
from bloonsim.players.bot_adapter import BotEnv, BotPlayer, SimBackend, match_info_for

FAKE_GD = SimpleNamespace(rules=SimpleNamespace(forced_powers=("TowerPower_Boost", "BloonPower_Boost",
                                                                "TrackPower_RedHotSpikes"),
                                                give_cash_amount=250.0, start_lives=150, mode="Assault",
                                                ruleset="FreePowerups_BoostsOnly"),
                          fingerprint="fp", root=None)


def _config(**kw) -> MatchConfig:
    lo0, lo1 = Loadout(("Bloonchipper", "BananaFarm", "MonkeyApprentice")), Loadout(("DartMonkey", "TackTower",
                                                                                      "BananaFarm"))
    return MatchConfig(map_name="park", loadouts=(lo0, lo1), seed=1, **kw)


class RecordingPolicy:
    def __init__(self):
        self.started = None
        self.seen = []

    def on_match_start(self, info):
        self.started = info

    def decide(self, obs):
        self.seen.append(obs.tick)
        return [SendBloons("RedGroup1")]


def test_bot_player_wraps_policy():
    passive = BotPlayer(policy=None)
    assert isinstance(passive, Player)
    passive.reset(h.match_info())
    assert passive.act(h.obs()) == ()
    pol = RecordingPolicy()
    bot = BotPlayer(pol)
    info = h.match_info()
    bot.reset(info)
    assert pol.started is info
    assert bot.act(h.obs(tick=7)) == (SendBloons("RedGroup1"),) and pol.seen == [7]
    assert bot.act(h.obs(tick=8, match_over=True)) == ()


def test_match_info_for_respects_visibility_and_forced_powers():
    cfg = _config()
    info = match_info_for(cfg, FAKE_GD, 1)
    assert info.player == 1 and info.my_map_side == "right" and info.opponent_map_side == "left"
    assert info.my_towers == ("DartMonkey", "TackTower", "BananaFarm")
    assert info.my_powers == FAKE_GD.rules.forced_powers
    assert info.opponent_towers is None and info.opponent_powers is None  # opponent_loadout HIDDEN by default
    assert not info.is_host and info.data_fingerprint == "fp"
    vis = VisibilityConfig(opponent_loadout=Visibility.EXACT)
    info0 = match_info_for(_config(visibility=(vis, VisibilityConfig())), FAKE_GD, 0)
    assert info0.is_host and info0.opponent_towers == ("DartMonkey", "TackTower", "BananaFarm")


def test_scenario_from_world_model_uses_opponent_cash_bound():
    cfg = _config()
    wm = {
        "config": cfg, "player": 1, "round": 13, "time_into_round": 4.5,
        "me": {"cash": 820.0, "income": 610.0, "lives": 132,
               "towers": [{"type_name": "DartMonkey", "x": 100, "y": 90, "upgrade_seq": [1, 1, 0]},
                          SimpleNamespace(type_name="TackTower", x=50.0, y=60.0, p1=2, p2=1)],
               "power_uses": {"TowerPower_Boost": 1}},
        "opponent": SimpleNamespace(cash=None, income=None, lives=140, towers=()),
        "incoming_sends": (["RedGroup1"], []),
    }
    sc = SimBackend(FAKE_GD).scenario_from_world_model(wm, opponent_cash=3500.0)
    assert isinstance(sc, Scenario) and sc.round == 13 and sc.time_into_round == 4.5
    bot, opp = sc.players[1], sc.players[0]
    assert bot.cash == 820.0 and bot.income == 610.0 and bot.lives == 132
    assert bot.towers[0] == TowerSpec("DartMonkey", 100.0, 90.0, (1, 1, 0))
    assert bot.towers[1].upgrade_seq == (0, 0, 1)  # p1 tiers first when the purchase order is unknown
    assert bot.power_uses == {"TowerPower_Boost": 1}
    assert opp.cash == 3500.0 and opp.income == 610.0 and opp.lives == 140
    assert sc.incoming_sends == (("RedGroup1",), ())
    with pytest.raises(ValueError):
        SimBackend(FAKE_GD).scenario_from_world_model({"me": {}}, 0.0)


def test_sim_backend_verdicts_and_empty_run():
    sb = SimBackend(FAKE_GD, workers=0)
    assert sb.run([]) == []
    r = WhatIfResult(tag="r13", end_tick=900, lives_lost=(0, 47), first_leak_tick=(None, 812), leaked_rbe=(0, 47),
                     result_winner=None, digest="d")
    v = sb.verdict(r, me=0)
    assert (v.my_lives_lost, v.opponent_lives_lost, v.opponent_first_leak_tick, v.tag) == (0, 47, 812, "r13")
    assert sb.verdict(r, me=1).my_lives_lost == 47


def test_bot_env_requires_reset():
    env = BotEnv(FAKE_GD)
    with pytest.raises(RuntimeError):
        env.step([])
    with pytest.raises(RuntimeError):
        env.info()
