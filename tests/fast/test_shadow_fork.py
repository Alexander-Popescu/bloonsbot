"""[C10-1] The shadow attacker field (one-field fork): ``docs/simulator/C10_PLAN_2026-10-21.md`` §2.1 "Tests",
``docs/simulator/PERFORMANCE.md`` §10.17 (the exactness argument and the audits A1-A3).

A shadow fork does not step the attacker S's field; the defender L's field must then be exactly the two-field fork's
at every tick (up to the relabelling of the ids created inside the fork), or the fork must say why it is not
(``Rollout.stopped == "shadow:<REASON>"``). Engine level: no decision code.

1. ``test_shadow_equals_two_field``: replayed meta positions at rounds 13 / 22 / 26 (both S = host and S = guest; with
   and without a defender upgrade): the reference is the no-rush baseline (a two-field fork with no attacker action),
   the truth a two-field fork with a seeded attacker stream (affordable sends, a Bloon Boost), the shadow fork the
   same stream on one field: every tick ``side_fingerprint(L)``, lives / cash / income / queue / in-flight sends /
   sent bloons / action results equal, or a shadow reason; at least 70 % of the cases valid.
2. one planted case per reason (CASH, L_SEND, S_ACTION, ROUND, REF_END, NEW_ID at submit and at apply, RESEED) and
   per refusal (POWER, REF, HASH, ALIVE);
3. the deadline off-by-one pinned on a constructed round (off the reference after a start that differs);
4. ``side_fingerprint`` sees a one-ulp change of one bloon's distance and ignores an id relabelling;
5. a clone of a shadow fork stays a shadow fork and equal.
"""

from __future__ import annotations

import pickle
import random
from collections import Counter
from typing import Any

import numpy as np
import pytest

from bloonsim import fast

pytestmark = pytest.mark.skipif(not fast.available(), reason="bloonsim._cfull is not built (tools/build_core.py)")

H = 2400  # ticks per case (40 s)


@pytest.fixture(scope="module")
def gd() -> Any:
    from bloonsim.analysis._core import get_gd

    return get_gd(None)


@pytest.fixture(scope="module")
def meta(gd: Any) -> list[Any]:
    """12 replayed meta-vs-meta positions on Park: 2 matches x rounds 13 / 22 / 26 x 2 ticks."""
    from bloonsim.trace.position_records import record_streams, replay_positions, sample_positions
    from bloonsim.match.pool import meta_jobs

    streams = record_streams(meta_jobs(2, maps=("park",), max_round=27, seed=1), workers=0, gd=gd)
    pos = sample_positions(streams, buckets=(13, 22, 26), per_bucket=2, sides=(0,), seed=1, workers=0, gd=gd)
    out = [ms for _p, ms in replay_positions(pos, streams, workers=0, gd=gd) if ms is not None]
    assert len(out) == 12
    return out


def _base(ms: Any, gd: Any, alive: tuple[int, ...], edit: Any = None) -> Any:
    from bloonsim.analysis._core import prepare_fork
    from bloonsim.fast.rollout import Rollout

    prep = prepare_fork(ms, keep_alive=list(alive))
    if edit is not None:
        edit(prep)
    r = Rollout(prep, gd, copy=False, require_native=True)
    assert r.is_native
    return r


def _sends(gd: Any, rnd: int, cash: float) -> list[Any]:
    unl = sorted((s for s in gd.sends if s.effective_unlock_round(gd.rules) <= rnd), key=lambda s: (s.cost, s.name))
    return [s for s in unl if s.cost <= cash / 2] or unl[:3]


def _attacker_stream(base: Any, S: int, gd: Any, rng: random.Random, n: int = 8) -> list[tuple[int, int, Any]]:
    from bloonsim.match.actions import ActivatePower, SendBloons

    cands = _sends(gd, base.round, base.cash(S))
    ev = [(base.tick + rng.randrange(0, 900), S, SendBloons(rng.choice(cands).name)) for _ in range(n)]
    ev.append((base.tick + rng.randrange(0, 900), S, ActivatePower("BloonPower_Boost")))
    return ev


def _towers(base: Any, side: int) -> list[Any]:
    return [t for t in base.state.sides[side].towers.values() if t.kind == "tower"]


def _reference(base: Any, S: int, ticks: int, ev: list = ()) -> Any:
    r = base.clone()
    r.record_reference(S)
    _run(r, ev, ticks)
    ref = r.reference()
    assert ref is not None and ref.t_end - ref.t0 == r.tick - base.tick
    return ref


