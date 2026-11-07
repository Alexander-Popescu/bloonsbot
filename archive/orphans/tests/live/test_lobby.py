"""The in-match lobby state machine (``bloonsim/live/lobby.py``; FEATURE_QUEUE §7) over planted screens.

Fakes only: ``PlantedScreens`` is the game (it moves on at each click), ``PlantedBackend`` the dry-run input,
``FakeClock`` the clock. The planted loadout table (``fixtures/lobby_table.json``): ``park`` has its own row
(BananaFarm+Bloonchipper+GlueGunner, n 10), every other map gets the pooled row BoomerangThrower+CobraMonkey+
DartMonkey, which only ``logs`` holds: an offered ``swamp`` is skipped once, ``park`` is accepted.
[live-no-manual-aim-2] Each list's top row holds a Dartling (BananaFarm+DartlingGun+GlueGunner on park,
BoomerangThrower+CobraMonkey+DartlingGun in the pool): the lobby skips it (``loadouts.MANUAL_AIM_TOWERS``, owner rule
2026-11-03) and plays the next row.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from bloonsim.btv import navigator as N
from bloonsim.decision import loadouts as Lo
from bloonsim.live import lobby as L

FIX = Path(__file__).resolve().parent / "fixtures"
TABLE = json.loads((FIX / "lobby_table.json").read_text(encoding="utf-8"))
PARK = ["BananaFarm", "Bloonchipper", "GlueGunner"]


def fill_maps(d: Path, *, approved: bool = True) -> Path:
    """Every lobby map filled (distinct rectangles, one frame size) and, by default, approved."""
    d.mkdir(parents=True, exist_ok=True)
    for k, sc in enumerate(L.MAP_SCREENS):
        m = L.placeholder_json(sc)
        m["placeholder"] = False
        m["approved"], m["approved_by"] = (True, "owner 2026-11-01") if approved else (False, None)
        for i, b in enumerate(sc.buttons):
            m[sc.state][b] = {"x": 10 + 40 * (i % 8), "y": 20 + 30 * (i // 8) + 200 * k, "w": 30, "h": 20,
                              "template": "", "source": "hand", "frame_size": [1920, 1280]}
        L.map_path(d, sc.state).write_text(json.dumps(m), encoding="utf-8")
    return d


def run(steps, tmp_path: Path, *, table=TABLE, maps_dir: Path | None = None, armed: bool = False, hook=None, **kw):
    sess = tmp_path / "session"
    screens = L.PlantedScreens.from_dir(steps, sess) if isinstance(steps, Path) else L.PlantedScreens(steps, sess)
    clock = L.FakeClock()
    maps = L.load_maps(maps_dir if maps_dir is not None else tmp_path / "no_maps")
    starts: list[L.MatchStart] = []
    m = L.LobbyMachine(screens, L.PlantedBackend(screens=screens), maps, armed=armed, table=table,
                       on_match_start=hook if hook is not None else starts.append, session_dir=sess, clock=clock,
                       sleep=clock.sleep, stop_file=sess / "STOP", **kw)
    out = m.run()
    return out, m, starts


def clicked(out: L.Outcome) -> list[str]:
    return [f"{c['state']}.{c['button']}" for c in out.clicks]


def log_rows(tmp_path: Path) -> list[dict]:
    p = tmp_path / "session" / "lobby.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


# ---------------------------------------------------------------------------------------------------------------
# the happy path: loadout, skip, (no) powers, handoff, win
# ---------------------------------------------------------------------------------------------------------------
def test_happy_path_skip_loadout_handoff_win(tmp_path):
    out, m, starts = run(FIX / "lobby_happy", tmp_path)
    assert out.result == "win", out.reason
    assert clicked(out) == ["LOBBY_LOADOUT.skip_map",
                            "LOBBY_LOADOUT.slot[0]", "LOBBY_TOWER_SELECT.tower[BananaFarm]",
                            "LOBBY_LOADOUT.slot[1]", "LOBBY_TOWER_SELECT.tower[Bloonchipper]",
                            "LOBBY_LOADOUT.slot[2]", "LOBBY_TOWER_SELECT.tower[GlueGunner]",
                            "LOBBY_LOADOUT.ready"]
    assert not any("DartlingGun" in c for c in clicked(out))  # park's top row (a Dartling) is skipped
    assert out.skipped and out.decision.map == "park" and out.decision.source == "map:park"
    assert out.decision.powers == ()  # the rows name no powers: none chosen
    # one handoff, with the loadout in slot order, after the last lobby click
    assert len(starts) == 1 and starts[0].towers == tuple(PARK) and starts[0].map == "park" and starts[0].skipped
    decisions = [r for r in log_rows(tmp_path) if r["ev"] == "decision"]
    assert [(d["map"], d["source"], d["skip"]) for d in decisions] == [("swamp", "pool", True),
                                                                      ("park", "map:park", False)]
    rows = log_rows(tmp_path)
    assert [r["ev"] for r in rows].index("handoff") > max(i for i, r in enumerate(rows) if r["ev"] == "click")
    assert rows[-1]["ev"] == "result" and rows[-1]["result"] == "win"


def test_accepted_map_no_skip_and_powers_from_the_row(tmp_path):
    t = copy.deepcopy(TABLE)
    t["maps"]["park"]["any"][1]["powers"] = ["TowerPower_Boost"]  # the row played ([0] holds the Dartling)
    steps = [{"state": "LOBBY_LOADOUT", "info": {"map": "park", "towers": ["BananaFarm", "Bloonchipper", "IceTower"]}},
             {"state": "LOBBY_TOWER_SELECT"},
             {"state": "LOBBY_LOADOUT", "info": {"map": "park"}},
             {"state": "LOBBY_POWER_SELECT"},
             {"state": "LOBBY_LOADOUT", "info": {"map": "park"}},
             {"state": "IN_MATCH", "polls": 2},
             {"state": "END_LOSS"}]
    out, _m, starts = run(steps, tmp_path, table=t)
    assert out.result == "loss" and not out.skipped
    # slots 0 and 1 already hold the row's towers: kept, only slot 2 is clicked
    assert clicked(out) == ["LOBBY_LOADOUT.slot[2]", "LOBBY_TOWER_SELECT.tower[GlueGunner]",
                            "LOBBY_LOADOUT.power_slot[0]", "LOBBY_POWER_SELECT.power[TowerPower_Boost]",
                            "LOBBY_LOADOUT.ready"]
    assert starts[0].powers == ("TowerPower_Boost",)


def test_pool_row_map_is_accepted_and_unknown_map_takes_the_pool_row(tmp_path):
    out, m, _ = run([{"state": "LOBBY_LOADOUT", "info": {"map": "logs"}}], tmp_path, lobby_timeout_s=5)
    d = out.decision
    assert d.source == "pool" and not d.skip and d.towers == ("BoomerangThrower", "CobraMonkey", "DartMonkey")
    # no map read: the pooled row, never a skip
    d2 = m.decide(None, None)
    assert d2.source == "pool" and not d2.skip and d2.towers == d.towers
    assert L.loadout_maps(TABLE, "BoomerangThrower+CobraMonkey+DartMonkey") == {"logs"}


def test_manual_aim_rows_are_skipped(tmp_path):
    """[live-no-manual-aim-2] The lobby's choice skips every row holding a Dartling / Mortar (the harness's
    ``choice`` without ``exclude`` would take them); a table of only such rows: the caller's fallback."""
    _out, m, _ = run([{"state": "LOBBY_LOADOUT", "info": {"map": "logs"}}], tmp_path, lobby_timeout_s=5)
    assert Lo.choice("park", None, table=TABLE)["towers"] == ("BananaFarm", "DartlingGun", "GlueGunner")
    assert Lo.choice("swamp", None, table=TABLE)["towers"] == ("BoomerangThrower", "CobraMonkey", "DartlingGun")
    for mp in ("park", "swamp", "logs", None):
        d = m.decide(mp, None)
        assert not set(d.towers) & set(Lo.MANUAL_AIM_TOWERS), (mp, d)
    assert m.decide("park", None).towers == tuple(PARK)
    only = {"version": 1, "params": TABLE["params"],
            "maps": {"*": {"n": 40, "any": [r for r in TABLE["maps"]["*"]["any"] if "DartlingGun" in r["towers"]]}}}
    _out, m2, _ = run([{"state": "LOBBY_LOADOUT", "info": {"map": "logs"}}], tmp_path / "only", table=only,
                      fallback=("DartMonkey", "TackTower", "BananaFarm"), lobby_timeout_s=5)
    d = m2.decide("logs", None)
    assert d.source == "fallback" and d.towers == ("DartMonkey", "TackTower", "BananaFarm")


