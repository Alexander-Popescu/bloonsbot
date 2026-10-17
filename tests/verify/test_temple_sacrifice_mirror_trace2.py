"""Temple sacrifice on a mirror: the victim stays until the owner's SOpponentSoldATower arrives.  [VERIFY]

Binary (ES §6.1e): ``CSacrificeTask::FireAt`` @0x100484556 counts every candidate and clears its sell flag (+0x145),
but sets the remove flag (+0x184) only when the task's player (game+0x1d0 -> +0x9c) is the screen's local slot
(``CGameScreen+0x308``, copied to +0x1070; -1 for a spectator; 0x1004847b9-0x1004847cb). The owner's
``CTowerManager::Process`` removes the victim after its Process (0x10016dede) and, +0x185 being the constructor's 1
(0x1002b1188), ``CGame::HandleEvent(CTowerRemovedEvent)`` @0x1002188a0 sends SOpponentSoldATower (event 16); a
mirror's handler @0x10021c7e4 sets +0x184, so the mirror drops the victim after its next Process.

Real trace ``battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace`` (spectating), slot 1: Super Monkey 924 becomes
the Temple (4/0) at tick 12249 while 926 (0/4, in range) is still listed (15 towers); 926 is gone at 12250. The
deriver's SellTower for 926 (action tick 12249) is that network event. The sim used to remove 926 in the upgrade
tick (14 towers at 12249) and rejected the SellTower.
"""

from __future__ import annotations

import pytest

from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace"
SLOT, OX = 1, 256.0
TEMPLE, VICTIM = 924, 926


@pytest.fixture(scope="module")
def trace(game_data_root):
    path = require_trace(trace_path(TRACE))
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import trace_setup

    tr = Trace.open(path)
    frames = {}
    for fr in tr.frames(SLOT):
        if fr.slot != SLOT:
            continue
        if fr.tick > 12250:
            break
        if fr.tick >= 12248:
            frames[fr.tick] = fr
    st = trace_setup(tr, load_game_data(game_data_root), fit_map=False)
    return frames, st, load_game_data(game_data_root, st.mode, st.ruleset)


def _tw(fr, tid):
    return next((t for t in fr.towers if t["id"] == tid and not t["removed"]), None)


def test_trace_victim_leaves_one_tick_after_the_temple(trace):
    F = trace[0]
    assert _tw(F[12248], TEMPLE)["ul0"] == 3 and _tw(F[12249], TEMPLE)["ul0"] == 4
    assert _tw(F[12249], VICTIM) is not None and len([t for t in F[12249].towers if not t["removed"]]) == 15
    assert _tw(F[12250], VICTIM) is None


def _match(trace, spectator: bool):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    F, st, gd = trace
    t, v = _tw(F[12248], TEMPLE), _tw(F[12248], VICTIM)
    lo = Loadout(("NinjaMonkey", "BananaFarm", "SuperMonkey"), ())
    cfg = MatchConfig(map_name=st.map_name, loadouts=(lo, lo), seed=0, map_sides=st.map_sides, mode=st.mode,
                      ruleset=st.ruleset, spectator=spectator)
    towers = (TowerSpec("SuperMonkey", float(t["x"]) - OX, float(t["y"]), (0, 0, 0)),
              TowerSpec("SuperMonkey", float(v["x"]) - OX, float(v["y"]), (1, 1, 1, 1)))
    ms = build_state(Scenario(config=cfg, round=10, time_into_round=0.0, natural_waves="none",
                              players=(PlayerSpec(1e6, 0, 100), PlayerSpec(1e6, 0, 100, towers=towers))), gd)
    m = Match.from_state(ms, gd)
    side = ms.sides[SLOT]
    temple = next(x for x in side.towers.values() if x.upgrade_seq == (0, 0, 0))
    victim = next(x for x in side.towers.values() if x.upgrade_seq == (1, 1, 1, 1))
    return m, side, temple, victim


def test_sim_spectator_keeps_the_victim_until_the_sold_input(trace):
    from bloonsim.match import actions as A

    m, side, temple, victim = _match(trace, spectator=True)
    m.submit(SLOT, [A.UpgradeTower(temple.id, 0)], at_tick=m.state.tick)
    m.step()  # the frame of the Temple (12249)
    assert temple.upgrade_seq == (0, 0, 0, 0) and victim.id in side.towers and len(side.towers) == 2
    m.submit(SLOT, [A.SellTower(victim.id)], at_tick=m.state.tick)  # SOpponentSoldATower (event 16)
    m.step()  # 12250
    assert victim.id not in side.towers
    assert all(r.accepted for r in m.state.action_results), m.state.action_results


def test_sim_authoritative_field_removes_the_victim_in_the_upgrade_tick(trace):
    from bloonsim.match import actions as A

    m, side, temple, victim = _match(trace, spectator=False)
    m.submit(SLOT, [A.UpgradeTower(temple.id, 0)], at_tick=m.state.tick)
    m.step()
    assert set(side.towers) == {temple.id}
