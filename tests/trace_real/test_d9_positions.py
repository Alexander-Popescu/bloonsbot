"""D9 human positions on the recorded human traces (``bloonsim/trace/humanpos.py``; the test set
``tests/decision/fixtures/d9_human_positions.jsonl`` and its labels ``d9_human_forks.jsonl.gz``, built by
``tools/d9_positions.py run``). Each test skips by registry key when its trace is absent (the traces are git-ignored).

* the builder's default traces are the registry's entries;
* per trace, the events found again from the trace (D5 extraction only, no replay) equal the stored positions (ids,
  ticks, sends, outcomes, reactions) and the stored sha256 is the trace's: the fixture is what the trace says;
* [slow] the full rebuild of a trace (one replay) gives the stored reproducibility verdicts with their causes, and its
  labels equal the stored fork records.
"""

from __future__ import annotations

import pytest

from bloonsim.trace import humanpos as H
from tests.trace_real._traces import TRACES, needs, path

pytestmark = pytest.mark.needs_game_data

_REPLAYED = ("reproducible", "divergence", "diverged_in_window", "window_divergence", "native")
KEYS = [pytest.param(k, marks=[needs(k)] + ([pytest.mark.slow] if k == "tv_swamp_speed_bananza" else []))
        for k in H.DEFAULT_TRACES]


def _fixture():
    from pathlib import Path

    p = Path(H.FIXTURE)
    if not p.exists():
        pytest.skip(f"{p} not built")
    return H.read_positions(p)


def _of(lines, key):
    return [x for x in lines if x["source"]["key"] == key]


def test_default_traces_are_the_registry_entries():
    assert {k: TRACES[k] for k in H.DEFAULT_TRACES} == H.DEFAULT_TRACES


@pytest.mark.parametrize("key", KEYS)
def test_events_from_the_trace_equal_the_stored_positions(key):
    from bloonsim.trace.dataset import sha256_file

    header, lines = _fixture()
    stored = _of(lines, key)
    assert stored, f"no stored positions for {key}"
    p = path(key)
    assert header["traces"][key]["sha256"] == sha256_file(p), "the trace changed since the test set was built"
    b = H.build_trace(p, key, rel=H.DEFAULT_TRACES[key], replay=False, sha=False)
    assert [H.position_id_of(x) for x in b.lines] == [H.position_id_of(x) for x in stored]
    for got, want in zip(b.lines, stored):
        assert {k: v for k, v in got["human"].items() if k not in _REPLAYED} == \
            {k: v for k, v in want["human"].items() if k not in _REPLAYED}, H.position_id_of(got)
        assert got["tick"] == want["tick"] and got["config"] == want["config"]


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param("private_wattle_P1", marks=needs("private_wattle_P1")),
                                 pytest.param("tv_mine_arena", marks=needs("tv_mine_arena"))])
def test_rebuild_gives_the_stored_verdicts_and_labels(key):
    from pathlib import Path

    from bloonsim.decision.declog import read_log, strip_volatile

    _header, lines = _fixture()
    stored = _of(lines, key)
    b = H.build_trace(path(key), key, rel=H.DEFAULT_TRACES[key], sha=False)
    for got, want in zip(b.lines, stored, strict=True):
        assert {k: got["human"][k] for k in _REPLAYED} == {k: want["human"][k] for k in _REPLAYED}
    forks = Path(H.FORKS_FIXTURE)
    if not forks.exists():
        pytest.skip(f"{forks} not built")
    pids = set(b.states)
    want = [r for r in read_log(forks) if r.get("type") == "fork" and r["ids"]["position_id"] in pids]
    recs, errors = H.label_positions(b)
    assert errors == []
    assert [strip_volatile(r, versions=True) for r in recs] == [strip_volatile(r, versions=True) for r in want]