def _run(r: Any, ev: list, ticks: int) -> None:
    ev = sorted(ev, key=lambda e: e[0])
    ei = 0
    end = r.tick + ticks
    while r.tick < end and not r.over:
        while ei < len(ev) and ev[ei][0] <= r.tick:
            r.submit(ev[ei][1], ev[ei][2])
            ei += 1
        nxt = ev[ei][0] if ei < len(ev) else end
        r.step(max(1, min(nxt, end) - r.tick))


def _view(r: Any, S: int) -> tuple:
    L = 1 - S
    return (r._sim.side_fingerprint(L), r.tick, r.over, r.lives(L), r.cash(L), r.income(L), r.queue_len(L),
            r.inflight_sends(S), r.sent_alive(L), tuple(r.poll_results()))


def _compare(truth: Any, sh: Any, S: int, ev: list, ticks: int) -> tuple[str | None, int]:
    """Step ``truth`` (two fields) and ``sh`` (shadow) tick by tick with the actions ``ev``; assert the defender's
    view equal after every tick until the shadow stops. Returns (the shadow's stop reason or None, ticks compared)."""
    ev = sorted(ev, key=lambda e: e[0])
    ei = 0
    for k in range(ticks):
        now = truth.tick
        while ei < len(ev) and ev[ei][0] <= now:
            truth.submit(ev[ei][1], ev[ei][2])
            sh.submit(ev[ei][1], ev[ei][2])
            ei += 1
        a = truth.step(1)
        b = sh.step(1)
        if sh.stopped is not None:
            assert sh.stopped.startswith("shadow:"), sh.stopped
            return sh.stopped[7:], k
        assert a == b
        va, vb = _view(truth, S), _view(sh, S)
        assert va == vb, f"tick {now}: two-field {va} != shadow {vb}"
        if truth.over:
            break
    return None, ticks


# ------------------------------------------------------------------------------------------------------------------
# 1. the shadow fork equals the two-field fork
# ------------------------------------------------------------------------------------------------------------------

def test_shadow_equals_two_field(meta: list[Any], gd: Any) -> None:
    from bloonsim.match.actions import UpgradeTower

    reasons: Counter[str] = Counter()
    off_valid = n = 0
    for i, ms in enumerate(meta):
        for S in (0, 1):
            for react in (False, True):
                L = 1 - S
                rng = random.Random(1000 * i + 10 * S + int(react))
                base = _base(ms, gd, (S,))
                ev = _attacker_stream(base, S, gd, rng)
                if react:  # the defender upgrades a tower: its round flow leaves the baseline's
                    tw = rng.choice(_towers(base, L))
                    ev.append((base.tick + rng.randrange(0, 1200), L, UpgradeTower(tw.id, rng.randrange(2))))
                ref = _reference(base, S, H)
                assert ref.taint is None
                truth, sh = base.clone(), base.clone()
                sh.shadow(S, ref)
                why, _ = _compare(truth, sh, S, ev, H)
                n += 1
                if why is not None:
                    reasons[why] += 1
                elif sh._sim.shadow_progress[0]:
                    off_valid += 1
    valid = n - sum(reasons.values())
    print(f"\nshadow vs two-field: {n} cases, {valid} valid ({100.0 * valid / n:.0f} %, {off_valid} of them off the "
          f"reference), fallbacks {dict(reasons)}")
    assert n == 48
    assert valid >= 0.7 * n, f"valid {valid} of {n}: {dict(reasons)}"


def test_reference_is_passive(meta: list[Any], gd: Any) -> None:
    base = _base(meta[2], gd, (1,))
    rec, plain = base.clone(), base.clone()
    rec.record_reference(1)
    rec.step(900)
    plain.step(900)
    assert rec.state_hash() == plain.state_hash()
    ref = rec.reference()
    assert ref.version == 1 and ref.slot == 1 and ref.t0 == base.tick and ref.t_end == base.tick + 900
    assert ref.base_hash == base.state_hash()
    assert len(ref.draws) == len(ref.starts)
    assert pickle.loads(pickle.dumps(ref)) == ref
    assert plain.reference() is None


# ------------------------------------------------------------------------------------------------------------------
# 2. planted reasons and refusals
# ------------------------------------------------------------------------------------------------------------------

