"""The live player's line follows our loadout from memory (branch ``live-loadout-line``).

E10 match 1 (game_data/live_sessions/e10_match1/): ``make_search_player`` built the player from
``Decider.from_preset`` without the harness's ``loadout=map``, so the Planner never got towers and the bot played
the meta strategy line (candidates ``line:3:upgrade:wiz1`` / ``line:4:upgrade:chip1``, neither tower in hand). Now
``LivePlayer.follow_loadout`` (``decision.loadouts.follow``) sets the line planner's towers to the match's loadout
before the reset that attaches the line, and the pick is logged (stdout, the decision log, the loop summary).

* the table's live loadout on patch (no per-map row; [live-no-manual-aim] the pooled rows with a Dartling / Mortar
  skipped): the pooled pro line ``plans/pro/_pool/BananaFarm+Bloonchipper+MonkeyAce.json``; the first act on a
  round-1 position with the cash for it places its first step's BananaFarm;
* [live-no-manual-aim] a loadout holding a manual-aim tower (the lobby's picks landed on a Dartling, or the lottery
  rolled one): one ``manual-aim tower ... not placed (owner rule)`` line, the nearest line whose build never places
  it, retargeted without it; the player never emits PlaceTower(DartlingGun);
* match 1's real (random) loadout, Bomb / Spike Factory / Ace + the lottery Sniper: no pro file for the three picks;
  [live-loadout-line-2] the pro line whose build places the most of its towers (``nearest_pro_line``; the meta
  line retargeted to it had an empty build and the bot never placed: tests/live/test_fork_config.py's training feed,
  Dart / Tack / Bomb / Ice on park), retargeted to the loadout; no pro line placing any of its towers: the player's
  own strategy line exactly as before the branch;
* the table's picks plus a lottery fourth tower: still the pooled pro line (the key is the first three towers);
* a loadout known only from the first observation (``info.my_towers`` empty): followed before the first act;
* the meta loadout (the player's own strategy's): nothing changes, no extra decision-log record (the loop and the
  harness logs stay equal, tests/live/test_decider.py);
* the screen probe runs once, right after the match's first PlaceTower, and lands in the loop summary.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from bloonsim.match.config import Loadout, MatchConfig

#: the live default (``live.run.default_live_loadout``: the pooled row without a manual-aim tower)
TABLE = ("BananaFarm", "Bloonchipper", "MonkeyAce")
MATCH1 = ("BombTower", "SpikeFactory", "MonkeyAce", "SniperMonkey")
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
POOL_KEY = "BananaFarm+Bloonchipper+MonkeyAce"
#: the harness's pooled row (before the owner rule, the live default too): a Dartling the bot would hand-aim
DARTLING = ("BananaFarm", "DartlingGun", "GlueGunner")
DARTLING_KEY = "BananaFarm+DartlingGun+GlueGunner"
NOT_PLACED = "manual-aim tower DartlingGun in loadout: not placed (owner rule)"
#: the thinks off: the line's step is the spend decision's first candidate, no fork is run
QUIET = dict(think_mode="inline", kill_finder=False, attack=False, defence=False, counter_rush=False)


def _match(gd, towers, *, cash=1500.0, map_name="patch"):
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(tuple(towers)), Loadout(META)), seed=1,
                      lottery_tower=len(towers) > 3)  # match 1: three picks + the lobby's random roll
    sc = Scenario(config=cfg, round=1, time_into_round=1.0,
                  players=(PlayerSpec(cash=cash, income=250.0, lives=150),
                           PlayerSpec(cash=650.0, income=250.0, lives=150)))
    return Match.from_state(build_state(sc, gd), gd)


def _player(gd, info, **kw):
    from bloonsim.decision.declog import MemorySink
    from bloonsim.live.loop import make_search_player

    sink = MemorySink()
    said: list[str] = []
    lp = make_search_player(gd, 0, info, workers=0, overrides=dict(QUIET), log_sink=sink, match_id="t",
                            think_mode="inline", echo=said.append, **kw)
    return lp, sink, said


def _req(m, gd, seq=1):
    from bloonsim.live.loop import DecisionRequest
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.observation import build_observation

    tick = int(m.state.tick)
    obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, tick - 1))
    return DecisionRequest(seq=seq, kind="periodic", obs=obs, fork=m.state, since=max(0, tick - 1), deadline=None,
                           t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)


def _close(lp):
    if lp.forks is not None:
        lp.forks.close()


@pytest.mark.needs_game_data
def test_table_loadout_plays_the_pooled_pro_line_on_patch(gd):
    from bloonsim.decision.lines import PLANS_DIR, load_line
    from bloonsim.match.match import match_info

    m = _match(gd, TABLE)
    info = match_info(m.state, gd, 0)
    assert info.my_towers == TABLE
    lp, sink, said = _player(gd, info)
    try:
        pool = PLANS_DIR / "pro" / "_pool" / f"{POOL_KEY}.json"
        assert not (PLANS_DIR / "pro" / "patch" / f"{POOL_KEY}.json").exists()  # patch has no row: the pool's
        sp = lp.player
        assert sp.line_planner.towers == TABLE and sp.line_planner.source == f"pro:_pool/{POOL_KEY}"
        assert list(sp.line.build) == list(load_line(pool).build)
        assert tuple(sp.cfg.towers) == TABLE
        pick = lp.line_pick
        assert pick["followed"] and pick["file"] == str(pool) and pick["source"] == f"pro:_pool/{POOL_KEY}"
        assert pick["steps"][0] == "0:place:BananaFarm" and pick["loadout"] == list(TABLE)
        assert len(said) == 1 and POOL_KEY in said[0] and "0:place:BananaFarm" in said[0]
        # the decision log: the header, then the line record
        assert [r["type"] for r in sink.records[:2]] == ["header", "line"]
        assert sink.records[1]["source"] == f"pro:_pool/{POOL_KEY}"
        # the first act: the line's first step (place BananaFarm), not the meta line's wiz / chip steps
        acts, _info = lp.decide(_req(m, gd))
        recs = [r for r in sink.records if r["type"] == "decision"]
        assert recs, "the first act bought: a decision record"
        keys = [c["key"] for c in recs[0]["candidates"]]
        line_keys = [k for k in keys if k.startswith("line:")]
        assert line_keys and line_keys[0] == "line:0:place:BananaFarm", keys
        assert not any("wiz" in k or "MonkeyApprentice" in k for k in keys), keys  # the meta line's own tower
        placed = [a for a in acts if type(a).__name__ == "PlaceTower"]
        assert placed and placed[0].tower == "BananaFarm", acts
    finally:
        _close(lp)


@pytest.mark.needs_game_data
def test_match1_loadout_without_a_pro_file_plays_the_nearest_pro_line(gd):
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.decision.loadouts import loadout_key
    from bloonsim.live.loop import nearest_pro_line
    from bloonsim.match.match import match_info

    picks = MATCH1[:3]  # the lottery roll (Sniper, appended last) is not part of the line's key
    key = loadout_key(picks)
    assert not (PLANS_DIR / "pro" / "_pool" / f"{key}.json").exists()
    assert not (PLANS_DIR / "pro" / "patch" / f"{key}.json").exists()
    near = nearest_pro_line("patch", MATCH1)
    assert near is not None and near["where"] == "_pool" and near["shared"] >= 1
    m = _match(gd, MATCH1)
    info = match_info(m.state, gd, 0)
    assert info.my_towers == MATCH1
    lp, sink, said = _player(gd, info)
    try:
        sp = lp.player
        assert lp.loadout == MATCH1 and sp.line_planner.towers == MATCH1
        assert sp.line_planner.source == f"line:nearest:_pool/{near['key']}+loadout:{loadout_key(MATCH1)}", \
            sp.line_planner.source
        assert tuple(sp.line.towers) == MATCH1 and tuple(sp.cfg.towers) == MATCH1
        placed = {s.tower for s in sp.line.build if s.kind == "place"}
        assert placed and placed <= set(MATCH1), placed  # not empty: the bot builds something it has
        assert lp.line_pick["file"] == str(near["path"]) and lp.line_pick["loadout"] == list(MATCH1)
        assert [r["type"] for r in sink.records[:2]] == ["header", "line"] and len(said) == 1
        acts, _info = lp.decide(_req(m, gd))  # no crash; nothing outside the loadout
        assert all(getattr(a, "tower", MATCH1[0]) in MATCH1 for a in acts if type(a).__name__ == "PlaceTower")
        for r in sink.records:
            if r["type"] == "decision":
                assert not any("wiz" in c["key"] or "chip" in c["key"] for c in r["candidates"])
    finally:
        _close(lp)


TRAINING_LOADOUT = ("DartMonkey", "TackTower", "BombTower", "IceTower")  # test_fork_config's Training trace


@pytest.mark.needs_game_data
def test_training_loadout_plays_the_nearest_line_and_places(gd):
    """The Training trace's loadout on park: no pro file of Dart / Tack / Bomb; the retargeted meta line had no
    step left (the first branch); now the nearest pro line places its Dart Monkey."""
    from bloonsim.live.loop import nearest_pro_line
    from bloonsim.match.match import match_info

    near = nearest_pro_line("park", TRAINING_LOADOUT)
    assert near["key"] == "BananaFarm+DartMonkey+SuperMonkey" and near["where"] == "_pool", near
    m = _match(gd, TRAINING_LOADOUT, map_name="park")
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        assert lp.line_pick["steps"][0] == "0:place:DartMonkey", lp.line_pick
        acts, _info = lp.decide(_req(m, gd))
        placed = [a for a in acts if type(a).__name__ == "PlaceTower"]
        assert placed and placed[0].tower == "DartMonkey", acts
    finally:
        _close(lp)


@pytest.mark.needs_game_data
def test_no_pro_line_plays_no_line_never_meta(gd, monkeypatch):
    """[live-no-meta] No pro line shares a tower: no line prior (no build step), one log line, never the meta
    strategy's build."""
    from bloonsim.live import loop as LOOP
    from bloonsim.match.match import match_info

    monkeypatch.setattr(LOOP, "nearest_pro_line", lambda *a, **k: None)
    m = _match(gd, TRAINING_LOADOUT, map_name="park")
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        sp = lp.player
        assert said[0] == f"no pro line for {'+'.join(TRAINING_LOADOUT)} on park: no line prior", said
        assert sp.line.name == "no_line" and sp.line.build == () and not sp.cfg.build
        assert tuple(sp.cfg.towers) == TRAINING_LOADOUT
        assert lp.line_pick["followed"] and lp.line_pick["source"] == "line:none" and lp.line_pick["file"] is None
        assert "meta" not in lp.line_pick["source"]
    finally:
        _close(lp)


