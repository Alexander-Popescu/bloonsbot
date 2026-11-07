"""Observation and belief noise hooks.

[archived 2026-11-07, last ran in bbeff39a] The observation-noise / harness half of ``tests/decision/test_noise.py``
(``eval/noise.py``, ``eval/harness.py``, ``tools/evaluate.py``); the belief-noise tests stayed live in
``tests/decision/test_noise.py``. Revive: merge back into that file with ``bloonsim/eval``.

* empty specs are byte-equal: no wrapper, no params, no record key; the 2-game harness run (``search:off`` vs
  ``easy``, park, seed 5, rounds 6) reproduces the records of main ``6c7dbdd`` (``versions`` aside: the compute hash
  includes the new ``belief_noise`` field); the digest fixtures are the gate's own tests (``test_actions``,
  ``test_declog``, conformance goldens, ``tests/live``);
* every perturbation is planted and checked: a synthetic Observation sequence through ``NoisyPlayer`` (lagged cash
  and income equal the history's value, sigma factors reproducible, clipped and re-drawn only on a change, a withheld
  tower appears after the lag, a withheld upgrade shows the old tiers until then); ``build_belief`` with
  ``belief_noise`` changes only the opponent's cash / income of the clone, by the keyed draw;
* a 2-game run with both specs set gives equal records on 0 and 2 workers (the 2-worker games run in spawned
  processes) and stamps each player's noise row.
"""

from __future__ import annotations

import dataclasses
import importlib.util
from pathlib import Path

import pytest

from bloonsim.eval.noise import NoisyPlayer, ObsNoiseSpec, wrap
from bloonsim.match.observation import BoardView, Observation, PlayerView, TowerView

# the repository root as seen from tests/decision/ (revive: the file goes back there)
ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------------------------------------------- specs

def test_obs_spec_parse() -> None:
    sp = ObsNoiseSpec.parse("cash_lag:0-4,cash_sigma:0.05,income_sigma:0.05,tower_lag:0-30")
    assert sp == ObsNoiseSpec(cash_lag=(0.0, 4.0), cash_sigma=0.05, income_sigma=0.05, tower_lag=(0, 30))
    assert sp.active and ObsNoiseSpec.parse(sp.text()) == sp
    assert ObsNoiseSpec.parse("cash_lag:2").cash_lag == (2.0, 2.0)
    assert not ObsNoiseSpec.parse("").active and ObsNoiseSpec.parse("").text() == ""
    for bad in ("lag:1", "cash_lag:3-1", "cash_sigma:0.5", "tower_lag:-1", "cash_sigma", "cash_sigma:0.1,cash_sigma:0.2"):
        with pytest.raises(ValueError):
            ObsNoiseSpec.parse(bad)


# ---------------------------------------------------------------------------------------------- planted Observations

def _pv(index: int, cash: float | None, income: float | None) -> PlayerView:
    return PlayerView(index=index, cash=cash, income=income, lives=150, powers=None, loadout_towers=None)


def _tv(tid: int, p1: int = 0, p2: int = 0) -> TowerView:
    return TowerView(id=tid, type_name="TackShooter", x=10.0 * tid, y=5.0, p1=p1, p2=p2, kind="tower",
                     targeting="first", ability_ready=None, sell_value=None)


def _obs(tick: int, cash: float | None, income: float | None, towers=()) -> Observation:
    def board(side, tw):
        return BoardView(side=side, map_side="left" if side == 0 else "right", towers=tw, bloons=(), collectables=(),
                         incoming_sends=())

    return Observation(player=0, tick=tick, time=tick / 60.0, round=1, round_phase="ROUND", next_round_in=None,
                       next_income_in=1.0, me=_pv(0, 650.0, 250.0), opponent=_pv(1, cash, income),
                       my_board=board(0, (_tv(900),)),
                       opponent_board=board(1, tuple(towers) if towers is not None else None), send_menu=(),
                       events=(), action_results=(), match_over=False, winner=None)


class _Seen:
    """A stand-in player that keeps what it was shown."""

    name = "seen"

    def __init__(self) -> None:
        self.seen: list[Observation] = []
        self.log_sink = None

    def reset(self, info) -> None:
        self.seen = []

    def act(self, obs):
        self.seen.append(obs)
        return ()

    def eval_report(self):
        return {"inner": True}


def _info(side: int = 0):
    from types import SimpleNamespace

    return SimpleNamespace(player=side)


def _run(spec: str, seq, *, seed: int = 11, side: int = 0) -> tuple[NoisyPlayer, _Seen]:
    inner = _Seen()
    p = NoisyPlayer(inner, spec, seed)
    p.reset(_info(side))
    for o in seq:
        p.act(o)
    return p, inner


