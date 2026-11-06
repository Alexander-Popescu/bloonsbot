"""[E10 match 19] A held fix need bought now when the real field's scan fails and the cash covers it
(game_data/live_sessions/e10_match19_moab, r7): t8799-t8880 cash $434, need 'up:Bloonc#534.0->10 $250' (event,
needed by t8999) held 'fix hold ... until t8987' while the scan read 'loses 129 of 129 lives (dead at t9322)', then
101 / 104 of 129 (tolerance 15); bought at t8944, landed t9008, 90 lives lost in that rush. Stub players,
SearchPlayer's own _fix_step, no forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.actions import FixNeed
from bloonsim.decision.player import SearchPlayer

LABEL = "up:Bloonchipper#534.0->10"


class Act:
    def __init__(self, free):
        self.holds = []
        self.budget = NS(free=float(free))

    def hold(self, h):
        self.holds.append(h)
        return h


class P:
    _fix_step = SearchPlayer._fix_step

    def __init__(self, *, failing=True, dead=True, lost=129):
        self.behaviour = {"scan.on": True}
        self.orders: list[str] = []
        self.spend_stats: dict = {"fix_dropped": 0, "fix_expired": 0, "fix_held": 0}
        self.enact = NS(active=False)
        self.scfg = NS(fix_lead_ticks=12)
        self._need = FixNeed(cand=NS(label=LABEL, cost=250.0, kind="upgrade", actions=()), created=8700, expires=9600,
                             needed_by=8999, source="event")
        self._scan = NS(tick=8799, failing=failing, lost=lost, lives=129, dead=dead, error="", horizon=900,
                        death_tick=9322 if dead else None, max_loss=15)
        self.bought = 0

    def _scan_on(self):
        return True

    def _scan_param(self, key, default):
        return default

    def _payouts_until(self, now, tick):
        return 0

    def _farm1_keeps_reserve(self, obs, need):
        return False

    def _need_kept_hold(self, obs, need, act):
        return False

    def _buy_need(self, obs, act):
        self.bought += 1
        return True


def _obs(tick=8799):
    return NS(tick=tick, round=7, match_over=False, me=NS(cash=434.0, lives=129, income=0.0))


def test_due_early_when_scan_fails_and_affordable():
    p = P()
    act = Act(434)
    assert p._fix_step(_obs(8799), act) == "buy"
    assert p.bought == 1 and not act.holds
    assert p.orders == [f"t8799 r7 fix due early {LABEL} $250: the scan fails (loses 129 of 129) and the cash "
                        f"covers it (needed by t8999)"]
    assert p.spend_stats["fix_due_early"] == 1
    assert p._fix_step(_obs(8820), Act(434)) == "buy"  # once per need
    assert len(p.orders) == 1 and p.spend_stats["fix_due_early"] == 1


def test_hold_when_scan_holds():
    p = P(failing=False, dead=False, lost=3)
    act = Act(434)
    assert p._fix_step(_obs(8799), act) == "hold"
    assert p.bought == 0 and len(act.holds) == 1
    assert p.orders == [f"t8799 r7 fix hold {LABEL} $250 until t8987 (needed by t8999)"]
    assert "fix_due_early" not in p.spend_stats


def test_hold_when_not_affordable():
    p = P()
    act = Act(200)
    assert p._fix_step(_obs(8799), act) == "hold"
    assert p.bought == 0 and len(act.holds) == 1
    assert not any("due early" in o for o in p.orders)