def META_STRATEGY_TOWERS(sp):
    """The player's own base towers (``decision/bot_base.json``: the meta script's loadout, no build), as a player
    built without any loadout has them; [B1] the base is never a strategy."""
    from bloonsim.decision.lines import BOT_BASE, bot_config

    assert sp.scfg.base == BOT_BASE
    return tuple(bot_config().towers)


@pytest.mark.needs_game_data
def test_table_picks_plus_the_lottery_roll_still_play_the_pool_line(gd):
    """An arena loadout: the three picks plus the lobby's random fourth tower, appended last."""
    from bloonsim.match.match import match_info

    m = _match(gd, TABLE + ("SniperMonkey",))
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        assert lp.player.line_planner.source == f"pro:_pool/{POOL_KEY}" and lp.player.line_planner.towers == TABLE
        acts, _info = lp.decide(_req(m, gd))
        placed = [a for a in acts if type(a).__name__ == "PlaceTower"]
        assert placed and placed[0].tower == "BananaFarm", acts
    finally:
        _close(lp)


def _no_dartling(lp, sink, acts):
    sp = lp.player
    assert not [s for s in sp.line.build if s.kind == "place" and s.tower == "DartlingGun"], sp.line.build
    assert "DartlingGun" not in tuple(sp.cfg.towers) and "DartlingGun" not in tuple(sp.line.towers)
    assert not [a for a in acts if type(a).__name__ == "PlaceTower" and a.tower == "DartlingGun"], acts
    for r in sink.records:
        if r["type"] == "decision":
            assert not any("DartlingGun" in c["key"] for c in r["candidates"]), r["candidates"]


