"""The UI-tree enactor (``bloonsim.live.enact_ui``, the enactment overhaul's A3).

* The field mapping from the match record's CMap rect of our slot, and its proof on the E10 traces: match 3 (slot 1,
  the right side) clicked every placement on the opponent's field; the right side's point is rect1's.
* A fake client (no game): the HUD of ``fixtures/ui/hud_*.json`` as UI snapshots, clicks hit-tested on its widgets in
  game screen units through the letterbox window mapping of match 3's window, the field rects of the fixture's match
  record, a selected tower's panel that replaces the shop and the send panel (``hud_overlays.json``), the rules popup,
  the send panel's pages; its frames carry the memory Observation and the engine events the memory predicates read.
* Every kind's happy path and its precondition refusals (no input sent), the panel guard (Escape first, the rules
  popup's close widget), a disabled send cell refused not clicked, the wrong tower's panel not acted on, a moved
  window followed, unsupported kinds refused.
"""

from __future__ import annotations

import copy
import json
import math
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.constants import BLOON_TYPE_FLAGS
from bloonsim.live.actuate import GuardResult
from bloonsim.live.enact_ui import (FieldMap, IncomeBoost, UI_KINDS, UIEnactor, bloon_of_set, evidence_of, send_rows,
                                    ui_unsupported_reason)
from bloonsim.live.ui_tree import FakeUITree, snapshot_from_json
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, SandboxSpawn, SellTower, SendBloons,
                                    SetAimPoint, SetTargeting, TowerCommand, UpgradeTower, UseAbility, WithdrawBank)
from bloonsim.match.events import Event, EventKind
from bloonsim.screen.actuator import Timing

FIX = Path(__file__).resolve().parent / "fixtures" / "ui"
OK_GUARD = GuardResult(True, "fake client (tests)", mode="Arena")
FAST = Timing(after_click=0.0, after_key=0.0, between_actions=0.0, verify_timeout=0.5, verify_poll=0.01)


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def _rects(m: dict) -> list[tuple[float, float, float, float]]:
    return [tuple(float(m[f"rect{s}_{c}"]) for c in "abcd") for s in (0, 1)]


# ------------------------------------------------------------------------------------------------------------------
# the window mapping of the tests (A1 owns the real one): the game's 512 x 384 screen letterboxed into the content
# view under the title bar, scale = content height / 384
# ------------------------------------------------------------------------------------------------------------------
class Win:
    def __init__(self, content_w=1089.0, content_h=742.0, title_h=28.0, origin=(0.0, 0.0)):
        self.w, self.h, self.title, self.origin = content_w, content_h, title_h, origin

    @property
    def s(self) -> float:
        return self.h / 384.0

    def to_window(self, gx, gy):
        ox = (self.w - 512.0 * self.s) / 2.0
        return self.origin[0] + ox + self.s * gx, self.origin[1] + self.title + self.s * gy

    def to_game(self, wx, wy):
        ox = (self.w - 512.0 * self.s) / 2.0
        return (wx - self.origin[0] - ox) / self.s, (wy - self.origin[1] - self.title) / self.s


# ------------------------------------------------------------------------------------------------------------------
# 1. the field mapping and its proof on the traces
# ------------------------------------------------------------------------------------------------------------------
def test_field_map_from_the_match_record_of_either_slot():
    left, right = _load("hud_left.json")["match"], _load("hud_right.json")["match"]
    fl, fr = FieldMap.from_match(left), FieldMap.from_match(right)
    assert fl.slot == 0 and fl.rect == (16.0, 256.0, 0.0, 320.0)
    assert fr.slot == 1 and fr.rect == (256.0, 496.0, 0.0, 320.0)
    assert fl.to_game(22.0, 204.0) == (38.0, 204.0)  # match 1 / 2 audit: trace x = ours + 16 on the left
    assert fr.to_game(112.0, 214.0) == (368.0, 214.0)
    assert fr.to_local(368.0, 214.0) == (112.0, 214.0)
    assert fr.contains(368.0, 214.0) and not fr.contains(128.0, 214.0)
    ctx = SimpleNamespace(rects=_rects(right), local_slot=1)
    assert FieldMap.from_context(ctx) == fr
    # never guessed: a spectator slot, a degenerate rect or no record gives no map
    assert FieldMap.from_match(right, slot=-1) is None
    assert FieldMap.from_rects([(0, 0, 0, 0), (0, 0, 0, 0)], 0) is None
    assert FieldMap.from_match(None) is None and FieldMap.from_context(None) is None
    # a scaled rect (not a 512 x 384 client): side-local stays 240 x 320
    fs = FieldMap.from_rects([(0, 480, 0, 640), (480, 960, 0, 640)], 1)
    assert fs.to_game(120.0, 160.0) == (720.0, 320.0)


#: E10 match 3 (game_data/live_sessions/e10_match3): recorder.log input lines (window points) and the trace's
#: player.touch2 of slot 1 (game screen units) at the same input, read from
#: traces/validation/btdb_20261103_231025_concrete_alley_Arena_m1.btrace (the window: frame (271, 103, 1089, 770),
#: content 1089 x 742 under the 28 pt title bar, recorder.log line 9)
M3_TOUCHES = [  # (window point, touch, what)
    ((297.2, 442.1), (128.01, 214.29), "field: PlaceTower Bloonchipper (112, 214), input 18 / trace t377"),
    ((268.2, 244.8), (113.00, 112.21), "field: PlaceTower MonkeyApprentice (97, 112), input 34 / t945"),
    ((246.9, 241.0), (101.99, 110.21), "field: PlaceTower Bloonchipper (86, 110), input 54 / t1853"),
    ((246.9, 210.0), (101.99, 94.20), "field: PlaceTower Bloonchipper (86, 94), input 58 / t2094"),
    ((297.2, 260.3), (128.01, 120.22), "field: PlaceTower MonkeyApprentice (112, 120), input 85 / t3549"),
    ((326.0, 687.5), (142.91, 341.31), "shop card 2 (Bloonchipper)"),
    ((172.0, 687.5), (63.22, 341.31), "shop card 0 (MonkeyApprentice)"),
    ((701.0, 683.0), (337.00, 338.97), "send cell RedGroup1"),
    ((765.0, 683.0), (370.12, 338.97), "send cell BlueGroup1: landed 3 times (act.jsonl seq 24 / 27 / 29, "
                                       "send_queued event ticks 3540 / 3782 / 3843; touches at t3573 / t3816 / t3875)"),
]
#: the asked side-local points of the five field touches (act.jsonl / reading.md)
M3_ASKED = [(112.0, 214.0), (97.0, 112.0), (86.0, 110.0), (86.0, 94.0), (112.0, 120.0)]
#: the opponent's (slot 0, left) towers in match 3: first record positions (game units)
M3_OPP_TOWERS = [(99.85, 50.42), (90.27, 73.55)]
#: E10 match 2 (our slot 0, left): the opponent's (slot 1, right) towers and our own placements (touch == tower)
M2_OPP_TOWERS = [(370.76, 91.97), (415.75, 198.29), (471.48, 106.53), (471.48, 147.08), (418.49, 74.87)]
M2_OWN = [((37.94, 204.28), (37.94, 204.28), (22.0, 204.0)), ((101.99, 22.15), (101.99, 22.15), (86.0, 22.0))]


