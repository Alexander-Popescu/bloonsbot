"""tools/replay/capture.py (cache scan) and tools/replay/build_dataset.py on synthetic files in a tmp dir."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from bloonsim.replay import load_replay

from . import synth

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "replay"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_replay_tool_{name}", TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def capture():
    return _load("capture")


@pytest.fixture(scope="module")
def build_dataset():
    return _load("build_dataset")


def _fake_cache(root: Path) -> Path:
    d = root / "com.ninjakiwi.link" / "0123456789abcdef"
    d.mkdir(parents=True)
    (d / "abc-match-1").write_bytes(synth.scenario_bytes())
    (root / "cache.files").write_text('{"files": []}')
    (root / "PublicProfile.save").write_bytes(b"DGDATA" + bytes(range(200)))
    return d / "abc-match-1"


def test_scan_copies_only_replays_and_leaves_cache_untouched(tmp_path, capture):
    cache, out = tmp_path / "cache", tmp_path / "out"
    out.mkdir()
    src = _fake_cache(cache)
    before = {p: p.read_bytes() for p in cache.rglob("*") if p.is_file()}
    state: dict = {}
    saved = capture.scan_once([cache], out, state)
    assert [p.name for p in saved] == ["abc-match-1.btdbreplay"]
    assert saved[0].read_bytes() == src.read_bytes()
    meta = json.loads((out / "abc-match-1.btdbreplay.meta.json").read_text())
    assert meta["source"] == "nk_cache" and meta["map"] == "Park" and meta["match_id"] == "abc-match-1"
    assert {p: p.read_bytes() for p in cache.rglob("*") if p.is_file()} == before
    # second pass: nothing new (signature cache), and identical content is never saved twice
    assert capture.scan_once([cache], out, state) == []
    assert capture.scan_once([cache], out, {}) == []
    rep = load_replay(saved[0])
    assert rep.metadata.match_id == "abc-match-1" and rep.metadata.winner == 0


def test_build_dataset_json(tmp_path, capture, build_dataset):
    out = tmp_path / "dumps"
    out.mkdir()
    capture.save_dump(synth.scenario_bytes(), out, {"source": "test", "match_id": "m1"}, "m1")
    summary = build_dataset.build(out, out / "dataset", fmt="json")
    assert summary["replays"] == 1 and summary["errors"] == []
    tables = {k: json.loads(Path(v).read_text()) for k, v in summary["tables"].items()}
    (match,) = tables["matches"]
    assert match["map"] == "Park" and match["winner"] == 0 and match["p0_actions"] == 11
    first = tables["openings"][0]
    assert first["type"] == "PlaceTower" and first["tower"] == "DartMonkey" and first["round"] == 0
    (rush,) = tables["rushes"]
    assert rush["player"] == 1 and rush["n_sends"] == 3 and rush["moab_class"] and rush["won_match"] is False
    assert rush["composition"] == {"MOABSpaced1": 3}
    eco0 = [r for r in tables["eco"] if r["player"] == 0]
    assert [r["round"] for r in eco0] == [0, 1] and eco0[0]["income"] == 250.0 and eco0[0]["towers_placed"] == 1