@pytest.mark.needs_game_data
def test_dartling_pick_is_never_placed(gd):
    """[live-no-manual-aim] The lobby's picks hold a Dartling (the harness's pooled row): no line of the picks (its
    pro file places the Dartling second); the nearest line whose build never places one, retargeted to Banana /
    Glue; one log line; the first act places no Dartling and no candidate names one."""
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.live.loop import nearest_pro_line
    from bloonsim.match.match import match_info

    assert (PLANS_DIR / "pro" / "_pool" / f"{DARTLING_KEY}.json").is_file()  # the line the bot would have played
    near = nearest_pro_line("patch", ("BananaFarm", "GlueGunner"), avoid=("DartlingGun",))
    assert near is not None and not near["places_avoided"] and "DartlingGun" not in near["key"], near
    m = _match(gd, DARTLING)
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        sp = lp.player
        assert lp.loadout == DARTLING  # the loadout in hand stays the whole loadout
        assert sp.line_planner.towers == ("BananaFarm", "GlueGunner")
        assert sp.line_planner.source.startswith(f"line:nearest:_pool/{near['key']}"), sp.line_planner.source
        assert said[0] == NOT_PLACED and len(said) == 2  # the rule's line, then the line pick
        assert lp.line_pick["file"] == str(near["path"])
        acts, _info = lp.decide(_req(m, gd))
        _no_dartling(lp, sink, acts)
        assert [a for a in acts if type(a).__name__ == "PlaceTower"], acts  # the bot still builds
    finally:
        _close(lp)


