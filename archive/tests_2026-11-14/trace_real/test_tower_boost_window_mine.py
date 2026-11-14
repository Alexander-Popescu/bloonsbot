"""ROADMAP A6 (gap G3) and A7 (Tower Boost): the first Tower Boost window of trace 7, read from the trace and diffed.

Trace 7 (``battles_tv/btdb_20261017_163720_mine_Arena_m1``, Battles TV, mine), slot 0 uses Tower Boost in frame
10817 (tracker ``uses`` 0 -> 1, ``elapsed`` = dt in that frame: the use precedes the tick's tracker update).

**G3 (boosted tick count), as the trace shows it:**
* The ``CApplyTowerModifierTask`` is listed alive in frames 10817-11536 (720 frames) and with ``dead = 1`` in frame
  11537, the frame whose update takes ``elapsed`` from 11.999989 to 12.016655 (the power tracker, reset in the same
  frame, carries the same float32 sum). ``CApplyTowerModifierTask::Process`` @0x10039a3c4 ran 721 times (frames
  10817-11537, ``ticks_until(12.0)`` = 721) and removed the modifiers in its 721st run.
* ``CWeaponTaskManager::Process`` runs before ``CTowerManager::Process`` (ES §2.1), so the towers were boosted in
  the 720 frames 10817-11536: the activation frame itself (the Monkey Apprentice's three weapons fire in frame 10817
  at timers 0.55 / 1.35 / 1.82 s against boosted cooldowns 0.492 / 0.937 / 1.167 s; unboosted they would still be
  cooling) and not frame 11537. **720 boosted TOWERS phases, 721 modifier updates.**
* The sim does the same: ``ActivatePower`` in tick index 10816 (frame 10817), the ``TowerPower_Boost`` modifier task
  ends in the TASKS phase of tick index 11536 (frame 11537) after 721 ``elapsed += dt`` (12.016655), before TOWERS.

**Window diff (A7, the plan's measurement 2 cut to 11560):** ``diff --ignore player.cash --ignore player.income
--max-ticks 11560`` has no divergence: weapon ``state`` / ``timer`` / ``shots`` of every boosted tower on slot 0 on
every tick of the window, projectiles, both trackers, the three Red Hot Spikes uses (5433, 8204, 8836) and rounds 1-10.
Cash and income are mirror copies on a spectator (not compared). About 5 minutes.
"""

from __future__ import annotations

import pytest

from tests.conftest import needs_trace, trace_path

TRACE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
TB = "TowerPower_Boost"
USE_FRAME, END_FRAME = 10817, 11537


@needs_trace(TRACE)
def test_trace_shows_720_boosted_frames_and_721_modifier_updates():
    from bloonsim.constants import DT
    from bloonsim.f32 import f32
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import Names

    tr = Trace.open(str(TRACE))
    nm, cls = Names.of_trace(tr), tr.classes
    alive, dead, tracker = [], [], {}
    for fr in tr.frames(0):
        if fr.tick > END_FRAME + 3:
            break
        if fr.tick < USE_FRAME - 3:
            continue
        for p in fr.powers:
            if nm.power(p["key"]) == TB:
                tracker[fr.tick] = (float(p["elapsed"]), int(p["uses"]))
        mods = [t for t in fr.tasks if "CApplyTowerModifierTask" in cls.get(t["vtable"], "")]
        assert len(mods) <= 1, fr.tick
        if mods:
            (dead if mods[0]["dead"] else alive).append(fr.tick)
    assert tracker[USE_FRAME - 1][1] == 0 and tracker[USE_FRAME] == (float(DT), 1)
    assert alive == list(range(USE_FRAME, END_FRAME)) and len(alive) == 720
    assert dead == [END_FRAME]
    x = 0.0
    for _ in range(720):
        x = f32(x + DT)
    assert tracker[END_FRAME - 1][0] == x < 12.0 <= f32(x + DT) == tracker[END_FRAME][0]


def _record_tower_boost(log: dict[str, list]) -> object:
    """A monkeypatch hook: log the sim's TowerPower_Boost modifier tasks (creation tick, targets) and their end
    (tick, elapsed)."""
    from bloonsim.engine import modifiers

    fire, end = modifiers.fire_tower_modifier, modifiers.end_modifier_task

    def _fire(task, tctx):  # noqa: ANN001, ANN202
        mt = fire(task, tctx)
        if mt is not None and mt.power == TB:
            log["start"].append((tctx.ctx.tick, tctx.owner_player, len(mt.targets)))
        return mt

    def _end(side, ctx, task):  # noqa: ANN001, ANN202
        if getattr(task, "power", None) == TB and task.alive:
            log["end"].append((ctx.tick, float(task.elapsed)))
        return end(side, ctx, task)

    def hook(mp) -> None:  # noqa: ANN001
        mp.setattr(modifiers, "fire_tower_modifier", _fire)
        mp.setattr(modifiers, "end_modifier_task", _end)

    return hook


@pytest.mark.slow
@needs_trace(TRACE)
def test_mine_diff_clean_through_the_first_tower_boost_window(monkeypatch, capsys):
    from tests.trace_real._powers import accepted_power_uses, run_diff_capturing

    log: dict[str, list] = {"start": [], "end": []}
    args = [str(TRACE), "--ignore", "player.cash", "--ignore", "player.income", "--max-ticks", "11560"]
    cap = run_diff_capturing(args, monkeypatch, hooks=[_record_tower_boost(log)])
    out = capsys.readouterr().out
    assert cap.code == 0, out
    assert "NO DIVERGENCE" in out
    rep = cap.report
    assert rep.offset == 1 and rep.last_tick == 11560 and rep.rejected == []
    uses = accepted_power_uses(cap.match, rep.offset)
    assert [u for u in uses if u[1] == 0] == [(5433, 0, "TrackPower_RedHotSpikes"), (8204, 0, "TrackPower_RedHotSpikes"),
                                             (8836, 0, "TrackPower_RedHotSpikes"), (USE_FRAME, 0, TB)]
    # the sim's window: created in the use frame, ended in the TASKS phase of frame 11537 after 721 updates
    (start_tick, owner, n_targets), = log["start"]
    assert (start_tick + rep.offset, owner) == (USE_FRAME, 0) and n_targets >= 4
    (end_tick, elapsed), = log["end"]
    assert end_tick + rep.offset == END_FRAME and end_tick - start_tick == 720
    assert 12.0 <= elapsed < 12.0 + 0.017
