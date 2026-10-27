"""The Battles TV navigator (``bloonsim.btv.navigator``; design docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md 1b.4,
1c, 1f; branch ``btv-navigator``). No game, no capture: a ``FakeDetector`` returns a scripted state sequence (indexed
by the number of clicks the ``DryRunBackend`` has logged, or one entry per call) and a fake clock stands in for
time. Pinned: the happy path's exact click sequence; 3 failed tries -> one back -> the UNKNOWN handling; UNKNOWN never
clicks; denylisted regions, templates and buttons are refused before the backend; the STOP file stops the next
event; the rate cap; typing a name (letters / digits / space / - / ., ``KEYCODES`` US-ANSI) and refusing any other
character before an event; the session's seam (``detect() -> str``, ``click(state, button) -> bool``, ``back``,
``screenshot``, ``type_text``, ``key``, ``read_leaderboard``, ``execute``; errors are the session's handled types);
every picker action (``SearchName`` / ``OpenStats`` / ``ScanList`` / ``OpenRow`` / ``Scroll`` / ``NextPlayer`` /
``NoneAvailable``) driven by a ``FakePicker``, also through the real ``session.PickerAdapter``; the navigator never
builds an input backend (the only armed one is ``session.armed_backend``; source scan as ``tests/live/test_run.py``).
"""

from __future__ import annotations

import ast
import enum
import random
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bloonsim.btv import navigator as N
from bloonsim.btv import picker as P
from bloonsim.btv import session as S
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
                        "scroll_down": R(100, 150, 600, 200)},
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


def _no_capture():
    raise AssertionError("the navigator tried to capture the screen in a test")