def test_cash_lag_shows_the_history_value() -> None:
    seq = [_obs(t, 100.0 + t, 250.0 + t // 120) for t in range(0, 600, 6)]
    p, inner = _run("cash_lag:1-1", seq)
    assert p.cash_lag_ticks == 60 and p.tower_lag_ticks == 0
    for o, shown in zip(seq, inner.seen):
        cut = o.tick - 60
        src = max((s for s in seq if s.tick <= cut), key=lambda s: s.tick, default=seq[0])
        assert shown.opponent.cash == src.opponent.cash and shown.opponent.income == src.opponent.income
        assert shown.tick == o.tick and shown.me == o.me and shown.opponent_board == o.opponent_board
    assert inner.seen[-1].opponent.cash != seq[-1].opponent.cash  # the lag is planted (the true value differs)
    assert seq[-1].opponent.cash == 100.0 + 594  # the true Observations are untouched
    # the per-game draw: inside [0, 4] s, reproducible per (seed, side), not the same for every seed
    lags = {(s, side): _run("cash_lag:0-4", seq[:1], seed=s, side=side)[0].cash_lag_ticks
            for s in range(1, 9) for side in (0, 1)}
    assert all(0 <= v <= 240 for v in lags.values()) and len(set(lags.values())) > 1
    assert lags == {(s, side): _run("cash_lag:0-4", seq[:1], seed=s, side=side)[0].cash_lag_ticks
                    for s in range(1, 9) for side in (0, 1)}


def test_sigma_noise_reproducible_clipped_and_redrawn_on_change() -> None:
    vals = [100.0] * 5 + [180.0] * 4 + [None] * 2 + [180.0] * 3 + [260.0] * 3
    seq = [_obs(6 * i, c, 300.0 if i < 8 else 330.0) for i, c in enumerate(vals)]
    p, inner = _run("cash_sigma:0.05,income_sigma:0.05", seq)
    f_cash = [s.opponent.cash / o.opponent.cash if o.opponent.cash is not None else None
              for o, s in zip(seq, inner.seen)]
    assert [s.opponent.cash for s in inner.seen[9:11]] == [None, None]  # hidden stays hidden
    assert all(0.85 - 1e-12 <= f <= 1.15 + 1e-12 for f in f_cash if f is not None)
    assert len(set(f_cash[0:5])) == 1 and f_cash[0] != 1.0  # one draw while the true value holds
    assert len(set(f_cash[5:9])) == 1 and f_cash[5] != f_cash[0]  # re-drawn on the change
    assert p._cash.redraws == 3 and p._income.redraws == 2  # 100, 180, 260 (None between 180s is no change)
    f_inc = [s.opponent.income / o.opponent.income for o, s in zip(seq, inner.seen)]
    assert len(set(f_inc[:8])) == 1 and len(set(f_inc[8:])) == 1 and f_inc[0] != f_inc[8]
    # reproducible per (seed, side); another side or seed draws differently
    again = _run("cash_sigma:0.05,income_sigma:0.05", seq)[1]
    assert [s.opponent for s in again.seen] == [s.opponent for s in inner.seen]
    other = _run("cash_sigma:0.05,income_sigma:0.05", seq, side=1)[1]
    assert [s.opponent.cash for s in other.seen] != [s.opponent.cash for s in inner.seen]
    # the cash channel's draws do not depend on the income knob
    solo = _run("cash_sigma:0.05", seq)[1]
    assert [s.opponent.cash for s in solo.seen] == [s.opponent.cash for s in inner.seen]
    assert [s.opponent.income for s in solo.seen] == [o.opponent.income for o in seq]


def test_tower_lag_withholds_new_towers_and_upgrades() -> None:
    def towers(t):
        out = [_tv(1, p1=0 if t < 60 else 1)]  # tower 1 from the start, upgraded at tick 60
        if t >= 12:
            out.append(_tv(2))  # placed at tick 12
        if t < 96:
            out.append(_tv(3, p2=2))  # sold at tick 96
        return out

    seq = [_obs(t, 500.0, 250.0, towers(t)) for t in range(0, 180, 6)]
    p, inner = _run("tower_lag:30-30", seq)
    assert p.tower_lag_ticks == 30
    for o, shown in zip(seq, inner.seen):
        ids = [tv.id for tv in shown.opponent_board.towers]
        t = o.tick
        # a tower first seen at f is shown from f + 30 (towers 1 and 3 at tick 0, tower 2 at 12); a sold one is gone
        assert ids == ([1] if t >= 30 else []) + ([2] if t >= 42 else []) + ([3] if 30 <= t < 96 else []), (t, ids)
        if t >= 30:
            t1 = shown.opponent_board.towers[0]
            assert t1.p1 == (1 if t >= 90 else 0), (t, t1)  # the upgrade seen at 60 is shown from 90
            assert dataclasses.replace(t1, p1=0) == _tv(1)
        assert shown.opponent.cash == 500.0 and shown.my_board == o.my_board
    st = p.noise_row()
    assert st["towers_withheld"] > 0 and st["upgrades_withheld"] == len(range(60, 90, 6))
    # zero lag drawn = the board as observed; a hidden board stays hidden
    _, same = _run("tower_lag:0-0,cash_sigma:0.01", seq)
    assert [s.opponent_board for s in same.seen] == [o.opponent_board for o in seq]
    _, hid = _run("tower_lag:30-30", [_obs(0, 1.0, 1.0, None)])
    assert hid.seen[0].opponent_board.towers is None


def test_wrapper_is_transparent_and_reports() -> None:
    inner = _Seen()
    p = NoisyPlayer(inner, "cash_sigma:0.05", 3)
    p.log_sink = "sink"  # the Recorder sets attributes on its inner player: they reach the wrapped player
    assert inner.log_sink == "sink" and p.name == "seen" and p.inner is inner
    p.reset(_info(1))
    p.act(_obs(0, 100.0, 10.0))
    rep = p.eval_report()
    assert rep["inner"] is True
    row = rep["noise"]
    assert row["spec"] == "cash_sigma:0.05" and row["seed"] == 3 and row["side"] == 1 and row["observations"] == 1
    assert row["cash_redraws"] == 1 and row["cash_changed"] == 1 and len(row["digest"]) == 16
    # an empty spec builds no wrapper
    assert wrap(inner, "", 3) is inner and wrap(inner, None, 3) is inner and isinstance(wrap(inner, "cash_lag:1", 3),
                                                                                         NoisyPlayer)


# ------------------------------------------------------------------------------------------------------------ harness

@pytest.fixture(scope="module")
def cgd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _cfg(**kw):
    from bloonsim.eval.harness import EvalConfig

    return EvalConfig(**{**dict(bot="search:off", opponent="easy", maps=("park",), seed=5, rounds=6, max_games=2,
                                batch=2, workers=0, sprt_stop=False), **kw})


#: the records (``versions`` left out) of ``_cfg()`` on main ``6c7dbdd`` before the noise hooks;
#: re-record only with the engine digests (tests/conformance/golden_digests.json)
MAIN_RECORDS_SHA = "07d0bded2d285779"
MAIN_STATE_HASHES = [8552855621535464161, 1121818619077124472]


def _evaluate_tool():
    spec = importlib.util.spec_from_file_location("_tn_evaluate_tool", ROOT / "tools" / "evaluate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_evaluate_cli_noise_flags() -> None:
    from bloonsim.decision.config import preset
    from bloonsim.eval.harness import parse_spec

    ev = _evaluate_tool()
    assert ev.belief_noise_bot("search", None, "") == ("search", None)
    bot, beh = ev.belief_noise_bot("search", None, "cash:0.10,income:0.05")
    assert bot == "search:default,belief_noise=cash:0.1+income:0.05" and beh is None
    (_, params), = parse_spec(bot)
    assert preset(params["preset"]).belief_noise == "cash:0.1+income:0.05"
    bot2, beh2 = ev.belief_noise_bot("search:anytime", "test_alt", "cash:0.1")
    assert bot2 == "search:anytime,belief_noise=cash:0.1@test_alt" and beh2 is None
    with pytest.raises(ValueError):
        ev.belief_noise_bot("meta", None, "cash:0.1")
    a = ev._args(["--obs-noise", "cash_lag:0-4", "--obs-noise-opponent", "tower_lag:0-30", "--belief-noise", "cash:0.1"])
    assert (a.obs_noise, a.obs_noise_opponent, a.belief_noise) == ("cash_lag:0-4", "tower_lag:0-30", "cash:0.1")
    d = ev._args([])
    assert (d.obs_noise, d.obs_noise_opponent, d.belief_noise) == ("", "", "")


@pytest.mark.needs_game_data
def test_player_factory_wraps_only_with_a_spec(cgd) -> None:
    from bloonsim.eval.players import FACTORY, player
    from bloonsim.match.pool import PlayerSpec

    base = (("kind", "scripted"), ("strategy", "easy"))
    plain = player(PlayerSpec(factory=FACTORY, params=base), cgd)
    assert not isinstance(plain.inner, NoisyPlayer)
    empty = player(PlayerSpec(factory=FACTORY, params=base + (("obs_noise", ""), ("obs_noise_seed", 4))), cgd)
    assert not isinstance(empty.inner, NoisyPlayer)
    noisy = player(PlayerSpec(factory=FACTORY, params=tuple(sorted(base + (("obs_noise", "cash_sigma:0.05"),
                                                                           ("obs_noise_seed", 4))))), cgd)
    assert isinstance(noisy.inner, NoisyPlayer) and noisy.inner.seed == 4
    assert noisy.cfg is noisy.inner.inner.cfg and noisy.name == plain.name  # transparent to loadout() and labels
