"""M6 in the rank check (``bloonsim.train.econ.position_features``): a position's ``own_field_sends`` are read
through ``reactions.IntervalHeads`` like every other reader's, so an opponent wave whose head has first tick -1 (an
interval spawn modifier, Arena powers) is counted once in the state vector's recent waves, at its estimated tick,
where the raw entry fell out of the recency window; a known-tick wave gives the vector of the raw entries."""

from __future__ import annotations

import pytest

from tests.decision.test_interval_heads import INTERVAL, KNOWN, TICKS, _full

pytestmark = pytest.mark.needs_game_data


@pytest.mark.parametrize("seq", [INTERVAL, KNOWN])
def test_econ_position_features_count_an_interval_wave_once(gd, seq):
    from bloonsim.decision.features import STATE_FEATURE_NAMES, state_features
    from bloonsim.decision.reactions import IntervalHeads
    from bloonsim.train.econ import position_features

    heads = IntervalHeads(gd)
    rows = []
    for t, s in zip(TICKS, seq):
        obs = _full(t, s)
        x = position_features(obs, heads, map_name="park", side=0)
        rows.append(dict(zip(STATE_FEATURE_NAMES, x.tolist())))
        if seq is KNOWN:  # pin: the raw entries' vector
            assert x.tobytes() == state_features(obs, None, map_name="park", side=0).tobytes()
    if seq is KNOWN:
        assert rows[0]["seen_waves_n"] == pytest.approx(0.2)  # Pink + Lead
    else:
        # one wave (the interval head, once), still recent at 1300 by its estimate (1001)
        assert [r["seen_waves_n"] for r in rows] == pytest.approx([0.1, 0.1, 0.1])
        raw = dict(zip(STATE_FEATURE_NAMES, state_features(_full(TICKS[-1], seq[-1]), None).tolist()))
        assert raw["seen_waves_n"] == 0.0  # the raw -1 head is never counted
