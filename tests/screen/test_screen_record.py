"""tools/record_frames.py on a fake capture source: frames and timestamps on disk, and nothing in it can send
input. Nothing touches the real screen."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np

TOOL = Path(__file__).resolve().parents[2] / "tools" / "record_frames.py"


def _load():
    spec = importlib.util.spec_from_file_location("record_frames", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_record_frames_is_read_only():
    src = TOOL.read_text()
    for forbidden in ("QuartzBackend", "CGEventPost", ".click(", ".key(", ".down(", ".up(", "DryRunBackend"):
        assert forbidden not in src, forbidden


def test_record_frames_writes_frames_and_timestamps(tmp_path, monkeypatch):
    from bloonsim.screen import backends as B
    from bloonsim.screen.geometry import WindowInfo
    from bloonsim.screen.imaging import load_png

    grabs = []

    class FakeCapture:
        def __init__(self, window_id):
            self.window_id = window_id

        def grab(self):
            i = len(grabs)
            grabs.append(i)
            frame = np.full((40, 60, 3), i * 10 % 256, np.uint8)
            return frame, WindowInfo(5.0, 6.0, 30.0, 20.0, 2.0, self.window_id, "BTD Battles", "")

    monkeypatch.setattr(B, "find_game_window", lambda *a, **k: {"id": 77, "owner": "BTD Battles"})
    monkeypatch.setattr(B, "QuartzCapture", FakeCapture)
    rec = _load()
    out = tmp_path / "rec"
    meta = rec.record(out, seconds=None, frames=5, hz=50.0, cli=False, window_id=None,
                      meta_extra={"map": "park", "label": "test"})
    assert meta["captured"] == 5 and meta["saved"] == 5 and meta["dropped"] == 0
    rows = [json.loads(x) for x in (out / "index.jsonl").read_text().splitlines()]
    assert [r["i"] for r in rows] == list(range(5))
    assert all(r["t_capture_end"] >= r["t_capture_start"] for r in rows)
    assert all(b["t_capture_start"] > a["t_capture_start"] for a, b in zip(rows, rows[1:]))
    assert rows[0]["scale"] == 2.0 and rows[0]["frame_w"] == 60
    f = load_png(out / rows[3]["file"])
    assert f.shape == (40, 60, 3) and int(f[0, 0, 0]) == 30
    m = json.loads((out / "meta.json").read_text())
    assert m["map"] == "park" and m["window_id"] == 77 and m["capture"] == "quartz"
