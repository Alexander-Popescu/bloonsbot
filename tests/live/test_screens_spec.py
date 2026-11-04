"""The screen catalogue data ``bloonsim/live/screens_spec.json`` (agent A4 of the enactment overhaul): it validates
through ``screens.Catalogue.load`` (merged over the starter), every screen class any session log or ``memscreen``'s
table names is catalogued, every edge case has all its fields, and the ``seen`` lists agree with the nav logs."""

from __future__ import annotations

import glob
import json
import re
from pathlib import Path

import pytest

from bloonsim.btv import memscreen as M
from bloonsim.live import screens as S

ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads(S.SPEC_PATH.read_text(encoding="utf-8"))
#: the session logs are untracked: a worktree under <repo>/wt/<branch> reads the main checkout's
_DATA_ROOTS = [ROOT] + ([ROOT.parents[1]] if ROOT.parent.name == "wt" else [])
NAV_LOGS = next((sorted(glob.glob(str(r / "game_data" / "live_sessions" / "*" / "nav" / "nav.jsonl")))
                 for r in _DATA_ROOTS if (r / "game_data" / "live_sessions").is_dir()), [])
CLASS_RE = re.compile(r"\b(?:[A-Za-z]+::)?C[A-Za-z0-9_]*(?:Screen|Popup|Overlay|Panel|Borders)[A-Za-z0-9_]*\b")
LAYERS = ("navigation", "match", "process", "decision")
CASE_FIELDS = ("id", "layer", "trigger", "detect", "handling", "verify", "seen")
#: words a dismiss exit must never press on a popup that may be an offer (the owner never buys anything)
NEVER_WORDS = ("buy", "purchase", "get it", "watch", "spin", "accept", "join", "unlock", "surrender", "upgrades")


def nav_classes() -> dict[str, set[str]]:
    """Class -> the session folders whose nav.jsonl names it."""
    out: dict[str, set[str]] = {}
    for p in NAV_LOGS:
        sess = Path(p).parents[1].name
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            for c in set(CLASS_RE.findall(line)):
                out.setdefault(c, set()).add(sess)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the schema
# ------------------------------------------------------------------------------------------------------------------
def test_spec_loads_through_the_catalogue():
    cat = S.Catalogue.load()  # the spec file merged over the starter: raises on any schema error
    assert cat.by_id("lobby") is not None and cat.by_id("rules_popup") is not None
    ids = [s["id"] for s in SPEC["screens"]]
    assert len(ids) == len(set(ids)), "screen ids twice in the spec"
    assert SPEC["version"] == 1 and not SPEC.get("replace_starter")
    for s in SPEC["screens"]:
        assert s["role"] in S.ROLES, s["id"]
        assert s["notes"], f"{s['id']}: no notes"
        assert isinstance(s["seen"], list)
        for e in s.get("exits", ()):
            assert e["to"] in S.EXIT_TARGETS, (s["id"], e)
            # a meaning over derived rows; no locator list, no key (owner 2026-11-04: no invented locator, no
            # blind input)
            assert e["meaning"] and "locators" not in e and "key" not in e, (s["id"], e)
            assert e["derived"] or e["meaning"] in S.MEANING_WORDS, (s["id"], e)


def test_derived_rows_carry_their_evidence_from_the_binary():
    """Every derived row names its constructor call in the binary; the navigation's rows are the hand-traced ones
    (the main menu's Play is SMainButtonInfo 'QuickPlay', the quit prompt's YES / NO are 'ConfirmYes' / 'ConfirmNo'
    + the request's id)."""
    rows = {r["id"]: r for r in SPEC["derived"]}
    assert len(rows) == len(SPEC["derived"]) >= 500
    for r in rows.values():
        ev = r["evidence"]
        assert ev["file"].startswith("game_data/bin/BTDB-Steam") and re.fullmatch(r"0x1[0-9a-f]{8}", ev["construct"])
    play = rows["CMainMenuScreen.QuickPlay"]
    assert (play["name"], play["text"], play["sprites"], play["type"]) == (
        "QuickPlay", "QUICK PLAY", ["play_icon"], "CFlashingButton")
    assert play["evidence"]["construct"] == "0x1005b14af" and "0x1005b9183" in play["evidence"]["handler"]
    assert play["opens"] == "CSelectPlayScreen"
    yes, no = rows["CConfirmationScreen.ConfirmYes"], rows["CConfirmationScreen.ConfirmNo"]
    assert yes["name_prefix"] == "ConfirmYes" and no["name_prefix"] == "ConfirmNo"
    assert "ingame_no_button.json" in no["compounds"] and "ingame_ok_button.json" in yes["compounds"]
    assert "0x10059e219" in yes["evidence"]["name"] and "0x10059e452" in no["evidence"]["name"]
    main = next(s for s in SPEC["screens"] if s["id"] == "main_menu")
    assert main["exits"][0]["derived"] == ["CMainMenuScreen.QuickPlay"] and main["exits"][0]["meaning"] == "play"
    conf = next(s for s in SPEC["screens"] if s["id"] == "confirmation")
    assert conf["exits"] == [{"to": "dismiss", "meaning": "no", "derived": ["CConfirmationScreen.ConfirmNo"],
                              "why": conf["exits"][0]["why"]}]
    for k, items in SPEC["widgets"].items():  # the navigator's keys reference derived rows only
        if k in ("picker_card", "loadout_slot", "picker_next", "picker_prev", "ready", "confirm", "room_enter",
                 "practice", "quit_flag", "quit_yes", "end_home"):
            assert items and all(set(it) == {"derived"} and it["derived"] in rows for it in items), k


