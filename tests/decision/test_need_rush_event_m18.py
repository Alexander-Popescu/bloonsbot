"""[E10 match 18] The scan need dropped inside his rush (game_data/live_sessions/e10_match18_ceramic, r7): t7801 'fix
need new:MonkeyEn $450 by t7801 (scan: field)' (cash $268), his GreenGroup1 rush event open since t7703 (first spawn
t6212, again t8040 $2,670); t7861 one holding forecast (loses 5 of 136, tolerance 15) -> 'fix dropped new:MonkeyEn:
the scan at t7861 holds without it', the eco spent $325 (t7861-t7929), t7954 loses 31, 58 lives lost in r7, 54 in
r8. [scan.need_keep_rush] the need is kept (its cost held, nothing bought) while the rush event is open. Stub players,
SearchPlayer's own methods, no forks."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.actions import FixNeed
from bloonsim.decision.player import SearchPlayer

LABEL = "new:MonkeyEngineer"


class Act:
    def __init__(self):
        self.holds = []

    def hold(self, h):
        self.holds.append(h)
        return h


class P:
    _scan_step = SearchPlayer._scan_step
    _fix_step = SearchPlayer._fix_step
    _drop_need = SearchPlayer._drop_need
    _need_keep_rush_on = SearchPlayer._need_keep_rush_on
    _rush_open_since = SearchPlayer._rush_open_since
    _scan_need_keep = SearchPlayer._scan_need_keep
    _need_kept_hold = SearchPlayer._need_kept_hold

    def __init__(self, *, rush_end=7840, behaviour=None, done=0, failing=False):
        self.behaviour = {"scan.on": True} if behaviour is None else behaviour
        self.orders: list[str] = []
        self.spend_stats: dict = {"fix_dropped": 0, "fix_expired": 0}
        self.scan_log: list = []
        self.enact = NS(active=False)
        self.rush = NS(cluster=[(6212, 6500, "GreenGroup1", 790.0, 60), (7600, rush_end, "GreenGroup1", 790.0, 60)],
                       fired_cost=2370.0, gap_ticks=180)
        self._need = FixNeed(cand=NS(label=LABEL, cost=450.0, kind="place", actions=()), created=7801, expires=9001,
                             needed_by=7801, source="scan", done=done)
        self._scan = NS(tick=7861, failing=failing, lost=5, lives=136, dead=False, error="", horizon=900,
                        death_tick=None)
        self._scan_sig = "sig"
        self._scan_fail_since = None
        self._scan_busy = False

    def _scan_on(self):
        return True

    def _scan_sig_of(self, obs):
        return "sig"

    def _scan_param(self, key, default):
        return default

    def _scan_track(self, obs, cur):
        return None

    def _scan_field_text(self, obs):
        return "field 89 bloons RBE 179"

    def _option_row(self, *a, **k):
        return None

    def _farm1_keeps_reserve(self, obs, need):
        return False


def _obs(tick=7861):
    return NS(tick=tick, round=7, match_over=False, me=NS(cash=268.0, lives=136))


def _kept(p):
    return [o for o in p.orders if "need kept:" in o]


def test_kept_while_rush_event_open_and_held():
    p = P()
    p._scan_step(_obs(7861))
    p._scan_step(_obs(7880))
    assert p._need is not None and p._need.cand.label == LABEL
    assert _kept(p) == [f"t7861 r7 need kept: {LABEL} $450 (scan held at t7861 but a rush event is open since t6212: "
                        f"his sends still arriving)"]
    assert not any("fix dropped" in o for o in p.orders)
    act = Act()
    assert p._fix_step(_obs(7905), act) == "hold"
    assert [(h.reason, h.amount, h.source) for h in act.holds] == [("need", 450.0, LABEL)]
    # the scan fails again: no longer a reserve, the defend path (buy) takes it
    p._scan = NS(tick=7954, failing=True, lost=31, lives=136, dead=False, error="", horizon=900, death_tick=None)
    p._scan_step(_obs(7954))
    assert p._need_kept is None and p._need is not None


def test_dropped_when_rush_event_closed():
    p = P(rush_end=7600)  # his last wave ended 261 ticks ago (> gap 180)
    p._scan_step(_obs(7861))
    assert p._need is None
    assert any(o.endswith(f"fix dropped {LABEL}: the scan at t7861 holds without it") for o in p.orders)
    assert not _kept(p)


def test_knob_off_drops():
    p = P(behaviour={"scan.on": True, "scan.need_keep_rush": False})
    p._scan_step(_obs(7861))
    assert p._need is None and not _kept(p)


def test_expired_and_bought():
    p = P()
    p._scan_step(_obs(7861))
    assert p._need is not None
    act = Act()
    assert p._fix_step(_obs(9002), act) == ""
    assert p._need is None and p._need_kept is None and not act.holds
    assert any(o.endswith(f"fix dropped {LABEL}: expired") for o in p.orders)
    q = P(done=1)  # partly bought: the rule before (kept, not a 'need kept' reserve)
    q._scan_step(_obs(7861))
    assert q._need is not None and not _kept(q)
