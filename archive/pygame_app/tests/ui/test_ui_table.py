"""The corner analysis table (FEATURE_QUEUE §3, simulator part): the overlay on a short bot game.

[archived at bbeff39a] The test of tests/ui/test_ui_table.py that needs the archived pygame app
(``ui.botgame.bot_match``, ``ui.hud``), verbatim. The row-builder and source tests stay in tests/ui/test_ui_table.py.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.ui.table import LiveSource, UiLogSink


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
