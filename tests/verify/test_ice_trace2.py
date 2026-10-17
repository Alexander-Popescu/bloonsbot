"""Ice Tower against the real trace (wattle_resorts Sandbox, slot 1, towers 618 4/0->4/2 and 619 0/4->2/4).  [tv2-ice]

Forced-bloon replay (``ice_replay``): weapons, statuses, Viral Frost spreads, Ice Shards bursts and the freeze damage
of every bloon are compared with the trace over ticks 10900-12770 (both towers alive 11882-12659).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ice_replay as R  # noqa: E402

from bloonsim.constants import STATUS_FLAGS  # noqa: E402
from tests.conftest import needs_trace  # noqa: E402

pytestmark = needs_trace(R.TRACE)

DR = STATUS_FLAGS["DiminishingReturns"]
#: harness artifacts: the trace has no parent link; these children are matched to the wrong popped parent
_MISMATCHED_PARENT = {162, 197}


@pytest.fixture(scope="module")
def frames():
    return R.load_frames()


@pytest.fixture(scope="module")
def replay(frames):
    return R.run(frames)


def test_weapons_and_rng_match(replay):
    assert replay["weapons"] == []
    assert replay["rng"] == []


def test_dr_status_on_immune_zomg(frames, replay):
    # CApplyStatusEffectTask::Apply runs the diminishing returns before AddStatusEffect's immunity test
    zomg = next(b for b in frames[11022].bloons if b["id"] == 127)
    assert [(s["type"], s["remaining"]) for s in zomg["statuses"]] == [(DR, 1.5)]
    assert not [x for x in replay["status"] if x[1] == 127]


def test_statuses_match(replay):
    # Ice / Permafrost / Slow (children: full duration) / ViralFrost / IceShards / DiminishingReturns, every tick
    # Allowed: children matched to a non-immune parent where the real parent was a White (immune to Ice and
    # Permafrost): the sim then has extra Ice / Permafrost, everything else equal.
    extra_ok = {STATUS_FLAGS["Ice"], STATUS_FLAGS["Permafrost"]}
    bad = []
    for t, bid, real, sim in replay["status"]:
        if bid in _MISMATCHED_PARENT:
            continue
        if all(sim.get(k) == v for k, v in real.items()) and set(sim) - set(real) <= extra_ok:
            continue
        bad.append((t, bid, real, sim))
    assert bad == []
    assert len({x[1] for x in replay["status"]}) <= 5


def test_viral_frost_spreads(frames, replay):
    sim = {(t, bid) for t, slot, bid, _x, _y in replay["fires"] if slot == 4}
    real = R.real_viral_spreads(frames)
    assert len(real) == 22 and sim == real


def test_ice_shards_bursts(frames, replay):
    sim: dict[int, list] = {}
    for t, slot, _bid, x, y in replay["fires"]:
        if slot == 3:
            sim.setdefault(t, []).append((x, y))
    real = R.real_shard_sources(frames)
    assert sorted(sim) == sorted(real) == [12542, 12544, 12545, 12546, 12547]
    for t in real:
        assert np.allclose(sorted(sim[t]), real[t], atol=0.011), t


def _shard_carrier_pops(F) -> list[tuple[int, int]]:
    """(tick, bloon) where a bloon carrying IceShards in the previous frame is gone (popped: children appear)."""
    out = []
    ticks = sorted(F)
    for a, b in zip(ticks, ticks[1:]):
        cur = {x["id"] for x in F[b].bloons if not x["removed"]}
        for x in F[a].bloons:
            if not x["removed"] and x["id"] not in cur and any(s["type"] == STATUS_FLAGS["IceShards"]
                                                                for s in x["statuses"]):
                out.append((b, x["id"]))
    return out


def test_shard_carriers_run_remove_on_pop(frames, replay):
    """[fix-popremove] 25 IceShards carriers pop (12544-12548). Each runs the effect's Remove exactly once: none is
    at its last layer (NumPersists 4: a Ceramic pops with 4 -> 3 and is deleted with 2 left, a Rainbow with 3 -> 2,
    deleted with 1; the sim's counts, the trace shows +0x68 only), so it survives PopBloon's
    ClearStatusEffects(true) and DeleteBloon's ClearStatusEffects(false) removes it. IceShards' FireMode (FireOnApply, RemoveOnLastApply) fires nothing there: the only shard bursts are the
    children's FireOnApply ones (test_ice_shards_bursts), none after the last pop (Rainbow 319 at 12548, whose Zebras
    are immune to IceShards)."""
    pops = _shard_carrier_pops(frames)
    assert len(pops) == 25 and max(pops)[0] == 12548
    rem = [(t, bid, lay) for t, bid, popped, lay in replay["removes"] if popped]
    assert sorted((t, bid) for t, bid, _lay in rem) == sorted(pops)
    assert {lay for _t, _bid, lay in rem} == {1, 2}
    assert max(R.real_shard_sources(frames)) == 12547


def test_freeze_damage(replay):
    # Snap Freeze damage (incl. the ZOMG) matches; the only differences are the shard hits in a stack of frozen
    # Ceramics (ticks 12543-12545: which bloon of the stack each shard hits)
    assert {t for t, _ in replay["health"]} <= {12543, 12544, 12545}