def _shadow_of(base: Any, S: int, ref: Any) -> Any:
    sh = base.clone()
    sh.shadow(S, ref)
    return sh


def test_planted_cash(meta: list[Any], gd: Any) -> None:
    """The attacker's cash = the first send's price + 1; a later send needs the field cash (farm collectables) the
    shadowed attacker does not earn: the two-field fork buys it, the shadow fork stops with CASH at that tick."""
    from bloonsim.match.actions import SendBloons

    from tests.fast.helpers import zoo_state

    S = 0
    # a Monkey Farmer collects the attacker's bananas without an action: field cash; the meta boards have none
    farm = zoo_state(gd, "cpp", ("BananaFarm", "MonkeyFarmer", "DartMonkey"))
    for board, field_cash in ((farm, True), (meta[0], False)):
        rnd = _base(board, gd, (S,)).round
        first = _sends(gd, rnd, 1e9)[0]

        def forks(extra: float, T: int) -> tuple[Any, Any, int]:
            base = _base(board, gd, (S,), lambda m: setattr(m.players[S], "cash", float(first.cost) + extra))
            return base.clone(), _shadow_of(base, S, _reference(base, S, 2 * T)), base.tick

        for T in (1200, 600, 300):
            # the cash argument: the shadowed attacker never has more cash, and exactly as much when its field pays
            # nothing by itself (sh_cash_exact: then a refusal for cash is exact and no reason)
            tr, sh, t0 = forks(0.0, T)
            ev1 = [(t0, S, SendBloons(first.name))]
            assert sh._sim.shadow_progress[5] == (not field_cash)
            _run(tr, ev1, T)
            _run(sh, ev1, T)
            lo, hi = sh.cash(S), tr.cash(S)
            assert lo <= hi and (field_cash or lo == hi)
            # extra cash so that a second send at t0 + T costs exactly the two-field fork's cash
            second = next((s for s in _sends(gd, rnd, 1e9) if s.cost > hi + 1.0), None)
            if second is None or (field_cash and not lo < hi):
                continue
            tr, sh, t0 = forks(float(second.cost) - hi, T)
            why, k = _compare(tr, sh, S, ev1 + [(t0 + T, S, SendBloons(second.name))], 2 * T)
            if field_cash:
                assert why == "CASH" and k == T
                assert [ok for _seq, ok, _r in tr.poll_results()] == [True]  # the two-field fork bought it
            else:
                assert lo == hi and why is None and k == 2 * T
            break
        else:
            pytest.fail(f"no planted cash case on {'the farm board' if field_cash else 'meta[0]'}")


def test_planted_l_send_s_action(meta: list[Any], gd: Any) -> None:
    from bloonsim.fast.rollout import ShadowInvalid
    from bloonsim.match.actions import SendBloons, UpgradeTower

    S, L = 1, 0
    base = _base(meta[0], gd, (S,), lambda ms: setattr(ms.players[L], "cash", 1e6))
    ref = _reference(base, S, 600)
    cheap = _sends(gd, base.round, 1e9)[0]
    sh = _shadow_of(base, S, ref)
    sh.submit(L, SendBloons(cheap.name))
    assert sh.step(600) == 1 and sh.stopped == "shadow:L_SEND"
    with pytest.raises(ShadowInvalid):
        sh.step(1)
    sh = _shadow_of(base, S, ref)
    sh.submit(S, UpgradeTower(_towers(base, S)[0].id, 0))
    assert sh.step(600) == 1 and sh.stopped == "shadow:S_ACTION"


def test_planted_ref_end(meta: list[Any], gd: Any) -> None:
    S = 0
    base = _base(meta[3], gd, (S,))
    ref = _reference(base, S, 600)
    sh = _shadow_of(base, S, ref)
    assert sh.step(900) == 601 and sh.stopped == "shadow:REF_END"  # the tick at t_end ran, then the stop
    sh = _shadow_of(base, S, ref)
    assert sh.step(600) == 600 and sh.stopped is None  # within the reference


