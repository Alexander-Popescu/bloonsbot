"""The Battles TV navigator (``bloonsim.btv.navigator``; design docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md 1b.4,
1c, 1f; branch ``btv-navigator``). No game, no capture: a ``FakeDetector`` returns a scripted state sequence (indexed
by the number of clicks the ``DryRunBackend`` has logged, or one entry per call) and a fake clock stands in for
time. Pinned: the happy path's exact click sequence; 3 failed tries -> one back -> the UNKNOWN handling; UNKNOWN never
clicks; denylisted regions, templates and buttons are refused before the backend; the STOP file stops the next
event; the rate cap; typing a name (letters / digits / space, ``KEYCODES`` US-ANSI) and refusing any other character
before an event; the armed backend only for an approved click map (source scan as ``tests/live/test_run.py``).
"""

from __future__ import annotations

import ast
import enum
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.btv import navigator as N
from bloonsim.screen.actuator import DryRunBackend
from bloonsim.screen.backends import KEYCODES

ROOT = Path(__file__).resolve().parents[2]
BTV = ROOT / "bloonsim" / "btv"
WIN = SimpleNamespace(x=100.0, y=50.0, w=800.0, h=600.0)


def R(x, y, w, h, template=None):
    d = {"x": x, "y": y, "w": w, "h": h, "score": 0.9, "frame_size": [1600, 1200], "window": [800, 600]}
    if template:
        d["template"] = template
    return d


def clickmap(**extra):
    cm = {
        "approved": False,
        "window": [800, 600],
        "denylist": [R(300, 400, 200, 80, "play_button")],
        "MAIN_MENU": {"battles_tv": R(20, 200, 100, 60, "battles_tv_icon"),
                      "leaderboards": R(20, 300, 100, 60, "weekly_icon"),
                      "play": R(300, 400, 200, 80, "play_button")},
        "LEADERBOARD": {"tab": {"global": R(100, 40, 80, 30), "weekly": R(200, 40, 80, 30)},
                        "row": [R(100, 100 + 40 * i, 500, 36) for i in range(8)],
                        "scroll_down": R(100, 100, 500, 320), "back": R(10, 10, 40, 40, "back_icon")},
        "PLAYER_STATS": {"replays": R(600, 500, 150, 50), "back": R(10, 10, 40, 40, "back_icon")},
        "REPLAY_LIST": {"row[0]": R(100, 150, 600, 50), "row[1]": R(100, 210, 600, 50),
                        "search_field": R(500, 60, 250, 30), "back": R(10, 10, 40, 40, "back_icon"),
                        "category": {"popular": R(100, 60, 100, 30), "recent": R(210, 60, 100, 30)},
                        "scroll_down": R(100, 150, 600, 400)},
        "SPECTATING": {"home": R(10, 10, 40, 40, "home_icon"), "play": R(60, 10, 40, 40, "play_icon"),
                       "fast_forward": R(110, 10, 40, 40, "ff_icon"), "row[0]": R(100, 150, 600, 50)},
        "POPUP": {"yes": R(300, 350, 90, 40), "ok": R(400, 350, 90, 40), "close": R(600, 150, 30, 30)},
        "END_GAME": {"home": R(350, 500, 100, 50, "home_icon")},
        "DISCONNECT": {"ok": R(350, 400, 100, 40)},
    }
    cm.update(extra)
    return cm


def pt(cm, state, button):
    e = cm[state][button] if button in cm[state] else None
    if e is None:
        base, idx = button[:-1].split("[")
        b = cm[state][base]
        e = b[int(idx)] if isinstance(b, list) else b[idx]
    return WIN.x + e["x"] + e["w"] / 2, WIN.y + e["y"] + e["h"] / 2


def click_line(cm, state, button):
    x, y = pt(cm, state, button)
    return f"click left {x:.1f} {y:.1f}"


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class FakeDetector:
    """Scripted states. With ``backend``: the state is ``script[min(n, len - 1)]`` where ``n`` counts the backend's
    clicks and drag releases; an entry that is a list is consumed one state per call (its last one repeats).
    Without ``backend``: one script entry per call (the last repeats)."""

    def __init__(self, script, backend=None, overrides=None):
        self.script = [s if isinstance(s, list) else [s] for s in script]
        self.backend = backend
        self.overrides = overrides or {}
        self.calls = 0
        self._pos: dict[int, int] = {}

    def _n(self):
        return sum(1 for ln in self.backend.log if ln.startswith(("click", "up ")))

    def detect(self):
        self.calls += 1
        if self.backend is None:
            flat = [s for seq in self.script for s in seq]
            st = flat[min(self.calls - 1, len(flat) - 1)]
        else:
            idx = min(self._n(), len(self.script) - 1)
            seq = self.script[idx]
            k = self._pos.get(idx, 0)
            st = seq[min(k, len(seq) - 1)]
            self._pos[idx] = k + 1
        d = {"state": st, "window": WIN, "words": frozenset(), "denylist": (), "screenshot": None}
        d.update(self.overrides.get(st, {}))
        return SimpleNamespace(**d)

    def screenshot(self):
        return "shots/unknown_0001.png"