def test_match3_right_side_mapping_is_proved_on_the_trace():
    rec = _load("hud_right.json")["match"]
    ours, theirs = FieldMap.from_match(rec), FieldMap.from_match(rec, slot=0)
    win = Win()
    # the test's window mapping reproduces every recorded input point from its trace touch (field and HUD alike)
    for wp, touch, what in M3_TOUCHES:
        got = win.to_window(*touch)
        assert math.hypot(got[0] - wp[0], got[1] - wp[1]) < 0.1, (what, got, wp)
    # the old mapping's five field touches are the ASKED side-local points on rect0, the opponent's field (where the
    # opponent's towers stand); the right side's mapping puts each one on rect1, our field
    for (_wp, touch, what), asked in zip(M3_TOUCHES[:5], M3_ASKED):
        assert theirs.contains(*touch) and not ours.contains(*touch), what
        lx, ly = theirs.to_local(*touch)
        assert abs(lx - asked[0]) < 0.35 and abs(ly - asked[1]) < 0.35, (what, (lx, ly), asked)
        gx, gy = ours.to_game(*asked)
        assert ours.contains(gx, gy) and gx == asked[0] + 256.0 and gy == asked[1]
    for t in M3_OPP_TOWERS:
        assert theirs.contains(*t) and not ours.contains(*t)
    # match 2 (left): the right-side opponent's towers lie in rect1; our landed placements are touch == tower on rect0
    m2_ours, m2_theirs = FieldMap.from_match(_load("hud_left.json")["match"]), FieldMap.from_match(rec, slot=1)
    for t in M2_OPP_TOWERS:
        assert m2_theirs.contains(*t) and not m2_ours.contains(*t)
    for touch, tower, asked in M2_OWN:
        assert touch == tower
        lx, ly = m2_ours.to_local(*tower)
        assert abs(lx - asked[0]) < 0.35 and abs(ly - asked[1]) < 0.35
    # the window point the enactor clicks for match 3's first placement
    wx, wy = win.to_window(*ours.to_game(112.0, 214.0))
    assert abs(wx - 760.9) < 0.2 and abs(wy - 441.5) < 0.2


M3_TRACE = Path("game_data/live_sessions/e10_match3/traces/validation/btdb_20261103_231025_concrete_alley_Arena_m1.btrace")


def _m3_trace() -> Path | None:
    here = Path(__file__).resolve()
    for root in (here.parents[2], here.parents[4]):  # this checkout, then the main checkout above wt/<branch>
        if (root / M3_TRACE).is_file():
            return root / M3_TRACE
    return None


def test_field_mapping_replayed_on_the_match3_trace():
    """[ui-integrate] The run's ``--ui`` field mapping read from the match-3 trace itself (not transcribed): the match
    record gives slot 1 and rect1; the same rects as the importer's (``trace.diff._rects``: ``LiveContext.rects``,
    which ``FieldMap.from_context`` reads); every tower record of each slot lies in that slot's rect, and its
    side-local point is the importer's ``LiveContext.xy``. The trace has no R_UI records (recorded before
    ui-tree-dylib): the locators are proved on the synthetic fixtures only, the live bench proves them on the game."""
    path = _m3_trace()
    if path is None:
        pytest.skip(f"{M3_TRACE} not on disk (git-ignored)")
    from bloonsim.live.importer import LiveContext
    from bloonsim.live.ui_tree import iter_trace_snapshots
    from bloonsim.trace import diff as D
    from bloonsim.trace.reader import Trace

    tr = Trace(path)
    m = tr.match
    fm = FieldMap.from_match(m)
    assert fm.slot == 1 and fm.rect == (256.0, 496.0, 0.0, 320.0)
    assert D.rect_usable(m) and [tuple(map(float, r)) for r in D._rects(m)] == [FieldMap.from_match(m, slot=0).rect,
                                                                               fm.rect]
    assert FieldMap.from_context(SimpleNamespace(rects=D._rects(m), local_slot=m["local_slot"])) == fm
    ctx = LiveContext(gd=None, config=None, names=None, local_slot=1, rects=D._rects(m))
    seen = {0: 0, 1: 0}
    frames = {0: 0, 1: 0}
    for fr in tr.frames():
        frames[fr.slot] += 1
        side = FieldMap.from_match(m, slot=fr.slot)
        for t in fr.towers:
            x, y = float(t["x"]), float(t["y"])
            assert side.contains(x, y), (fr.slot, fr.tick, x, y)
            lx, ly = side.to_local(x, y)
            ix, iy = ctx.xy(fr.slot, x, y)
            assert abs(lx - ix) < 1e-3 and abs(ly - iy) < 1e-3
            gx, gy = side.to_game(lx, ly)
            assert abs(gx - x) < 1e-3 and abs(gy - y) < 1e-3
            seen[fr.slot] += 1
    # the opponent's (slot 0) towers all in rect0; ours: none in the whole match (the old mapping clicked our five
    # placements onto rect0, the opponent's field: test_match3_right_side_mapping_is_proved_on_the_trace)
    assert frames[0] > 0 and frames[1] > 0 and seen[0] > 0 and seen[1] == 0, (frames, seen)
    assert next(iter_trace_snapshots(path), None) is None  # no R_UI records in this trace


# ------------------------------------------------------------------------------------------------------------------
# 2. the fake client
# ------------------------------------------------------------------------------------------------------------------
def _walk(ws):
    """Every widget dict of a fixture widget list (depth first)."""
    for w in ws:
        yield w
        yield from _walk(w.get("children") or ())


def _walk_screens(screens):
    for s in screens:
        yield s
        yield from _walk_screens(s.get("children") or ())


def _fill(obj, **fill):
    """A copy of a fixture dict with ``{type}`` / ``{gid}`` / ``{mode}`` / ``{name}`` filled in its strings."""
    if isinstance(obj, dict):
        return {k: _fill(v, **fill) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_fill(v, **fill) for v in obj]
    if isinstance(obj, str) and "{" in obj:
        out = obj.format(**fill)
        return int(out) if obj == "{gid}" else out
    return obj


def _hid(w) -> str:
    """A widget's test handle: ``extra._id``, else its name."""
    return str((w.extra if hasattr(w, "extra") else w.get("extra") or {}).get("_id")
               or (w.name if hasattr(w, "name") else w.get("name")) or "")


def _inside(p, r):
    r = tuple(r)
    return r[0] <= p[0] <= r[0] + r[2] and r[1] <= p[1] <= r[1] + r[3]


def _centre(w):
    r = tuple(w.rect)
    return r[0] + r[2] / 2.0, r[1] + r[3] / 2.0


TOWER_COST = {"MonkeyApprentice": 400.0, "BananaFarm": 250.0, "Bloonchipper": 600.0, "MortarTower": 750.0}
UPGRADES = ((100.0, 200.0, 300.0, 400.0), (150.0, 250.0, 350.0, 450.0))
POWER_MODE = {"TrackPower_MonkeyGlue": "Tower", "EconomyPower_EcoBoost": "InstantUse",
              "BloonPower_ImprovedBoost": "InstantUse"}
#: the containers a selected tower's panel replaces (the shop's cards, the send / income panel; extra._id)
BOTTOM_PANELS = ("shop_panel", "send_panel", "income_panel")


def fake_gd():
    def td(cost):
        return SimpleNamespace(base_cost=cost, upgrade_prices=UPGRADES, legal_combos=None, available_target_modes=(),
                               raw={})

    return SimpleNamespace(towers={k: td(v) for k, v in TOWER_COST.items()},
                           rules=SimpleNamespace(price_modifier=1.0, camo_unlock_round=12, regen_unlock_round=8,
                                                 disable_regen_bloons=False),
                           powers={k: SimpleNamespace(placement_mode=v, max_cooldown=60.0) for k, v in POWER_MODE.items()})