def nav(script, tmp_path, *, cm=None, backend=None, overrides=None, by_click=True, **kw):
    cm = cm if cm is not None else clickmap()
    backend = backend if backend is not None else DryRunBackend()
    det = FakeDetector(script, backend if by_click and isinstance(backend, DryRunBackend) else None, overrides)
    clk = FakeClock()
    kw.setdefault("grab", _no_capture)
    kw.setdefault("layouts", {})
    kw.setdefault("calib_dir", tmp_path / "calib")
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
    assert N.text_keys("x-y.z") == ["x", "minus", "y", "period", "z"]
    assert KEYCODES["-"] == KEYCODES["minus"] == 27 and KEYCODES["period"] == KEYCODES["."] == 47
    for bad in ("pro_player", "Zoë", "a/b", "tab\t", "a+b"):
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
    for bad in ("x_Pro", "Zoë", "a/b"):
        with pytest.raises(ValueError):
            n.search(bad)
        with pytest.raises(ValueError):
            n.type_text(bad)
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
    # the back was a click: the UNKNOWN handling has both escapes of a recovery (each after a settle window)
    assert inputs(b) == [row, row, row, back, "key escape", "key escape"]
    kinds = [ev["ev"] for ev in n.events if ev["ev"] != "detect"]
    assert kinds == ["click", "click", "click", "transition_failed", "click", "unknown", "key", "key", "quit_game"]
    assert next(ev for ev in n.events if ev["ev"] == "unknown")["screenshot"] == "shots/unknown_0001.png"
    tf = next(ev for ev in n.events if ev["ev"] == "transition_failed")
    assert tf["screenshot"] == "shots/unknown_0001.png" and (tf["src"], tf["button"]) == ("REPLAY_LIST", "row[0]")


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
    # the backs of the UNKNOWN handling are keys, never clicks (two escapes at most per recovery)
    assert inputs(b) == ["key escape", "key escape"]
    n2, _, b2, _ = nav(["UNKNOWN"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n2._click(N.Seen("UNKNOWN", WIN), "battles_tv")
    with pytest.raises(N.Refused):
        n2._click(N.Seen("SOMETHING_ELSE", WIN), "battles_tv")
    assert n2.click("UNKNOWN", "battles_tv") is False  # the session's click: no click, False
    # recovered after the escape: the step is not reported as done
    n3, _, b3, _ = nav(["UNKNOWN", "MAIN_MENU"], tmp_path, by_click=False)
    with pytest.raises(N.TransitionFailed) as ei:
        n3.open_battles_tv()
    assert ei.value.state == "MAIN_MENU" and inputs(b3) == ["key escape"]


class ShotDetector(FakeDetector):
    """One script entry per detection; each screenshot records its tag and the inputs sent before it."""

    def __init__(self, script, backend):
        super().__init__(script, None)
        self.inputs_of = backend
        self.shots = []

    def screenshot(self, tag):
        self.shots.append((tag, list(inputs(self.inputs_of))))
        return f"shots/{len(self.shots):04d}_{tag}.png"


def shot_nav(script, tmp_path):
    backend = DryRunBackend()
    det = ShotDetector(script, backend)
    clk = FakeClock()
    n = N.Navigator(det, clickmap(), backend, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    rng=random.Random(7), grab=_no_capture, layouts={}, calib_dir=tmp_path / "calib")
    return n, det, backend, clk


def test_failed_transition_screenshot_before_any_recovery_key(tmp_path):
    """Dry run 1 (2026-10-27): MAIN_MENU.leaderboards opened the Weekly Boards screen (UNKNOWN to the detector);
    the only screenshot was taken after the escape. Now the screen the click produced is shot first, tagged
    ``transition_failed``, and the row carries the path."""
    n, det, b, clk = shot_nav(["MAIN_MENU", "UNKNOWN", "MAIN_MENU"], tmp_path)
    with pytest.raises(N.TransitionFailed) as ei:
        n.go("MAIN_MENU", "leaderboards")
    assert ei.value.state == "MAIN_MENU"
    tag, before = det.shots[0]
    assert tag == "transition_failed" and not any(ln.startswith("key") for ln in before)
    assert before == [click_line(clickmap(), "MAIN_MENU", "leaderboards")]
    tf = next(ev for ev in n.events if ev["ev"] == "transition_failed")
    assert tf["screenshot"] == "shots/0001_transition_failed.png"
    assert (tf["src"], tf["button"], tf["got"]) == ("MAIN_MENU", "leaderboards", "UNKNOWN")
    kinds = [ev["ev"] for ev in n.events if ev["ev"] != "detect"]
    assert kinds.index("transition_failed") < kinds.index("key")


def test_recovery_waits_for_the_menu_instead_of_a_second_escape(tmp_path):
    """The escape back lands on a menu still animating in (UNKNOWN once, then MAIN_MENU): exactly one escape, the
    navigator polls instead of pressing escape again (the second escape opened the quit prompt on 2026-10-27)."""
    n, det, b, clk = shot_nav(["MAIN_MENU", "UNKNOWN", "UNKNOWN", "MAIN_MENU"], tmp_path)
    with pytest.raises(N.TransitionFailed) as ei:
        n.go("MAIN_MENU", "leaderboards")
    assert ei.value.state == "MAIN_MENU"
    assert [ln for ln in inputs(b) if ln.startswith("key")] == ["key escape"]
    rec = [ev for ev in n.events if ev["ev"] == "recovered"]
    assert rec == [dict(rec[0], state="MAIN_MENU", via="escape", escapes=1)]
    # the handler alone: UNKNOWN once after its escape, then MAIN_MENU -> one escape
    n2, det2, b2, _ = shot_nav(["UNKNOWN", "MAIN_MENU"], tmp_path)
    assert n2.handle_unknown("test", N.Seen("UNKNOWN", WIN)) == "MAIN_MENU"
    assert inputs(b2) == ["key escape"]


def test_recovery_stays_unknown_two_escapes_then_quit(tmp_path):
    n, det, b, clk = shot_nav(["MAIN_MENU", "UNKNOWN"], tmp_path)
    t0 = clk.t
    with pytest.raises(N.QuitGame):
        n.go("MAIN_MENU", "leaderboards")
    assert [ln for ln in inputs(b) if ln.startswith("key")] == ["key escape", "key escape"]
    keys = [ev for ev in n.events if ev["ev"] == "key"]
    assert keys[1]["t"] - keys[0]["t"] >= N.RECOVER_SETTLE_S  # the second escape only after the settle window
    assert next(ev for ev in n.events if ev["ev"] == "quit_game")["escapes"] == 2
    assert clk.t - t0 < 30  # bounded
    n2, _, b2, _ = shot_nav(["UNKNOWN"], tmp_path)
    with pytest.raises(N.QuitGame):
        n2.handle_unknown("test", N.Seen("UNKNOWN", WIN))
    assert inputs(b2) == ["key escape", "key escape"]


def test_recovery_escape_to_a_popup_is_logged_and_left_to_the_caller(tmp_path):
    """An escape that lands on a POPUP (the quit prompt) is reported, not silently 'recovered': the row says
    ``via: escape`` and the state, and the caller gets ``TransitionFailed(state=POPUP)`` to handle the popup."""
    n, det, b, clk = shot_nav(["MAIN_MENU", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN",
                               "UNKNOWN", "UNKNOWN", "POPUP"], tmp_path)
    with pytest.raises(N.TransitionFailed) as ei:
        n.go("MAIN_MENU", "leaderboards")
    assert ei.value.state == "POPUP"
    rec = next(ev for ev in n.events if ev["ev"] == "recovered")
    assert (rec["state"], rec["via"]) == ("POPUP", "escape")
    assert n.popup_dismiss_button() == "close"
    no_close = clickmap()
    no_close["POPUP"] = {"ok": R(400, 350, 90, 40), "no": R(150, 350, 90, 40)}
    n2, *_ = nav(["POPUP"], tmp_path, cm=no_close)
    assert n2.popup_dismiss_button() == "no" and ("POPUP", "no") in N.TRANSITIONS


def test_popup_no_is_exempt_from_the_word_gate_yes_is_not(tmp_path):
    """Coordinator decision 2026-10-27: ``POPUP.no`` is clicked without popup words (NO only declines);
    ``POPUP.yes`` / ``ok`` / ``close`` are still refused when the words were not read."""
    cm = clickmap()
    cm["POPUP"] = dict(cm["POPUP"], no=R(150, 350, 90, 40))
    n, det, b, _ = nav(["POPUP", "MAIN_MENU"], tmp_path, cm=cm, overrides={"POPUP": {"words": None}})
    assert n.go("POPUP", "no") == "MAIN_MENU"
    assert inputs(b) == [click_line(cm, "POPUP", "no")]
    for button in ("yes", "ok", "close"):
        n2, _, b2, _ = nav(["POPUP"], tmp_path, cm=cm, backend=ExplodingBackend(), by_click=False,
                           overrides={"POPUP": {"words": None}})
        with pytest.raises(N.Refused, match="popup words were not read"):
            n2.go("POPUP", button)


def test_session_home_button_prefers_the_popup_no(tmp_path):
    no_close = clickmap()
    no_close["POPUP"] = {"ok": R(400, 350, 90, 40), "no": R(150, 350, 90, 40)}
    n, *_ = nav(["POPUP"], tmp_path, cm=no_close)
    assert S.home_button(n, S.POPUP) == "no" and S.home_button(SimpleNamespace(nav=n), S.POPUP) == "no"
    assert S.home_button(object(), S.POPUP) == "close" and S.home_button(n, S.LEADERBOARD) == "back"
    assert "no" in S.PHASE1_BUTTONS[S.POPUP]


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
# the news panel (NEWS, dry run 0 on 2026-10-26): opened by the client over the main menu, dismissed with back
# ------------------------------------------------------------------------------------------------------------------
NEWS_CM = {"NEWS": {"back": R(10, 530, 60, 60, "back_icon")}}


def test_news_is_a_state_left_with_back_only():
    assert "NEWS" in N.STATES and N.TRANSITIONS[("NEWS", "back")] == frozenset({"MAIN_MENU"})
    assert [k for k in N.TRANSITIONS if k[0] == "NEWS"] == [("NEWS", "back")]


def test_a_step_finds_the_news_panel_dismisses_it_then_goes_on(tmp_path):
    n, det, b, cm = nav(["NEWS", "MAIN_MENU", "REPLAY_LIST"], tmp_path, cm=clickmap(**NEWS_CM))
    assert n.open_battles_tv() == "REPLAY_LIST"
    assert inputs(b) == [click_line(cm, "NEWS", "back"), click_line(cm, "MAIN_MENU", "battles_tv")]
    # the session's click(state, button) the same way
    n, det, b, cm = nav(["NEWS", "MAIN_MENU", "LEADERBOARD"], tmp_path, cm=clickmap(**NEWS_CM))
    assert n.click("MAIN_MENU", "leaderboards") is True
    assert inputs(b) == [click_line(cm, "NEWS", "back"), click_line(cm, "MAIN_MENU", "leaderboards")]


def test_recovery_to_the_main_menu_dismisses_the_news_panel(tmp_path):
    # no popup-word gate: the panel's button is the plain back icon (its words are not read here)
    n, det, b, cm = nav(["NEWS", "MAIN_MENU"], tmp_path, cm=clickmap(**NEWS_CM), overrides={"NEWS": {"words": None}})
    assert n.to_main_menu() == "MAIN_MENU"
    assert inputs(b) == [click_line(cm, "NEWS", "back")]


def test_news_without_a_click_map_entry_is_never_clicked(tmp_path):
    n, det, b, cm = nav(["NEWS"], tmp_path, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n.dismiss_news()


def test_news_back_inside_a_denylisted_region_is_refused(tmp_path):
    cm = clickmap(NEWS={"back": R(310, 410, 60, 60, "back_icon")})  # inside the play button's region
    n, det, b, _ = nav(["NEWS"], tmp_path, cm=cm, backend=ExplodingBackend())
    with pytest.raises(N.Refused):
        n.dismiss_news()


def test_window_grab_finds_the_new_window_after_a_relaunch(monkeypatch):
    """The captured window is gone (``QuartzCapture``: not on screen): the window is looked up once more (a
    relaunch opens a new window); no game window at all raises the "not on screen" error the session reads."""
    from bloonsim.screen import backends as B

    windows = [{"id": 1}, {"id": 2}, None]
    alive = {1: True, 2: True}

    class Cap:
        def __init__(self, wid):
            self.wid = wid

        def grab(self):
            if not alive[self.wid]:
                raise RuntimeError(f"window {self.wid} is not on screen")
            return f"frame{self.wid}", None

    monkeypatch.setattr(B, "find_game_window", lambda: windows.pop(0))
    monkeypatch.setattr(B, "QuartzCapture", Cap)
    g = N._WindowGrab()
    assert g()[0] == "frame1" and g()[0] == "frame1"
    alive[1] = False
    assert g()[0] == "frame2"
    alive[2] = False
    with pytest.raises(RuntimeError, match="not on screen") as ei:
        g()
    assert S.window_gone(ei.value)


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
    s = n.observe()
    n._click(s, "battles_tv")
    n._click(s, "battles_tv")
    with pytest.raises(N.Disarmed):
        n._click(s, "battles_tv")
    assert len(inputs(b)) == 2
    n.reset_match()
    with pytest.raises(S.Disarmed):  # disarmed stays disarmed (the session's handled type)
        n._click(s, "battles_tv")
    with pytest.raises(N.Disarmed):
        n.key("escape")
    assert len(inputs(b)) == 2


def test_click_faster_than_one_per_second_disarms(tmp_path):
    det = FakeDetector(["MAIN_MENU"])
    b = DryRunBackend()
    t = [0.0]
    n = N.Navigator(det, clickmap(), b, stop_file=tmp_path / "STOP", clock=lambda: t[0], sleep=lambda s: None,
                    grab=_no_capture, layouts={})
    s = n.observe()
    n._click(s, "battles_tv")
    with pytest.raises(N.Disarmed, match="click rate"):
        n._click(s, "battles_tv")  # the sleep did not pass: the clock says 0 s since the last click
    assert len(inputs(b)) == 1


# ------------------------------------------------------------------------------------------------------------------
# the click-map forms the sibling branch may hand over
# ------------------------------------------------------------------------------------------------------------------
class _State(enum.Enum):
    MAIN_MENU = "main_menu"
    REPLAY_LIST = "replay_list"


def test_clickmap_dict_reads_the_real_clickmap_class(tmp_path):
    """Dry run 1 on 2026-10-26 died on ``TypeError: cannot read a click map from ClickMap``: the session hands the
    navigator a ``bloonsim.btv.clickmap.ClickMap`` (``to_json``, ``w_pt / h_pt`` windows)."""
    from bloonsim.btv import clickmap as CM

    win = SimpleNamespace(w_pt=1089.0, h_pt=770.0, backing_scale=2.0, x_pt=639.0, y_pt=281.0)
    e = CM.ClickEntry.from_px((1434.0, 1134.0, 107.0, 101.0), "lobby_screen/battles_tv_icon", 0.9167, (2178, 1540),
                              win, scale=1.733)
    real = CM.ClickMap()
    real.set("MAIN_MENU", "battles_tv", e)
    real.set("MAIN_MENU", "leaderboards", CM.ClickEntry(947.0, 619.0, 129.5, 54.5, "hand:weekly_boards", 0.0,
                                                         (2178, 1540), e.window, "hand", 1.733))
    p = real.save(tmp_path / "click_map.json")
    d = N.clickmap_dict(CM.load(p))
    assert d["MAIN_MENU"]["battles_tv"]["x"] == 717.0 and d["MAIN_MENU"]["leaderboards"]["source"] == "hand"
    w = d["MAIN_MENU"]["battles_tv"]["window"]
    assert w["w"] == 1089.0 and w["h"] == 770.0 and w["w_pt"] == 1089.0
    b = DryRunBackend()
    det = FakeDetector([_State.MAIN_MENU, _State.REPLAY_LIST], b)
    clk = FakeClock()
    n = N.Navigator(det, CM.load(p), b, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    grab=_no_capture, layouts={})
    assert n.entry("MAIN_MENU", "leaderboards")["w"] == 129.5 and n.entry("MAIN_MENU", "battles_tv") is not None


def test_live_window_info_gives_the_click_origin(tmp_path):
    """Dry run 1 on 2026-10-26: the live grab returns ``screen.geometry.WindowInfo`` (``x_pt`` ...); the navigator
    refused every click with "no window origin". The view maps it to ``x / y / w / h``."""
    from bloonsim.screen.geometry import WindowInfo

    cm = clickmap()  # discovered at 800x600 points: the live window must be that size (origin may differ)
    win = WindowInfo(639.0, 281.0, 800.0, 600.0, 2.0, 77, "Bloons TD Battles", "Bloons TD Battles")
    b = DryRunBackend()

    def det(frame):  # a bare state name: the window comes from the grab, as with the real Detector
        return "REPLAY_LIST" if inputs(b) else "MAIN_MENU"

    clk = FakeClock()
    n = N.Navigator(det, cm, b, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    grab=lambda: (np.zeros((4, 4, 3), np.uint8), win), layouts={})
    s = n.observe()
    assert (s.window.x, s.window.y, s.window.w, s.window.h) == (639.0, 281.0, 800.0, 600.0)
    assert n.open_battles_tv() == "REPLAY_LIST"
    e = cm["MAIN_MENU"]["battles_tv"]
    assert inputs(b)[0] == f"click left {639.0 + e['x'] + e['w'] / 2:.1f} {281.0 + e['y'] + e['h'] / 2:.1f}"


class WindowPointBackend(DryRunBackend):
    """A dry-run backend that takes window points (the in-process input's ``coords``)."""

    coords = "window"


def test_window_point_backend_gets_the_click_map_points_without_an_origin(tmp_path):
    """btv-inproc (design 1g): the in-process backend takes the click map's window points; no window origin is added
    and none is needed (a detection without a window still clicks); the gate is unchanged (denylist in window
    points)."""
    cm = clickmap()
    b = WindowPointBackend()
    n, det, _, _ = nav(["MAIN_MENU", "REPLAY_LIST"], tmp_path, backend=b, cm=cm,
                       overrides={"MAIN_MENU": {"window": None}, "REPLAY_LIST": {"window": None}})
    assert n.window_coords and n.open_battles_tv() == "REPLAY_LIST"
    e = cm["MAIN_MENU"]["battles_tv"]
    assert inputs(b) == [f"click left {e['x'] + e['w'] / 2:.1f} {e['y'] + e['h'] / 2:.1f}"]
    # the same map with a screen-point backend still adds the live window's origin
    n2, _, b2, _ = nav(["MAIN_MENU", "REPLAY_LIST"], tmp_path, cm=cm)
    assert not n2.window_coords and n2.open_battles_tv() == "REPLAY_LIST"
    assert inputs(b2) == [click_line(cm, "MAIN_MENU", "battles_tv")]
    # a guarded in-process backend is still a window-point backend for the navigator
    from bloonsim.btv.inproc import InProcBackend

    g = S.GuardedBackend(InProcBackend(), S.StopSwitch(tmp_path / "STOP"), phase="armed")
    assert g.coords == "window" and S.GuardedBackend(DryRunBackend(), g.stop, phase="armed").coords == "screen"


def test_in_process_drag_and_click_reach_the_drain_as_window_points(tmp_path):
    """The navigator's scroll drag through the real ``InProcBackend`` (its waits tick the Python mirror of the
    dylib's drain): move, down, four DRAG_MOVEs (``mouseDragged:``), up, all in window points; a click is one CLICK
    command (mouseMoved + mouseDown, then mouseUp a later tick)."""
    from bloonsim.btv import inproc as I

    d = I.InputDrain(pid=9)
    b = I.InProcBackend(seg=I.InputSeg(d.buf), pid=9, hold_ms=0, sleep=lambda s: d.tick())
    cm = clickmap()
    n, det, _, _ = nav(["LEADERBOARD"], tmp_path, backend=b, cm=cm)
    assert n.click("LEADERBOARD", "scroll_down") is True
    assert [k for _, k in b.issued] == [I.MOVE, I.DOWN, I.DRAG_MOVE, I.DRAG_MOVE, I.DRAG_MOVE, I.DRAG_MOVE, I.UP]
    e = cm["LEADERBOARD"]["scroll_down"]
    cx, y0, y1 = e["x"] + e["w"] / 2, e["y"] + 0.8 * e["h"], e["y"] + 0.2 * e["h"]
    assert [ev[:3] for ev in d.delivered] == [
        ("mouseMoved", cx, y0), ("mouseDown", cx, y0),
        *[("mouseDragged", cx, pytest.approx(y0 + (y1 - y0) * k / 4)) for k in range(1, 5)], ("mouseUp", cx, y1)]
    d.delivered.clear()
    n2, _, _, _ = nav(["MAIN_MENU", "REPLAY_LIST"], tmp_path, backend=b, cm=cm, by_click=False)
    assert n2.open_battles_tv() == "REPLAY_LIST"
    m = cm["MAIN_MENU"]["battles_tv"]
    p = (m["x"] + m["w"] / 2, m["y"] + m["h"] / 2)
    assert [ev[:3] for ev in d.delivered] == [("mouseMoved", *p), ("mouseDown", *p), ("mouseUp", *p)]
    assert b.issued[-1][1] == I.CLICK


def test_window_grab_is_bound_to_the_launched_pid(monkeypatch):
    """Capture only from the launched game's windows after ``aim`` (cherry-picked from btv-window-guard); never a
    title match."""
    from bloonsim.screen import backends as B

    calls = []
    monkeypatch.setattr(B, "find_game_window", lambda hints=B.GAME_OWNER_HINTS, pid=None: calls.append(pid) or
                        {"id": 5})
    monkeypatch.setattr(B, "QuartzCapture", lambda wid: SimpleNamespace(grab=lambda: (f"f{wid}", None)))
    n = N.Navigator(lambda f: "MAIN_MENU", clickmap(), DryRunBackend(), layouts={})
    assert n.aim(4242) and n.frame() == "f5" and calls == [4242]
    g = N._WindowGrab()
    g()
    assert calls[-1] is None and g.aim(7) and g.cap is None and g.pid == 7
    g()
    assert calls[-1] == 7
    n2 = N.Navigator(lambda f: "MAIN_MENU", clickmap(), DryRunBackend(), layouts={}, grab=lambda: "frame")
    assert not n2.aim(1)  # a caller's grab without aim: not bound (the session logs nothing then)


def test_clickmap_object_and_enum_states(tmp_path):
    class CM:
        approved = False

        def to_dict(self):
            return clickmap()

    b = DryRunBackend()
    det = FakeDetector([_State.MAIN_MENU, _State.REPLAY_LIST], b)
    clk = FakeClock()
    n = N.Navigator(det, CM(), b, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep, grab=_no_capture,
                    layouts={})
    assert n.open_battles_tv() == "REPLAY_LIST"
    assert n.entry("LEADERBOARD", "row[2]")["y"] == 180 and n.entry("LEADERBOARD", "tab[weekly]")["x"] == 200
    assert n.entry("LEADERBOARD", "row[99]") is None and n.entry("NOPE", "back") is None
    assert N.state_name("main_menu") == "MAIN_MENU" and N.state_name(None) == "UNKNOWN"
    # states under a "states" key (the form session.phase1_gate reads), and an object with ``states``
    cm = clickmap()
    nested = {"states": {k: v for k, v in cm.items() if k.isupper()}, "denylist": cm["denylist"],
              "window": cm["window"]}
    assert N.clickmap_dict(nested)["MAIN_MENU"]["battles_tv"] == cm["MAIN_MENU"]["battles_tv"]
    obj = SimpleNamespace(states=nested["states"], denylist=cm["denylist"])
    assert N.clickmap_dict(obj)["REPLAY_LIST"]["back"] == cm["REPLAY_LIST"]["back"]
    assert N.clickmap_dict(obj)["denylist"] == cm["denylist"]


# ------------------------------------------------------------------------------------------------------------------
# the armed backend: approved click map only
# ------------------------------------------------------------------------------------------------------------------
def _names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    return names


def _backend_calls(path: Path, cls: str = "InProcBackend") -> list[tuple[int, str | None]]:
    """(line, enclosing function) of every ``<cls>(...)`` call."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []

    def visit(node, fn):
        for ch in ast.iter_child_nodes(node):
            f = ch.name if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
            if isinstance(ch, ast.Call):
                name = ch.func.attr if isinstance(ch.func, ast.Attribute) else getattr(ch.func, "id", None)
                if name == cls:
                    out.append((ch.lineno, fn))
            visit(ch, f)

    visit(tree, None)
    return out


def test_armed_backend_only_in_session_armed_backend_after_the_gate():
    """btv-inproc: the auto-recorder never names the global-event backend (QuartzBackend: its clicks reached the
    terminal on 2026-10-26); the one armed backend is the in-process one, built in ``session.armed_backend`` after
    the gate check, and nowhere else (inproc.py defines it)."""
    for p in sorted(BTV.glob("*.py")):
        assert "QuartzBackend" not in _names(p), p.name
    found = {p.name: _backend_calls(p) for p in sorted(BTV.glob("*.py")) if p.name != "inproc.py"}
    found = {k: v for k, v in found.items() if v}
    assert set(found) == {"session.py"}, found
    calls = found["session.py"]
    assert [fn for _, fn in calls] == ["armed_backend"], calls
    # inside armed_backend the gate check (a raise) comes before the construction
    tree = ast.parse((BTV / "session.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "armed_backend")
    raises = [r.lineno for r in ast.walk(fn) if isinstance(r, ast.Raise)]
    assert raises and min(raises) < calls[0][0], (raises, calls)
    # the navigator never names a backend class at all: it only uses the backend it is given
    assert not {"QuartzBackend", "InProcBackend"} & _names(BTV / "navigator.py")


def test_navigator_never_builds_a_backend(tmp_path, monkeypatch):
    import bloonsim.screen.backends as B

    class NoQuartz:
        def __init__(self, *a, **kw):
            raise AssertionError("QuartzBackend constructed")

    monkeypatch.setattr(B, "QuartzBackend", NoQuartz)
    n, det, b, cm = nav(["MAIN_MENU", "REPLAY_LIST"], tmp_path)
    assert n.open_battles_tv() == "REPLAY_LIST" and n.backend is b


# ------------------------------------------------------------------------------------------------------------------
# the session's seam (session.NavigatorLike, GuardedNavigator, selfcheck)
# ------------------------------------------------------------------------------------------------------------------
def test_session_seam_names_and_error_types():
    for m in ("detect", "click", "back", "screenshot", "type_text", "key", "read_leaderboard", "execute",
              "reset_match"):
        assert callable(getattr(N.Navigator, m)), m
    assert S.selfcheck()["bloonsim.btv.navigator.Navigator"] == {
        m: True for m in ("detect", "click", "back", "screenshot", "type_text", "key", "read_leaderboard", "execute",
                          "can_type")}
    assert S.selfcheck()["bloonsim.btv.picker.Picker"] == {m: True for m in ("plan", "choose", "release", "skip")}
    assert issubclass(N.Stopped, S.StopRequested) and issubclass(N.Refused, S.ClickRefused)
    assert issubclass(N.Disarmed, S.Disarmed) and issubclass(N.NeedsHuman, S.HumanNeeded)


def test_session_click_returns_bool(tmp_path):
    # positional (detector, clickmap, backend, log) with a SessionLog: rows are "nav_*"
    log = S.SessionLog(None)
    b = DryRunBackend()
    det = FakeDetector(["MAIN_MENU", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "MAIN_MENU"], b)
    clk = FakeClock()
    n = N.Navigator(det, clickmap(), b, log, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    grab=_no_capture, layouts={}, calib_dir=tmp_path)
    assert n.detect() == "MAIN_MENU"
    assert n.click("REPLAY_LIST", "row[0]") is False and inputs(b) == []  # not on that screen: nothing clicked
    assert n.click("MAIN_MENU", "battles_tv") is True
    assert n.click("REPLAY_LIST", "row[0]") is False  # 3 tries, one back, MAIN_MENU now
    assert inputs(b)[1:] == [click_line(clickmap(), "REPLAY_LIST", "row[0]")] * 3 + [
        click_line(clickmap(), "REPLAY_LIST", "back")]
    assert n.detect() == "MAIN_MENU"
    assert {r["kind"] for r in log.rows} >= {"nav_detect", "nav_click", "nav_transition_failed", "nav_click_failed"}
    n.back()
    n.type_text("Ab-1")
    n.key("return")
    assert inputs(b)[-6:] == ["key escape", "key a", "key b", "key minus", "key 1", "key return"]
    # safety refusals are raised as the session's handled types, never swallowed into False
    with pytest.raises(S.ClickRefused):
        n.click("MAIN_MENU", "play")


def test_session_click_scroll_down_is_a_drag(tmp_path):
    n, det, b, cm = nav(["LEADERBOARD"], tmp_path)
    assert n.click("LEADERBOARD", "scroll_down") is True
    assert [ln.split()[0] for ln in inputs(b)] == ["move", "down", "move", "move", "move", "move", "up"]


def test_detector_that_needs_a_frame_and_screenshot(tmp_path):
    frames = []

    def grab():
        f = np.full((60, 80, 3), 40 + len(frames), np.uint8)
        frames.append(f)
        return f, SimpleNamespace(x=10.0, y=20.0, w=800.0, h=600.0)

    seen = []

    class FrameDetector:
        def detect(self, frame):
            seen.append(int(frame[0, 0, 0]))
            return "MAIN_MENU" if len(seen) == 1 else "REPLAY_LIST"

    b = DryRunBackend()
    clk = FakeClock()
    n = N.Navigator(FrameDetector(), clickmap(), b, stop_file=tmp_path / "STOP", clock=clk.clock, sleep=clk.sleep,
                    grab=grab, layouts={}, calib_dir=tmp_path / "calib")
    assert n.open_battles_tv() == "REPLAY_LIST"
    assert seen == [40, 41]  # one fresh frame per detection
    e = clickmap()["MAIN_MENU"]["battles_tv"]
    assert inputs(b) == [f"click left {10 + e['x'] + e['w'] / 2:.1f} {20 + e['y'] + e['h'] / 2:.1f}"]  # its origin
    p = Path(n.screenshot("after open"))
    assert p.is_file() and p.parent == tmp_path / "calib" / "shots" and p.name.endswith("_after_open.png")


# ------------------------------------------------------------------------------------------------------------------
# the picker's actions (bloonsim.btv.picker) driven through the navigator
# ------------------------------------------------------------------------------------------------------------------
def _pick(i=0, name="ProOne", rank=1):
    return P.Pick(t100_player=name, rank=rank, board="global", board_date="2026-10-25", picked_via="B1",
                  row_text=f"{name} | other | map | d{i}", row_index=i)


def _rows(*names):
    return [P.ReplayRow(i, a, "other", "Logs", 10, "today", "recorded", 0.9, 0.9, 0.9) for i, a in enumerate(names)]


class FakePicker:
    """Scripted ``plan()`` / ``choose()`` answers; records the rows it was shown and every ``release``."""

    def __init__(self, plans, chooses=()):
        self.plans, self.chooses = list(plans), list(chooses)
        self.shown, self.released = [], []

    def plan(self):
        return self.plans.pop(0)

    def choose(self, rows, after):
        self.shown.append((type(after).__name__, [r.left for r in rows]))
        return self.chooses.pop(0)

    def release(self, pick, reason=""):
        self.released.append((pick.row_text, reason))


@pytest.fixture()
def rows_on_screen(monkeypatch):
    """``picker.read_replay_rows`` replaced: the list shows ``current[0]``."""
    current = [_rows("ProOne", "Nobody")]
    monkeypatch.setattr(P, "read_replay_rows", lambda frame, layout, reader=None: list(current[0]))
    return current


def _frame_grab():
    return np.zeros((60, 80, 3), np.uint8), WIN


def test_search_name_then_open_row_through_the_session_adapter(tmp_path, rows_on_screen):
    script = ["MAIN_MENU", "REPLAY_LIST", "REPLAY_LIST", "SPECTATE_WAIT"]
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    pk = _pick(0)
    fp = FakePicker([P.SearchName("ProOne", 1)], [P.OpenRow(0, pk)])
    ad = S.PickerAdapter(None)
    ad.picker = fp
    assert ad.pick(n, "auto") is pk
    assert fp.shown == [("SearchName", ["ProOne", "Nobody"])]
    assert inputs(b) == [click_line(cm, "MAIN_MENU", "battles_tv"), click_line(cm, "REPLAY_LIST", "search_field"),
                         *["key backspace"] * 24, *[f"key {k}" for k in "proone"], "key return",
                         click_line(cm, "REPLAY_LIST", "row[0]")]


def test_open_stats_route_b2(tmp_path, rows_on_screen):
    script = ["MAIN_MENU", "LEADERBOARD", "LEADERBOARD", "LEADERBOARD", "LEADERBOARD", "PLAYER_STATS", "REPLAY_LIST"]
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    rows = n.execute(P.OpenStats("ProOne", 23, screen=2, row=3))
    assert [r.left for r in rows] == ["ProOne", "Nobody"]
    drags = [i for i, ln in enumerate(inputs(b)) if ln.startswith("up ")]
    clicks = [ln for ln in inputs(b) if ln.startswith("click")]
    assert len(drags) == 2
    assert clicks == [click_line(cm, "MAIN_MENU", "leaderboards"), click_line(cm, "LEADERBOARD", "tab[global]"),
                      click_line(cm, "LEADERBOARD", "row[3]"), click_line(cm, "PLAYER_STATS", "replays")]
    # with a locate() that does not see the rank at first: one more drag, then the row it found
    n, det, b, cm = nav(script[:4] + ["LEADERBOARD"] * 2 + ["PLAYER_STATS", "REPLAY_LIST"], tmp_path)
    answers = [None, 1]
    st = n.perform(P.OpenStats("ProOne", 23, screen=2, row=3), locate=lambda: answers.pop(0))
    assert st.state == "REPLAY_LIST" and st.row == 1
    assert sum(ln.startswith("up ") for ln in inputs(b)) == 3
    assert click_line(cm, "LEADERBOARD", "row[1]") in inputs(b)
    # never seen: no click on a guess
    n, det, b, cm = nav(script[:5] + ["LEADERBOARD"] * 4, tmp_path)
    with pytest.raises(N.TransitionFailed, match="no click on a guess"):
        n.perform(P.OpenStats("ProOne", 23, screen=2, row=3), locate=lambda: None)
    assert not any("row[" in ln for ln in inputs(b)) and not any(
        ln.startswith("click") and ln not in (click_line(cm, "MAIN_MENU", "leaderboards"),
                                              click_line(cm, "LEADERBOARD", "tab[global]")) for ln in inputs(b))


def test_scan_list_scroll_and_next_player(tmp_path, rows_on_screen):
    script = ["MAIN_MENU", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "MAIN_MENU"]
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    assert [r.left for r in n.execute(P.ScanList("recent"))] == ["ProOne", "Nobody"]
    rows_on_screen[0] = _rows("Later")
    assert [r.left for r in n.execute(P.Scroll("recent"))] == ["Later"]
    assert n.execute(P.NextPlayer("nothing here")) is None  # after a scan: back to the menu
    assert n.detect() == "MAIN_MENU"
    e = cm["REPLAY_LIST"]["scroll_down"]
    sx = WIN.x + e["x"] + e["w"] / 2
    assert [ln for ln in inputs(b) if ln.startswith("click")] == [
        click_line(cm, "MAIN_MENU", "battles_tv"), click_line(cm, "REPLAY_LIST", "category[recent]"),
        click_line(cm, "REPLAY_LIST", "back")]
    assert f"up {sx:.1f} {WIN.y + e['y'] + 0.2 * e['h']:.1f}" in inputs(b)


def test_next_player_after_a_search_stays_on_the_list(tmp_path, rows_on_screen):
    n, det, b, cm = nav(["REPLAY_LIST"], tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    assert n.execute(P.SearchName("abc", 3)) is not None
    before = len(inputs(b))
    assert n.perform(P.NextPlayer("empty")).state == "REPLAY_LIST"
    assert len(inputs(b)) == before


def test_next_player_after_b2_walks_back_to_the_menu(tmp_path):
    script = ["REPLAY_LIST", "PLAYER_STATS", "LEADERBOARD", "MAIN_MENU"]
    n, det, b, cm = nav(script, tmp_path)
    n._last_action = P.OpenStats("x", 5, 0, 0)
    assert n.perform(P.NextPlayer("list empty")).state == "MAIN_MENU"
    assert inputs(b) == [click_line(cm, "REPLAY_LIST", "back"), click_line(cm, "PLAYER_STATS", "back"),
                         click_line(cm, "LEADERBOARD", "back")]


def test_none_available_records_nothing(tmp_path):
    n, det, b, cm = nav(["MAIN_MENU"], tmp_path)
    r = n.perform(P.NoneAvailable("no T100 match"))
    assert r.done and r.state == "MAIN_MENU" and inputs(b) == []
    ad = S.PickerAdapter(None)
    ad.picker = FakePicker([P.NoneAvailable("none")])
    assert ad.pick(n, "auto") is None and inputs(b) == []


def test_open_row_failure_releases_the_pick(tmp_path):
    n, det, b, cm = nav(["REPLAY_LIST"] * 4 + ["MAIN_MENU"], tmp_path)
    pk = _pick(1)
    fp = FakePicker([])
    assert n.execute(P.OpenRow(1, pk), picker=fp) is None  # logged, not raised
    assert fp.released and fp.released[0][0] == pk.row_text
    assert [ev for ev in n.events if ev["ev"] == "action_failed"]
    assert n.last_failure is not None and n.last_failure["kind"] == "navigation"
    n.spectate_failed(fp, pk, "no recording line in 60 s")
    assert len(fp.released) == 2


def test_untypeable_search_name_gives_no_rows_and_no_event(tmp_path, rows_on_screen):
    n, det, b, cm = nav(["MAIN_MENU"], tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    assert n.execute(P.SearchName("pro_name", 4)) == []
    assert inputs(b) == [] and det.calls == 0
    assert n.last_failure["kind"] == "untypeable_name"  # [] here is not "the search found nothing"
    assert not n.can_type("pro_name") and not n.can_type("Pröne") and not n.can_type("PRO!")
    assert n.can_type("Pro One-2.x")
    assert n.execute(P.NextPlayer("next")) is None and n.last_failure is None  # a success clears it


def test_adapter_failed_open_row_releases_the_pick_and_moves_on(tmp_path, rows_on_screen):
    """session.PickerAdapter hands the picker to execute(): the failed OpenRow releases its pick (picker.release),
    and the adapter does not return that pick (nothing was opened): the next plan() is asked instead."""
    script = ["MAIN_MENU", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "REPLAY_LIST", "MAIN_MENU"]
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"replay_list": object()})
    pk = _pick(0)
    fp = FakePicker([P.SearchName("ProOne", 1), P.NoneAvailable("done")], [P.OpenRow(0, pk)])
    ad = S.PickerAdapter(None)
    ad.picker = fp
    assert ad.pick(n, "auto") is None
    assert [r for r, _why in fp.released] == [pk.row_text] and fp.plans == []
    assert inputs(b).count(click_line(cm, "REPLAY_LIST", "row[0]")) == 3  # 3 tries, then one back


def test_adapter_failed_navigation_is_not_an_empty_search(tmp_path):
    """A SearchName whose navigation fails gives [] from execute() but is not shown to Picker.choose: B1 stays
    enabled however many times it happens; an untypeable name is logged and skipped for the session."""
    tb = P.T100Board("global", "2026-10-25", 1.0e9)
    for rank, name in enumerate(["Alpha", "Beta", "Gamma", "pro_name"], 1):
        tb.entries[rank] = P.T100Entry(rank, name, read_score=0.9)
    picker = P.Picker(tb, route="B1", now=lambda: 1.0e9 + 60.0)
    n, det, b, cm = nav(["MAIN_MENU"], tmp_path)  # battles_tv never leads to REPLAY_LIST: every search fails
    log = S.SessionLog(None)
    g = S.GuardedNavigator(n, S.ClickPolicy("armed"), S.StopSwitch(tmp_path / "STOP"), log)
    ad = S.PickerAdapter(None, max_actions=16)
    ad.picker = picker
    assert ad.pick(g, "auto") is None
    assert picker.b1_empty == 0 and not picker.b1_disabled
    assert picker.exhausted == {4}  # the untypeable one only; the failed searches are retried later
    (u,) = log.kinds("untypeable_name")
    assert u["name"] == "pro_name" and u["rank"] == 4
    assert {r["name"] for r in log.kinds("action_failed")} == {"Alpha", "Beta", "Gamma"}
    assert not any(ln.startswith("key ") and ln not in ("key escape",) for ln in inputs(b))  # nothing typed


def test_read_leaderboard_step_a(tmp_path, monkeypatch):
    script = ["MAIN_MENU", "LEADERBOARD", "LEADERBOARD", "LEADERBOARD", "MAIN_MENU"]
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"leaderboard": "LAYOUT"})
    calls = []

    def scan(scroller, layout, board, **kw):
        calls.append((layout, board))
        scroller.grab()
        scroller.scroll()
        scroller.grab()
        tb = P.T100Board(board, "2026-10-25", 1.0e9)
        tb.entries[1] = P.T100Entry(1, "ProOne", read_score=0.9)
        return tb

    tb = n.read_leaderboard("weekly", scan=scan)
    assert calls == [("LAYOUT", "weekly")] and tb.entries[1].name == "ProOne"
    assert (tmp_path / "calib" / "t100_weekly_20261025.json").is_file()
    assert [ln for ln in inputs(b) if ln.startswith("click")] == [
        click_line(cm, "MAIN_MENU", "leaderboards"), click_line(cm, "LEADERBOARD", "tab[weekly]"),
        click_line(cm, "LEADERBOARD", "back")]
    assert sum(ln.startswith("up ") for ln in inputs(b)) == 1
    # through the session adapter (route config only)
    n, det, b, cm = nav(script, tmp_path, grab=_frame_grab, layouts={"leaderboard": "LAYOUT"})
    monkeypatch.setattr(P, "scan_leaderboard", scan)  # the default scan is picker.scan_leaderboard
    ad = S.PickerAdapter(SimpleNamespace(route="auto"))
    entries = ad.refresh_board(n, "global")
    assert [e.name for e in entries] == ["ProOne"] and isinstance(ad.picker, P.Picker)
    assert calls[-1] == ("LAYOUT", "global")
    # before D2 there is no layout: nothing is read, nothing clicked, the session records nothing
    n, det, b, cm = nav(["MAIN_MENU"], tmp_path)
    assert n.read_leaderboard("global") is None and inputs(b) == []
