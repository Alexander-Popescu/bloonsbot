"""[overhaul v2] The enactor guard in ``LiveLoop._issue`` (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §5).

A PlaceTower / UpgradeTower / SellTower / SendBloons / ActivatePower leaves the loop only with a valid plan token
(``search.root.make_token`` / ``stamp`` by the root; ``token_of`` / ``verify`` here); CollectAt /
SetTargeting / TowerCommand / UseAbility are free, and a farm placement / tier is exempt (farms first, counted as
``guard_farm``). A refused action is never submitted: the request's ``guard_refused``, the row's key, one note per
(decision, kind), the summary's total. The early path and the kill burst go through the same check.

No feed, no game data: a ``LiveLoop`` around a stub feed and a ``FakeEnactor``, ``_decide`` called directly with a
stub player (the pattern of ``tests/live/test_loop_reactions.py::test_stop_reason_lives_and_match_over``).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.search import root as inv
from bloonsim.live import enact as E
from bloonsim.match import actions as A


class _Player:
    """A decision side returning ``acts`` (and ``info``) every decision; ``early`` goes out first (the reaction
    policy's ``early_submit`` path)."""

    def __init__(self, acts, info=None, early=()):
        self.acts = list(acts)
        self.info = dict(info or {})
        self.early = list(early)
        self.issue = None  # LiveLoop sets it to its _issue_early

    def decide(self, req):
        if self.early:
            self.issue(self.early)
        return list(self.acts), dict(self.info)


class _GapEnactor(E.FakeEnactor):
    """A FakeEnactor whose submit takes the decision's gap (the burst schedule), recorded per action."""

    def __init__(self, **kw):
        super().__init__(threaded=False, **kw)
        self.gaps: list[tuple[object, float | None]] = []

    def submit(self, action, *, tick, obs=None, decision=0, early=False, gap_s=None):
        self.gaps.append((action, gap_s))
        return super().submit(action, tick=tick, obs=obs, decision=decision, early=early)


def _obs(tick=6000, towers=()):
    return SimpleNamespace(tick=tick, round=8, match_over=False, me=SimpleNamespace(lives=150),
                           opponent=SimpleNamespace(lives=150), my_board=SimpleNamespace(towers=tuple(towers)))


def _run(player, enactor=None, obs=None, seq=1):
    from bloonsim.live.loop import DecisionRequest, LiveLoop

    fake = enactor or E.FakeEnactor(threaded=False)
    loop = LiveLoop(SimpleNamespace(clock=lambda: 0.0), player, fake, realtime=False, warm_up=False,
                    screen_probe=False, aim=False)
    req = DecisionRequest(seq=seq, kind="periodic", obs=obs or _obs(), fork=None, since=5994, deadline=None,
                          t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)
    loop._decide(req)
    return loop, fake, req, loop.log.rows[-1]


def _stamped(seq, label, actions):
    acts = list(actions)
    tok = inv.make_token(seq, label, acts)
    out = inv.stamp(acts, tok)
    return list(out) if out is not None else acts


def test_an_unstamped_placement_is_refused_and_never_submitted():
    place = A.PlaceTower("Bloonchipper", 60.0, 100.0)
    loop, fake, req, row = _run(_Player([place, A.PlaceTower("Bloonchipper", 70.0, 100.0)]))
    assert fake.submitted == []
    assert req.guard_refused == 2 and row["guard_refused"] == 2 and row["actions"] == 0
    note = "t6000 d1 guard: refused PlaceTower(Bloonchipper) (no plan token)"
    assert loop.result_notes == [note], "one note per (decision, kind)"
    assert row["guard"] == [note]
    assert loop.summary()["guard_refused"] == 2


def test_a_stamped_placement_is_submitted():
    acts = _stamped(1, "new:Bloonchipper", [A.PlaceTower("Bloonchipper", 60.0, 100.0)])
    loop, fake, req, row = _run(_Player(acts))
    assert [t.action for t in fake.submitted] == acts
    assert req.guard_refused == 0 and row["guard_refused"] == 0 and row["guard"] == []
    assert loop.result_notes == []


def test_a_farm_without_a_token_is_exempt():
    farm = A.PlaceTower("BananaFarm", 70.0, 98.0)
    tier = A.UpgradeTower(62, 0)  # the standing farm #62 (its type read off our board)
    chip_up = A.UpgradeTower(534, 0)  # a Bloonchipper tier: not exempt
    obs = _obs(towers=[SimpleNamespace(id=62, type_name="BananaFarm"), SimpleNamespace(id=534,
                                                                                         type_name="Bloonchipper")])
    loop, fake, req, row = _run(_Player([farm, tier, chip_up]), obs=obs)
    assert [t.action for t in fake.submitted] == [farm, tier]
    assert row["guard_farm"] == 2 and loop.summary()["guard_farm"] == 2
    assert row["guard_refused"] == 1
    assert loop.result_notes == ["t6000 d1 guard: refused UpgradeTower(#534 Bloonchipper) (no plan token)"]


def test_free_kinds_need_no_token():
    acts = [A.SetTargeting(534, "Strong"), A.CollectAt(x=31.0, y=144.0), A.UseAbility(3),
            A.TowerCommand(3, "x")]
    loop, fake, req, row = _run(_Player(acts))
    assert [t.action for t in fake.submitted] == acts
    assert row["guard_refused"] == 0 and row["guard_farm"] == 0


def test_a_stamped_burst_keeps_its_gaps_and_an_unstamped_send_is_dropped():
    boost = "BloonPower_ImprovedBoost"
    schedule = [(6000, "power", boost), (6012, "send", "MoabGroup1"), (6045, "send", "ZebraGroup1")]
    burst = _stamped(1, "send:1xMoabGroup1|boost", [A.ActivatePower(boost), A.SendBloons("MoabGroup1"),
                                                    A.SendBloons("ZebraGroup1")])
    stray = A.SendBloons("RedGroup1")  # unstamped: refused, the burst's gaps unchanged
    gap = _GapEnactor()
    loop, fake, req, row = _run(_Player(burst + [stray], info={"burst": schedule}), enactor=gap)
    # [W8] the burst is ONE transaction on the Runner, which holds the cadence: the boost goes now, each send at its
    # offset from the transaction's start (12 / 45 ticks: 0.2 s / 0.75 s), the clock here never moves past t0
    tx = loop.tx_runner.active()
    assert [s.action for s in tx.steps] == burst and [s.offset_ticks for s in tx.steps] == [0, 12, 45]
    assert [t.action for t in fake.submitted] == burst[:1]
    assert row["guard_refused"] == 1
    assert loop.result_notes[0] == "t6000 d1 guard: refused SendBloons(RedGroup1) (no plan token)"


def test_the_early_path_goes_through_the_guard():
    ok = _stamped(1, "power:MonkeyGlue", [A.ActivatePower("MonkeyGlue")])
    loop, fake, req, row = _run(_Player([], early=[A.SellTower(64)] + ok))
    assert [t.action for t in fake.submitted] == ok and [t.early for t in fake.submitted] == [True]
    assert row["guard_refused"] == 1 and row["early"] == 1
    assert loop.result_notes == ["t6000 d1 guard: refused SellTower(#64) (no plan token)"]