class SpyBackend(DryRunBackend):
    """A DryRunBackend that also runs ``after_click`` once after its first click."""

    def __init__(self, after_click=None):
        super().__init__()
        self.after_click = after_click

    def click(self, x, y, button="left"):
        super().click(x, y, button)
        if self.after_click is not None:
            f, self.after_click = self.after_click, None
            f()


class ExplodingBackend:
    """Any input event fails the test."""

    armed = False

    def __getattr__(self, name):
        if name in ("move", "click", "down", "up", "key"):
            def boom(*a, **kw):
                raise AssertionError(f"backend.{name}{a} reached")
            return boom
        raise AttributeError(name)


def nav(script, tmp_path, *, cm=None, backend=None, overrides=None, by_click=True, **kw):
    cm = cm if cm is not None else clickmap()
    backend = backend if backend is not None else DryRunBackend()
    det = FakeDetector(script, backend if by_click and isinstance(backend, DryRunBackend) else None, overrides)
    clk = FakeClock()
    n = N.Navigator(det, cm, backend, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    rng=random.Random(7), **kw)
    return n, det, backend, cm


def inputs(backend):
    return [ln for ln in backend.log if not ln.startswith("sleep")]


# ------------------------------------------------------------------------------------------------------------------
# KEYCODES (bloonsim/screen/backends.py addition)
# ------------------------------------------------------------------------------------------------------------------
def test_keycodes_letters_us_ansi():
    letters = "abcdefghijklmnopqrstuvwxyz"
    assert all(c in KEYCODES for c in letters)
    # HIToolbox Events.h kVK_ANSI_* spot checks, and the keys that existed before keep their codes
    assert (KEYCODES["a"], KEYCODES["s"], KEYCODES["z"], KEYCODES["b"], KEYCODES["w"], KEYCODES["o"],
            KEYCODES["p"], KEYCODES["l"], KEYCODES["k"], KEYCODES["n"], KEYCODES["m"]) == (
            0, 1, 6, 11, 13, 31, 35, 37, 40, 45, 46)
    assert (KEYCODES["q"], KEYCODES["space"], KEYCODES["return"], KEYCODES["1"], KEYCODES[","]) == (12, 49, 36, 18,
                                                                                                    43)
    codes = [KEYCODES[c] for c in letters + "0123456789"] + [KEYCODES[k] for k in ("space", "return", "escape",
                                                                                   "backspace", "tab", ",", ".")]
    assert len(set(codes)) == len(codes)


def test_text_keys():
    assert N.text_keys("Ab 9z") == ["a", "b", "space", "9", "z"]
    for bad in ("pro_player", "name-x", "Zoë", "a.b", "tab\t"):
        with pytest.raises(ValueError):
            N.text_keys(bad)


def test_typing_a_name_on_dryrun(tmp_path):
    n, det, b, cm = nav(["REPLAY_LIST"], tmp_path)
    assert n.search("Pro Player9", clear=2) == "REPLAY_LIST"
    assert inputs(b) == [click_line(cm, "REPLAY_LIST", "search_field"), "key backspace", "key backspace",
                         *[f"key {k}" for k in ("p", "r", "o", "space", "p", "l", "a", "y", "e", "r", "9")],
                         "key return"]


def test_untypeable_name_raises_before_any_event(tmp_path):
    n, det, b, cm = nav(["REPLAY_LIST"], tmp_path)
    for bad in ("x_Pro", "Zoë", "a-b"):
        with pytest.raises(ValueError):
            n.search(bad)
    assert b.log == [] and det.calls == 0