class FakeClient:
    """The game for the enactor: UI snapshots (``snapshot``), the input backend (``click`` / ``move`` / ``key`` /
    ``sleep``, window points) and the memory frames (``frame``)."""

    def __init__(self, fixture="hud_left.json", *, cash=5000.0, income=250.0, rnd=6, towers=(), win=None):
        self.fx, self.ov = _load(fixture), _load("hud_overlays.json")
        self.slot = int(self.fx["match"]["local_slot"])
        self.rects = _rects(self.fx["match"])
        self.win = win or Win(**{k: self.fx["window"][k] for k in ("content_w", "content_h", "title_h")})
        self.lock = threading.RLock()
        self.tick, self.round, self.cash, self.income = 100, rnd, float(cash), float(income)
        self.towers: dict[int, dict] = {}
        self.tower_ids: dict[int, dict[int, int]] = {0: {}, 1: {}}
        self._next = 1
        for t in towers:
            self.add_tower(*t)
        self.held = None
        self.selected = None
        self.page = 0
        self.toggles = {"camo": False, "regrow": False}
        self.rules_popup = False
        self.pending_power = None
        self.powers = {p: {"uses": 3, "ready_in": 0.0} for p in self.fx["powers"]}
        sc = self.fx.get("send_cells") or {"top": [], "bottom": []}
        names = list(sc["top"]) + list(sc["bottom"])
        self.send_menu = {bs: {"cost": 25.0 + 17.0 * i, "unlocked": True} for i, bs in enumerate(names)}
        self.disabled: set[str] = set()
        self.removed: set[str] = set()
        self.panel_identity = None  # (type, gid) the panel shows instead of the selected tower's
        self.place_selects = True
        self.collectables: list[dict] = []
        self.inputs: list[tuple] = []
        self._new: list[tuple] = []
        #: ui-tree-2 planted states: the placement ghost's verdict while a tower is held (None: no ghost screen),
        #: extra fields per widget handle, a touch widget drawn over a handle's widget, the window's state bits
        self.ghost: bool | None = None
        self.extra_over: dict[str, dict] = {}
        self.cover_over: str | None = None
        self.win_state: int = 0

    # ---- state helpers ----
    def add_tower(self, type_name, x, y, p1=0, p2=0, targeting="First", ability=None):
        tid = self._next
        self._next += 1
        self.towers[tid] = {"type": type_name, "x": float(x), "y": float(y), "p1": p1, "p2": p2,
                            "targeting": targeting, "gid": 1000 + tid, "ability": ability}
        self.tower_ids[self.slot][1000 + tid] = tid
        return tid

    def _emit(self, kind, player, side, data):
        self._new.append((kind, player, side, data))

    def window_of(self, gx, gy):
        return tuple(round(v, 1) for v in self.win.to_window(gx, gy))

    def widget(self, handle):
        """A widget of the current tree by its test handle (``extra._id``, else its name)."""
        return next(w for w in self.snapshot().widgets if w.kind != "screen" and _hid(w) == handle)

    def clicks(self):
        return [(x, y) for k, *p in self.inputs if k == "click" for x, y in [p]]

    # ---- the UI tree (a real ui_tree.Snapshot from the fixture's nested screens) ----
    def tree(self) -> dict:
        panel = self.selected is not None
        screens = copy.deepcopy(self.fx["screens"])
        game = screens[0]
        sel = self.towers.get(self.selected) if panel else None
        for s in _walk_screens(screens):
            if s["cls"] == "CBloonSpawningScreen_Tablet":
                s["widgets"][0]["children"].extend(self._cells())
            for w in _walk(s.get("widgets") or ()):
                ex = w.setdefault("extra", {})
                hid, name = ex.get("_id"), w.get("name")
                if panel and hid in BOTTOM_PANELS:
                    w["visible"] = False  # the tower panel replaces the shop and the send / income panel
                if name in ("Camo", "Regen"):
                    key = "camo" if name == "Camo" else "regrow"
                    ex["on"] = self.toggles[key]
                    ex["locked"] = (key == "camo" and self.round < 12) or (key == "regrow" and self.round < 8)
                if name == "NextPage":
                    w["enabled"] = self.page < self._pages() - 1
                if name == "PrevPage":
                    w["enabled"] = self.page > 0
                if w.get("cls") == "CPowerButton":
                    p = self.powers[ex["power"]]
                    w["enabled"] = p["uses"] > 0 and p["ready_in"] <= 0.0
                if name == "Ability":
                    w["visible"] = sel is not None and sel["ability"] is not None
        if panel:
            t = self.towers[self.selected]
            typ, gid = self.panel_identity or (t["type"], t["gid"])
            game.setdefault("children", []).append(_fill(self.ov["panel"], type=typ, gid=gid, mode=t["targeting"],
                                                         name=typ))
        if self.rules_popup:
            game["top"] = False
            screens.append(copy.deepcopy(self.ov["rules_popup"]))
        for s in _walk_screens(screens):
            for w in _walk(s.get("widgets") or ()):
                w.setdefault("extra", {}).update(self.extra_over.get(_hid(w) or "", {}))
        if self.cover_over is not None:  # a (non-popup) screen drawn last with a button over that widget
            r = next(w["rect"] for s in _walk_screens(screens) for w in _walk(s.get("widgets") or ())
                     if _hid(w) == self.cover_over)
            game.setdefault("children", []).append({"cls": "CTipOverlay", "widgets": [
                {"cls": "CSpriteButton", "name": "TipClose", "rect": list(r), "button": True}]})
        if self.ghost is not None and self.held is not None:
            game.setdefault("children", []).append({"cls": "CTowerPlacementScreen", "widgets": [],
                                                    "extra": {"placement_valid": self.ghost}})
        for s in _walk_screens(screens):
            s["widgets"] = self._prune(s.get("widgets") or [])
        out = {"tick": self.tick, "screens": screens}
        if self.win_state:
            out["geometry"] = {"input_scale": 2.0, "input_off_x": 0.0, "input_off_y": 0.0, "true_height": 742,
                               "win_x": 0.0, "win_y": 0.0, "win_w": 1089.0, "win_h": 770.0, "view_x": 0.0,
                               "view_y": 0.0, "view_w": 1089.0, "view_h": 742.0, "win_state": self.win_state}
        return out

    def _prune(self, ws):
        out = []
        for w in ws:
            if _hid(w) in self.removed:
                continue
            if _hid(w) in self.disabled:
                w["enabled"] = False
            w["children"] = self._prune(w.get("children") or [])
            out.append(w)
        return out

    def snapshot(self):
        with self.lock:
            return snapshot_from_json(self.tree(), source="fake client")

    def _pages(self):
        sc = self.fx.get("send_cells")
        if not sc:
            return 1
        ncol = max(len(sc["top"]), len(sc["bottom"]))
        return 1 + max(0, -(-(ncol - sc["visible"]) // sc["step"]))

    def _cells(self):
        """The send cells as A1 publishes them: CBloonButton "BloonSet" with the bloon type only (extra.bloon /
        bloon_flag), the top row's sets over the bottom row's, one column per set; the page shows four columns."""
        sc = self.fx.get("send_cells")
        if not sc:
            return []
        ncol = max(len(sc["top"]), len(sc["bottom"]))
        start = min(sc["step"] * self.page, ncol - sc["visible"])
        out = []
        for row, names in enumerate((sc["top"], sc["bottom"])):
            for c, bs in enumerate(names):
                k = c - start
                on_page = 0 <= k < sc["visible"]
                cx = sc["xs"][k] if on_page else sc["xs"][0] + sc["pitch"] * k
                cy = sc["y"][row]
                bloon = bloon_of_set(bs)
                r = [cx - sc["w"] / 2, cy - sc["h"] / 2, sc["w"], sc["h"]]
                out.append({"cls": "CBloonButton", "name": "BloonSet", "rect": r, "visible": on_page,
                            "enabled": self.send_menu[bs]["unlocked"], "button": True,
                            "extra": {"bloon": bloon, "bloon_flag": BLOON_TYPE_FLAGS[bloon], "_id": bs},
                            "children": [{"cls": "CTextObject", "text": f"${self.send_menu[bs]['cost']:g}",
                                          "rect": [r[0], r[1] + 20, r[2], 7], "button": False}]})
        return out

    # ---- the input backend ----
    def move(self, x, y):
        with self.lock:
            self.inputs.append(("move", round(x, 1), round(y, 1)))
            gx, gy = self.win.to_game(x, y)
            a, b, c, d = self.rects[self.slot]
            lx, ly = gx - a, gy - c
            for p in list(self.collectables):
                if math.hypot(p["x"] - lx, p["y"] - ly) <= 20.0:
                    self.collectables.remove(p)
                    self.cash += p["value"]

    def key(self, name):
        with self.lock:
            self.inputs.append(("key", name))
            if name != "escape":
                return
            if self.rules_popup:
                self.rules_popup = False
            elif self.selected is not None:
                self.selected = None
            self.held = None
            self.pending_power = None

    def sleep(self, s):
        time.sleep(s)

    def click(self, x, y, button="left"):
        with self.lock:
            self.inputs.append(("click", round(x, 1), round(y, 1)))
            gp = self.win.to_game(x, y)
            snap = self.snapshot()
            if self.rules_popup:  # modal: only its own widgets take a click
                close = next(w for w in snap.widgets if w.name == "Continue" and w.screen == "CRuleSetPopup")
                if _inside(gp, close.rect):
                    self.rules_popup = False
                return
            # the touch goes to the deepest button (an IInput widget) under the point; labels / sprites take none
            buttons = [w for w in snap.widgets if w.kind != "screen" and w.visible and w.button
                       and _inside(gp, w.rect)]
            hit = max(buttons, key=lambda w: w.depth) if buttons else None
            if self.selected is not None:
                root = snap.screen_widget("CTowerUpgradeScreen_Tablet")
                if hit is not None and hit.screen == "CTowerUpgradeScreen_Tablet":
                    self._panel_click(hit)
                    return
                if root is not None and _inside(gp, root.rect):
                    return  # the panel covers the HUD under it
            if hit is not None:
                self._hud_click(hit)
                return
            self._field_click(gp)

    def _panel_click(self, w):
        tid = self.selected
        t = self.towers[tid]
        if not w.enabled:
            return
        if w.name in ("FirstUpgrade", "SecondUpgrade"):
            path = 0 if w.name == "FirstUpgrade" else 1
            tier = (t["p1"], t["p2"])[path]
            price = UPGRADES[path][tier]
            if self.cash >= price:
                self.cash -= price
                t["p1" if path == 0 else "p2"] += 1
                self._emit(EventKind.TOWER_UPGRADED, self.slot, self.slot,
                           {"tower_id": tid, "path": path, "tier": tier + 1, "cost": price})
        elif w.name == "Sell":
            del self.towers[tid]
            self.cash += 100.0
            self.selected = None
            self._emit(EventKind.TOWER_SOLD, self.slot, self.slot, {"tower_id": tid, "value": 100.0})
        elif w.name in ("NextTargetMode", "PrevTargetMode"):
            modes = ["First", "Last", "Close", "Strong"]
            step = 1 if w.name == "NextTargetMode" else -1
            t["targeting"] = modes[(modes.index(t["targeting"]) + step) % len(modes)]
            self._emit(EventKind.TARGETING_CHANGED, self.slot, self.slot, {"tower_id": tid, "mode": t["targeting"]})

    def _hud_click(self, w):
        screen = w.screen
        if not w.enabled:
            return
        if screen == "CTowerSelectionScreen_Tablet":
            if w.name == "Ability":
                t = self.towers.get(self.selected) if self.selected is not None else None
                if t is not None and t["ability"] is not None and t["ability"] <= 0.0:
                    t["ability"] = 30.0
            elif self.cash >= TOWER_COST[w.extra["tower"]]:
                self.held = w.extra["tower"]
        elif screen == "CBloonSpawningScreen_Tablet":
            if w.name == "NextPage":
                self.page += 1
            elif w.name == "PrevPage":
                self.page -= 1
            elif w.name in ("Camo", "Regen"):
                key = "camo" if w.name == "Camo" else "regrow"
                if not w.extra.get("locked"):
                    self.toggles[key] = not self.toggles[key]
            elif w.name == "BloonSet":
                bs = w.extra["_id"]
                cost = self.send_menu[bs]["cost"]
                if self.cash >= cost:
                    self.cash -= cost
                    self._emit(EventKind.SEND_QUEUED, self.slot, 1 - self.slot,
                               {"bloonset": bs, "camo": self.toggles["camo"], "regrow": self.toggles["regrow"]})
        elif w.cls == "CPowerButton":
            p = w.extra["power"]
            if POWER_MODE[p] == "InstantUse":
                self._use_power(p)
            else:
                self.pending_power = p
        elif screen == "CIncomeBoostScreen_Tablet":
            cost, boost = ((50.0, 2.0), (300.0, 15.0), (1000.0, 70.0), (7500.0, 700.0))[w.extra["index"]]
            if self.cash >= cost:
                self.cash -= cost
                self.income += boost

    def _use_power(self, power, at=None):
        p = self.powers[power]
        p["uses"] -= 1
        p["ready_in"] = 30.0
        self._emit(EventKind.POWER_ACTIVATED, self.slot, self.slot, {"power": power, "at": at})

    def _field_click(self, gp):
        a, b, c, d = self.rects[self.slot]
        if not (a <= gp[0] <= b and c <= gp[1] <= d):
            self.held = None  # the opponent's field (E10 match 3): nothing placed
            return
        lx, ly = gp[0] - a, gp[1] - c
        if self.held is not None:
            tid = self.add_tower(self.held, lx, ly)
            self.cash -= TOWER_COST[self.held]
            self._emit(EventKind.TOWER_PLACED, self.slot, self.slot,
                       {"type": self.held, "x": lx, "y": ly, "tower_id": tid, "cost": TOWER_COST[self.held]})
            self.held = None
            self.selected = tid if self.place_selects else None  # E10 match 2: a placed tower stays selected
            return
        if self.pending_power is not None:
            self._use_power(self.pending_power, (lx, ly))
            self.pending_power = None
            return
        near = [(math.hypot(t["x"] - lx, t["y"] - ly), tid) for tid, t in self.towers.items()]
        near = [n for n in near if n[0] <= 8.0]
        self.selected = min(near)[1] if near else None

    # ---- the memory frames ----
    def frame(self):
        with self.lock:
            self.tick += 1
            new, self._new = self._new, []
            evs = tuple(Event(k, self.tick, p, s, d) for k, p, s, d in new)
            towers = tuple(SimpleNamespace(id=tid, type_name=t["type"], x=t["x"], y=t["y"], p1=t["p1"], p2=t["p2"],
                                           kind="tower", targeting=t["targeting"],
                                           ability_ready=(((0, t["ability"]),) if t["ability"] is not None else ()),
                                           sell_value=100) for tid, t in self.towers.items())
            pickups = tuple(SimpleNamespace(**p) for p in self.collectables)
            powers = tuple(SimpleNamespace(power=k, uses_left=v["uses"], ready_in=v["ready_in"])
                           for k, v in self.powers.items())
            menu = tuple(SimpleNamespace(bloonset=k, cost=v["cost"], camo_cost=None, regrow_cost=None,
                                         income_change=0.0, unlocked=v["unlocked"]) for k, v in self.send_menu.items())
            me = SimpleNamespace(cash=self.cash, income=self.income, lives=150, powers=powers,
                                 loadout_towers=tuple(self.fx["loadout"]))
            obs = SimpleNamespace(tick=self.tick, round=self.round, player=self.slot, events=evs, match_over=False,
                                  me=me, my_board=SimpleNamespace(map_side=("left", "right")[self.slot], towers=towers,
                                                                  collectables=pickups),
                                  send_menu=menu)
            t = time.monotonic()
            return SimpleNamespace(seq=self.tick, observation=obs, estimate=SimpleNamespace(observation=obs),
                                   t_capture_start=t, t_capture_end=t, t_built=t, t_perceived=t, game_t=t)


class Rig:
    """The enactor on a fake client, with a frame thread at ~200 Hz."""

    def __init__(self, fixture="hud_left.json", *, to_window=None, **kw):
        self.game = FakeClient(fixture, **kw)
        g = self.game
        imp = SimpleNamespace(ctx=SimpleNamespace(rects=g.rects, local_slot=g.slot), tower_ids=g.tower_ids)
        self.results = []
        feed = SimpleNamespace(importer=imp, note_results=self.results.extend)
        self.enactor = UIEnactor(
            feed, g, to_window or g.win.to_window, g, fake_gd(), dry_run=False, guard=OK_GUARD, timing=FAST,
            planner_kw=dict(ui_wait_s=0.3, select_wait_s=0.3, place_panel_wait_s=0.1, ui_poll_s=0.002),
            executor_kw=dict(publish_slack=0.1),
            actuator_kw=dict(max_rate_s=None, max_actions=None,
                             verify_bounds={"SendBloons": 0.6, "PlaceTower": 0.6, "*": 0.6}))
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.enactor.observe(g.frame())
        self.thread = threading.Thread(target=self._frames, daemon=True)
        self.thread.start()

    def _frames(self):
        while not self._stop.is_set():
            with self.lock:
                self.enactor.observe(self.game.frame())
            time.sleep(0.005)

    def run(self, action, timeout=6.0):
        with self.lock:
            st = self.game.frame()
            self.enactor.observe(st)
            t = self.enactor.submit(action, tick=int(st.observation.tick), decision=1)
        t_end = time.monotonic() + timeout
        got = []
        while time.monotonic() < t_end:
            got += self.enactor.poll()
            r = next((r for r in got if r.ticket.id == t.id), None)
            if r is not None:
                return r
            time.sleep(0.005)
        raise AssertionError(f"no result for {action!r} within {timeout} s")

    def close(self):
        self._stop.set()
        self.thread.join(2.0)
        self.enactor.close()


@pytest.fixture()
def rig_factory():
    rigs = []

    def make(fixture="hud_left.json", **kw):
        r = Rig(fixture, **kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        r.close()


def _steps(r):
    return [e.get("step") for e in evidence_of(r) if "step" in e]


def _assert_refused(r, game, *, contains="", rejected=None, n0=0):
    """Refused with nothing sent: ``game`` has its ``n0`` inputs from before the action only."""
    assert r.status == "refused", (r.status, r.reason)
    assert contains in r.reason, r.reason
    if rejected is not None:
        assert r.detail.get("rejected") == rejected, r.detail
    assert len(game.inputs) == n0, game.inputs
    assert r.t_input is None


# ------------------------------------------------------------------------------------------------------------------
# 3. PlaceTower
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fixture", ["hud_left.json", "hud_right.json"])
def test_place_tower_clicks_the_card_then_our_field_then_escapes_the_panel(rig_factory, fixture):
    rig = rig_factory(fixture)
    g = rig.game
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", (r.reason, evidence_of(r))
    card = g.widget("Bloonchipper")
    field_game = FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0)
    assert field_game == ((128.0 if g.slot == 0 else 368.0), 214.0)
    assert g.inputs[0] == ("click",) + g.window_of(*_centre(card))
    assert ("move",) + g.window_of(*field_game) in g.inputs and ("click",) + g.window_of(*field_game) in g.inputs
    assert g.inputs[-1] == ("key", "escape"), "the placed tower's panel is closed"
    assert g.selected is None and [t["type"] for t in g.towers.values()] == ["Bloonchipper"]
    ev = evidence_of(r)
    click_card = next(e for e in ev if e.get("step") == "shop card Bloonchipper")
    # A1: an unnamed CTowerSelectionButtons in the shop's CDynamicScroller, told by its extra.tower
    assert "CTowerSelectionScreen_Tablet/" in click_card["widget"]["path"]
    assert click_card["widget"]["cls"] == "CTowerSelectionButtons" and click_card["widget"]["name"] == ""
    assert any(e.get("step") == "shop card Bloonchipper read back" for e in ev)
    assert [round(v, 1) for v in click_card["window"]] == list(g.window_of(*_centre(card)))
    place = next(e for e in ev if str(e.get("step", "")).startswith("place Bloonchipper"))
    assert place["slot"] == g.slot and place["game"] == list(field_game) and place["field"] == [112.0, 214.0]
    assert r.detail["effect"]["event"] == "tower_placed" and r.detail["effect"]["type"] == "Bloonchipper"


def test_right_side_placement_reproduces_match3s_click_on_our_field(rig_factory):
    """Match 3's first placement, Bloonchipper (112, 214): the old mapping clicked window (297.2, 442.1), the
    opponent's field; the UI enactor clicks rect1's point (761, 441.5) and the tower lands."""
    rig = rig_factory("hud_right.json")
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    field_clicks = [c for c in rig.game.clicks() if c[1] < 600.0]
    assert field_clicks == [(760.9, 441.5)], rig.game.inputs
    assert (297.2, 442.1) not in rig.game.clicks()


def test_a_placement_with_a_tower_panel_open_presses_escape_first(rig_factory):
    rig = rig_factory(towers=[("BananaFarm", 60.0, 60.0)])
    g = rig.game
    g.selected = 1  # E10 match 2: the farm's panel covers the shop (shop card 2 sits under its Sell box)
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("key", "escape"), g.inputs
    assert 1 in g.towers, "the farm was not sold"
    assert any(e.get("step") == "escape" and "tower panel" in e.get("why", "") for e in evidence_of(r))


def test_the_rules_popup_is_closed_by_its_close_widget_first(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.rules_popup = True  # E10 match 1: the match started under CRuleSetPopup
    close = g.widget("Continue")  # A1: CRuleSetPopup's close is Continue (DontShowCheck beside it is never clicked)
    assert close.screen == "CRuleSetPopup"
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("click",) + g.window_of(*_centre(close))
    assert ("key", "escape") not in g.inputs[:1]


def test_a_popup_that_does_not_cover_the_target_is_left_alone(rig_factory):
    rig = rig_factory("hud_right.json")  # CCannedChatScreen is listed as a popup, at the left edge
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "ok", r.reason
    assert not any(e.get("step") == "escape" for e in evidence_of(r)[:2])


@pytest.mark.parametrize("case", ["cash", "loadout", "illegal", "outside", "under_hud", "no_card", "card_disabled"])
def test_placement_preconditions_refuse_before_any_input(rig_factory, case):
    kw = {"cash": 100.0} if case == "cash" else {}
    rig = rig_factory(**kw)
    g = rig.game
    action = PlaceTower("Bloonchipper", 112.0, 214.0)
    want = {"cash": "insufficient_cash", "loadout": "not_in_loadout", "illegal": "invalid_placement",
            "outside": "invalid_placement", "under_hud": "invalid_placement", "no_card": None, "card_disabled": None}
    if case == "loadout":
        action = PlaceTower("DartMonkey", 112.0, 214.0)
    elif case == "illegal":
        rig.enactor.planner._placeable = lambda tower, est: (lambda x, y: False)
    elif case == "outside":
        action = PlaceTower("Bloonchipper", 250.0, 214.0)
    elif case == "under_hud":
        action = PlaceTower("Bloonchipper", 210.0, 20.0)  # game (226, 20): under the glue power button
    elif case == "no_card":
        g.removed.add("Bloonchipper")
    elif case == "card_disabled":
        g.disabled.add("Bloonchipper")
    r = rig.run(action)
    _assert_refused(r, g, rejected=want[case],
                    contains={"no_card": "no shop card widget", "card_disabled": "disabled"}.get(case, ""))
    assert g.towers == {}


def test_a_moved_window_is_followed(rig_factory):
    win = Win()
    rig = rig_factory(win=win)
    g = rig.game
    r1 = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    win.origin = (37.0, -12.0)  # the window moved: the next clicks follow
    r2 = rig.run(PlaceTower("BananaFarm", 160.0, 100.0))
    assert r1.status == r2.status == "ok", (r1.reason, r2.reason)
    gp = FieldMap.from_rects(g.rects, 0).to_game(160.0, 100.0)
    assert ("click",) + g.window_of(*gp) in g.inputs
    assert ("click",) + tuple(round(v, 1) for v in Win().to_window(*gp)) not in g.inputs


def test_a_lost_window_ends_the_action(rig_factory):
    rig = rig_factory(to_window=lambda x, y: None)
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "refused" and "no window" in r.reason, r.reason
    assert rig.game.inputs == []


def test_a_placement_the_client_ignores_fails_with_its_evidence(rig_factory):
    rig = rig_factory()
    g = rig.game
    g._field_click = lambda gp: None  # the click lands nowhere
    r = rig.run(PlaceTower("BananaFarm", 60.0, 100.0))
    assert r.status == "failed" and r.reason.startswith("verify failed"), r.reason
    assert "place BananaFarm at 60.0,100.0" in _steps(r) and r.t_input is not None


# ------------------------------------------------------------------------------------------------------------------
# 4. tower panel actions
# ------------------------------------------------------------------------------------------------------------------
def _ov_rect(g, name):
    """The rect of the panel overlay's widget ``name``."""
    return next(w for w in _walk(g.ov["panel"]["widgets"]) if w.get("name") == name)["rect"]


def _tower_rig(rig_factory, fixture="hud_left.json", **kw):
    rig = rig_factory(fixture, towers=[("BananaFarm", 60.0, 60.0, 0, 0, "First", 0.0)], **kw)
    return rig, rig.game, 1


@pytest.mark.parametrize("fixture", ["hud_left.json", "hud_right.json"])
def test_upgrade_selects_the_tower_checks_its_panel_clicks_the_path_and_escapes(rig_factory, fixture):
    rig, g, tid = _tower_rig(rig_factory, fixture)
    r = rig.run(UpgradeTower(tid, 1))
    assert r.status == "ok", (r.reason, evidence_of(r))
    tower_pt = FieldMap.from_rects(g.rects, g.slot).to_game(60.0, 60.0)
    up1 = _ov_rect(g, "SecondUpgrade")
    assert g.inputs[0] == ("click",) + g.window_of(*tower_pt)
    assert g.inputs[1] == ("click",) + g.window_of(up1[0] + up1[2] / 2, up1[1] + up1[3] / 2)
    assert g.inputs[-1] == ("key", "escape") and g.selected is None
    assert g.towers[tid]["p2"] == 1
    panel = next(e for e in evidence_of(r) if e.get("step") == "panel")
    assert panel["is_ours"] is True and panel["identity"]["tower_type"] == "BananaFarm"
    assert r.detail["effect"]["event"] == "tower_upgraded"


def test_the_wrong_towers_panel_is_not_acted_on(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.panel_identity = ("DartMonkey", 1999)
    up0 = _ov_rect(g, "FirstUpgrade")
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "not acted on" in r.reason, r.reason
    up0_pt = g.window_of(up0[0] + up0[2] / 2, up0[1] + up0[3] / 2)
    assert up0_pt not in g.clicks(), "the upgrade button of another tower's panel was never clicked"
    assert ("key", "escape") in g.inputs and g.selected is None
    assert g.towers[tid]["p1"] == 0 and g.cash == 5000.0


def test_a_panel_identified_by_game_id_only_is_checked_against_the_importer_map(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.ov = json.loads(json.dumps(g.ov))
    g.ov["panel"]["extra"] = {"tower_id": "{gid}"}  # the panel screen's extra: the game id only
    g.ov["panel"]["widgets"][0]["children"][0]["text"] = ""  # no title text
    g.panel_identity = ("BananaFarm", 1777)  # another game id
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "not acted on" in r.reason, r.reason
    g.panel_identity = None
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "ok", r.reason


def test_sell_targeting_and_ability(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    r = rig.run(SetTargeting(tid, "Strong"))
    assert r.status == "ok", r.reason
    assert g.towers[tid]["targeting"] == "Strong"
    cycles = [s for s in _steps(r) if s and s.startswith("targeting Strong (cycle")]
    assert len(cycles) == 3 and g.inputs[-1] == ("key", "escape")
    n = len(g.inputs)
    r = rig.run(SetTargeting(tid, "Strong"))
    assert r.status == "ok" and len(g.inputs) == n, "already Strong: nothing clicked"
    r = rig.run(UseAbility(tid))
    assert r.status == "ok", r.reason
    assert g.towers[tid]["ability"] == 30.0
    r = rig.run(SellTower(tid))
    assert r.status == "ok", r.reason
    assert tid not in g.towers and r.detail["effect"]["event"] == "tower_sold"


@pytest.mark.parametrize("case", ["max_tier", "cash", "no_tower", "bad_mode", "ability_cooling", "sell_no_tower"])
def test_tower_action_preconditions_refuse_before_any_input(rig_factory, case):
    rig = rig_factory(cash=50.0 if case == "cash" else 5000.0,
                      towers=[("BananaFarm", 60.0, 60.0, 4 if case == "max_tier" else 0, 0, "First",
                               12.0 if case == "ability_cooling" else 0.0)])
    action, want = {"max_tier": (UpgradeTower(1, 0), "max_tier"), "cash": (UpgradeTower(1, 0), "insufficient_cash"),
                    "no_tower": (UpgradeTower(9, 0), "no_such_tower"),
                    "bad_mode": (SetTargeting(1, "Elite"), "invalid_target_mode"),
                    "ability_cooling": (UseAbility(1), "ability_not_ready"),
                    "sell_no_tower": (SellTower(9), "no_such_tower")}[case]
    r = rig.run(action)
    _assert_refused(r, rig.game, rejected=want)


def test_a_disabled_panel_button_escapes_and_fails(rig_factory):
    rig, g, tid = _tower_rig(rig_factory)
    g.disabled.add("FirstUpgrade")
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and "disabled" in r.reason, r.reason
    assert g.inputs[-1] == ("key", "escape") and g.towers[tid]["p1"] == 0


# ------------------------------------------------------------------------------------------------------------------
# ui-tree-2 states (the catalogue's edge cases): ghost verdict, greyed widgets, draw-order cover, window state
# ------------------------------------------------------------------------------------------------------------------
def test_a_red_placement_ghost_is_not_clicked_and_escaped(rig_factory):
    """placement-invalid-spot: after the hover the client's ghost is red: Escape, no field click, failed."""
    rig = rig_factory()
    g = rig.game
    g.ghost = False
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "failed" and "ghost is red" in r.reason, r.reason
    field = g.window_of(*FieldMap.from_rects(g.rects, g.slot).to_game(112.0, 214.0))
    assert ("click",) + field not in g.inputs and ("move",) + field in g.inputs
    assert g.inputs[-1] == ("key", "escape") and g.towers == {}
    ghost = next(e for e in evidence_of(r) if e.get("step") == "placement ghost")
    assert ghost["valid"] is False
    g.ghost = True  # black: clicked
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    assert r.status == "ok", r.reason
    assert next(e for e in evidence_of(r) if e.get("step") == "placement ghost")["valid"] is True


def test_a_shop_card_the_client_greys_is_refused_before_any_input(rig_factory):
    """cash-short-at-click: memory says the cash suffices, the card's availability says no."""
    rig = rig_factory()
    g = rig.game
    g.extra_over["Bloonchipper"] = {"available": False, "availability": 1, "grey": True}
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="unavailable (availability 1")


@pytest.mark.parametrize("state", ["unaffordable", "locked"])
def test_an_upgrade_box_not_available_escapes_without_a_click(rig_factory, state):
    rig, g, tid = _tower_rig(rig_factory)
    g.extra_over["FirstUpgrade"] = {"upgrade_state": state}
    up0 = _ov_rect(g, "FirstUpgrade")
    r = rig.run(UpgradeTower(tid, 0))
    assert r.status == "failed" and f"the upgrade box shows {state}" in r.reason, r.reason
    assert g.window_of(up0[0] + up0[2] / 2, up0[1] + up0[3] / 2) not in g.clicks()
    assert g.inputs[-1] == ("key", "escape") and g.towers[tid]["p1"] == 0
    g.extra_over["FirstUpgrade"] = {"upgrade_state": "available"}
    assert rig.run(UpgradeTower(tid, 0)).status == "ok"


def test_a_widget_drawn_over_the_target_is_not_clicked(rig_factory):
    """panel-covers-target / popup-mid-match by draw order: a touch widget of a screen drawn above the shop card
    would take the click: refused, nothing sent."""
    rig = rig_factory()
    g = rig.game
    g.cover_over = "Bloonchipper"
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="drawn over the target")
    g.cover_over = None
    assert rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)).status == "ok"


def test_an_unusable_window_refuses_before_any_input(rig_factory):
    from bloonsim.live.ui_tree import W_MINIATURIZED, W_ON_SCREEN, W_READ

    rig = rig_factory()
    g = rig.game
    g.win_state = W_READ | W_MINIATURIZED | W_ON_SCREEN
    r = rig.run(PlaceTower("Bloonchipper", 112.0, 214.0))
    _assert_refused(r, g, contains="window is not usable for input (minimised")
    g.win_state = W_READ | W_ON_SCREEN | (1 << 2)  # visible, on screen: usable
    assert rig.run(PlaceTower("Bloonchipper", 112.0, 214.0)).status == "ok"


# ------------------------------------------------------------------------------------------------------------------
# 5. SendBloons
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fixture", ["hud_left.json", "hud_right.json"])
def test_send_clicks_the_cell_by_name(rig_factory, fixture):
    rig = rig_factory(fixture)
    g = rig.game
    cash0 = g.cash
    r = rig.run(SendBloons("BlueGroup1"))
    assert r.status == "ok", r.reason
    cell = g.widget("BlueGroup1")
    assert g.clicks() == [g.window_of(*_centre(cell))] == [(765.0, 683.0)]  # match 2/3's landed BlueGroup1 point
    assert g.cash == cash0 - g.send_menu["BlueGroup1"]["cost"]
    assert r.detail["effect"]["event"] == "send_queued" and r.detail["effect"]["bloonset"] == "BlueGroup1"


def test_send_pages_with_the_chevrons_and_sets_the_toggle(rig_factory):
    rig = rig_factory(rnd=13)  # camo unlocked
    g = rig.game
    r = rig.run(SendBloons("LeadGroup1", camo=True))
    assert r.status == "ok", (r.reason, evidence_of(r))
    steps = _steps(r)
    assert "camo toggle on" in steps
    assert steps.count("next page (for LeadGroup1)") == 2 and g.page == 2
    assert r.detail["effect"]["camo"] is True
    r = rig.run(SendBloons("RedGroup1"))  # back to page 0 with the left chevron, camo off again
    assert r.status == "ok", (r.reason, evidence_of(r))
    assert _steps(r).count("prev page (for RedGroup1)") == 2 and g.page == 0
    assert r.detail["effect"]["camo"] is False and "camo toggle off" in _steps(r)


def test_a_send_whose_cell_is_disabled_is_refused_not_clicked(rig_factory):
    rig = rig_factory()
    rig.game.disabled.add("RedGroup1")
    r = rig.run(SendBloons("RedGroup1"))
    _assert_refused(r, rig.game, contains="disabled", rejected="send_locked")


@pytest.mark.parametrize("case", ["locked", "cash", "camo_locked", "unknown", "no_cell"])
def test_send_preconditions_refuse_before_any_input(rig_factory, case):
    rig = rig_factory(cash=10.0 if case == "cash" else 5000.0)
    g = rig.game
    action = SendBloons("PinkGroup1", camo=(case == "camo_locked"))
    if case == "locked":
        g.send_menu["PinkGroup1"]["unlocked"] = False
    if case == "unknown":
        action = SendBloons("NoSuchGroup")
    if case == "no_cell":
        g.removed.add("PinkGroup1")
    want = {"locked": "send_locked", "cash": "insufficient_cash", "camo_locked": "modifier_locked",
            "unknown": "unknown_send", "no_cell": None}[case]
    r = rig.run(action)
    _assert_refused(r, g, rejected=want, contains="no send cell" if case == "no_cell" else "")


def test_a_send_with_a_tower_panel_open_presses_escape_first(rig_factory):
    """E10 match 2: the BlueGroup1 clicks bought the selected farm's upgrades (its path-1 box covers the cell)."""
    rig, g, tid = _tower_rig(rig_factory)
    g.selected = tid
    r = rig.run(SendBloons("BlueGroup1"))
    assert r.status == "ok", r.reason
    assert g.inputs[0] == ("key", "escape") and g.towers[tid]["p1"] == 0 and g.towers[tid]["p2"] == 0


def test_the_practice_hud_has_no_send_panel(rig_factory):
    rig = rig_factory("hud_practice.json")
    g = rig.game
    g.send_menu = {"RedGroup1": {"cost": 25.0, "unlocked": True}}
    r = rig.run(SendBloons("RedGroup1"))
    _assert_refused(r, g, contains="no CBloonSpawningScreen_Tablet")


# ------------------------------------------------------------------------------------------------------------------
# 6. powers, income boosts, collecting
# ------------------------------------------------------------------------------------------------------------------
def test_powers_instant_and_placed(rig_factory):
    rig = rig_factory("hud_right.json")
    g = rig.game
    r = rig.run(ActivatePower("EconomyPower_EcoBoost"))
    assert r.status == "ok", r.reason
    assert g.clicks() == [g.window_of(*_centre(g.widget("EconomyPower_EcoBoost")))]
    r = rig.run(ActivatePower("TrackPower_MonkeyGlue", x=120.0, y=150.0))
    assert r.status == "ok", r.reason
    assert g.clicks()[-1] == g.window_of(376.0, 150.0), "the glue goes on our (right) field"
    n0 = len(g.inputs)
    r = rig.run(ActivatePower("EconomyPower_EcoBoost"))
    _assert_refused(r, g, rejected="power_not_ready", n0=n0)


def test_a_power_button_disabled_in_the_tree_is_refused(rig_factory):
    rig = rig_factory()
    g = rig.game
    g.disabled.add("BloonPower_ImprovedBoost")
    r = rig.run(ActivatePower("BloonPower_ImprovedBoost"))
    _assert_refused(r, g, rejected="power_not_ready", contains="UI tree")


def test_income_boost_on_the_practice_hud(rig_factory):
    rig = rig_factory("hud_practice.json")
    g = rig.game
    r = rig.run(IncomeBoost(1))
    assert r.status == "ok", r.reason
    assert g.income == 265.0 and g.clicks() == [g.window_of(*_centre(g.widget("IncomeBoost1")))]
    assert r.detail["effect"] == {"income_before": 250.0, "income_after": 265.0, "boost": 15.0}
    r = rig.run(IncomeBoost(3))
    _assert_refused(r, g, rejected="insufficient_cash", n0=1)


def test_income_boost_in_the_arena_is_refused(rig_factory):
    rig = rig_factory()
    r = rig.run(IncomeBoost(0))
    _assert_refused(r, rig.game, contains="no CIncomeBoostScreen_Tablet")


def test_collect_hovers_the_pickup_at_its_memory_position(rig_factory):
    rig = rig_factory("hud_right.json")
    g = rig.game
    g.collectables.append({"id": 7, "x": 50.0, "y": 70.0, "value": 40.0, "expires_in": 9.0})
    r = rig.run(CollectAt(52.0, 71.0))
    assert r.status == "ok", r.reason
    assert ("move",) + g.window_of(306.0, 70.0) in g.inputs and not g.clicks()
    assert g.cash == 5040.0


# ------------------------------------------------------------------------------------------------------------------
# 7. kinds not enacted
# ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("action", [SetAimPoint(1, 10.0, 10.0), WithdrawBank(1), TowerCommand(1, "x"),
                                    SandboxSpawn("Red")])
