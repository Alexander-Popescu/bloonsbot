"""His board as the live path builds it (e10_match15_ceramic analysis fix 6: "them.board lists 3 of his 8 farms at r20
and 13 of 23 at r28").

The importer -> ``build_observation`` opponent board equals the trace's live slot-1 towers at the round starts r10 /
r20 / r28, and the decision log's ``state.them.board`` equals both. The analysis's 8 / 23 were farms ever placed:
he sold 2-x farms (r8 t10433 / t10447 before his first bank, then t14814, t17837, t20070) and x-4 farms from r24 on
(t28030 1-4 +$11,210 two ticks later, t32481 1-4 +$11,480, t39593 0-4); the mirror drops each one with its sale.
"""

from __future__ import annotations

import gzip
import json
from collections import Counter

import pytest

from tests.conftest import game_data_path

SESSION = game_data_path("live_sessions") / "e10_match15_ceramic"
TRACE = SESSION / "traces" / "validation" / "btdb_20261105_155657_battle_sands_Arena_m1.btrace"
DECLOG = SESSION / "dec.jsonl.gz"
#: round -> (first decision tick of the round, his live farms, his live towers, his farms ever placed by then)
ROUND_STARTS = {10: (11690, 1, 3, 3), 20: (23667, 3, 7, 8), 28: (39376, 13, 22, 23)}

pytestmark = pytest.mark.skipif(not (TRACE.is_file() and DECLOG.is_file()),
                                reason="e10_match15_ceramic absent (git-ignored live session)")


def _trace_boards() -> tuple[dict[int, Counter], dict[int, int]]:
    """tick -> his live tower types (slot 1, not removed) at that frame; tick -> farm ids seen by then."""
    from bloonsim.trace.reader import Trace

    tr = Trace.open(TRACE)
    want = sorted(t for t, *_ in ROUND_STARTS.values())
    live: dict[int, Counter] = {}
    farms: set[int] = set()
    placed: dict[int, int] = {}
    for fr in tr.frames(1):
        for t in fr.towers:
            if tr.tower_name(int(t["type"])) == "BananaFarm":
                farms.add(int(t["id"]))
        for tk in want:
            if tk not in live and fr.tick >= tk:
                live[tk] = Counter(tr.tower_name(int(t["type"])) for t in fr.towers if not t["removed"])
                placed[tk] = len(farms)
        if len(live) == len(want):
            break
    return live, placed


def _declog_boards() -> dict[int, Counter]:
    want = {t for t, *_ in ROUND_STARTS.values()}
    out: dict[int, Counter] = {}
    with gzip.open(DECLOG, "rt") as fh:
        for line in fh:
            st = json.loads(line).get("state") or {}
            tk = st.get("tick")
            if tk in want and tk not in out:
                out[tk] = Counter(str(t[0]) for t in st["them"]["board"] or ())
    return out


def test_his_board_equals_the_trace_at_round_starts():
    from bloonsim.trace.position import positions_at

    live, placed = _trace_boards()
    dec = _declog_boards()
    pos = positions_at(TRACE, [t for t, *_ in ROUND_STARTS.values()])
    for rnd, (tk, farms, towers, ever) in ROUND_STARTS.items():
        p = pos[tk]
        assert p.player == 0  # our slot (summary.json local_slot 0): his side is slot 1
        obs = Counter(t.type_name for t in p.obs().opponent_board.towers or ())
        assert live[tk]["BananaFarm"] == farms, (rnd, live[tk])
        assert sum(live[tk].values()) == towers, (rnd, live[tk])
        assert obs["BananaFarm"] == farms, (rnd, obs)
        assert sum(obs.values()) == towers, (rnd, obs)
        assert dec[tk] == live[tk], (rnd, dec[tk], live[tk])
        # the analysis's count: farms ever placed, the sold ones included
        assert placed[tk] == ever, (rnd, placed[tk])
