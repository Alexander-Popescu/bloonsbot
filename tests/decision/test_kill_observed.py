"""[kill.observed_profile] e10_match11: he made 0 purchases in any rush window all match, yet the send-time re-check's
``income`` set dropped the $810 5xWhiteSpaced1+r kill at t10095 (123/149) and r9-r15 kills were held "fragile".
The kill finder's robust sets are weighted by the opponent's observed rush responses (``opponent.ResponseProfile``,
``killfinder.observed_filter``): a purchase reaction he never showed in >= 2 rush windows is skipped; fewer windows
keep the pro-dataset prior; a kind he showed once is kept. Fake finder (no fork): fast."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import killfinder
from bloonsim.decision.killfinder import KillFinder, observed_filter, recheck_order
from bloonsim.decision.opponent import ResponseProfile
from bloonsim.match.actions import SendBloons

BUY_SETS = ("income", "save", "up1")


class _FakeKF(KillFinder):
    """robust_sets / observed filtering of the real class; ``run``: every set with a purchase reaction holds (he
    buys a Chipper with the income model), anything else (frozen, sell_buy, powers) kills."""

    def __init__(self, state, side, gd, **kw):  # noqa: ANN001, ARG002
        self.reactions = tuple(kw.get("reactions", ()))
        self.robust_mode = kw.get("robust_mode", "joint")
        self.places = True
        self.defender_forks = 0
        self.pro_responses = {"": ((("upgrade", "Bloonchipper"),), (("place", "Bloonchipper"),))}
        self.set_profile(kw.get("observed_profile"))

    def run(self, plan, rs, leak_hint=None):  # noqa: ANN001, ARG002
        held = any(r in BUY_SETS or r.startswith("pro:") for r in rs)
        return SimpleNamespace(verdict="held" if held else "kill", lives_taken=123 if held else 149,
                               lives_before=149, leak_tick=10119)

    def close(self) -> None:
        pass


def _state(cash: float) -> SimpleNamespace:  # his cash below the income set's cheapest purchase ($100 < $250)
    return SimpleNamespace(players=[SimpleNamespace(cash=5000.0), SimpleNamespace(cash=cash)])


def _recheck(monkeypatch: pytest.MonkeyPatch, profile) -> tuple[bool, str, int, int]:  # noqa: ANN001
    monkeypatch.setattr(killfinder, "KillFinder", _FakeKF)
    return recheck_order(_state(100.0), 1, None, [("WhiteSpaced1", False, True)] * 5, [0, 10, 25, 195, 204], 0,
                         10095, reactions=("tower_boost", "sell_buy", "income"), robust_mode="single",
                         observed_profile=profile)


def _obs(tick: int, *, sends: int = 0, cost: float = 0.0, towers=(), powers: int = 0,  # noqa: ANN001
         name: str = "WhiteSpaced1", regrow: bool = True) -> SimpleNamespace:
    res = tuple(SimpleNamespace(action=SendBloons(name, regrow=regrow), accepted=True, player=0,
                                info={"cost": cost / sends}) for _ in range(sends)) if sends else ()
    tv = tuple(SimpleNamespace(id=t[0], p1=t[1], p2=t[2], kind="tower", type_name=t[3] if len(t) > 3 else "")
               for t in towers)
    ev = tuple(SimpleNamespace(kind=SimpleNamespace(value="power_activated"), player=1) for _ in range(powers))
    return SimpleNamespace(tick=tick, action_results=res, send_menu=(), events=ev,
                           opponent_board=SimpleNamespace(towers=tv, incoming_sends=None))


def _profile(windows: int, buy_in: int | None = None) -> ResponseProfile:
    """``windows`` rush windows of 5 sends ($810) each 1200 ticks apart; his board 2 towers, never changed except
    one upgrade inside window ``buy_in``."""
    p = ResponseProfile(me=0)
    board = [(1, 2, 0), (2, 0, 1)]
    p.update(_obs(100, towers=board))
    for i in range(windows):
        t0 = 1000 + 1200 * i
        p.update(_obs(t0, sends=5, cost=810.0, towers=board))
        if buy_in == i:
            board = [(1, 3, 0), (2, 0, 1)]
        p.update(_obs(t0 + 300, towers=board))
        p.update(_obs(t0 + 700, towers=board))  # the window closed (600 ticks)
    p.update(_obs(1000 + 1200 * windows + 700, towers=board))
    return p


def test_profile_counts_rush_windows_only() -> None:
    p = ResponseProfile(me=0)
    p.update(_obs(100, towers=[(1, 0, 0)]))
    p.update(_obs(200, sends=1, cost=75.0, towers=[(1, 0, 0)]))  # an eco send below min_cost: no rush window
    p.update(_obs(900, towers=[(1, 1, 0)]))
    assert p.kw()["windows"] == 0
    q = _profile(3)
    assert q.kw() == {"windows": 3, "min_windows": 2, "shown": (), "buys_per_window": 0.0, "eco_windows": 0}
    assert _profile(3, buy_in=1).kw()["shown"] == ("buy",)


def _rbe(name: str) -> float:  # stub RBE per send (the live player uses reactions.send_rbe on the game data)
    return {"GreenGroup1": 18.0, "RainbowGroup1": 470.0}.get(name, 0.0)


def test_pure_eco_window_is_not_a_rush_window() -> None:
    """E10 match 11: 7 'rush windows' before r16 were our Green / Yellow eco stream ($511-$1,545 per 600 ticks) and
    his build order counted as responses. By the reaction classifier's rule (every send a plain eco group, RBE under
    eco_stream_max_rbe 620 within 480 ticks) such a window is no test of him: not counted, the pro prior stays."""
    p = ResponseProfile.from_knob(0, {"min_windows": 2}, eco_max_rbe=620.0)
    p.rbe_of = _rbe
    board = [(1, 0, 0, "Bloonchipper")]
    p.update(_obs(100, towers=board))
    for i in range(3):  # three $900 windows of 15 GreenGroup1, a Chipper tier bought in each
        t0 = 1000 + 1200 * i
        p.update(_obs(t0, sends=15, cost=900.0, towers=board, name="GreenGroup1", regrow=False))
        board = [(1, i + 1, 0, "Bloonchipper")]
        p.update(_obs(t0 + 300, towers=board))
        p.update(_obs(t0 + 700, towers=board))
    kw = p.kw()
    assert kw["windows"] == 0 and kw["eco_windows"] == 3 and kw["shown"] == ()
    # a regrow Rainbow window (not a plain eco group, RBE over the cap) is a rush window
    for i in range(2):
        t0 = 6000 + 1200 * i
        p.update(_obs(t0, sends=5, cost=2750.0, towers=board, name="RainbowGroup1", regrow=True))
        p.update(_obs(t0 + 700, towers=board))
    assert p.kw()["windows"] == 2 and p.kw()["eco_windows"] == 3
    # eco group names alone but RBE at the cap within 480 ticks: a rush (40 x 18 = 720 >= 620)
    q = ResponseProfile.from_knob(0, {}, eco_max_rbe=620.0)
    q.rbe_of = _rbe
    q.update(_obs(100, sends=40, cost=2400.0, name="GreenGroup1", regrow=False))
    q.update(_obs(800))
    assert q.kw()["windows"] == 1 and q.kw()["eco_windows"] == 0


def test_farm_buys_are_not_responses() -> None:
    """A Banana Farm placement or tier inside a rush window is economy, never a response (E10 match 11: Farm 2-0 at
    t7201 and a new farm at t8137 counted as 'buy'); a defence tier still counts."""
    p = ResponseProfile(me=0)
    board = [(1, 0, 0, "BananaFarm"), (2, 0, 0, "Bloonchipper")]
    p.update(_obs(100, towers=board))
    for i in range(2):
        t0 = 1000 + 1200 * i
        p.update(_obs(t0, sends=5, cost=810.0, towers=board))
        board = [(1, i + 1, 0, "BananaFarm")] + board[1:] + [(10 + i, 0, 0, "BananaFarm")]  # a tier + a new farm
        p.update(_obs(t0 + 300, towers=board))
        p.update(_obs(t0 + 700, towers=board))
    kw = p.kw()
    assert kw["windows"] == 2 and kw["shown"] == () and kw["buys_per_window"] == 0.0
    p.update(_obs(4000, sends=5, cost=810.0, towers=board))
    board = [board[0], (2, 1, 0, "Bloonchipper")] + board[2:]  # a Chipper tier: a response
    p.update(_obs(4300, towers=board))
    p.update(_obs(4700, towers=board))
    assert p.kw()["windows"] == 3 and p.kw()["shown"] == ("buy",)


def test_no_purchases_in_three_windows_skips_income_kill_stays_robust(monkeypatch: pytest.MonkeyPatch) -> None:
    """(a) 0 purchases in 3 rush windows and his cash below the income set's price: income / save / up1 / pro sets
    skipped, sell_buy and the powers kept, the re-check passes and names the skipped sets."""
    prof = _profile(3).kw()
    ok, why, taken, lives = _recheck(monkeypatch, prof)
    assert ok and (taken, lives) == (149, 149)
    assert "kill.observed_profile" in why and "income" in why and "3 rush windows" in why
    sets, notes = observed_filter((("tower_boost",), ("sell_buy",), ("income",), ("save", "tower_boost"),
                                   ("up1", "tower_boost"), ("pro:0", "income")), prof)
    assert sets == (("tower_boost",), ("sell_buy",)) and len(notes) == 4


def test_fewer_than_two_windows_keeps_the_prior(monkeypatch: pytest.MonkeyPatch) -> None:
    """(b) one rush window seen: the pro-dataset sets apply, the income set still drops the order."""
    prof = _profile(1).kw()
    assert prof["windows"] == 1
    ok, why, taken, _ = _recheck(monkeypatch, prof)
    assert not ok and why == "income" and taken == 123
    ok0, why0, _, _ = _recheck(monkeypatch, None)  # no profile at all: the rule before
    assert not ok0 and why0 == "income"


def test_a_kind_shown_once_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """(c) he bought once in 3 windows: the income set (and save / up1 / pro) stays a robustness requirement."""
    prof = _profile(3, buy_in=1).kw()
    ok, why, _, _ = _recheck(monkeypatch, prof)
    assert not ok and why == "income"
    sets, notes = observed_filter((("sell_buy",), ("income",), ("save",)), prof)
    assert sets == (("sell_buy",), ("income",), ("save",)) and not notes


def test_joint_mode_strips_reactions_and_empty_sets_drop() -> None:
    prof = {"windows": 2, "min_windows": 2, "shown": ()}
    joint = ("tower_boost", "sell_buy", "income", "powers")
    sets, _ = observed_filter((joint, ("tower_boost", "income", "powers")), prof)
    assert sets == (("tower_boost", "sell_buy", "powers"), ("tower_boost", "powers"))
    assert observed_filter((("income",),), prof)[0] == ()
    # keep=() lets sell_buy go too when he never sold nor bought
    assert observed_filter((("sell_buy",),), {**prof, "keep": ()})[0] == ()
    assert observed_filter((("sell_buy",),), {**prof, "keep": (), "shown": ("sell",)})[0] == (("sell_buy",),)