def test_unsupported_kinds_are_refused_at_submit(rig_factory, action):
    rig = rig_factory()
    r = rig.run(action)
    _assert_refused(r, rig.game, contains=f"unsupported: {type(action).__name__}")
    assert type(action).__name__ not in rig.enactor.capabilities()
    assert ui_unsupported_reason(action) == r.reason


def test_capabilities_and_rows():
    assert UI_KINDS == {"PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SendBloons", "ActivatePower",
                        "UseAbility", "CollectAt", "IncomeBoost"}
    assert ui_unsupported_reason(SetAimPoint(1, 0.0, 0.0)).startswith("unsupported: SetAimPoint (owner rule")


def test_every_row_carries_its_evidence(rig_factory, tmp_path):
    rig = rig_factory()
    r = rig.run(SendBloons("RedGroup1"))
    assert r.status == "ok"
    rows = [row for row in rig.enactor.actuator.rows if row.get("seq") is not None]
    assert rows and all("evidence" in row for row in rows)
    ev = rows[-1]["evidence"]
    assert any(e.get("plan") == "SendBloons" for e in ev) and any(e.get("step") == "send cell RedGroup1" for e in ev)


# ------------------------------------------------------------------------------------------------------------------
# 8. A1's real names: the send table, the synthetic fixtures (ui_*.json), the engine results
# ------------------------------------------------------------------------------------------------------------------
def test_send_sets_are_told_by_bloon_row_and_order():
    """A1: every send cell is named "BloonSet" and knows only its bloon type; the set is (row, k-th of its bloon in
    that row) from BloonSets.json's Top / Bottom (layout.SEND_TOP / SEND_BOTTOM)."""
    rows = send_rows()
    assert rows["RedGroup1"] == (0, "Red", 0) and rows["BlueGroup1"] == (0, "Blue", 0)
    assert rows["BlueSpaced1"] == (1, "Blue", 0)  # the same bloon in the other row
    assert rows["RainbowSpaced1"] == (1, "Rainbow", 0) and rows["RainbowGroup1"] == (1, "Rainbow", 1)
    assert rows["MOABGroup1"] == (0, "MOAB", 0) and bloon_of_set("ZOMGSpaced1") == "ZOMG"
    assert bloon_of_set("NoSuchThing") is None and "NoSuchThing" not in rows


