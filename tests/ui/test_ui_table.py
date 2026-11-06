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
    assert len(files) >= 3  # the retired decision player's logs (saved logs of that schema still render)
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


def _search_row(tick: int, *, chosen: str = "hold", how: str = "p2", lethal: bool = False, refusals=()) -> dict:
    """A ``search/1`` row (``bloonsim/search/record.py``) with a hold, an economy move and one rush."""
    cands = [{"id": "hold", "kind": "hold", "cost": 0.0, "p1_ok": not lethal, "p1_margin": 0.0, "p3_ok": False,
              "p_kill_min": 0.0, "score": 0.5},
             {"id": "economy:farm.place", "kind": "economy", "cost": 1100.0, "p1_ok": not lethal, "p1_margin": 2.0,
              "p3_ok": False, "p_kill_min": 0.0, "score": 0.6},
             {"id": "attack:rush:Pink:x", "kind": "attack", "cost": 900.0, "p1_ok": True, "p1_margin": 1.0,
              "p3_ok": how == "p3", "p_kill_min": 0.95 if how == "p3" else 0.1, "score": 0.4}]
    return {"type": "search", "schema": "search/1", "tick": tick, "round": 3, "seq": 0, "cash": 1200.0,
            "free": 1200.0, "income": 300.0, "lives": [150, 140],
            "belief": {"tick": tick, "p": {"eco": 0.6, "rusher": 0.3, "turtle": 0.1}}, "candidates": cands,
            "chosen": chosen, "how": how, "lethal": lethal, "refusals": [dict(r) for r in refusals], "horizon": 1800,
            "forks": 12, "wall_s": 0.25}


def test_urgency_colours_on_search_rows():
    """A root decision log: the choice colours by how it was made (lethal alert, P3 go, a hold idle), refusals
    warn, the rows are the search rows."""
    from bloonsim.ui.table import SEARCH_ROW_KEYS

    m = TableModel()
    m.feed(_search_row(60))
    rows = {x.key: x for x in m.rows}
    assert [x.key for x in m.rows] == [k for k, _ in SEARCH_ROW_KEYS] and m.decision_tick == 60
    assert rows["decision"].level == "idle" and rows["decision"].text.startswith("hold (p2)")
    assert rows["belief"].text.startswith("eco 0.60") and rows["lives"].text == "150 vs 140"
    assert rows["refused"].text == "-" and rows["survive"].level == "ok"
    m.feed(_search_row(120, chosen="attack:rush:Pink:x", how="p3",
                       refusals=[{"rule": "inv.farm", "id": "defence:new:MonkeyAce", "line": "x"}]))
    rows = {x.key: x for x in m.rows}
    assert rows["decision"].level == "go" and rows["attack"].level == "go" and "0.95" in rows["attack"].text
    assert rows["refused"].level == "warn" and "inv.farm" in rows["refused"].text
    m.feed(_search_row(180, chosen="economy:farm.place", how="lethal", lethal=True))
    rows = {x.key: x for x in m.rows}
    assert rows["decision"].level == "alert" and rows["survive"].level == "alert" and m.decisions == 3


def test_age_and_eta():
    r = TableRow("fix", "fix need", "x", tick=600, level="warn", eta_tick=1200, eta_label="needed")
    assert r.age_s(900) == 5.0
    assert r.eta(900) == "needed in 5s" and r.eta(1300) == "needed now"
    assert TableRow("kill", "kill", "-", 10).eta(20) == ""


def test_timeline_source_follows_the_clock_and_seeks_back():
    recs = [{"type": "header", "schema": "search/1", "player": "root"}] + [_search_row(t) for t in (0, 60, 120, 180)]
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
    """A short inline bot game with the UI sink: the root player's ``search/1`` rows arrive and the table draws them
    (no extra simulation: the sink only receives what the player logs)."""
    from bloonsim.ui.botgame import bot_match
    from bloonsim.ui.hud import Hud, UiState
    from bloonsim.ui.table import SEARCH_ROW_KEYS, TableOverlay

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
        assert [r.key for r in ov.model.rows] == [k for k, _ in SEARCH_ROW_KEYS]
        other = d.info(1).my_map_side
        fx, fy, fw, fh = app.hud.geo.field_rect(other)
        x, y, w, h = ov.rect
        assert fx <= x and x + w <= fx + fw and y + h <= fy + fh  # in the corner of the opponent's field
        assert ov.key("t", app) and not ov.visible
    finally:
        d.close()
    assert sink.closed and sink.summary is not None  # the bot's log was closed with its summary
