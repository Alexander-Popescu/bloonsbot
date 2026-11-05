"""[E10 match 17] A robust affordable true kill declined 6 decisions (game_data/live_sessions/e10_match17_ceramic,
cards, r17). kill@18864 '4xLeadSpaced1+c|human|boost:exit' $792 robust on every reaction set ('income' included),
cash $1,550, his 150 lives, his board (Mortar 2-2, Ninja 4-1, Ninja 3-1) and $118 unchanged from t18804 to t19354:
- t18987 / t19170: the order was made, the send-time re-check dropped it ('income 95/150', 'income 108/150');
- t19048 / t19109 / t19231 / t19292: kill.resend held by the fix need up:BombTo#228.1->23, a $900 threat reserve
  (nothing bought, the scan of the real field holding); the gate note named 'a kill think in flight'.
tools/kill_truth.py --best 18987: a true kill (150/150 with his 10 recorded inputs). Stub players, SearchPlayer's
own methods, no forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.player import SearchPlayer

KEY = "4xLeadSpaced1+c|human|boost:exit"
BOARD = (("MortarTower", 2, 2), ("NinjaMonkey", 4, 1), ("NinjaMonkey", 3, 1))
SETS = {"income": "kill", "pro:0+income": "kill", "red_hot_spikes": "kill", "tower_boost": "kill",
        "save+tower_boost": "kill"}


class P:
    """The SearchPlayer methods under test on a planted state."""

    _recheck_overruled = SearchPlayer._recheck_overruled
    _think_current = SearchPlayer._think_current
    _trust_think_on = SearchPlayer._trust_think_on
    _need_reserve = SearchPlayer._need_reserve
    _kill_think_key = SearchPlayer._kill_think_key
    _kill_pos = SearchPlayer._kill_pos
    _kill_resend = SearchPlayer._kill_resend
    _kill_gate_note = SearchPlayer._kill_gate_note

    def __init__(self, *, need=None, scan_holds=True, behaviour=None, think_tick=18864, board=BOARD):
        self.behaviour = {"kill.resend": True, "kill.gate": True} if behaviour is None else behaviour
        self.orders: list[str] = []
        self.spend_stats: dict = {}
        self.kill_gate_stats: dict = {"sent": 0}
        self._pending = []
        self._counter = None
        self._kill_pending = None
        self._kill = None
        self._kill_busy = True
        self._danger_until = -1
        self._need = need
        self._fix_lethal = {}
        best = NS(plan=NS(key=KEY, cost=792.0), cost=792.0, robust=True, lives_taken=150, verdict="kill",
                  reactions=dict(SETS))
        self._kill_last = NS(kill=True, best=best, tick=think_tick)
        self._board = board
        self._kill_think_pos = {think_tick: (BOARD, 150, 0)}
        self._kill_last_pos = (BOARD, 150)
        self._scan = NS(error="", failing=not scan_holds, tick=18960, lives=150, lost=3, max_loss=12)
        self.started = 0

    def _scan_on(self):
        return True

    def _scan_param(self, key, default):
        return default

    def _dt(self):
        return 1.0 / 60.0

    def _obs_keys(self, obs):
        return {"opp_towers": self._board, "opp_lives": int(obs.opponent.lives), "n_acts": 0}

    def _responding(self, now):
        return False

    def _unheld_event(self, obs):
        return None

    def _start_kill(self, obs, res):
        self.started += 1
        self._kill = NS(label=res.best.plan.key)


def _obs(tick=18987, cash=1550.0, lives=150):
    return NS(tick=tick, round=17, me=NS(cash=cash, lives=150), opponent=NS(lives=lives))


def _need(source="threat", done=0):
    return NS(source=source, done=done, spent=0.0, cand=NS(label="up:BombTo#228.1->23", cost=900.0),
              state="react")


def _gate_lines(p):
    return [o for o in p.orders if " kill.gate: " in o]


def test_recheck_conflict_with_a_current_think_sends():
    """t18987: the re-check's 'income 95/150' against the think 123 ticks old on the same board, lives and powers
    that judged 'income' a kill: the order goes out, one kill.gate line."""
    p = P(need=_need())
    k = NS(label=KEY, cost=792.0)
    assert SearchPlayer._recheck_overruled(p, _obs(), k, "income", 95, 150) is True
    lines = _gate_lines(p)
    assert len(lines) == 1 and "sent " + KEY in lines[0] and "over the send-time re-check (income 95/150)" in lines[0]
    assert p.spend_stats["kill_recheck_overruled"] == 1


def test_busy_think_resends_a_current_verdict():
    """(1) a think in flight, no need: the finished robust verdict goes out (kill.resend)."""
    p = P()
    assert SearchPlayer._kill_resend(p, _obs(19048, 1670.0)) is True
    assert p.started == 1 and any("kill.resend:" in o for o in p.orders)


def test_threat_reserve_does_not_hold_the_kill():
    """(2) t19048: the $900 threat reserve (nothing bought, the scan holds) no longer declines the kill; the need
    stays."""
    need = _need()
    p = P(need=need)
    assert SearchPlayer._kill_resend(p, _obs(19048, 1670.0)) is True
    assert p._need is need
    lines = _gate_lines(p)
    assert len(lines) == 1 and "over the threat reserve up:BombTo#228.1->23 $900" in lines[0]


def test_scan_need_or_failing_scan_still_comes_first():
    """(3) a scan-sourced need, a threat need under a failing forecast, a need under way, a lethal forecast: the
    rule before (declined)."""
    for kw in ({"need": _need("scan")}, {"need": _need(), "scan_holds": False}, {"need": _need(done=1)}):
        p = P(**kw)
        assert SearchPlayer._kill_resend(p, _obs(19048, 1670.0)) is False and p.started == 0
    p = P(need=_need())
    p._fix_lethal = {"up:BombTo#228.1->23": True}
    assert SearchPlayer._kill_resend(p, _obs(19048, 1670.0)) is False
    p = P(need=_need("scan"))
    SearchPlayer._kill_gate_note(p, _obs(19048, 1670.0))
    assert "fix need up:BombTo#228.1->23 (scan: comes before the kill)" in _gate_lines(p)[-1]


def test_stale_or_moved_verdict_is_declined():
    """(4) his board changed, the think too old, a frozen failure, a set the think did not judge a kill, the
    knob off, the cost over the free cash: the re-check's drop / the decline stands."""
    k = NS(label=KEY, cost=792.0)
    moved = P(board=BOARD + (("SuperMonkey", 0, 0),))
    assert SearchPlayer._recheck_overruled(moved, _obs(), k, "income", 95, 150) is False
    assert SearchPlayer._kill_resend(P(board=BOARD + (("SuperMonkey", 0, 0),)), _obs(19048)) is False
    old = P(think_tick=18000)
    old._kill_think_pos = {18000: (BOARD, 150, 0)}
    assert SearchPlayer._recheck_overruled(old, _obs(), k, "income", 95, 150) is False
    assert SearchPlayer._recheck_overruled(P(), _obs(), k, "frozen", 95, 150) is False
    assert SearchPlayer._recheck_overruled(P(), _obs(), k, "sell_buy", 95, 150) is False
    assert SearchPlayer._recheck_overruled(P(behaviour={"kill.trust_think": False}), _obs(), k, "income", 95,
                                           150) is False
    assert SearchPlayer._kill_resend(P(), _obs(19048, 700.0)) is False
    assert not _gate_lines(moved)
