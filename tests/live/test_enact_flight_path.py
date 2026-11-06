"""[plane-live] The Ace's flight path enacted live: ``TowerCommand(ace, "flight_path", (delta,))`` -> the tower panel's
path arrow (row flight_arrow) clicked until the plane's ``path_index`` in memory (the v4 aircraft record +0x360, via
the importer's ``restore_flight`` and ``TowerView.flight_path``) reads the wanted path. The recorded Ace panel (E10
match 4, tick 12394): the box NextFlightMode (64.25, 356, 121.5, 22.5) and the right arrow NextFlightMode (170.5,
358.75, 11.5, 16.5) lie over the enabled Ability buttons; the left arrow PrevFlightMode (68, 358.75, 11.5, 16.5) has
a free point."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.live.enact_ui import UI_KINDS, UIAbort, _rect_dist, click_point
from bloonsim.live.ui_tree import RecordTree
from bloonsim.match.actions import TowerCommand
from tests.live.test_enact_ui import _IO, _real, _real_planner


def _panel():
    (snap,) = _real("real_hud_tower_panel.json")
    return snap, snap.screen_widget("CTowerUpgradeScreen_Tablet")


def test_the_arrow_click_point_is_inside_the_prev_arrow_and_clear_of_the_ability_buttons():
    snap, pn = _panel()
    p = _real_planner(RecordTree([snap]))
    arrow, way, why = p._flight_arrow(snap, pn)
    assert arrow is not None and arrow.name == "PrevFlightMode" and way == "prev"
    assert "NextFlightMode has no point" in why
    pt, _info = click_point(snap, arrow, p.click_clearance)
    assert arrow.rect.contains(*pt)
    abil = [w for w in snap.widgets if w.name == "Ability" and w.button and w.visible and w.enabled]
    assert len(abil) == 3 and all(not w.rect.contains(*pt) for w in abil)
    assert min(_rect_dist(pt, (w.rect.x, w.rect.y, w.rect.w, w.rect.h)) for w in abil) >= 0.75
    box = next(w for w in snap.widgets if w.name == "NextFlightMode" and w.under(pn) and w.rect.w > 20)
    assert p._flight_box(box) and not p._flight_box(arrow)
    with pytest.raises(UIAbort, match="flight-path box"):
        p._click(_IO(RecordTree([snap])), snap, box, "box")


def test_path_0_to_2_takes_two_clicks_and_verifies_by_memory():
    snap, pn = _panel()
    tree = RecordTree([snap])
    p = _real_planner(tree)
    state = {"path": 0}
    p.flight_reader = lambda tid: state["path"]
    arrow, _way, _why = p._flight_arrow(snap, pn)

    def on_click(gp):
        assert arrow.rect.contains(*gp)
        state["path"] = (state["path"] + 1) % 3  # the planted memory: each arrow press moves the path once

    io = _IO(tree, on_click=on_click)
    tv = SimpleNamespace(id=1, type_name="MonkeyAce", x=0.0, y=0.0, flight_path=0)
    assert p._run_flight_path(io, tv, 2) is True
    assert len(io.clicks) == 2 and state["path"] == 2 and io.keys == []
    # the verify step: the Observation's flight_path reads the wanted path
    est = SimpleNamespace(observation=SimpleNamespace(tick=100, my_board=SimpleNamespace(towers=(tv,))))
    chk = p.memory_check(TowerCommand(1, "flight_path", (2,)), est)
    assert chk.kind == "flight_path"
    seen = lambda fp: SimpleNamespace(my_board=SimpleNamespace(towers=(SimpleNamespace(id=1, flight_path=fp),)))  # noqa: E731
    assert chk._state(seen(1)) is False and chk._state(seen(2)) is True
    assert chk.info["path_after"] == 2


def test_no_free_arrow_refuses_with_escape_and_no_click():
    snap, pn = _panel()
    for w in snap.widgets:
        if w.name == "PrevFlightMode":
            w.enabled = False
    tree = RecordTree([snap])
    p = _real_planner(tree)
    p.flight_reader = lambda tid: 0
    io = _IO(tree)
    tv = SimpleNamespace(id=1, type_name="MonkeyAce", x=0.0, y=0.0, flight_path=0)
    with pytest.raises(UIAbort, match="Escape pressed"):
        p._run_flight_path(io, tv, 1)
    assert io.clicks == [] and io.keys == ["escape"]


def test_tower_command_is_a_ui_kind_and_other_commands_are_unsupported():
    from bloonsim.screen.actuator import PlanError

    assert "TowerCommand" in UI_KINDS
    snap, _pn = _panel()
    p = _real_planner(RecordTree([snap]))
    with pytest.raises(PlanError, match="unsupported action TowerCommand 'move_target'"):
        p._plan_TowerCommand(TowerCommand(1, "move_target", (1.0, 2.0)), None)


def test_live_targeting_ranks_the_paths(monkeypatch):
    """The live player (``early_submit`` set) ranks the flight paths and emits the path TowerCommand."""
    from bloonsim.decision import targeting as TG

    calls = []

    def fake_best_mode(belief, tid, horizon, **kw):
        calls.append(kw)
        ch = TG.ModeChoice(tower_id=tid, type_name="MonkeyAce", mode="Any", cur_mode="Any", path=2, cur_path=0)
        return ch

    monkeypatch.setattr(TG, "best_mode", fake_best_mode)
    tv = SimpleNamespace(id=5, type_name="MonkeyAce", kind="tower", p1=1, p2=0, x=1.0, y=2.0)
    belief = SimpleNamespace(sides={0: SimpleNamespace(towers={5: object()})})
    player = SimpleNamespace(_gd_=lambda: None, _my_towers=lambda obs: [tv], _belief=lambda: belief,
                             _native_refusal=lambda b: None, early_submit=object(), behaviour={}, orders=[],
                             planner=None)
    obs = SimpleNamespace(round=7, tick=1234, player=0)
    acts = TG.AutoTargeting().step(player, obs)
    assert calls and calls[0]["paths"] is True
    assert acts == [TowerCommand(5, "flight_path", (2,))]