def _planner(fixture, **kw):
    from bloonsim.live.enact_ui import UIActionPlanner

    tree = FakeUITree.load(FIX / fixture)
    return tree, UIActionPlanner(None, fake_gd(), (), (), ui=tree, to_window=tree.to_window, **kw)


def test_locators_on_the_synthetic_hud():
    """A1's synthetic ui_hud_left.json (its inventory's classes / names / extra keys): every HUD widget the enactor
    clicks is found by its real name or extra key."""
    tree, p = _planner("ui_hud_left.json")
    s = tree.snapshot()
    card = p.shop_card(s, "BananaFarm")
    assert (card.cls, card.name, card.rect.x) == ("CTowerSelectionButtons", "", 88.0)
    assert p.shop_card(s, "DartMonkey") is None
    for bs, x, y in (("RedGroup1", 337.0, 339.0), ("BlueGroup1", 370.0, 339.0), ("BlueSpaced1", 337.0, 369.0),
                     ("RainbowSpaced1", 536.0, 369.0), ("RainbowGroup1", 569.0, 369.0)):
        c = p.send_cell(s, bs)
        assert c is not None and c.name == "BloonSet" and (round(c.rect.x), round(c.rect.y)) == (x, y), (bs, c)
    assert p._shown(s, p.send_cell(s, "RedGroup1")) and not p._shown(s, p.send_cell(s, "PinkGroup1"))
    assert p.send_cell(s, "CeramicGroup1") is None  # the fixture's scroller holds 8 columns: not invented
    assert (p.chevron(s, "next").name, p.chevron(s, "prev").name) == ("NextPage", "PrevPage")
    assert (p.toggle(s, "camo").name, p.toggle(s, "regrow").name) == ("Camo", "Regen")
    # a field point under a sprite of the HUD is not covered (sprites take no touch); under a power button it is
    assert p._hud_cover(s, (100.0, 40.0)) is None
    assert p._hud_cover(s, (225.0, 29.0)).cls == "CPowerButton"
    # the power buttons carry the power flag only (names need the trace's tables: the live run passes them)
    assert p.power_button(s, "TrackPower_MonkeyGlue", 0) is None
    _t, q = _planner("ui_hud_left.json", power_index_fallback=True)
    assert q.power_button(s, "TrackPower_MonkeyGlue", 1).extra["power_flag"] == 18


