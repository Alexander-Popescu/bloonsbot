"""[E10 match 18] A robust kill dribbled out after the defence took its cash (game_data/live_sessions/
e10_match18_ceramic, r9): kill@t10924 '11xWhiteSpaced1+r|human|boost:exit' $1,782 robust, order issued t11165 (plan
15 s), 4 of 11 sends out by t11285; the scan failed for round 10 at t11346, the fix bought $500 at t11406
(up #634.0) and the reaction $2,050 at t11466 while the order hold stood; the other 7 sends went out from t12662 on
(29.6 s first to last), 6 of the predicted 125 lives taken. [kill.order_starved] such an order is cancelled: the
defence comes first, the dribble is not sent. Stub player, SearchPlayer's own methods, no forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.actions import Actuation, KillOrder
from bloonsim.decision.player import SearchPlayer
from bloonsim.match.actions import UpgradeTower
from bloonsim.players.scripted import _Budget, _Pending

KEY = "11xWhiteSpaced1+r|human|boost:exit"
SEND = 162.0  # one WhiteSpaced1+r


class P:
    _kill_order_starved = SearchPlayer._kill_order_starved
    _order_starved_on = SearchPlayer._order_starved_on
    _trust_think_on = SearchPlayer._trust_think_on

    def __init__(self, behaviour=None) -> None:
        self.behaviour = {"kill.resend": True} if behaviour is None else behaviour
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.kill_gate_stats: dict = {}
        self.rows: list = []
        self._kill_sig = "sig"
        self._kill = self.order = KillOrder(
            sends=[("WhiteSpaced1", False, True)] * 7, boost=True, boosted=True, created=11165, expires=12965,
            label=KEY, cost=1782.0, offsets=[141, 150, 300, 450, 600, 750, 900], issued=4, burst="pro", delay=0)

    def _dt(self) -> float:
        return 1.0 / 60.0

    def _send_cost(self, opt, camo, regrow):  # noqa: ANN001
        return opt.cost, camo, regrow

    def _option_row(self, obs, event, kind, key, gate, outcome="", cost=None, params=None):  # noqa: ANN001
        self.rows.append((event, kind, outcome))


def _step(p: P, tick: int, cash: float, bought: tuple = ()) -> tuple[bool, Actuation]:
    """One decision: rungs 1-2 bought ``bought`` ((kind, cost) pairs) from ``cash``, then the order's check."""
    obs = NS(tick=tick, round=9, send_menu=(NS(bloonset="WhiteSpaced1", unlocked=True, cost=SEND),))
    budget = _Budget(cash)
    out: list = []
    for kind, cost in bought:
        out.append(_Pending(UpgradeTower(634, 0), tick, kind, cost=cost))
        budget.spend(cost)
    act = Actuation(p, budget, out)
    return SearchPlayer._kill_order_starved(p, obs, p.order, act), act


def _lines(p: P) -> list[str]:
    return [o for o in p.orders if " kill.order_starved: " in o]


def test_defence_bought_and_next_send_late_cancels():
    """(a) 4 of 11 out, the fix's $500 (t11406) and the reaction's $2,050 (t11466): at t11526 the next send (planned
    t11306) is 3.7 s late and unaffordable: cancelled, one line, no order hold, the option ended."""
    p = P()
    assert _step(p, 11406, 600.0, (("upgrade", 500.0),))[0] is False  # 1.7 s late: inside the allowance
    assert _step(p, 11466, 2100.0, (("react", 2050.0),))[0] is False  # 2.7 s late
    ok, act = _step(p, 11526, 40.0)
    assert ok is True and p._kill is None and p._kill_sig is None and not act.holds
    lines = _lines(p)
    assert len(lines) == 1 and lines[0].startswith(f"t11526 r9 kill.order_starved: {KEY} cancelled after 4/11 sends: "
                                                   "next send 3.7 s late, $2550 taken by upgrade UpgradeTower #634.0")
    assert "(the defence comes first; the dribble is not sent)" in lines[0]
    assert p.kill_gate_stats["order_starved"] == 1 and p.rows[-1][0] == "end" and "starved" in p.rows[-1][2]


def test_waiting_for_a_payout_inside_the_allowance_goes_on():
    """(b) the defence bought, the order waits for the payout: inside SLIP_CANCEL_S, or affordable again once it
    lands: not cancelled."""
    p = P()
    assert _step(p, 11406, 600.0, (("upgrade", 500.0),))[0] is False
    assert _step(p, 11480, 20.0)[0] is False  # 2.9 s late, short: still inside the allowance
    assert _step(p, 11540, 400.0)[0] is False  # 3.9 s late but the payout pays the send: it goes out
    assert p._kill is not None and not _lines(p)


def test_no_defence_purchase_or_paced_only_goes_on():
    """(c) no defence purchase since the last send (the actuator / queue pace, a payout wait): not cancelled, even
    late; a purchase before the order's last send does not count (the tally restarts with each send)."""
    p = P()
    assert _step(p, 11700, 20.0)[0] is False  # 6.6 s late, short, nothing bought
    assert _step(p, 11701, 2300.0, (("upgrade", 2050.0),))[0] is False  # bought, but the send is affordable
    p.order.issued, p.order.sends, p.order.offsets = 5, p.order.sends[1:], p.order.offsets[1:]  # a send went out
    assert _step(p, 11800, 20.0)[0] is False  # the purchase was before that send
    assert p._kill is not None and not _lines(p)


def test_knob_off_keeps_the_rule_before():
    """(d) kill.order_starved false, or absent with kill.resend / kill.trust_think off (champion 0)."""
    for b in ({"kill.resend": True, "kill.order_starved": False}, {}):
        p = P(behaviour=b)
        assert _step(p, 11406, 600.0, (("upgrade", 500.0),))[0] is False
        assert _step(p, 11526, 40.0)[0] is False
        assert p._kill is not None and not _lines(p)
