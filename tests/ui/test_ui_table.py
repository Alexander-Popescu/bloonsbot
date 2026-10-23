"""The corner analysis table (FEATURE_QUEUE §3, simulator part): the row builder on the recorded decision-log
fixtures (the same cells as tools/analysis_table.py, no simulation), the sources (live sink, timeline), and the
overlay on a short bot game."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.ui.table import (ROW_KEYS, LiveSource, TableModel, TableRow, TimelineSource, UiLogSink,
                               analysis_table, record_tick)

FIXTURES = Path(__file__).resolve().parents[1] / "decision" / "fixtures"


def _logs() -> list[Path]:
    return sorted(FIXTURES.glob("decisions_*.jsonl*"))


def _read(path: Path) -> list[dict]:
    from bloonsim.decision.declog import read_log

    return read_log(path)


def test_rows_match_the_offline_table_on_every_fixture():
    at = analysis_table()
    files = _logs()
    assert len(files) >= 5
    for path in files:
        recs = _read(path)
        model = TableModel()
        offline = at.rows(recs)
        decisions = [r for r in recs if r.get("type") == "decision"]
        assert len(offline) == len(decisions)
        i = 0
        for r in recs:
            model.feed(r)
            if r.get("type") != "decision":
                continue
            want = offline[i]
            i += 1
            rows = {x.key: x for x in model.rows}
            assert [x.key for x in model.rows] == [k for k, _ in ROW_KEYS]
            assert model.decision_tick == want["tick"]
            for key in ("cash", "powers", "decision", "fix"):
                assert rows[key].text == want[key], (path, key)
            # the heads: the offline cell without its "(t.., N s ago)" suffix (the overlay shows the age itself)
            for key in ("kill", "threat", "curve"):
                assert rows[key].text.replace("SENDING ", "") == at_strip(want[key]), (path, key)
            assert rows["line"].text.startswith(want["line"])
            # every row is stamped with the tick it came from: a head with its think's tick, never in the future
            for x in model.rows:
                assert x.tick <= want["tick"]
        assert i == len(offline)


def at_strip(text: str) -> str:
    from bloonsim.ui.table import _strip_age

    return _strip_age(text)


def test_urgency_colours_on_the_fixtures():
    """b3_rhs ends unsafe with a fix need: threat is an alert, the fix row counts down to its deadline."""
    recs = _read(FIXTURES / "decisions_b3_rhs.jsonl.gz")
    model = TableModel()
    model.feed_many(recs)
    rows = {x.key: x for x in model.rows}
    assert rows["threat"].level == "alert"
    assert rows["fix"].level in ("alert", "warn") and rows["fix"].eta_tick is not None
    assert rows["reserve"].text.startswith("off")  # the fixtures' preset has no checkpoint reserve
    seen = {x.level for f in _logs() for x in _final_rows(f)}
    assert {"alert", "info"} <= seen


def _final_rows(path: Path) -> list[TableRow]:
    m = TableModel()
    m.feed_many(_read(path))
    return m.rows


def test_age_and_eta():
    r = TableRow("fix", "fix need", "x", tick=600, level="warn", eta_tick=1200, eta_label="needed")
    assert r.age_s(900) == 5.0
    assert r.eta(900) == "needed in 5s" and r.eta(1300) == "needed now"
    assert TableRow("kill", "kill", "-", 10).eta(20) == ""


def test_timeline_source_follows_the_clock_and_seeks_back():
    recs = _read(FIXTURES / "decisions_spend_fixhold.jsonl")
    src = TimelineSource(recs)
    ticks = [record_tick(r) for r in src.records]
    assert len(ticks) >= 3
    m = TableModel()
    src.pull(ticks[-1], m)
    assert m.decision_tick == ticks[-1] and m.decisions == len(ticks)
    src.pull(ticks[1], m)  # a backward seek: rebuilt from the start
    assert m.decision_tick == ticks[1] and m.decisions == 2
    src.pull(ticks[0] - 1, m)
    assert m.decision_tick is None and m.rows == []


def test_ui_log_sink_keeps_decisions_and_writes_the_file(tmp_path):
    from bloonsim.decision.declog import read_log

    path = tmp_path / "game.decisions.jsonl"
    sink = UiLogSink(path, maxlen=3)
    sink.write({"type": "header", "player": "search:default", "compute": {"checkpoint_reserve": False}})
    for t in range(5):
        sink.write({"type": "fork", "ids": {"tick": t}})
        sink.write({"type": "decision", "ids": {"tick": 6 * t}})
    sink.write({"type": "summary"})
    sink.close()
    assert sink.forks == 5 and sink.n == 5 and len(sink.records) == 3
    new, n = sink.since(3)
    assert n == 5 and [record_tick(r) for r in new] == [18, 24]
    assert sink.since(5) == ([], 5)
    on_disk = read_log(path)
    assert [r["type"] for r in on_disk] == ["header"] + ["decision"] * 5 + ["summary"]
    m = TableModel()
    src = LiveSource(sink)
    src.pull(100, m)
    assert m.player == "search:default" and m.decisions == 3


@pytest.mark.needs_game_data
def test_table_overlay_on_a_bot_game(pg, gd):
    """A short inline bot game with the UI sink: decision records arrive and the table draws them (no extra
    simulation: the sink only receives what the player's DecisionLogger writes)."""
    from bloonsim.ui.botgame import bot_match
    from bloonsim.ui.hud import Hud, UiState
    from bloonsim.ui.table import TableOverlay

    sink = UiLogSink()
    d = bot_match(gd, opponent="scripted", workers=0, threaded=False, log_sink=sink)
    surf = pg.Surface((1388, 790))
    app = SimpleNamespace(driver=d, hud=Hud(), ui=UiState())
    ov = TableOverlay(LiveSource(sink))
    try:
        for _ in range(30):
            d.advance(20)
            ov.draw(surf, app)
        assert d.error is None
        assert sink.header is not None and sink.n > 0
        assert ov.model.decisions == min(sink.n, len(sink.records))
        assert [r.key for r in ov.model.rows] == [k for k, _ in ROW_KEYS]
        other = d.info(1).my_map_side
        fx, fy, fw, fh = app.hud.geo.field_rect(other)
        x, y, w, h = ov.rect
        assert fx <= x and x + w <= fx + fw and y + h <= fy + fh  # in the corner of the opponent's field
        assert ov.key("t", app) and not ov.visible
    finally:
        d.close()
    assert sink.closed and sink.summary is not None  # the bot's log was closed with its summary