def test_locators_on_the_synthetic_send_pages_income_and_panel():
    tree, p = _planner("ui_send_panel.json")
    s0, s1 = tree.snapshots
    assert not p._shown(s0, p.send_cell(s0, "RedGroup1")) and p._shown(s0, p.send_cell(s0, "PinkGroup1"))
    from bloonsim.live.enact_ui import toggle_state

    assert toggle_state(p.toggle(s0, "camo"), p.names.toggle_state_keys) is True
    b = p.boost_button(s1, 2, 70.0)
    assert (b.name, b.extra["cost"], b.extra["index"]) == ("Income", 1000, 2)
    assert p.boost_button(s1, 0, 2.0).extra["cost"] == 50
    tree, p = _planner("ui_tower_panel.json")
    s = tree.snapshot()
    (pn,) = p._panels(s)
    assert pn.cls == "CTowerUpgradeScreen_Tablet" and pn.kind == "screen"
    assert p.panel_identity(s, pn) == {"tower_id": 3, "tower_type": "BananaFarm"}
    assert p.in_panel(s, pn, p.names.upgrade[0]).name == "FirstUpgrade"
    assert p.in_panel(s, pn, p.names.upgrade[1]).name == "SecondUpgrade"
    assert p.in_panel(s, pn, p.names.sell).name == "Sell"
    assert p.in_panel(s, pn, p.names.target).name == "NextTargetMode"
    # with the panel up a send cell is behind it: the guard closes the panel first
    cell = p.send_cell(s, "RedGroup1")
    assert p._blocker(s, cell, None)[0] == "panel"
    _t, p = _planner("ui_rules_popup.json")
    s = _t.snapshot()
    (pop,) = p._popups(s)
    assert pop.cls == "CRuleSetPopup" and p._close_widget(s, pop).name == "Continue"