# ---------------------------------------------------------------------------------------------------------------
# disconnect, reconnect, the opponent-disconnected dialog
# ---------------------------------------------------------------------------------------------------------------
def test_disconnect_path(tmp_path):
    out, _m, starts = run(FIX / "lobby_disconnect", tmp_path)
    assert out.result == "disconnect" and "dismissed" in out.reason
    # the only clicks: ready (the loadout already on screen), then the connection-lost dialog's ok; nothing while
    # in the match, reconnecting or under the opponent-disconnected dialog
    assert clicked(out) == ["LOBBY_LOADOUT.ready", "DISCONNECT.ok"]
    assert len(starts) == 1
    evs = [r["ev"] for r in log_rows(tmp_path)]
    assert evs.count("reconnecting") == 2 and evs.count("reconnected") == 1
    assert out.screenshot and Path(out.screenshot).is_file()


def test_reconnect_timeout_stops_without_input(tmp_path):
    steps = [{"state": "IN_MATCH", "polls": 1}, {"state": "RECONNECTING"}]
    out, _m, starts = run(steps, tmp_path, reconnect_timeout_s=10)
    assert out.result == "stopped" and "reconnecting" in out.reason and out.clicks == []
    assert len(starts) == 1 and starts[0].towers == ()  # attached in the match: handed off without a loadout