# ------------------------------------------------------------------------------------------------------------------
# the happy path
# ------------------------------------------------------------------------------------------------------------------
def test_happy_path_exact_click_sequence(tmp_path):
    script = [
        "MAIN_MENU",  # 0 clicks
        "LEADERBOARD",  # after leaderboards
        "LEADERBOARD",  # after tab[global]
        "LEADERBOARD",  # after the scroll drag
        "MAIN_MENU",  # after LEADERBOARD.back
        "REPLAY_LIST",  # after battles_tv
        "REPLAY_LIST",  # after the search field
        ["LOADING", "SPECTATE_WAIT", "SPECTATE_WAIT", "SPECTATING", "SPECTATING", "END_GAME"],  # after row[0]
        "MAIN_MENU",  # after END_GAME.home
    ]
    n, det, b, cm = nav(script, tmp_path)
    # step A (once per session)
    assert n.open_leaderboard("global") == "LEADERBOARD"
    n.scroll("LEADERBOARD")
    assert n.leaderboard_back() == "MAIN_MENU"
    # one match, route B1
    n.begin_match()
    assert n.open_battles_tv() == "REPLAY_LIST"
    assert n.search("abc", clear=0) == "REPLAY_LIST"
    assert n.open_row(0) == "SPECTATE_WAIT"
    assert n.wait_spectating() == "SPECTATING"
    assert n.wait_for({"END_GAME"}, 600, through={"SPECTATING"}) == "END_GAME"
    assert n.leave_end_game() == "MAIN_MENU"

    e = cm["LEADERBOARD"]["scroll_down"]
    sx = WIN.x + e["x"] + e["w"] / 2
    y0, y1 = WIN.y + e["y"] + 0.8 * e["h"], WIN.y + e["y"] + 0.2 * e["h"]
    drag = [f"move {sx:.1f} {y0:.1f}", f"down {sx:.1f} {y0:.1f}",
            *[f"move {sx:.1f} {y0 + (y1 - y0) * k / 4:.1f}" for k in range(1, 5)], f"up {sx:.1f} {y1:.1f}"]
    assert inputs(b) == [
        click_line(cm, "MAIN_MENU", "leaderboards"),
        click_line(cm, "LEADERBOARD", "tab[global]"),
        *drag,
        click_line(cm, "LEADERBOARD", "back"),
        click_line(cm, "MAIN_MENU", "battles_tv"),
        click_line(cm, "REPLAY_LIST", "search_field"),
        "key a", "key b", "key c", "key return",
        click_line(cm, "REPLAY_LIST", "row[0]"),
        click_line(cm, "END_GAME", "home"),
    ]
    assert not [ev for ev in n.events if ev["ev"] in ("refused", "unknown", "transition_failed")]
    # human pace: every click / drag at least 1 s after the previous one
    ts = [ev["t"] for ev in n.events if ev["ev"] in ("click", "drag")]
    assert all(t1 - t0 >= 1.0 - 1e-6 for t0, t1 in zip(ts, ts[1:]))
    assert n.clicks_this_match == 4  # battles_tv, search field, row, home (the drag is not counted)