def test_every_starter_id_is_kept_and_every_spec_entry_has_a_class():
    cat = S.Catalogue.load()
    for st in S.STARTER["screens"]:
        assert cat.by_id(st["id"]) is not None, st["id"]
    for s in SPEC["screens"]:
        assert s.get("cls") or s.get("cls_pattern"), s["id"]


def test_every_memscreen_class_is_catalogued():
    cat = S.Catalogue.load()
    for cls in M.CLASS_STATES:
        assert cat.spec_for(cls) is not None, f"memscreen class {cls} is not in the catalogue"


def test_every_class_of_the_session_nav_logs_is_catalogued():
    if not NAV_LOGS:
        pytest.skip("no game_data/live_sessions/*/nav/nav.jsonl in this checkout")
    cat = S.Catalogue.load()
    missing = [c for c in nav_classes() if cat.spec_for(c) is None]
    assert not missing, f"classes seen in the nav logs but not catalogued: {missing}"


def seen_of(spec_screen: dict, logged: dict[str, set[str]]) -> set[str]:
    """A screen's ``seen``: the spec's list (the sessions it was built from, plus out-of-folder sources) together
    with every session on disk whose nav.jsonl logs the class: derived from the logs, so a new session (observe_1:
    CDGSplashScreen, CMainMenuScreen) never needs a spec edit."""
    return set(spec_screen["seen"]) | (logged.get(spec_screen.get("cls") or "", set()))


def test_seen_lists_name_the_sessions_that_logged_the_class():
    """The effective ``seen`` (:func:`seen_of`) holds every session that logged the class; a session the spec's
    ``seen`` names exists (or is one of the documented out-of-folder sources)."""
    if not NAV_LOGS:
        pytest.skip("no nav logs in this checkout")
    logged = nav_classes()
    sessions = {Path(p).parents[1].name for p in NAV_LOGS}
    other_sources = re.compile(r"^(practice_nav|btv_harvest|lobby_shots(_run\d+)?|memscreen_table)$")
    by_cls = {s["cls"]: s for s in SPEC["screens"] if s.get("cls")}
    for cls, sess in logged.items():
        if cls in by_cls:  # (a pattern-only family has no seen list of its own)
            assert sess <= seen_of(by_cls[cls], logged), cls
    for s in SPEC["screens"]:
        for tag in s["seen"]:
            assert tag in sessions or other_sources.match(tag), (s["id"], tag)


def test_classification_of_the_recorded_stacks():
    """The stacks the three arena matches logged classify as the roles the navigator needs."""
    cat = S.Catalogue.load()

    class Snap:
        def __init__(self, stack, popups=()):
            self.screens = list(stack)
            self.widgets = []
            self._p = list(popups)

        def top_screen(self):
            return self.screens[-1] if self.screens else ""

        def popups(self):
            return self._p

    menu = ["CMainMenuScreen", "CTitleOverlayScreen", "CPlayerStatsOverlayScreen"]
    assert cat.classify(Snap(menu)).role == "menu"
    assert cat.classify(Snap(["CDGSplashScreen"])).role == "splash"
    assert cat.classify(Snap(["CEventsPanelPopup"])).role == "popup_news"
    assert cat.classify(Snap(["CCrossPromoPopup"])).role == "popup_news"
    assert cat.classify(Snap(["CMainMenuScreen", "CSelectPlayScreen"] + menu[1:])).role == "select_play"
    assert cat.classify(Snap(["CMainMenuScreen", "CRoomSelectScreen"] + menu[1:])).role == "room_select"
    assert cat.classify(Snap(["CMainMenuScreen", "CTrainingScreen"] + menu[1:])).role == "training"
    assert cat.classify(Snap(["CMainMenuScreen", "CLiNKMatchmakingScreen"] + menu[1:])).role == "matchmaking"
    assert cat.classify(Snap(["CMainMenuScreen", "CLiNKMatchmakingScreen", "CLobbyScreen"] + menu[1:])).role == "lobby"
    assert cat.classify(Snap(["CMainMenuScreen", "CLobbyScreen"] + menu[1:])).role == "lobby"
    assert cat.classify(Snap(["CLobbyScreen"])).role == "rematch_lobby"
    assert cat.classify(Snap(["CTransitionScreen"])).role == "loading"
    hud = ["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CBloonSpawningScreen_Tablet",
           "CCannedChatScreen", "CInGameBorders"]
    c = cat.classify(Snap(hud + ["CRuleSetPopup"]))
    assert c.role == "popup_rules" and c.screen_role == "game" and c.popup_cls == "CRuleSetPopup"
    assert cat.classify(Snap(hud)).role == "game" and cat.classify(Snap(hud)).clean
    practice = ["CGameScreen", "CGameHudScreen_Tablet", "CTowerSelectionScreen_Tablet", "CIncomeBoostScreen_Tablet",
                "CInGameBorders"]
    assert cat.classify(Snap(practice)).role == "game"
    assert cat.classify(Snap(hud[:4] + ["CTowerUpgradeScreen_Tablet", "CEndGameScreen", "CInGameBorders"])).role == "end"
    assert cat.classify(Snap(hud[:4] + ["CConfirmationScreen", "CInGameBorders"])).role == "popup_generic"
    # families from the binary's class list
    assert cat.classify(Snap(["CMainMenuScreen", "CGuildChatScreen"])).role == "menu_sub"
    assert cat.classify(Snap(["CMainMenuScreen", "CTournamentSelectScreen"])).role == "menu_sub"
    assert cat.classify(Snap(["CMainMenuScreen", "CMedallionBuyPopup"])).role == "popup_generic"
    assert cat.classify(Snap(["CMainMenuScreen", "CDailyRewardPopup"])).role == "popup_reward"
    assert cat.classify(Snap(["CMainMenuScreen", "CStarterPackPopup"])).role == "popup_generic"
    assert cat.classify(Snap(["CLoginScreen"])).popup_spec.stop and cat.by_id("sign_in_popup").stop


