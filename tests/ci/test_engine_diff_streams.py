"""[C6] Continuous Python-vs-C++ engine diffs on bot-shaped action streams (``tools/diff_streams.py``).

Each stream is recorded on the Python reference (scripted meta vs meta on the six competitive maps, or two seeded
random players drawing from the whole action catalogue) and replayed on the full-tick C++ engine with the production
native tower set. Every test asserts

(a) ``state_digest`` equality on every sampled tick (every 60th tick, every action's apply tick, the last tick); a
    failure prints the ``tools/diff_engines.py`` breakdown of the first divergent tick (slot, entity, field,
    real = Python, sim = C++);
(b) every fallback reason of the C++ side (a tick it ran on Python) is in ``tests/ci/known_fallbacks.json``. A NEW
    reason fails; an allowlist entry recorded for a stream that ran without it is reported as "allowlist stale"
    (a warning, at the end of the module).

The fast variant (``PRESETS["fast"]``: 6 rounds of meta per map, 2400 random ticks on two maps) runs in
``tools/ci_local.py``; the full variant is ``slow`` (``-m slow``). Refresh the allowlist when a package lands:
``tools/diff_streams.py --preset fast --update-allowlist`` then ``--preset slow --update-allowlist``
(docs/simulator/PERFORMANCE.md §12).
"""

from __future__ import annotations

import json
import warnings

import pytest

#: StreamResult of every stream run in this session (stale-allowlist report)
_RESULTS: list = []


def _presets():
    import importlib.util
    import sys
    from pathlib import Path

    name = "_diff_streams_tool"
    if name not in sys.modules:
        p = Path(__file__).resolve().parents[2] / "tools" / "diff_streams.py"
        spec = importlib.util.spec_from_file_location(name, p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name].PRESETS


@pytest.fixture(scope="module")
def allow(streams_tool):
    return streams_tool.load_allowlist()


@pytest.fixture(scope="module", autouse=True)
def _stale_report(streams_tool, allow):
    yield
    if _RESULTS:
        for e in streams_tool.stale_entries(allow, _RESULTS):
            warnings.warn(f"allowlist stale: {e['kind']}: {e['detail']} no longer seen in "
                          f"{', '.join(sorted(set(e.get('streams', ())) & {r.spec.id for r in _RESULTS}))} "
                          "(refresh tests/ci/known_fallbacks.json: tools/diff_streams.py --update-allowlist)",
                          UserWarning, stacklevel=1)


def _check(tool, gd, spec, allow) -> None:
    res = tool.run_stream(gd, spec)
    _RESULTS.append(res)
    head = (f"stream {spec.id}: {res.ran} ticks, {res.actions} actions ({res.accepted} accepted), {res.samples} "
            f"digest samples, native {res.native_share:.1%}")
    assert res.ok, f"{head}\nDIGEST MISMATCH at sampled state.tick {res.mismatch}\n{res.report}"
    new, _ = tool.classify(res.fallback, allow)
    assert not new, (f"{head}\nNEW fallback reasons (not in tests/ci/known_fallbacks.json):\n"
                     + "\n".join(f"  {n:6d} ticks  {getattr(r, 'label', r)}" for r, n in new.items())
                     + "\nif expected (a package changed what is refused), refresh the allowlist: "
                       "tools/diff_streams.py --preset fast --update-allowlist")


PRESETS = _presets()


@pytest.mark.parametrize("spec", PRESETS["fast"], ids=lambda s: s.id)
def test_stream_fast(gd, cfull, streams_tool, allow, spec):
    _check(streams_tool, gd, spec, allow)


@pytest.mark.slow
@pytest.mark.parametrize("spec", PRESETS["slow"], ids=lambda s: s.id)
def test_stream_slow(gd, cfull, streams_tool, allow, spec):
    _check(streams_tool, gd, spec, allow)


# ---- the harness itself -----------------------------------------------------------------------------------------

PLANT_TICK = 137