@pytest.mark.needs_game_data
def test_an_ok_ui_placement_releases_its_pending_purchase(rig_factory, gd):
    """[dec-reactions] The UI path feeds the engine results exactly as MemoryEnactor (``ScreenActuator._drain`` ->
    ``feed.note_results`` -> ``Observation.action_results``): an ok placement releases the player's pending cost at
    once instead of after the 600-tick pending timeout."""
    from dataclasses import replace

    from bloonsim.live.loop import make_search_player
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.players.scripted import _Pending

    rig = rig_factory()
    a = PlaceTower("Bloonchipper", 112.0, 214.0)
    r = rig.run(a)
    assert r.status == "ok", r.reason
    eng = [x for x in rig.results if x.action == a]
    assert len(eng) == 1 and eng[0].accepted and "live" in eng[0].info and eng[0].player == 0
    cfg = MatchConfig(map_name="concrete_alley", seed=1, lottery_tower=True,
                      loadouts=(Loadout(("MonkeyApprentice", "BananaFarm", "Bloonchipper", "MortarTower")),
                                Loadout(("DartMonkey", "NinjaMonkey", "MonkeyApprentice"))))
    sc = Scenario(config=cfg, round=2, time_into_round=1.0,
                  players=(PlayerSpec(cash=3000.0, income=250.0, lives=150), PlayerSpec(cash=650.0, income=250.0,
                                                                                          lives=150)))
    m = Match.from_state(build_state(sc, gd), gd)
    lp = make_search_player(gd, 0, match_info(m.state, gd, 0), preset_name="default", workers=0,
                            overrides=dict(think_mode="inline", kill_finder=False, attack=False, defence=False,
                                           counter_rush=False), think_mode="inline", echo=None)
    try:
        p = lp.player
        p.enact.live = True
        tick = int(m.state.tick)
        p._pending[:] = [_Pending(a, tick, "place", cost=600.0)]
        obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, tick - 1))
        p._ingest(replace(obs, action_results=tuple(eng)))
        assert p._pending == [], "the ok result released the pending placement"
    finally:
        if lp.forks is not None:
            lp.forks.close()