@pytest.mark.needs_game_data
def test_lottery_dartling_is_never_placed(gd):
    """[live-no-manual-aim] The live picks plus a lottery Dartling (appended last): the picks' own pool line, the
    rule's log line, no Dartling step or act."""
    from bloonsim.match.match import match_info

    m = _match(gd, TABLE + ("DartlingGun",))
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        assert lp.player.line_planner.source == f"pro:_pool/{POOL_KEY}" and lp.player.line_planner.towers == TABLE
        assert said[0] == NOT_PLACED
        acts, _info = lp.decide(_req(m, gd))
        _no_dartling(lp, sink, acts)
        placed = [a for a in acts if type(a).__name__ == "PlaceTower"]
        assert placed and placed[0].tower == "BananaFarm", acts
    finally:
        _close(lp)


@pytest.mark.needs_game_data
def test_loadout_known_only_from_the_first_observation(gd):
    from dataclasses import replace

    from bloonsim.match.match import match_info

    m = _match(gd, TABLE)
    info = replace(match_info(m.state, gd, 0), my_towers=())
    lp, sink, said = _player(gd, info)
    try:
        assert lp.loadout is None and lp.player.line_planner is None  # not known yet: the strategy's own line
        lp.decide(_req(m, gd))
        assert lp.loadout == TABLE and lp.player.line_planner.source == f"pro:_pool/{POOL_KEY}"
        assert tuple(lp.player.cfg.towers) == TABLE and len(said) == 2
        # once acted, a later observation never re-attaches
        n = len(said)
        lp.follow_loadout(())
        lp.decide(_req(m, gd, seq=2))
        assert len(said) == n
    finally:
        _close(lp)


MATCH21 =("BananaFarm", "Bloonchipper", "MonkeyApprentice", "CobraMonkey")  # E10 match 21, the lottery Cobra last
MATCH21_KEY = "BananaFarm+Bloonchipper+MonkeyApprentice"


@pytest.mark.needs_game_data
@pytest.mark.parametrize("towers", [MATCH21, MATCH21[:3], ("MonkeyApprentice", "BananaFarm", "Bloonchipper")])
def test_meta_loadout_plays_its_pro_line_not_the_meta_build(gd, towers):
    """[live-no-meta] E10 match 21 (supermonkey, Banana / Chipper / Apprentice = the meta strategy's own towers):
    the 'strategy brings the loadout: left alone' rule played the hand-built meta build step for step. Now the
    supermonkey pro file, whatever the picks' order or the lottery fourth tower."""
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.match.match import match_info

    m = _match(gd, towers, map_name="supermonkey")
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        assert lp.player.line_planner.source == f"pro:supermonkey/{MATCH21_KEY}"
        assert lp.line_pick["followed"] and lp.line_pick["file"] == \
            str(PLANS_DIR / "pro" / "supermonkey" / f"{MATCH21_KEY}.json")
        assert "spot_margin" not in sink.records[0]  # [live-log-gaps] margin 0: the header as before
    finally:
        _close(lp)


@pytest.mark.needs_game_data
def test_meta_loadout_on_a_map_without_its_file_plays_the_pool_line(gd):
    """[live-no-meta] park has no file of the meta key: the pool file, never the meta build."""
    from bloonsim.match.match import match_info

    m = _match(gd, META, map_name="park")
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        assert lp.player.line_planner.source == f"pro:_pool/{MATCH21_KEY}"
    finally:
        _close(lp)