# ---------------------------------------------------------------------------------------------------------------
# the unknown-screen fallback
# ---------------------------------------------------------------------------------------------------------------
def test_unknown_screen_stops_without_any_input(tmp_path):
    out, m, starts = run([{"state": "UNKNOWN"}], tmp_path)
    assert out.result == "stopped" and "unknown screen" in out.reason
    assert out.clicks == [] and m.nav.backend.log == []  # no click, no key, no move
    assert starts == []
    shot = Path(out.screenshot)
    assert shot.is_file() and shot.parent == tmp_path / "session" / "shots"
    stopped = [r for r in log_rows(tmp_path) if r["ev"] == "stopped"]
    assert len(stopped) == 1 and stopped[0]["screenshot"] == str(shot)


def test_unknown_after_a_click_stops_without_recovery_keys(tmp_path):
    steps = [{"state": "LOBBY_LOADOUT", "info": {"map": "park"}}, {"state": "UNKNOWN"}]
    out, m, _ = run(steps, tmp_path)
    assert out.result == "stopped"
    assert clicked(out) == ["LOBBY_LOADOUT.slot[0]"]
    assert not any(line.startswith("key") for line in m.nav.backend.log)  # the Battles TV escape is not sent
    assert out.screenshot and Path(out.screenshot).is_file()


def test_unknown_or_unexpected_screen_in_the_match_stops(tmp_path):
    for i, st in enumerate(("UNKNOWN", "LOBBY_LOADOUT", "MAIN_MENU")):
        out, m, starts = run([{"state": "IN_MATCH", "polls": 2}, {"state": st}], tmp_path / str(i))
        assert out.result == "stopped" and out.clicks == [] and len(starts) == 1, st


def test_stop_file_stops_before_anything(tmp_path):
    (tmp_path / "session").mkdir()
    (tmp_path / "session" / "STOP").write_text("", encoding="utf-8")
    out, _m, _ = run(FIX / "lobby_happy", tmp_path)
    assert out.result == "stopped" and "Stopped" in out.reason and out.clicks == []


def test_hook_failure_stops(tmp_path):
    def boom(_start):
        raise RuntimeError("runner refused")

    out, _m, _ = run([{"state": "IN_MATCH"}], tmp_path, hook=boom)
    assert out.result == "stopped" and "runner refused" in out.reason and out.clicks == []


# ---------------------------------------------------------------------------------------------------------------
# click maps: placeholders, the armed refusal
# ---------------------------------------------------------------------------------------------------------------
def test_armed_refused_with_placeholder_maps(tmp_path):
    maps_dir = tmp_path / "maps"
    written = L.write_placeholders(maps_dir)
    assert sorted(p.name for p in written) == sorted(f"{s.state.lower()}.json" for s in L.MAP_SCREENS)
    assert L.write_placeholders(maps_dir) == []  # never overwrites
    for p in written:
        d = json.loads(p.read_text(encoding="utf-8"))
        assert d["placeholder"] is True and d["screenshot"].endswith(".png") and d["shows"]
    lm = L.load_maps(maps_dir)
    assert set(lm.placeholders) == {s.state for s in L.MAP_SCREENS} and not lm.ready
    with pytest.raises(L.LobbyMapError, match="PLACEHOLDER"):
        run(FIX / "lobby_happy", tmp_path, maps_dir=maps_dir, armed=True)
    with pytest.raises(L.LobbyMapError):  # no files at all: the built-in placeholders
        run(FIX / "lobby_happy", tmp_path, maps_dir=tmp_path / "none", armed=True)


