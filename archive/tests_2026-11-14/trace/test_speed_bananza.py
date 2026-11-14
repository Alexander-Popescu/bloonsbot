"""Rules of the Battles TV trace btdb_20261017_164552_swamp_Arena_m1 (Arena, ruleset Speed_Bananza: Default, Medium,
Arena, FreePowerups, Speed, Bananza).

* Bananza income representation: the game shows income 500 with multiplier 1.0 and cash 1300 at frame 1. The CGameRules
  ctor multiplies GiveCashAmount by GiveCashAmountModifier (0x10029cae4); the payout multiplier profile+0x138 stays at
  its ctor value 1.0. Setup.MoneyModifier scales the starting cash (CGameProfile::StartGame 0x10024e177).
  BonusIncomeMul (CGameRules+0xec) multiplies IncomeChange deltas (CIncomeChangeTask::FireAt 0x10062e476).
* Speed.mode BloonSpawnTimeMul / BloonSpawnGapMul are natural-round multipliers only: the trace's first sent wave
  (8 Reds, Interval 0.1) has interval 0.1 and its timer steps from -0.1 by dt; the first frame that shows it has
  already ticked it once (-0.0833 = -0.1 + 1/60), which is the sent-queue head timing gap G4, not a multiplier.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.constants import DT
from bloonsim.f32 import f32
from bloonsim.match.config import Loadout, MatchConfig

POWERS = ("TrackPower_RedHotSpikes", "TowerPower_Boost", "BloonPower_Boost")
#: sent queue head timer in trace frames 38..42 (slot 1), recorded float32 values
TRACE_TIMERS = (-0.0833333358168602, -0.06666667014360428, -0.05000000447034836, -0.03333333879709244,
                -0.016666671261191368)


@pytest.fixture(scope="module")
def gd_sb(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Arena", "Speed_Bananza")


def _state(gd):
    from bloonsim.match.match import new_state

    cfg = MatchConfig(map_name="swamp", loadouts=(Loadout(("MonkeyAce", "BananaFarm", "HeliPilot"), POWERS),
                                                  Loadout(("NinjaMonkey", "BananaFarm", "SuperMonkey"), POWERS)),
                      mode=gd.rules.mode, ruleset=gd.rules.ruleset)
    return new_state(cfg, gd)


def test_bananza_keys_in_data(gd_sb):
    r = gd_sb.rules
    assert (r.money_modifier, r.give_cash_amount_modifier, r.bonus_income_mul) == (2.0, 2.0, 2.0)
    for f in ("money_modifier", "give_cash_amount_modifier", "bonus_income_mul"):
        assert r.source(f) == "Modes/Bananza.mode", f
    assert (r.initial_cash, r.initial_income) == (1300.0, 500.0)


def test_standard_rules_unchanged(gd):
    r = gd.rules
    assert (r.bonus_income_mul, r.initial_cash, r.initial_income) == (1.0, 650.0, 250.0)
    assert r.source("bonus_income_mul") is None  # absent from every file: binary default 1.0 (0x10008a25b)


def test_initial_player_matches_trace_frame_1(gd_sb):
    for p in _state(gd_sb).players:
        assert (p.cash, p.income, p.income_multiplier) == (1300.0, 500.0, 1.0)


@pytest.mark.parametrize("which, before, after", [("sb", 500.0, 560.0), ("std", 250.0, 280.0)])
def test_income_change_times_bonus_income_mul(gd, gd_sb, which, before, after):
    from bloonsim.engine.tasks.special import income_change

    g = gd_sb if which == "sb" else gd
    ms = _state(g) if which == "sb" else _std_state(g)
    ctx = SimpleNamespace(ms=ms, tick=0, emit=lambda e: None,
                          unknowns=SimpleNamespace(bank_income_change_cumulative=True))
    tctx = SimpleNamespace(ctx=ctx, tower=None, gd=g, owner_player=0)
    assert ms.players[0].income == before
    income_change(SimpleNamespace(params={"MoneyRange": [30, 30]}), tctx)
    assert ms.players[0].income == after


def _std_state(gd):
    from bloonsim.match.match import new_state

    lo = Loadout(("DartMonkey", "BananaFarm", "TackTower"), tuple(gd.rules.forced_powers))
    return new_state(MatchConfig(map_name="park", loadouts=(lo, lo)), gd)


def test_speed_mode_does_not_scale_sent_waves(gd_sb):
    from bloonsim.engine.spawning import sent_wave_runtime

    r = gd_sb.rules
    assert (r.bloon_spawn_time_mul, r.bloon_spawn_gap_mul) == (0.4666662, 0.7)
    assert r.source("bloon_spawn_time_mul") == "Modes/Speed.mode"
    w = sent_wave_runtime(gd_sb, "RedGroup1", camo=False, regrow=False, sender=0)
    assert (w.bloon, w.remaining_count, w.interval, w.timer) == ("Red", 8, f32(0.1), f32(-0.1))
    t, seen = w.timer, []
    for _ in TRACE_TIMERS:
        t = f32(t + DT)
        seen.append(t)
    assert tuple(seen) == TRACE_TIMERS  # one dt per tick from -Interval; no 5/6 or 0.7 factor anywhere