def test_live_margin_lands_in_the_header_and_the_loop_summary(gd):
    """[live-log-gaps] ``make_search_player(spot_margin=SPOT_MARGIN_PX)`` (the live run's): the decision log's header
    carries the margin (written at the reset, after the margin is set) and the loop summary reports it."""
    from bloonsim.live.loop import LiveLoop
    from bloonsim.match.match import match_info
    from bloonsim.players.scripted import SPOT_MARGIN_PX

    m = _match(gd, META, map_name="park")
    lp, sink, _said = _player(gd, match_info(m.state, gd, 0), spot_margin=SPOT_MARGIN_PX)
    try:
        heads = [r for r in sink.records if r["type"] == "header"]
        assert heads and all(h["spot_margin"] == SPOT_MARGIN_PX for h in heads)
        loop = LiveLoop(SimpleNamespace(clock=lambda: 0.0, speed=1.0), lp, _Actuator(), lambda: 0.0, realtime=False,
                        think_mode="inline", warm_up=False)
        assert loop.summary()["spot_margin"] == SPOT_MARGIN_PX
    finally:
        _close(lp)


# ------------------------------------------------------------------------------------------------------------------
# fakes only
# ------------------------------------------------------------------------------------------------------------------

class _FakePlayer:
    """No line (a probe / scripted player): follow_loadout must not raise."""

    def __init__(self):
        self.resets = 0

    def reset(self, info):
        self.resets += 1

    def act(self, obs):
        return []


def test_follow_loadout_on_a_player_without_a_line():
    from bloonsim.live.loop import LivePlayer

    lp = LivePlayer(_FakePlayer(), 0)
    assert lp.follow_loadout(TABLE) is False and lp.loadout == TABLE
    assert lp.follow_loadout(()) is False and lp.loadout == TABLE
    lp.reset(SimpleNamespace(map_name="patch", my_towers=TABLE))
    assert lp.line_pick["source"] == "strategy:?" and lp.line_pick["file"] is None
    # a loadout without a pro file of its own: the nearest line cannot be installed either
    assert lp.follow_loadout(("DartMonkey", "TackTower", "BombTower"), "park") is False


def _plant(root, where, key, towers):
    from bloonsim.decision.lines import save_line, strategy_line
    from bloonsim.decision.loadouts import retarget_line

    line = retarget_line(strategy_line("meta", rushes=False), tuple(towers))
    save_line(line.with_(name=f"{where}_{key}"), root / where / f"{key}.json")


def test_nearest_pro_line_counts_placed_towers_then_games_then_pool(tmp_path):
    from bloonsim.live.loop import nearest_pro_line

    # meta places Bloonchipper, BananaFarm, MonkeyApprentice: a retarget keeps the ones in its towers
    _plant(tmp_path, "_pool", "BananaFarm+Bloonchipper+NinjaMonkey", ("BananaFarm", "Bloonchipper", "NinjaMonkey"))
    _plant(tmp_path, "_pool", "BananaFarm+GlueGunner+NinjaMonkey", ("BananaFarm", "GlueGunner", "NinjaMonkey"))
    _plant(tmp_path, "park", "BananaFarm+Bloonchipper+TackTower", ("BananaFarm", "Bloonchipper", "TackTower"))
    # its key holds SniperMonkey but its build never places one (as a six-purchase opening may)
    _plant(tmp_path, "_pool", "GlueGunner+NinjaMonkey+SniperMonkey", ("GlueGunner", "NinjaMonkey", "SniperMonkey"))
    lo = ("Bloonchipper", "BananaFarm", "SniperMonkey")

    def table(pool_n, map_n):
        return {"maps": {"*": {"any": [{"key": "BananaFarm+Bloonchipper+NinjaMonkey", "n": pool_n}]},
                         "park": {"any": [{"key": "BananaFarm+Bloonchipper+TackTower", "n": map_n}]}}}

    near = nearest_pro_line("park", lo, pro_dir=str(tmp_path), table=table(3, 5))
    assert (near["where"], near["key"], near["shared"], near["n"]) == ("park", "BananaFarm+Bloonchipper+TackTower",
                                                                       2, 5)
    near = nearest_pro_line("park", lo, pro_dir=str(tmp_path), table=table(5, 5))  # equal games: the pool row
    assert (near["where"], near["key"]) == ("_pool", "BananaFarm+Bloonchipper+NinjaMonkey")
    near = nearest_pro_line("the_rift", lo, pro_dir=str(tmp_path), table={})  # no map dir: the pool only
    assert near["where"] == "_pool" and near["shared"] == 2
    # the key shares SniperMonkey, the build places none of the loadout: no line
    assert nearest_pro_line("park", ("SniperMonkey", "IceTower"), pro_dir=str(tmp_path), table={}) is None
    assert nearest_pro_line("park", ("SuperMonkey",), pro_dir=str(tmp_path), table={}) is None