def test_route_b2_and_quit_spectating(tmp_path):
    script = ["MAIN_MENU", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST", "SPECTATING", "POPUP", "REPLAY_LIST"]
    n, det, b, cm = nav(script, tmp_path, overrides={"POPUP": {"words": {"quit": True, "watching": True}}})
    n.go("MAIN_MENU", "leaderboards")
    assert n.open_row(3, "LEADERBOARD") == "PLAYER_STATS"
    assert n.stats_replays() == "REPLAY_LIST"
    assert n.open_row(1) == "SPECTATING"
    assert n.quit_spectating() == "REPLAY_LIST"
    assert inputs(b) == [click_line(cm, "MAIN_MENU", "leaderboards"), click_line(cm, "LEADERBOARD", "row[3]"),
                         click_line(cm, "PLAYER_STATS", "replays"), click_line(cm, "REPLAY_LIST", "row[1]"),
                         click_line(cm, "SPECTATING", "home"), click_line(cm, "POPUP", "yes")]


# ------------------------------------------------------------------------------------------------------------------
# failures and UNKNOWN
# ------------------------------------------------------------------------------------------------------------------
def test_three_failed_tries_one_back_then_unknown_handling(tmp_path):
    script = ["REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "UNKNOWN"]  # row[0] never opens
    n, det, b, cm = nav(script, tmp_path)
    with pytest.raises(N.QuitGame):
        n.open_row(0)
    row, back = click_line(cm, "REPLAY_LIST", "row[0]"), click_line(cm, "REPLAY_LIST", "back")
    assert inputs(b) == [row, row, row, back, "key escape"]
    kinds = [ev["ev"] for ev in n.events if ev["ev"] != "detect"]
    assert kinds == ["click", "click", "click", "transition_failed", "click", "unknown", "key", "quit_game"]
    assert next(ev for ev in n.events if ev["ev"] == "unknown")["screenshot"] == "shots/unknown_0001.png"


def test_failed_transition_back_to_a_known_state(tmp_path):
    script = ["REPLAY_LIST"] * 4 + ["MAIN_MENU"]
    n, det, b, cm = nav(script, tmp_path)
    with pytest.raises(N.TransitionFailed) as ei:
        n.open_row(0)
    assert ei.value.state == "MAIN_MENU"
    assert inputs(b) == [click_line(cm, "REPLAY_LIST", "row[0]")] * 3 + [click_line(cm, "REPLAY_LIST", "back")]


def test_unknown_never_clicks(tmp_path):
    n, det, b, cm = nav(["UNKNOWN"], tmp_path, by_click=False)
    with pytest.raises(N.QuitGame):
        n.open_battles_tv()
    assert inputs(b) == ["key escape"]  # the one back of the UNKNOWN handling is a key, never a click
    n2, _, b2, _ = nav(["UNKNOWN"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n2.click(N.Seen("UNKNOWN", WIN), "battles_tv")
    with pytest.raises(N.Refused):
        n2.click(N.Seen("SOMETHING_ELSE", WIN), "battles_tv")
    # recovered after the escape: the step is not reported as done
    n3, _, b3, _ = nav(["UNKNOWN", "MAIN_MENU"], tmp_path, by_click=False)
    with pytest.raises(N.TransitionFailed) as ei:
        n3.open_battles_tv()
    assert ei.value.state == "MAIN_MENU" and inputs(b3) == ["key escape"]


def test_login_needs_the_user_and_is_never_clicked(tmp_path):
    n, det, b, cm = nav(["LOGIN"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.NeedsHuman):
        n.open_battles_tv()
    n, det, b, cm = nav(["MAIN_MENU", "LOGIN"], tmp_path)
    with pytest.raises(N.NeedsHuman):
        n.open_battles_tv()
    assert inputs(b) == [click_line(cm, "MAIN_MENU", "battles_tv")]


def test_wrong_state_does_not_click(tmp_path):
    n, det, b, cm = nav(["REPLAY_LIST"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.WrongState):
        n.open_battles_tv()


# ------------------------------------------------------------------------------------------------------------------
# the denylist and the allowlist
# ------------------------------------------------------------------------------------------------------------------
def test_click_inside_a_denylisted_region_is_refused_before_the_backend(tmp_path):
    cm = clickmap()
    cm["REPLAY_LIST"]["row[0]"] = R(320, 410, 100, 40)  # inside the top-level play_button region
    n, det, b, _ = nav(["REPLAY_LIST"], tmp_path, cm=cm, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="denylisted region"):
        n.open_row(0)
    assert [ev["ev"] for ev in n.events if ev["ev"] != "detect"] == ["refused"]
    # within the margin of a region counts too
    cm2 = clickmap()
    cm2["REPLAY_LIST"]["row[0]"] = R(250, 380, 52, 20)  # centre (276, 390): 4 points above-left of the region
    cm2["denylist"] = [R(279, 393, 50, 50, "quick_play_button")]
    n, *_ = nav(["REPLAY_LIST"], tmp_path, cm=cm2, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n.open_row(0)


def test_denylist_from_the_detection_and_per_state(tmp_path):
    # battles_tv's centre is (70, 230): a detected arena button over it
    n, *_ = nav(["MAIN_MENU"], tmp_path, backend=ExplodingBackend(),
                overrides={"MAIN_MENU": {"denylist": [R(60, 220, 30, 30, "arena_button_2")]}})
    with pytest.raises(N.Refused, match="denylisted region"):
        n.open_battles_tv()
    cm = clickmap()
    cm["MAIN_MENU"]["denylist"] = {"join_battle_button": [R(0, 190, 200, 200)]}
    n, *_ = nav(["MAIN_MENU"], tmp_path, cm=cm, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="denylisted region"):
        n.go("MAIN_MENU", "leaderboards")


def test_denylisted_templates_and_buttons_are_refused(tmp_path):
    cm = clickmap()
    cm["MAIN_MENU"]["battles_tv"] = R(20, 200, 100, 60, "quick_play_button")  # discovery matched the wrong sprite
    n, *_ = nav(["MAIN_MENU"], tmp_path, cm=cm, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="denylisted template"):
        n.open_battles_tv()
    cm["MAIN_MENU"]["battles_tv"] = R(20, 200, 100, 60, "assault_mode_button_big")
    n, *_ = nav(["MAIN_MENU"], tmp_path, cm=cm, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n.open_battles_tv()
    for t in ("play_button", "arena_button3", "create_battle_button", "buy_button_gold", "watch_ad_button"):
        assert N.denied_template(t)
    for t in ("battles_tv_icon", "back_icon", "play_icon", "home_icon", None):
        assert not N.denied_template(t)
    # not in the transition table: never clicked, even with an entry (MAIN_MENU.play is the play button)
    n, *_ = nav(["MAIN_MENU"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="not allowed"):
        n.go("MAIN_MENU", "play", {"MAIN_MENU"})
    # in SPECTATING only play / home / fast forward exist
    n, *_ = nav(["SPECTATING"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="not allowed"):
        n.go("SPECTATING", "row[0]", {"REPLAY_LIST"})
    assert {b for (s, b) in N.TRANSITIONS if s == "SPECTATING"} == {"play", "home", "fast_forward"}
    # a button with no click-map entry
    n, *_ = nav(["REPLAY_LIST"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused, match="no REPLAY_LIST.row"):
        n.open_row(5)


def test_popup_clicked_only_without_purchase_words(tmp_path):
    for words in ({"watch", "ad"}, {"buy": True}, "Purchase now", None):
        n, *_ = nav(["POPUP"], tmp_path, backend=ExplodingBackend(), overrides={"POPUP": {"words": words}})
        with pytest.raises(N.Refused):
            n.dismiss_popup("ok")
    n, det, b, cm = nav(["POPUP", "REPLAY_LIST"], tmp_path, overrides={"POPUP": {"words": {"ok", "connection"}}})
    assert n.dismiss_popup("ok") == "REPLAY_LIST"
    assert inputs(b) == [click_line(cm, "POPUP", "ok")]


def test_window_size_must_match_the_click_map(tmp_path):
    n, *_ = nav(["MAIN_MENU"], tmp_path, backend=ExplodingBackend(),
                overrides={"MAIN_MENU": {"window": SimpleNamespace(x=0.0, y=0.0, w=1024.0, h=768.0)}})
    with pytest.raises(N.Refused, match="discovered at"):
        n.open_battles_tv()


# ------------------------------------------------------------------------------------------------------------------
# STOP file and rate cap
# ------------------------------------------------------------------------------------------------------------------
def test_stop_file_stops_the_next_click(tmp_path):
    stop = tmp_path / "STOP"
    b = SpyBackend(after_click=lambda: stop.write_text(""))
    n, det, _, cm = nav(["MAIN_MENU", "REPLAY_LIST"], tmp_path, backend=b)
    with pytest.raises(N.Stopped):  # the re-detect after the click is a poll: the file is seen there
        n.open_battles_tv()
    with pytest.raises(N.Stopped):
        n.open_row(0)
    assert inputs(b) == [click_line(cm, "MAIN_MENU", "battles_tv")]
    assert n.events[-1]["ev"] == "stop"
    # typing stops before the first key
    stop.unlink()
    b = SpyBackend(after_click=lambda: stop.write_text(""))
    n, det, _, cm = nav(["REPLAY_LIST"], tmp_path, backend=b)
    with pytest.raises(N.Stopped):
        n.search("abc", clear=0)
    assert inputs(b) == [click_line(cm, "REPLAY_LIST", "search_field")]
    # present from the start: nothing at all, not even a detection
    n, det, b, _ = nav(["MAIN_MENU"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Stopped):
        n.open_battles_tv()
    assert det.calls == 0


def test_rate_cap_per_match_disarms(tmp_path):
    n, det, b, cm = nav(["MAIN_MENU"], tmp_path, max_clicks_per_match=2)
    s = n.detect()
    n.click(s, "battles_tv")
    n.click(s, "battles_tv")
    with pytest.raises(N.Disarmed):
        n.click(s, "battles_tv")
    assert len(inputs(b)) == 2
    n.begin_match()
    with pytest.raises(N.Disarmed):  # disarmed stays disarmed
        n.click(s, "battles_tv")
    with pytest.raises(N.Disarmed):
        n.key("escape")
    assert len(inputs(b)) == 2


def test_click_faster_than_one_per_second_disarms(tmp_path):
    det = FakeDetector(["MAIN_MENU"])
    b = DryRunBackend()
    t = [0.0]
    n = N.Navigator(det, clickmap(), b, stop_file=tmp_path / "STOP", clock=lambda: t[0], sleep=lambda s: None)
    s = n.detect()
    n.click(s, "battles_tv")
    with pytest.raises(N.Disarmed, match="click rate"):
        n.click(s, "battles_tv")  # the sleep did not pass: the clock says 0 s since the last click
    assert len(inputs(b)) == 1


# ------------------------------------------------------------------------------------------------------------------
# the click-map forms the sibling branch may hand over
# ------------------------------------------------------------------------------------------------------------------
class _State(enum.Enum):
    MAIN_MENU = "main_menu"
    REPLAY_LIST = "replay_list"


def test_clickmap_object_and_enum_states(tmp_path):
    class CM:
        approved = False

        def to_dict(self):
            return clickmap()

    b = DryRunBackend()
    det = FakeDetector([_State.MAIN_MENU, _State.REPLAY_LIST], b)
    clk = FakeClock()
    n = N.Navigator(det, CM(), b, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep)
    assert n.open_battles_tv() == "REPLAY_LIST"
    assert n.entry("LEADERBOARD", "row[2]")["y"] == 180 and n.entry("LEADERBOARD", "tab[weekly]")["x"] == 200
    assert n.entry("LEADERBOARD", "row[99]") is None and n.entry("NOPE", "back") is None
    assert N.state_name("main_menu") == "MAIN_MENU" and N.state_name(None) == "UNKNOWN"


# ------------------------------------------------------------------------------------------------------------------
# the armed backend: approved click map only
# ------------------------------------------------------------------------------------------------------------------
def _armed_quartz_calls(path: Path) -> list[tuple[int, str | None]]:
    """(line, enclosing function) of every ``QuartzBackend(...)`` call whose ``armed`` is not literally False."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def visit(node, fn):
        for ch in ast.iter_child_nodes(node):
            f = ch.name if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(ch, ast.Call):
                name = ch.func.attr if isinstance(ch.func, ast.Attribute) else getattr(ch.func, "id", None)
                if name == "QuartzBackend":
                    kw = {k.arg: k.value for k in ch.keywords}
                    armed = kw.get("armed", ch.args[0] if ch.args else None)
                    if not (isinstance(armed, ast.Constant) and armed.value is False) and armed is not None:
                        out.append((ch.lineno, fn))
            visit(ch, f)

    visit(tree, None)
    return out


def test_armed_quartz_only_in_input_backend_after_the_approval_check():
    found = {p.name: _armed_quartz_calls(p) for p in sorted(BTV.glob("*.py"))}
    found = {k: v for k, v in found.items() if v}
    assert set(found) == {"navigator.py"}, found
    calls = found["navigator.py"]
    assert [fn for _, fn in calls] == ["input_backend"], calls
    tree = ast.parse((BTV / "navigator.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "input_backend")
    req = [c.lineno for c in ast.walk(fn) if isinstance(c, ast.Call)
           and getattr(c.func, "id", None) == "_require_approved"]
    assert req and min(req) < calls[0][0], (req, calls)


def test_input_backend_refuses_without_approval(tmp_path, monkeypatch):
    made = []

    class FakeQuartz:
        def __init__(self, armed=False, **kw):
            made.append(armed)
            self.armed = armed

    monkeypatch.setattr(N, "QuartzBackend", FakeQuartz)
    stop = tmp_path / "STOP"
    approved = clickmap(approved=True, approved_by="user 2026-10-26: click map reviewed, approved")
    for cm in (None, clickmap(), clickmap(approved=True), clickmap(approved=True, approved_by="  "),
               clickmap(approved="true", approved_by="x"), clickmap(approved=1, approved_by="x")):
        with pytest.raises(N.Refused):
            N.input_backend(True, cm, stop_file=stop)
    stop.write_text("")
    with pytest.raises(N.Refused, match="stop file"):
        N.input_backend(True, approved, stop_file=stop)
    stop.unlink()
    assert made == []
    assert isinstance(N.input_backend(False, None, stop_file=stop), DryRunBackend)
    assert isinstance(N.input_backend(False, approved, stop_file=stop), DryRunBackend)
    q = N.input_backend(True, approved, stop_file=stop)
    assert made == [True] and q.armed is True
    # the navigator itself refuses an armed backend with an unapproved map
    with pytest.raises(N.Refused):
        N.Navigator(FakeDetector(["MAIN_MENU"]), clickmap(), q, stop_file=stop)
    N.Navigator(FakeDetector(["MAIN_MENU"]), approved, q, stop_file=stop)