def test_planted_new_id(meta: list[Any], gd: Any) -> None:
    from bloonsim.fast import bridge
    from bloonsim.match.actions import StampedAction, UpgradeTower

    S, L = 0, 1
    base = _base(meta[0], gd, (S,))
    ref = _reference(base, S, 600)
    sh = _shadow_of(base, S, ref)
    id0 = sh._sim.shadow_id0
    assert id0 == base.state.ids.next_id
    sh.submit(L, UpgradeTower(_towers(base, L)[0].id, 0))  # an id from before the fork: fine
    assert sh.step(5) == 5 and sh.stopped is None
    sh.submit(L, UpgradeTower(id0 + 3, 0), at_tick=sh.tick + 50)  # caught at the stamp (Rollout.submit)
    assert sh.step(100) == 0 and sh.stopped == "shadow:NEW_ID"
    sh = _shadow_of(base, S, ref)  # caught at apply (fs_match.cpp apply_pending_actions)
    sa = StampedAction(tick=sh.tick + 10, player=L, seq=sh._sim.action_seq, action=UpgradeTower(id0 + 3, 1))
    sh._sim.submit(*bridge.pending_pack(sa, gd))
    sh._sim.action_seq = sa.seq + 1
    assert sh.step(100) == 11 and sh.stopped == "shadow:NEW_ID"


def test_refusals(meta: list[Any], gd: Any) -> None:
    from bloonsim.fast.rollout import ShadowRefused
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.state import PowerTrackerState

    S, L = 0, 1
    base = _base(meta[0], gd, (S,))
    ref = _reference(base, S, 300)
    moved = base.clone()
    moved.step(1)
    with pytest.raises(ShadowRefused) as e:
        moved.shadow(S, ref)
    assert e.value.reason == "HASH"
    with pytest.raises(ShadowRefused) as e:
        _shadow_of(base, L, ref)
    assert e.value.reason == "STATE"
    # a reference whose fork had a defender send (it landed on the attacker's field) is refused
    r = base.clone()
    r.record_reference(S)
    r.submit(L, SendBloons(_sends(gd, base.round, 1e9)[0].name))
    r.step(300)
    tainted = r.reference()
    assert tainted.taint == "L_SEND"
    with pytest.raises(ShadowRefused) as e:
        _shadow_of(base, S, tainted)
    assert e.value.reason == "REF"
    # the attacker not kept alive
    nb = _base(meta[0], gd, ())
    with pytest.raises(ShadowRefused) as e:
        _shadow_of(nb, S, _reference(nb, S, 60))
    assert e.value.reason == "ALIVE"

    # a power outside Boosts Only in a loadout
    def other_power(ms: Any) -> None:
        ms.players[L].powers.append(PowerTrackerState(power="BloonPower_SuperBoost", max_uses=1))

    pb = _base(meta[0], gd, (S,), other_power)
    with pytest.raises(ShadowRefused) as e:
        _shadow_of(pb, S, _reference(pb, S, 60))
    assert e.value.reason == "POWER"


def _off_reference_case(gd: Any, towers: tuple[str, str, str], S: int, ticks: int) -> tuple[Any, Any, list, Any]:
    """A zoo board (both players: ``towers``, round 25, full send queues) whose shadow fork leaves the reference at
    a round start: the defender sells half its towers in the fork (not in the reference), so its round ends later
    and the next start differs. Returns (base, ref, actions, the truth's reference of S over ``ticks``)."""
    from bloonsim.match.actions import SellTower
    from tests.fast.helpers import zoo_state

    zoo = zoo_state(gd, "cpp", towers)
    base = _base(zoo, gd, (0, 1))
    L = 1 - S
    ref = _reference(base, S, ticks)
    ev = [(base.tick, L, SellTower(t.id)) for t in _towers(base, L)[::2]]
    tr = base.clone()
    tr.record_reference(S)
    _run(tr, ev, ticks)
    return base, ref, ev, tr.reference()