def test_nearest_pro_line_avoid_prefers_a_line_that_never_places_the_tower(tmp_path):
    """[live-no-manual-aim] The committed pooled Dartling line (places Banana, Dartling) has the most games; with
    ``avoid`` the Dartling does not count as shared and a line that never places it comes first."""
    from bloonsim.decision.lines import PLANS_DIR, load_line, save_line
    from bloonsim.live.loop import nearest_pro_line

    dl = load_line(PLANS_DIR / "pro" / "_pool" / f"{DARTLING_KEY}.json")
    assert {"BananaFarm", "DartlingGun"} <= {s.tower for s in dl.build if s.kind == "place"}
    save_line(dl, tmp_path / "_pool" / f"{DARTLING_KEY}.json")
    _plant(tmp_path, "_pool", "BananaFarm+Bloonchipper+NinjaMonkey", ("BananaFarm", "Bloonchipper", "NinjaMonkey"))
    table = {"maps": {"*": {"any": [{"key": DARTLING_KEY, "n": 45}]}}}
    near = nearest_pro_line("patch", DARTLING, pro_dir=str(tmp_path), table=table)
    assert (near["key"], near["shared"], near["places_avoided"]) == (DARTLING_KEY, 2, False)
    near = nearest_pro_line("patch", DARTLING, pro_dir=str(tmp_path), table=table, avoid=("DartlingGun",))
    assert (near["key"], near["shared"], near["places_avoided"]) == ("BananaFarm+Bloonchipper+NinjaMonkey", 1, False)
    # only lines that place it: still the nearest one, flagged
    (tmp_path / "_pool" / "BananaFarm+Bloonchipper+NinjaMonkey.json").unlink()
    near = nearest_pro_line("patch", DARTLING, pro_dir=str(tmp_path), table=table, avoid=("DartlingGun",))
    assert (near["key"], near["shared"], near["places_avoided"]) == (DARTLING_KEY, 1, True)


def test_new_tower_types_skip_a_manual_aim_tower_the_line_left_out():
    """[live-no-manual-aim-2] ``SearchPlayer._new_tower_types`` (the fix candidates' "new:<tower>" step and
    ``warm_up``): ``info.my_towers`` without a manual-aim tower that ``cfg.towers`` leave out; a harness player
    (``cfg.towers`` = its picks, Dartling included) keeps every tower; other lottery towers are kept."""
    from bloonsim.decision.player import SearchPlayer

    def types(my, line):
        return SearchPlayer._new_tower_types(SimpleNamespace(info=SimpleNamespace(my_towers=my),
                                                             cfg=SimpleNamespace(towers=line)))

    assert types(DARTLING, DARTLING) == DARTLING  # harness: unchanged
    assert types(DARTLING, ("BananaFarm", "GlueGunner")) == ("BananaFarm", "GlueGunner")  # live follow_loadout
    assert types(TABLE + ("DartlingGun",), TABLE) == TABLE  # a lottery Dartling
    assert types(TABLE + ("SniperMonkey",), TABLE) == TABLE + ("SniperMonkey",)  # another lottery tower: kept
    assert types(("MortarTower", "TackTower", "BananaFarm"), ("TackTower", "BananaFarm")) == ("TackTower", "BananaFarm")
    assert SearchPlayer._new_tower_types(SimpleNamespace(info=None, cfg=None)) == ()


@pytest.mark.needs_game_data
def test_live_dartling_player_fix_layer_never_offers_a_dartling(gd):
    """[live-no-manual-aim-2] The live player of a Dartling loadout: the fix layer's new-tower types and its
    defence candidates (the board's first position, defence on) name no Dartling."""
    from bloonsim.match.match import match_info

    m = _match(gd, DARTLING)
    lp, sink, said = _player(gd, match_info(m.state, gd, 0))
    try:
        sp = lp.player
        assert "DartlingGun" in sp.info.my_towers and "DartlingGun" not in sp._new_tower_types()
        acts, _info = lp.decide(_req(m, gd))
        _no_dartling(lp, sink, acts)
        req = _req(m, gd, seq=2)
        assert sp.planner is not None and sp.knowledge is not None  # step 3 (new towers) runs

        def dartling(cands):
            return [c for c in cands if any(getattr(a, "tower", "") == "DartlingGun" for a in c.actions)
                    or "Dartling" in str(c.label)]

        assert not dartling(sp._defence_candidates(req.obs, m.state))
        sp._new_tower_types = lambda: tuple(sp.info.my_towers)  # the gate off (before this branch): it is offered
        assert dartling(sp._defence_candidates(req.obs, m.state))
    finally:
        _close(lp)


