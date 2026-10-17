"""[spectator] A mirror's tower upgrade takes the owner's tower RNG from the network message.  [VERIFY]

Battles TV trace ``battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace`` (spectating: both fields are mirrors),
slot 0, Monkey Apprentice real id 933. At tick 4288 it goes 2/0 -> 2/1 (Fireball, new weapon slot 3) and its RNG
jumps from 1028631150 to 1422677447, 25 MINSTD steps, in a frame where no weapon fires (shot counts unchanged). The
sim stepped once (the authoritative upgrade rule) and diverged on ``towers[0].rng``.

Binary: the owner's ``CGame::HandleEvent(CTowerUpgradedEvent)`` @0x100218904 steps the RNG only on its own
(authoritative, +0xe10 == 0, @0x100218911) game and sends ``SOpponentUpgradedATower`` (event 17) with the new state at
+0x14 (@0x1002189d4). The mirror's ``CNetworkGameController::HandleEvent<17>`` @0x10021c83c upgrades the tower
(``CTowerManager::UpgradeTower`` @0x10021c9fb; the CTowerUpgradedEvent handler returns on the mirror), then sets
``tower+0x330`` to the message value mod 2^31-1 (0 -> 1) and copies it to the +0x128 sub-objects
(0x10021ce6c-0x10021ced9). Owner and mirror RNGs drift apart, so the value is an input: ``UpgradeTower.rng_state``,
derived from the frame's RNG in spectator mode.
"""

from __future__ import annotations

import pytest

from bloonsim.match import actions as A
from tests.conftest import require_trace, trace_path

TRACE = "battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace"
TID, SLOT, T_UP = 933, 0, 4288
RNG_BEFORE, RNG_AFTER = 1028631150, 1422677447
M = 2147483647


def _steps(a: int, b: int, limit: int = 1000) -> int | None:
    x = a
    for n in range(limit):
        if x == b:
            return n
        x = x * 48271 % M
    return None


@pytest.fixture(scope="module")
def trace():
    from bloonsim.trace.reader import Trace

    return Trace.open(require_trace(trace_path(TRACE)))


@pytest.fixture(scope="module")
def frames(trace):
    out = {}
    for fr in trace.frames(SLOT):
        if fr.tick > T_UP + 1:
            break
        if fr.tick >= T_UP - 1:
            out[fr.tick] = next(t for t in fr.towers if t["id"] == TID)
    return out


def test_real_upgrade_jumps_25_steps_with_nothing_fired(frames):
    a, b = frames[T_UP - 1], frames[T_UP]
    assert (a["ul0"], a["ul1"], b["ul0"], b["ul1"]) == (2, 0, 2, 1)
    assert (int(a["rng"]), int(b["rng"])) == (RNG_BEFORE, RNG_AFTER)
    assert _steps(RNG_BEFORE, RNG_AFTER) == 25  # not the authoritative single step
    shots = {w["slot"]: w["shots"] for w in a["weapons"]}
    assert all(w["shots"] == shots.get(w["slot"], 0) for w in b["weapons"])  # no weapon fired in that frame
    assert int(frames[T_UP + 1]["rng"]) == RNG_AFTER


def test_spectator_upgrades_carry_the_frame_rng(trace, gd):
    from bloonsim.trace import inputs as I
    from bloonsim.trace.view import Names

    def head():
        for fr in trace.frames():
            if fr.tick > T_UP:
                return
            yield fr

    acts, _ = I.derive_actions(head(), lambda: Names.of_trace(trace), gd, spectator=True)
    up = [(a.tick, a.player, a.action) for a in acts if isinstance(a.action, A.UpgradeTower)]
    assert up[-1] == (T_UP, SLOT, A.UpgradeTower(-1, 1, rng_state=RNG_AFTER))  # the Apprentice is slot 0's 1st tower
    assert all(a.rng_state is not None for _, _, a in up)
    acts, _ = I.derive_actions(head(), lambda: Names.of_trace(trace), gd)  # authoritative: no rng_state
    assert all(a.action.rng_state is None for a in acts if isinstance(a.action, A.UpgradeTower))


def _apprentice_match(spectator: bool, frames, trace):
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.trace.diff import rect_xform

    gd = load_game_data(None, "Arena", "Default")
    lo = Loadout(("MonkeyApprentice", "BananaFarm", "GlueGunner", "HeliPilot"))
    cfg = MatchConfig(map_name="mine", loadouts=(lo, lo), seed=0, mode="Arena", ruleset="Default",
                      lottery_tower=True, spectator=spectator)
    m = Match.new(cfg, gd)
    for p in m.state.players:
        p.cash = 1e7
    rt = frames[T_UP - 1]
    x, y = rect_xform(trace.match)(SLOT, float(rt["x"]), float(rt["y"]))
    m.submit(SLOT, [A.PlaceTower("MonkeyApprentice", x, y)])
    m.step()
    tid = m.state.action_results[-1].info["tower_id"]
    m.submit(SLOT, [A.UpgradeTower(tid, 0), A.UpgradeTower(tid, 0)])
    m.step()
    assert all(r.accepted for r in m.state.action_results)
    return m, m.state.sides[SLOT].towers[tid]


def test_mirror_upgrade_sets_the_message_rng(frames, trace, game_data_root):
    m, tw = _apprentice_match(True, frames, trace)
    tw.rng_state = RNG_BEFORE
    m.submit(SLOT, [A.UpgradeTower(tw.id, 1, rng_state=RNG_AFTER)])
    m.step()
    assert m.state.action_results[-1].accepted
    assert tw.upgrade_seq == (0, 0, 1)
    assert tw.rng_state == RNG_AFTER  # the real frame 4288 (nothing else draws in that tick)
    m.submit(SLOT, [A.UpgradeTower(tw.id, 1, rng_state=M + 5)])  # reduced mod 2^31-1 like the handler
    m.step()
    assert tw.rng_state == 5
    before = tw.rng_state
    m.submit(SLOT, [A.UpgradeTower(tw.id, 0)])  # no message value: a mirror does not step its RNG
    m.step()
    assert m.state.action_results[-1].accepted and tw.rng_state == before


def test_authoritative_upgrade_steps_once_and_rejects_rng_state(frames, trace, game_data_root):
    from bloonsim.match.actions import RejectReason
    from bloonsim.rng import minstd_next

    m, tw = _apprentice_match(False, frames, trace)
    tw.rng_state = RNG_BEFORE
    m.submit(SLOT, [A.UpgradeTower(tw.id, 1, rng_state=RNG_AFTER)])
    m.step()
    r = m.state.action_results[-1]
    assert not r.accepted and r.reason == RejectReason.UNSUPPORTED
    assert tw.upgrade_seq == (0, 0) and tw.rng_state == RNG_BEFORE
    m.submit(SLOT, [A.UpgradeTower(tw.id, 1)])
    m.step()
    assert tw.upgrade_seq == (0, 0, 1) and tw.rng_state == minstd_next(RNG_BEFORE)  # @0x100218938 (ES §7.2)