def test_planted_divergence_is_explained(gd, cfull, streams_tool, monkeypatch):
    """One extra cash for player 0 in the Python INCOME phase of tick 137 (the C++ engine never calls it): the stream
    mismatches at the first sample after it and the breakdown names state.tick 138, slot 0, player.cash."""
    from bloonsim.match import economy

    orig = economy.process_income

    def income(ms, gd_, ctx):
        orig(ms, gd_, ctx)
        if ctx.tick == PLANT_TICK and ctx.slot == 0:
            ms.players[0].cash += 1.0

    monkeypatch.setattr(economy, "process_income", income)
    spec = streams_tool.StreamSpec("meta", "park", 1, rounds=2, max_ticks=600)
    res = streams_tool.run_stream(gd, spec)
    assert not res.ok and PLANT_TICK + 1 <= res.mismatch <= PLANT_TICK + 60
    assert f"FIRST DIVERGENCE: state.tick {PLANT_TICK + 1}" in res.report
    assert "player.cash" in res.report and "players[0].cash" in res.report


def test_random_stream_covers_the_catalogue(gd, cfull, streams_tool):
    """The random players submit every action kind, accepted and rejected ones."""
    spec = streams_tool.StreamSpec("random", "park", 5, max_ticks=1500, p_act=1.0)
    rec = streams_tool.record(gd, spec)
    kinds = {type(sa.action).__name__ for _, sa in rec.actions}
    assert {"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SetAimPoint", "UseAbility", "TowerCommand",
            "ActivatePower", "SendBloons"} <= kinds, kinds
    res = rec.match.state.action_results
    assert any(r.accepted for r in res) and any(not r.accepted for r in res)
    assert len(rec.digests) > 1500 // 60  # action ticks are sampled too


def test_allowlist_logic(streams_tool, tmp_path):
    from collections import Counter

    from bloonsim.fast import FallbackReason as R

    t = streams_tool
    a = R("spec", "BombTower(1, 1, 1, 0): task:TimerFire")
    b = R("tower_state", "tower flags ['x']")
    c = R("action", "SellTower (whatever)")
    assert t.allow_pattern(a.kind, a.detail) == "BombTower(*): task:TimerFire"
    assert t.allow_pattern(b.kind, b.detail) == "tower flags [[]'x'[]]"
    s1, s2, s3 = (t.StreamSpec("meta", "park", k, rounds=18) for k in (1, 2, 3))  # slow-preset ids
    assert {s1.id, s2.id, s3.id} <= {s.id for s in t.PRESETS["slow"]}
    allow = [{"kind": "spec", "detail": "BombTower(*): task:TimerFire", "streams": [s1.id]},
             {"kind": "tower_state", "detail": t.allow_pattern(b.kind, b.detail), "streams": [s2.id]},
             {"kind": "task", "detail": "gone", "streams": [s1.id]}]
    new, used = t.classify(Counter({a: 3, b: 1, c: 2}), allow)
    assert new == {c: 2} and used == {0, 1}

    res = t.StreamResult(s1, fallback=Counter({a: 3}))
    assert [e["detail"] for e in t.stale_entries(allow, [res])] == ["gone"]  # s2 did not run: entry 1 not stale

    p = tmp_path / "allow.json"
    p.write_text(json.dumps({"entries": allow}))
    res3 = t.StreamResult(s3, fallback=Counter({c: 2}))
    out = t.update_allowlist([res, res3], p)
    got = {(e["kind"], e["detail"]): e["streams"] for e in out}
    assert got == {("spec", "BombTower(*): task:TimerFire"): [s1.id],
                   ("tower_state", "tower flags [[]'x'[]]"): [s2.id],
                   ("action", "SellTower (whatever)"): [s3.id]}
    assert t.load_allowlist(p) == out


def test_allowlist_file_is_well_formed(streams_tool):
    allow = streams_tool.load_allowlist()
    from bloonsim.fast import REASON_KINDS

    ids = {s.id for v in streams_tool.PRESETS.values() for s in v}
    for e in allow:
        assert e["kind"] in REASON_KINDS, e
        assert e["detail"] and e["streams"], e
        assert set(e["streams"]) <= ids, f"{e}: unknown stream ids (presets changed? refresh the allowlist)"