def test_follow_loadout_without_a_map_drops_the_manual_aim_pick():
    """[live-no-manual-aim] No map known yet: ``loadouts.follow`` with the picks minus the Dartling."""
    from bloonsim.live.loop import LivePlayer

    said: list[str] = []
    pl = SimpleNamespace(line_planner=None, cfg=SimpleNamespace(towers=META), set_line=lambda line: None,
                         scfg=SimpleNamespace(base="none"), reset=lambda info: None)
    lp = LivePlayer(pl, 0)
    lp.echo = said.append
    assert lp.follow_loadout(DARTLING) is True and lp.loadout == DARTLING
    assert pl.line_planner.towers == ("BananaFarm", "GlueGunner") and said == [NOT_PLACED]
    # a strategy that brings the Dartling picks itself is not left alone
    pl2 = SimpleNamespace(line_planner=None, cfg=SimpleNamespace(towers=DARTLING), set_line=lambda line: None,
                          scfg=SimpleNamespace(base="none"), reset=lambda info: None)
    lp2 = LivePlayer(pl2, 0)
    assert lp2.follow_loadout(DARTLING) is True and pl2.line_planner.towers == ("BananaFarm", "GlueGunner")


def test_line_file_names_the_source_file(tmp_path):
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.live.loop import _line_file

    assert _line_file(None, f"pro:_pool/{POOL_KEY}", "patch") == str(PLANS_DIR / "pro" / "_pool" / f"{POOL_KEY}.json")
    pl = SimpleNamespace(pro_dir=str(tmp_path), plans_dir=str(tmp_path))
    assert _line_file(pl, f"pro:patch/{POOL_KEY}", "patch") == str(tmp_path / "patch" / f"{POOL_KEY}.json")
    assert _line_file(pl, "plan:park", "park") == str(tmp_path / "park.json")
    assert _line_file(pl, "none", "park") is None  # [B1] no line prior: no file (never a strategy's line)
    assert _line_file(pl, "line:proline", "park") is None
    assert _line_file(pl, f"line:nearest:_pool/{POOL_KEY}+loadout:A+B", "park") == \
        str(tmp_path / "_pool" / f"{POOL_KEY}.json")


class _Actuator:
    def __init__(self):
        self.sent = []

    def submit(self, action, *, decision, tick, early):
        self.sent.append(action)

    def observe(self, st):
        return []

    def close(self):
        pass


def test_screen_probe_runs_once_at_the_first_place_tower():
    from bloonsim.live.loop import DecisionRequest, LiveLoop
    from bloonsim.match.actions import PlaceTower, SendBloons

    calls = []

    def probe():
        calls.append(1)
        return {"state": "IN_MATCH", "classes": ["CGameScreen", "CRuleSetPopup"], "why": "",
                "popups": ["CRuleSetPopup"]}

    player = SimpleNamespace(decide=lambda req: ([], {}))
    feed = SimpleNamespace(clock=lambda: 0.0, speed=1.0)
    loop = LiveLoop(feed, player, _Actuator(), lambda: 0.0, realtime=False, think_mode="inline",
                    screen_probe=probe, warm_up=False)
    req = DecisionRequest(seq=3, kind="periodic", obs=SimpleNamespace(tick=1922), fork=None, since=1916,
                          deadline=None, t_frame_source=0.0, t_frame_built=0.0, t_dispatch=0.0, dispatch_ms=0.0)
    from bloonsim.decision.plan import invariants as inv

    def stamped(*acts):  # the planner's (the loop's enactor guard)
        inv.stamp(acts, inv.make_token(3, "scripted", acts))
        return list(acts)

    loop._issue(stamped(SendBloons("RedGroup1")), req, False)
    assert not calls and loop.screen_at_first_place is None
    loop._issue(stamped(PlaceTower("BombTower", 126.0, 210.0), PlaceTower("BombTower", 126.0, 210.0)), req, False)
    loop._issue(stamped(PlaceTower("BombTower", 126.0, 210.0)), req, False)
    assert calls == [1]
    rec = loop.screen_at_first_place
    assert rec["popups"] == ["CRuleSetPopup"] and rec["tick"] == 1922 and rec["decision"] == 3
    assert rec["tower"] == "BombTower"
    assert loop.summary()["screen_at_first_place"] == rec
    # off unless realtime (replays, tests) or asked; a failing read is kept, not raised
    assert LiveLoop(feed, player, _Actuator(), lambda: 0.0, realtime=False, think_mode="inline").screen_probe is None

    def bad():
        raise OSError("gone")

    loop2 = LiveLoop(feed, player, _Actuator(), lambda: 0.0, realtime=False, think_mode="inline", screen_probe=bad)
    loop2._issue(stamped(PlaceTower("BombTower", 1.0, 2.0)), req, False)
    assert loop2.screen_at_first_place["error"] == "OSError: gone"
    assert math.isfinite(float(loop2.screen_at_first_place["tick"]))