def test_armed_refused_with_one_placeholder_or_unapproved_map(tmp_path):
    full = fill_maps(tmp_path / "full")
    assert L.load_maps(full).ready
    one = fill_maps(tmp_path / "one")
    p = L.map_path(one, L.LOBBY_POWER_SELECT)
    d = json.loads(p.read_text(encoding="utf-8"))
    d[L.LOBBY_POWER_SELECT]["power[BloonPower_Boost]"].update(w=0, h=0)
    p.write_text(json.dumps(d), encoding="utf-8")
    lm = L.load_maps(one)
    assert list(lm.placeholders) == [L.LOBBY_POWER_SELECT] and "empty rectangles" in lm.placeholders[L.LOBBY_POWER_SELECT]
    with pytest.raises(L.LobbyMapError, match="LOBBY_POWER_SELECT"):
        lm.require_armed()
    with pytest.raises(L.LobbyMapError, match="not approved"):
        L.load_maps(fill_maps(tmp_path / "unapproved", approved=False)).require_armed()
    # filled and approved: the armed machine is built and plays the planted match (still the fake backend)
    out, _m, _ = run(FIX / "lobby_happy", tmp_path / "armed", maps_dir=full, armed=True)
    assert out.result == "win" and all(c["x"] > 0 for c in out.clicks)


def test_maps_reject_mixed_frame_sizes_and_foreign_states(tmp_path):
    d = fill_maps(tmp_path / "mixed")
    p = L.map_path(d, L.DISCONNECT)
    m = json.loads(p.read_text(encoding="utf-8"))
    m[L.DISCONNECT]["ok"]["frame_size"] = [1000, 700]
    p.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(L.LobbyMapError, match="frame sizes"):
        L.load_maps(d)
    m[L.DISCONNECT]["ok"]["frame_size"] = [1920, 1280]
    m["END_WIN"] = {"continue": {"x": 1, "y": 1, "w": 5, "h": 5}}
    p.write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(L.LobbyMapError, match="one screen per file"):
        L.load_maps(d)


# ---------------------------------------------------------------------------------------------------------------
# tables
# ---------------------------------------------------------------------------------------------------------------
def test_tables():
    # nothing is clickable after the handoff but the connection-lost dialog's ok
    after = {L.IN_MATCH, L.OPPONENT_WAIT, L.RECONNECTING, L.END_WIN, L.END_LOSS, L.LOADING, L.LOBBY_WAIT}
    assert not [k for k in L.TRANSITIONS if k[0] in after]
    assert [k for k in L.TRANSITIONS if k[0] == L.DISCONNECT] == [(L.DISCONNECT, "ok")]
    # every allowlisted button has a click-map button, every click-map button an allowlist row
    for sc in L.MAP_SCREENS:
        for b in sc.buttons:
            assert N._table_key(sc.state, b) in L.TRANSITIONS, (sc.state, b)
    assert {s for s, _b in L.TRANSITIONS} <= {s.state for s in L.MAP_SCREENS}
    assert {s.state for s in L.SCREENS} | {L.MAIN_MENU, L.LOADING} == set(L.STATES)
    assert len({s.screenshot for s in L.SCREENS}) == len(L.SCREENS)
    # the Battles TV navigator keeps its own tables
    assert N.Navigator.transitions is N.TRANSITIONS and N.Navigator.states is N.STATES
    assert L.LobbyNavigator.transitions is L.TRANSITIONS


def test_every_playable_tower_of_the_committed_table_has_a_button():
    t = Lo.load_table()
    towers = {x for e in t["maps"].values() for lst in ("any", "left", "right") for r in e.get(lst) or ()
              if r.get("playable") for x in r["towers"]}
    assert towers <= set(L.TOWERS), sorted(towers - set(L.TOWERS))


# ---------------------------------------------------------------------------------------------------------------
# the dry-run CLI
# ---------------------------------------------------------------------------------------------------------------
def test_dry_run_cli_prints_every_click(tmp_path, capsys):
    rc = L._main(["--dry-run", "--screens", str(FIX / "lobby_happy"), "--maps", str(tmp_path / "maps"),
                  "--session", str(tmp_path / "s"), "--table", str(FIX / "lobby_table.json")])
    text = capsys.readouterr().out
    assert rc == 0
    lines = [x for x in text.splitlines() if "would click" in x]
    assert len(lines) == 8 and all("PLACEHOLDER" in x for x in lines)
    assert "would click LOBBY_LOADOUT.skip_map" in lines[0] and "LOBBY_LOADOUT.ready" in lines[-1]
    assert "[hook] the live runner would take over" in text and '"result": "win"' in text
    assert (tmp_path / "s" / "lobby.jsonl").is_file()


def test_status_cli(tmp_path, capsys):
    assert L._main(["--status", "--maps", str(tmp_path / "m")]) == 0
    out = capsys.readouterr().out
    assert out.count("PLACEHOLDER") == len(L.MAP_SCREENS) and "lobby_tower_select.png" in out