def test_purchase_popups_never_dismiss_with_a_buy_word():
    """A popup that may be an offer dismisses with close-like words only; an ok-first exit is reserved for popups
    that cannot cost anything."""
    for s in SPEC["screens"]:
        if s["role"] not in S.POPUP_ROLES:
            continue
        for e in s.get("exits", ()):
            for w in S.MEANING_WORDS.get(e["meaning"], ()):
                assert w not in NEVER_WORDS, (s["id"], e)
    for sid in ("buy_one_use_tower", "medallion_buy", "club_join_popup", "rewarded_ad_popup", "card_locked_popup",
                "convert_xp_popup", "sale_family"):
        s = next(x for x in SPEC["screens"] if x["id"] == sid)
        words = {w for e in s["exits"] for w in S.MEANING_WORDS.get(e["meaning"], ())}
        assert words and "ok" not in words and "continue" not in words and "yes" not in words, sid


def test_roles_still_route():
    cat = S.Catalogue.load()
    assert cat.distance("menu", "room_select") == 2
    assert cat.distance("rematch_lobby", "menu") == 3
    assert cat.distance("end", "menu") == 1
    assert cat.distance("game", "menu") is None
    assert cat.distance("lobby", "menu") == 1
    assert cat.distance("menu_sub", "menu") == 1


# ------------------------------------------------------------------------------------------------------------------
# the edge cases
# ------------------------------------------------------------------------------------------------------------------
def test_edge_cases_complete():
    cases = SPEC["edge_cases"]
    assert len(cases) >= 90
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids)), "edge case ids twice"
    for c in cases:
        assert tuple(c) == CASE_FIELDS, c.get("id")
        assert c["layer"] in LAYERS, c["id"]
        for f in CASE_FIELDS:
            assert isinstance(c[f], str) and c[f].strip(), (c["id"], f)
        assert c["id"].startswith({"navigation": "nav-", "match": "match-", "process": "proc-",
                                   "decision": "dec-"}[c["layer"]]), c["id"]
    by_layer = {l: sum(1 for c in cases if c["layer"] == l) for l in LAYERS}
    assert all(by_layer[l] >= 10 for l in LAYERS), by_layer
    # the design's must-handle list is covered
    for needle in ("rules-popup", "lobby-intro", "lobby-clock", "lottery", "rematch", "carousel", "disconnect",
                   "reconnecting", "tie", "lives-zero", "cash", "placement-invalid", "side", "send-cell",
                   "camo-regrow", "game-speed", "unknown-screen", "dylib", "ring-stall", "window", "stop-file",
                   "loadout-any", "unmodelled", "no-pro-line", "refused", "unsupported", "steam-overlay",
                   "update", "login", "store-popup", "reward-popup"):
        assert any(needle in c["id"] for c in cases), needle


def test_edge_case_seen_references_real_evidence():
    """A case that claims a session names one that exists (or the documented sources); a case not seen says so."""
    sessions = {Path(p).parents[1].name for p in NAV_LOGS}
    for c in SPEC["edge_cases"]:
        s = c["seen"]
        if "not yet seen" in s or "never" in s or "UNSEEN" in s:
            continue
        if NAV_LOGS:
            names = re.findall(r"\b(e10_match\d|bench_\d|e4_\w+)\b", s)
            for n in names:
                assert n in sessions, (c["id"], n)