def test_screen_once_reads_a_segment_buffer():
    from bloonsim.btv import memscreen as M
    from bloonsim.live.practice import screen_once

    rec = screen_once(name="btdb_nx_t")
    assert rec == {"state": "UNKNOWN", "classes": [], "why": "no screen segment", "popups": []}
    assert screen_once(name="btdb_" + "x" * 60)["state"] == "UNKNOWN"  # any attach error: a record, not a raise
    w = M.ScreenWriter()
    rd = M.ScreenReader(w.buf)
    rec = screen_once(reader=rd)
    assert set(rec) == {"state", "classes", "why", "popups"} and isinstance(rec["classes"], list)


def test_replay_of_a_live_log_builds_the_player_with_the_logged_margin(tmp_path, monkeypatch):
    """[live-log-gaps] ``run_trace(from_log=)`` (``python -m bloonsim.live.loop replay --from-log``): the player of a
    replay of a live session is built with the ``spot_margin`` of the session's decision-log header (a planted log
    with 8), so it scores the spots the live run scored; a log without the key, or no log, builds margin 0 (the
    harness's spots, as before); an explicit ``spot_margin`` wins."""
    import bloonsim.match.match as MM
    from bloonsim.decision.declog import FileSink
    from bloonsim.live import loop as L

    def planted(name, header):
        p = tmp_path / name
        with FileSink(p) as w:
            w.write({"type": "header", "schema": 1, "match": {"side": 0}, **header})
            w.write({"type": "summary"})
        return str(p)

    live_log = planted("live.jsonl.gz", {"spot_margin": 8.0})
    old_log = planted("old.jsonl.gz", {})
    built = []
    cfg = SimpleNamespace(map_name="park", mode="Arena")
    feed = SimpleNamespace(importer=SimpleNamespace(gd=None, ms=None, ctx=SimpleNamespace(config=cfg)),
                           decision_kwargs=lambda: {"react_stamp_ticks": 11})

    def fake_player(gd, slot, info, **kw):
        built.append(kw["spot_margin"])
        return SimpleNamespace(forks=None, player=SimpleNamespace(log=None, scfg=SimpleNamespace(think_mode="deferred"),
                                                                  report=lambda: {"thinks": {}}))

    class FakeLoop:
        def __init__(self, *a, **kw):
            pass

        def run(self, max_ticks=None):
            return {}

    monkeypatch.setattr(L, "replay_feed", lambda *a, **kw: (feed, lambda: 0.0, 0))
    monkeypatch.setattr(L, "make_search_player", fake_player)
    monkeypatch.setattr(L, "LiveLoop", FakeLoop)
    monkeypatch.setattr(L, "fork_overrides", lambda c: {})
    monkeypatch.setattr(MM, "match_info", lambda *a: SimpleNamespace())
    out = L.run_trace("trace.btrace", workers=0, fast=True, from_log=live_log)
    assert built == [8.0] and out["from_log"] == live_log
    for kw, want in (({"from_log": old_log}, 0.0), ({}, 0.0), ({"from_log": live_log, "spot_margin": 3.0}, 3.0)):
        built.clear()
        L.run_trace("trace.btrace", workers=0, fast=True, **kw)
        assert built == [want], kw
    # the CLI flag reaches run_trace
    seen = {}
    monkeypatch.setattr(L, "run_trace", lambda trace, **kw: seen.update(kw) or {})
    assert L.main(["replay", "trace.btrace", "--fast", "--from-log", live_log]) == 0
    assert seen["from_log"] == live_log and seen["spot_margin"] is None