def test_planted_round_and_deadline(gd: Any) -> None:
    """3. Off the reference after a start that differs, S cannot complete before its natural waves have spawned:
    the shadow stops with ROUND exactly at the tick of the last spawn (deadline - 1), and the two-field fork's
    completion of that round comes no earlier."""
    from bloonsim.engine.spawning import wave_remaining_ticks

    S = 1  # guest: the reseed does not read S's draws
    base, ref, ev, true_ref = _off_reference_case(gd, ("DartMonkey", "TackTower", "BombTower"), S, 7200)
    assert true_ref.starts != ref.starts  # the fork's round flow differs from the reference's
    sh = _shadow_of(base, S, ref)
    tr = base.clone()
    why, k = _compare(tr, sh, S, ev, 7200)
    assert why == "ROUND"
    off, _k, _ci, deadline, _static, _exact = sh._sim.shadow_progress
    assert off and deadline is not None
    stop_tick = sh.tick - 1
    assert stop_tick == deadline - 1
    # the deadline is the start of the round in progress plus its natural waves' spawn ticks
    start = max(t for _r, t in true_ref.starts if t <= stop_tick)
    waves = sh.state.sides[S].spawner.natural_waves  # fresh since that start (the shadowed field is not stepped)
    assert deadline == start + max(wave_remaining_ticks(w) for w in waves)
    rnd = next(r for r, t in true_ref.starts if t == start)
    done = [t for r, t in true_ref.completions if r == rnd]
    print(f"\nround {rnd} started at {start} (reference starts {ref.starts}, fork starts {true_ref.starts}); shadow "
          f"stopped at {stop_tick}, deadline {deadline}; the two-field attacker completed it at {done}")
    assert done and done[0] >= deadline - 1  # sound: the attacker never completes before the last spawn's tick


def test_planted_reseed(gd: Any) -> None:
    """S host with aircraft (children that take reseed draws and can leave the field): off the reference its draw
    count is unknown, so the defender's tower seeds are (RESEED); the same board without aircraft stays valid."""
    S = 0
    base, ref, ev, true_ref = _off_reference_case(gd, ("HeliPilot", "DartMonkey", "TackTower"), S, 7200)
    assert int(base.state.config.unknowns.host_slot) == S
    assert true_ref.starts != ref.starts
    sh = _shadow_of(base, S, ref)
    why, _k = _compare(base.clone(), sh, S, ev, 7200)
    assert why == "RESEED"
    base2, ref2, ev2, true2 = _off_reference_case(gd, ("DartMonkey", "TackTower", "BombTower"), S, 7200)
    assert true2.starts != ref2.starts
    sh2 = _shadow_of(base2, S, ref2)
    why2, _k = _compare(base2.clone(), sh2, S, ev2, 7200)
    assert why2 != "RESEED"
    assert sh2._sim.shadow_progress[0]  # it did leave the reference (and the static reseed held)


# ------------------------------------------------------------------------------------------------------------------
# 4. the fingerprint; 5. clones
# ------------------------------------------------------------------------------------------------------------------

def test_fingerprint_sensitivity(meta: list[Any], gd: Any) -> None:
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.snapshot import clone_state

    base = _base(meta[4], gd, (0,))
    base.step(120)
    ms = base.state
    side = next(i for i in (0, 1) if int(ms.sides[i].bloons.n) > 0)
    a = Rollout(ms, gd)
    ms2 = clone_state(ms)
    d = ms2.sides[side].bloons.distance
    d[0] = np.nextafter(np.float32(d[0]), np.float32(np.inf))
    b = Rollout(ms2, gd)
    assert a._sim.side_fingerprint(side) != b._sim.side_fingerprint(side)
    assert a._sim.side_fingerprint(1 - side) == b._sim.side_fingerprint(1 - side)
    # ids are left out: a relabelled copy (every later id shifted) has the same fingerprints at every tick
    ms3 = clone_state(ms)
    ms3.ids.next_id += 1000
    c = Rollout(ms3, gd)
    for _ in range(6):
        a.step(100)
        c.step(100)
        for s in (0, 1):
            assert a._sim.side_fingerprint(s) == c._sim.side_fingerprint(s)
    assert a.state_hash() != c.state_hash()


def test_shadow_clone_and_accessors(meta: list[Any], gd: Any) -> None:
    S = 1
    base = _base(meta[5], gd, (S,))
    ref = _reference(base, S, 1200)
    sh = _shadow_of(base, S, ref)
    sh.step(200)
    c = sh.clone()
    assert c.shadow_slot == S and c._sim.shadow_slot == S and c._sim.shadow_id0 == sh._sim.shadow_id0
    for _ in range(4):
        sh.step(150)
        c.step(150)
        assert _view(sh, S) == _view(c, S)
    for f in (sh.digest, sh.state_hash, lambda: sh.observe(1 - S), lambda: sh.observe(S), sh.invalidate):
        with pytest.raises(RuntimeError):
            f()
    assert sh.state.sides[1 - S] is not None  # the export stays available (the fork loops read it)
    assert sh.step(1200) > 0 and sh.stopped == "shadow:REF_END"
    assert c.step(1200) > 0 and c.stopped == "shadow:REF_END"
