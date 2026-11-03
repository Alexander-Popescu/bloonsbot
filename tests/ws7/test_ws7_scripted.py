"""ScriptedPlayer decision logic on hand-built Observations.  [WS7]"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

import ws7_helpers as h
from bloonsim.match.actions import (ActivatePower, CollectAt, PlaceTower, RejectReason, SellTower, SendBloons,
                                    SetTargeting, UpgradeTower)
from bloonsim.match.events import Event, EventKind
from bloonsim.match.observation import SendView
from bloonsim.players.base import Player
from bloonsim.players.scripted import (BuildStep, DefencePolicy, EcoPolicy, PowerPolicy, Rush, RushSend,
                                       ScriptConfig, ScriptedPlayer, SpotPlanner, available_strategies,
                                       config_from_dict, load_strategy)

CHIP_FARM_WIZ = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def make(cfg: ScriptConfig, towers=CHIP_FARM_WIZ, player: int = 0) -> ScriptedPlayer:
    p = ScriptedPlayer(cfg, knowledge=h.knowledge())
    p.reset(h.match_info(towers, player))
    return p


def of_type(actions, cls):
    return [a for a in actions if isinstance(a, cls)]


# ---------------------------------------------------------------------------------------------- config

def test_presets_load_and_are_well_formed():
    names = available_strategies()
    assert "easy" in names and "meta" in names
    for name in ("easy", "meta"):
        cfg = load_strategy(name)
        assert cfg.name == name and len(cfg.towers) == 3
        assert isinstance(cfg.build, tuple) and all(isinstance(s, BuildStep) for s in cfg.build)
        placed: dict[str, str] = {}
        for i, s in enumerate(cfg.build):
            assert s.kind in ("place", "upgrade", "sell", "target", "withdraw"), (name, i)
            assert s.min_round <= s.deadline(), (name, i, s)
            if s.kind == "place":
                assert s.tower in cfg.towers and s.ref and s.ref not in placed, (name, i)
                placed[s.ref] = s.tower
            else:
                assert s.ref in placed, f"{name} step {i}: {s.ref} used before it is placed"
        rounds = [r.round for r in cfg.all_rushes()]
        assert rounds == sorted(rounds)
        assert all(isinstance(rs, RushSend) for r in cfg.rushes for rs in r.sends)


def test_meta_follows_base_behavior_milestones():
    cfg = load_strategy("meta")
    assert cfg.towers == CHIP_FARM_WIZ  # 02 loadout rank 1
    assert cfg.eco.start_round <= 2  # eco from the first rounds
    # Farms come late: in the simulator, farms before round ~15 lost win rate against send eco (scratch harness);
    # the late-game economy still uses them.
    farms = [s for s in cfg.build if s.kind == "place" and s.tower == "BananaFarm"]
    assert len(farms) >= 4
    # defence milestones (rushes.md section 3): a 1/1 Wizard by round 2 against grouped sends, camo by 12,
    # the MOAB answer (Chipper 3/x) well before the round-18 MOAB
    tiers: dict[str, list[int]] = {}
    reached: dict[tuple[str, int, int], int] = {}
    for s in cfg.build:
        if s.kind == "place":
            tiers[s.ref] = [0, 0]
        elif s.kind == "upgrade":
            tiers[s.ref][s.path] += 1
            reached.setdefault((s.ref[:4], s.path, tiers[s.ref][s.path]), s.deadline())
    assert reached[("wiz1", 1, 1)] <= 2 and reached[("wiz1", 0, 1)] <= 2
    assert min(v for (r, p, t), v in reached.items() if p == 1 and (r == "chip" or t >= 2)) <= 12
    assert reached[("chip", 0, 3)] <= 16
    assert cfg.defence.enabled
    r13 = [r for r in cfg.rushes if r.round == 13]
    assert r13 and r13[0].bloon_boost and any(s.regrow for s in r13[0].sends)
    # one Tower Boost is still held through the round-13 all-out (spending the others earlier won more harness games)
    assert cfg.tower_boost.keep_one_until_round >= 13
    assert cfg.collect_bananas


def test_easy_is_gentler_than_meta():
    easy, meta = load_strategy("easy"), load_strategy("meta")
    assert easy.think_every_ticks > meta.think_every_ticks
    assert not any(r.bloon_boost for r in easy.rushes)
    assert easy.eco.max_income is not None
    assert sum(1 for s in easy.build if s.tower == "BananaFarm") < sum(1 for s in meta.build if s.tower == "BananaFarm")


def test_config_rejects_unknown_keys_and_converts_lists():
    with pytest.raises(ValueError, match="unknown keys"):
        config_from_dict({"towers": ["DartMonkey"], "bulid": []})
    with pytest.raises(ValueError, match="unknown keys"):
        config_from_dict({"build": [{"kind": "place", "towr": "DartMonkey"}]})
    bad = [
        {"build": [{"kind": "plcae", "tower": "DartMonkey", "ref": "d"}]},
        {"build": [{"kind": "place", "tower": "DartMonkey", "ref": "d", "spot": "best"}]},
        {"build": [{"kind": "upgrade", "ref": "d", "path": 0}]},
        {"build": [{"kind": "place", "tower": "DartMonkey", "ref": "d"}, {"kind": "place", "tower": "DartMonkey",
                                                                          "ref": "d"}]},
        {"build": [{"kind": "place", "tower": "DartMonkey", "ref": "d"}, {"kind": "upgrade", "ref": "d", "path": 2}]},
        {"eco": {"choice": "random"}},
        {"rushes": [{"round": 5, "sell_refs": ["nope"]}]},
    ]
    for d in bad:
        with pytest.raises(ValueError):
            config_from_dict(d)
    cfg = config_from_dict({"towers": ["DartMonkey"], "_comment": "ignored",
                            "build": [{"kind": "place", "tower": "DartMonkey", "ref": "d", "position": [10, 20]}],
                            "rushes": [{"round": 5, "sends": [{"bloonset": "RedGroup1", "count": 2}]}],
                            "rush_schedule": [[7, ["BlueGroup1"]]], "eco": {"prefer": ["RedGroup1"]}})
    assert cfg.towers == ("DartMonkey",) and cfg.build[0].position == (10, 20)
    assert cfg.eco.prefer == ("RedGroup1",)
    assert [(r.round, r.sends) for r in cfg.all_rushes()] == [(5, (RushSend("RedGroup1", count=2),)),
                                                                (7, (RushSend("BlueGroup1"),))]


def test_player_protocol_and_defaults():
    p = ScriptedPlayer()
    assert isinstance(p, Player)
    with pytest.raises(RuntimeError):
        p.act(h.obs())
    assert ScriptedPlayer(load_strategy("meta")).name == "scripted:meta"


def test_scripted_module_never_touches_match_state():
    """Fair-player rule: the scripted AI imports neither MatchState nor the Match (only Observation types)."""
    import bloonsim.players.scripted as mod

    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
        elif isinstance(node, ast.Import):
            imported.extend(a.name for a in node.names)
    forbidden = {"bloonsim.match.state", "bloonsim.match.match", "bloonsim.engine.state", "bloonsim.match.runner",
                 "bloonsim.match.snapshot", "bloonsim.match.scenario"}
    assert not forbidden & set(imported), sorted(forbidden & set(imported))


# ---------------------------------------------------------------------------------------------- spots

def test_spot_planner_prefers_path_coverage_and_respects_mask_and_overlap():
    k = h.knowledge()
    sp = SpotPlanner(k.geometry, grid_step=4.0, margin=0.0)  # the scores alone (margin rule: tests/decision)
    p = sp.choose("Bloonchipper", "coverage", 110.0)
    assert p is not None and h.fake_allows("Bloonchipper", *p)
    assert 14.0 < abs(p[0] - h.PATH_X) <= 30.0  # hugs the path
    assert 108.0 <= p[1] <= 212.0  # full chord of the range circle on the path
    occupied = [(h.FOOTPRINTS["Bloonchipper"], p)]
    q = sp.choose("Bloonchipper", "coverage", 110.0, occupied)
    assert q is not None and q != p and math.hypot(q[0] - p[0], q[1] - p[1]) >= 16.0
    early = sp.choose("DartMonkey", "early", 100.0)
    late = sp.choose("DartMonkey", "late", 100.0)
    assert early[1] < late[1]  # the route runs from y = 0 to y = 320
    farm = sp.choose("BananaFarm", "farm", 0.0)
    assert farm is not None and h.fake_allows("BananaFarm", *farm) and abs(farm[0] - h.PATH_X) >= 40.0
    farm2 = sp.choose("BananaFarm", "farm", 0.0, [(h.FOOTPRINTS["BananaFarm"], farm)], anchor=farm)
    assert farm2 is not None and not h.fake_overlaps(h.FOOTPRINTS["BananaFarm"], farm2, h.FOOTPRINTS["BananaFarm"], farm)
    assert math.hypot(farm2[0] - farm[0], farm2[1] - farm[1]) < 60.0  # clustered for collection


def test_fine_grid_fallback_and_no_spot_skips_step():
    from dataclasses import replace as dc_replace

    k = h.knowledge()
    only = (51.0, 51.0)  # off the 4-px grid (2, 6, ..., 50, 54), on the 2-px grid
    k.geometry = dc_replace(k.geometry, allows=lambda t, x, y: (x, y) == only)
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1"), BuildStep("place", "DartMonkey", "d2",
                                                                                 max_attempts=2)))
    p = ScriptedPlayer(cfg, knowledge=k)
    p.reset(h.match_info(("DartMonkey",)))
    place = p.act(h.obs(tick=0))
    assert place == (PlaceTower("DartMonkey", 51.0, 51.0),)
    d1 = h.tower(1, "DartMonkey", 51.0, 51.0)
    res = [h.accepted(place[0], 1, tower_id=1)]
    assert p.act(h.obs(tick=1, towers=[d1], results=res)) == ()  # the only spot is taken: attempt 1
    assert p.act(h.obs(tick=2, towers=[d1])) == ()  # attempt 2 -> skipped
    assert p._step_skipped[1] and any("no valid spot" in m for m in p.log)


def test_route_point_for_red_hot_spikes_is_on_path_near_exit():
    k = h.knowledge()
    sp = SpotPlanner(k.geometry)
    x, y = sp.route_point(0.85, k.geometry.on_path)
    assert h.fake_on_path(x, y) and abs(y - 0.85 * h.H) < 3.0


# ---------------------------------------------------------------------------------------------- build order

def test_meta_opening_places_chipper_then_waits_for_result():
    p = make(load_strategy("meta"))
    acts = p.act(h.obs(tick=0))
    assert len(acts) == 1 and isinstance(acts[0], PlaceTower) and acts[0].tower == "Bloonchipper"
    assert h.fake_allows("Bloonchipper", acts[0].x, acts[0].y)
    assert p.act(h.obs(tick=6, cash=650)) == ()  # result not back yet: no duplicate placement
    place = acts[0]
    chip = h.tower(1, "Bloonchipper", place.x, place.y)
    acts = p.act(h.obs(tick=12, cash=50, towers=[chip], results=[h.accepted(place, 7, tower_id=1)]))
    assert acts == ()  # next step (Suckier) only from round 2; eco only from round 2
    assert p.stats["accepted"] == 1 and p.stats["rejected"] == 0


#: Build-order mechanics fixture (the pre-tuning meta opening): Chipper on 0, Suckier eligible on 2 and due on 3, a
#: farm eligible on 3; eco from round 2 by throughput with 4 queued sends. Independent of the tuned meta preset.
MECHANICS = ScriptConfig(
    towers=CHIP_FARM_WIZ, queue_limit=4, eco=EcoPolicy(start_round=2),
    build=(BuildStep("place", "Bloonchipper", "chip1", min_round=0, by_round=0),
           BuildStep("upgrade", ref="chip1", path=0, min_round=2, by_round=3),
           BuildStep("place", "BananaFarm", "farm1", spot="farm", min_round=3, by_round=5)))


def _meta_after_chipper(cash_round2: float):
    p = make(MECHANICS)
    place = p.act(h.obs(tick=0))[0]
    chip = h.tower(1, "Bloonchipper", place.x, place.y)
    p.act(h.obs(tick=6, cash=50, towers=[chip], results=[h.accepted(place, 1, tower_id=1)]))
    return p, chip


def test_eco_spends_spare_cash_on_best_throughput_send():
    p, chip = _meta_after_chipper(0)
    acts = p.act(h.obs(tick=360, round_=2, phase="in_round", cash=200, towers=[chip]))
    sends = of_type(acts, SendBloons)
    # Suckier (250) is not urgent before round 3 and not affordable: eco takes the cash. RedGroup1 has the best
    # eco per queue second of the round-2 menu; the queue limit (4) caps the number of sends.
    assert sends == [SendBloons("RedGroup1")] * 4
    assert not of_type(acts, UpgradeTower)
    # the queue is believed full now: nothing more until the sends have spawned
    res = [h.accepted(a, 361) for a in acts]
    assert p.act(h.obs(tick=366, round_=2, phase="in_round", cash=200, towers=[chip], results=res)) == ()
    later = p.act(h.obs(tick=366 + 6 * 60, round_=2, phase="in_round", cash=100, towers=[chip]))
    assert of_type(later, SendBloons)


def test_affordable_step_is_bought_before_eco():
    p, chip = _meta_after_chipper(0)
    acts = p.act(h.obs(tick=360, round_=2, phase="in_round", cash=300, towers=[chip]))
    assert acts[0] == UpgradeTower(1, 0)
    assert of_type(acts, SendBloons) == [SendBloons("RedGroup1")] * 2  # 300 - 250 = 50 left for eco


def test_urgent_step_reserves_cash_and_pauses_eco():
    p, chip = _meta_after_chipper(0)
    acts = p.act(h.obs(tick=720, round_=3, phase="in_round", cash=240, towers=[chip]))
    assert acts == ()  # Suckier is due by round 3: save for it
    acts = p.act(h.obs(tick=726, round_=3, phase="in_round", cash=260, towers=[chip]))
    assert acts == (UpgradeTower(1, 0),)


def test_upgrade_steps_complete_from_the_board_state():
    p, chip = _meta_after_chipper(0)
    up = p.act(h.obs(tick=360, round_=2, phase="in_round", cash=250, towers=[chip]))[0]
    chip10 = h.tower(1, "Bloonchipper", chip.x, chip.y, p1=1)
    acts = p.act(h.obs(tick=366, round_=3, phase="in_round", cash=1100, towers=[chip10],
                       results=[h.accepted(up, 361)]))
    assert of_type(acts, PlaceTower)[0].tower == "BananaFarm"  # step 2 of the build


def _alert_player(enabled: bool, **kw):
    off = PowerPolicy(enabled=False)
    cfg = ScriptConfig(
        towers=CHIP_FARM_WIZ, queue_limit=4, eco=EcoPolicy(start_round=2), tower_boost=off, red_hot_spikes=off,
        defence=DefencePolicy(enabled=enabled, leak_lives=1, leak_window_s=6.0, alert_s=10.0, pull_rounds=4, **kw),
        build=(BuildStep("place", "Bloonchipper", "chip1", min_round=0, by_round=0),
               BuildStep("place", "BananaFarm", "farm1", spot="farm", min_round=3, by_round=5),
               BuildStep("place", "MonkeyApprentice", "wiz1", min_round=5, by_round=6)))
    p = make(cfg)
    place = p.act(h.obs(tick=0))[0]
    chip = h.tower(1, "Bloonchipper", place.x, place.y)
    p.act(h.obs(tick=6, cash=50, towers=[chip], results=[h.accepted(place, 1, tower_id=1)]))
    return p, chip


@pytest.mark.parametrize("enabled", [True, False])
def test_leak_alert_pauses_eco_and_pulls_defence_forward(enabled):
    """A leak (lives drop) alerts: eco pauses and the next non-farm step (the Wizard, due on round 6) is bought now,
    skipping the farm. Without the defence policy the same observations only buy eco."""
    p, chip = _alert_player(enabled)
    assert p.act(h.obs(tick=360, round_=2, phase="in_round", cash=0, lives=150, towers=[chip])) == ()
    acts = p.act(h.obs(tick=366, round_=2, phase="in_round", cash=600, lives=140, towers=[chip]))
    if enabled:
        assert [a.tower for a in of_type(acts, PlaceTower)] == ["MonkeyApprentice"]
        assert not of_type(acts, SendBloons)
        assert p.alerts == 1
        # 10 s later with no further leak the alert is over: eco again
        later = p.act(h.obs(tick=366 + 11 * 60, round_=2, phase="in_round", cash=100, lives=140, towers=[chip]))
        assert of_type(later, SendBloons)
    else:
        assert not of_type(acts, PlaceTower) and of_type(acts, SendBloons)


def test_danger_alert_before_any_leak():
    p, chip = _alert_player(True, danger_fraction=0.5, danger_rbe=20.0)
    deep = [h.bloon(100 + i, "Green", 0.6) for i in range(7)]  # 21 RBE past half the route
    acts = p.act(h.obs(tick=360, round_=2, phase="in_round", cash=600, towers=[chip], bloons=deep))
    assert [a.tower for a in of_type(acts, PlaceTower)] == ["MonkeyApprentice"]
    assert not of_type(acts, SendBloons)


def test_insufficient_cash_rejection_retries_and_invalid_placement_moves():
    cfg = ScriptConfig(towers=("DartMonkey",), build=(BuildStep("place", "DartMonkey", "d1"),),
                       eco=EcoPolicy(enabled=False))
    p = make(cfg, towers=("DartMonkey",))
    first = p.act(h.obs(tick=0))[0]
    acts = p.act(h.obs(tick=1, results=[h.rejected(first, 1, RejectReason.INSUFFICIENT_CASH)]))
    assert acts == (first,)  # same spot again
    acts = p.act(h.obs(tick=2, results=[h.rejected(first, 2, RejectReason.INVALID_PLACEMENT)]))
    assert len(acts) == 1 and (acts[0].x, acts[0].y) != (first.x, first.y)


def _sided(side):
    """[pro-line-spots] one Dart place step at a recorded spot (40, 50) recorded on ``side`` (the player is left)."""
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1", position=(40.0, 50.0), position_side=side),))
    return make(cfg, towers=("DartMonkey",))


def test_sided_position_is_used_on_its_side_only():
    """A place step's recorded spot is used by a player on the recorded side; on the other side the step chooses
    automatically (the SpotPlanner here: no book under a knowledge override), as a step without a position does."""
    (a,) = _sided("left").act(h.obs(tick=0))
    assert (a.x, a.y) == (40.0, 50.0)
    (b,) = _sided("right").act(h.obs(tick=0))
    auto = make(ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                             build=(BuildStep("place", "DartMonkey", "d1"),)), towers=("DartMonkey",))
    assert (b.x, b.y) != (40.0, 50.0) and b == auto.act(h.obs(tick=0))[0]
    (c,) = _sided(None).act(h.obs(tick=0))  # no side: the position applies on every side (today's rule)
    assert (c.x, c.y) == (40.0, 50.0)


def test_refused_sided_position_falls_back_to_the_automatic_choice():
    """The engine refuses the recorded spot (INVALID_PLACEMENT: illegal / overlapping there): the next attempt is the
    automatic choice, not the same point again; one attempt is spent, the step is not skipped."""
    p = _sided("left")
    (first,) = p.act(h.obs(tick=0))
    (again,) = p.act(h.obs(tick=1, results=[h.rejected(first, 1, RejectReason.INVALID_PLACEMENT)]))
    assert (first.x, first.y) == (40.0, 50.0) and (again.x, again.y) != (40.0, 50.0)
    assert p._step_attempts[0] == 1 and not p._step_skipped[0]
    assert p._sided_position(p.cfg.build[0], p._blacklist.get("DartMonkey", [])) is None
    # a step without position_side keeps its rule: the refused point is blacklisted, the planner chooses
    q = _sided(None)
    (f2,) = q.act(h.obs(tick=0))
    (a2,) = q.act(h.obs(tick=1, results=[h.rejected(f2, 1, RejectReason.INVALID_PLACEMENT)]))
    assert (a2.x, a2.y) == (again.x, again.y)


def test_sided_position_keeps_the_book_spot_as_fallback():
    """``maps_ai.book.assign_refs``: a step with an explicit position takes no book spot, a sided one counts as a step
    without a position (its book spot is the fallback on the other side / after a refusal)."""
    from bloonsim.maps_ai.book import assign_refs

    book = {"maps": {"m": {"left": {"DartMonkey": [[1, 2], [3, 4]]}}}}
    build = (BuildStep("place", "DartMonkey", "a", position=(9.0, 9.0)),
             BuildStep("place", "DartMonkey", "b", position=(8.0, 8.0), position_side="right"),
             BuildStep("place", "DartMonkey", "c"))
    assert assign_refs(book, "m", "left", build) == {"b": (1.0, 2.0), "c": (3.0, 4.0)}


def test_step_skipped_after_max_attempts_and_fatal_rejections():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1"), BuildStep("upgrade", ref="d1", path=0),
                              BuildStep("upgrade", ref="d1", path=1)))
    p = make(cfg, towers=("DartMonkey",))
    place = p.act(h.obs(tick=0))[0]
    d1 = h.tower(5, "DartMonkey", place.x, place.y)
    up = p.act(h.obs(tick=1, towers=[d1], results=[h.accepted(place, 1, tower_id=5)]))[0]
    assert up == UpgradeTower(5, 0)
    acts = p.act(h.obs(tick=2, towers=[d1], results=[h.rejected(up, 2, RejectReason.ILLEGAL_CROSSPATH)]))
    assert acts == (UpgradeTower(5, 1),)  # the illegal step is skipped, the next one runs
    assert any("skipped" in m for m in p.log)


def test_tower_identified_by_position_without_result_info_and_gone_tower_skips_upgrades():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1"), BuildStep("upgrade", ref="d1", path=0),
                              BuildStep("place", "DartMonkey", "d2")))
    p = make(cfg, towers=("DartMonkey",))
    place = p.act(h.obs(tick=0))[0]
    d1 = h.tower(9, "DartMonkey", place.x, place.y)
    acts = p.act(h.obs(tick=1, towers=[d1], results=[h.accepted(place, 1)]))  # no tower_id in info
    assert acts == (UpgradeTower(9, 0),)
    acts = p.act(h.obs(tick=2, towers=[], results=[h.rejected(acts[0], 2, RejectReason.NO_SUCH_TOWER)]))
    assert len(acts) == 1 and isinstance(acts[0], PlaceTower)  # d1 is gone: its upgrade is skipped


def test_sell_and_target_steps():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1"), BuildStep("target", ref="d1", mode="Strong"),
                              BuildStep("sell", ref="d1")))
    p = make(cfg, towers=("DartMonkey",))
    place = p.act(h.obs(tick=0))[0]
    d1 = h.tower(3, "DartMonkey", place.x, place.y)
    tgt = p.act(h.obs(tick=1, towers=[d1], results=[h.accepted(place, 1, tower_id=3)]))
    assert tgt == (SetTargeting(3, "Strong"),)
    d1s = h.tower(3, "DartMonkey", place.x, place.y, targeting="Strong")
    sell = p.act(h.obs(tick=2, towers=[d1s], results=[h.accepted(tgt[0], 2)]))
    assert sell == (SellTower(3),)
    assert p.act(h.obs(tick=3, towers=[], results=[h.accepted(sell[0], 3)])) == ()


def test_build_step_waits_for_between_rounds_timing():
    cfg = ScriptConfig(towers=("BananaFarm",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "BananaFarm", "f1", spot="farm", timing="between_rounds"),))
    p = make(cfg, towers=("BananaFarm",))
    assert p.act(h.obs(tick=400, round_=1, phase="in_round", cash=2000)) == ()
    acts = p.act(h.obs(tick=900, round_=1, phase="between", cash=2000))
    assert of_type(acts, PlaceTower)[0].tower == "BananaFarm"


def test_loadout_mismatch_skips_steps():
    cfg = ScriptConfig(towers=("SuperMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "SuperMonkey", "s"), BuildStep("place", "DartMonkey", "d")))
    p = make(cfg, towers=("DartMonkey",))
    acts = p.act(h.obs(tick=0))
    assert of_type(acts, PlaceTower) == [] or of_type(acts, PlaceTower)[0].tower == "DartMonkey"
    acts = acts or p.act(h.obs(tick=1))
    assert of_type(acts, PlaceTower)[0].tower == "DartMonkey"
    assert any("not in loadout" in m or "not in the loadout" in m for m in p.log)


# ---------------------------------------------------------------------------------------------- eco / queue

def _eco_only(**eco) -> ScriptedPlayer:
    return make(ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(**eco)), towers=("DartMonkey",))


def test_eco_list_choice_and_income_cap_and_rounds():
    p = _eco_only(choice="list", prefer=("BlueSpaced1", "RedGroup1"), max_sends_per_decision=1)
    assert of_type(p.act(h.obs(tick=0, round_=2, phase="in_round", cash=100)), SendBloons) == [SendBloons("BlueSpaced1")]
    p = _eco_only(max_income=300.0)
    assert p.act(h.obs(tick=0, round_=2, phase="in_round", cash=500, income=300.0)) == ()
    p = _eco_only(start_round=3)
    assert p.act(h.obs(tick=0, round_=2, phase="in_round", cash=500)) == ()
    p = _eco_only(stop_round=10)
    assert p.act(h.obs(tick=0, round_=10, phase="in_round", cash=500)) == ()


def test_eco_skips_poor_eco_sends_and_prefers_grouped_pinks_late():
    p = _eco_only(max_sends_per_decision=1)
    acts = p.act(h.obs(tick=0, round_=14, phase="in_round", cash=5000))
    assert acts == (SendBloons("PinkGroup1"),)  # best eco per second of queue time (bloon_sends.md table 2)


def test_eco_respects_reserve_and_visible_queue():
    p = make(ScriptConfig(towers=("DartMonkey",), eco_reserve=90.0), towers=("DartMonkey",))
    assert of_type(p.act(h.obs(tick=0, round_=2, phase="in_round", cash=140)), SendBloons) == [SendBloons("RedGroup1")] * 2
    q = tuple(SendView("RedGroup1", False, False, 0) for _ in range(4))
    p = _eco_only()
    assert p.act(h.obs(tick=0, round_=2, phase="in_round", cash=500, incoming=q)) == ()
    q3 = q[:3]
    assert len(of_type(p.act(h.obs(tick=6, round_=2, phase="in_round", cash=500, incoming=q3)), SendBloons)) == 1


def _quota_line_player():
    """[pro-eco-rate] A line: no eco before round 2, a window of 1.5 sends per round from round 2, one of 1.0 from
    round 4 (RedGroup1 is the only eco send unlocked in rounds 2-3 of the fixture menu)."""
    from bloonsim.decision.lines import EcoWindow, Line, LinePlayer

    line = Line(name="quota", build=(), base=ScriptConfig(towers=("DartMonkey",)),
                eco=(EcoWindow(0, EcoPolicy(enabled=False)), EcoWindow(2, EcoPolicy(sends_per_round=1.5)),
                     EcoWindow(4, EcoPolicy(sends_per_round=1.0))))
    p = LinePlayer(line, knowledge=h.knowledge())
    p.reset(h.match_info(("DartMonkey",)))
    return p


def test_eco_quota_per_round_of_the_window():
    """``EcoPolicy.sends_per_round`` = 1.5: 1 eco send in the window's first round, 3 by the end of its second, none
    more within a round once the quota is used; a new window restarts the count (1.0: one send in its first
    round). Decisions 1000 ticks apart: the queue and the pending sends have cleared."""
    p = _quota_line_player()
    t = iter(range(0, 100000, 1000))

    def sends(rnd):
        return len(of_type(p.act(h.obs(tick=next(t), round_=rnd, phase="in_round", cash=5000)), SendBloons))

    assert sends(1) == 0  # the disabled window
    assert sends(2) == 1 and sends(2) == 0
    assert p._eco_quota_from == 2 and p._eco_quota_sent == 1
    assert sends(3) == 2 and sends(3) == 0
    assert p._eco_quota_sent == 3
    assert sends(4) == 1 and sends(4) == 0  # the r4 window: the count restarted
    assert p._eco_quota_from == 4 and p._eco_quota_sent == 1
    assert sends(5) == 1
    p.reset(h.match_info(("DartMonkey",)))
    assert p._eco_quota_from == 0 and p._eco_quota_sent == 0


def test_eco_quota_without_a_rate_is_the_per_decision_limit():
    """No ``sends_per_round`` (every policy before pro-eco-rate): the per-decision limit only, every decision."""
    p = _eco_only(max_sends_per_decision=2)
    for tick in (0, 1000, 2000):
        assert len(of_type(p.act(h.obs(tick=tick, round_=2, phase="in_round", cash=5000)), SendBloons)) == 2
    assert p._eco_quota_left(h.obs(round_=2)) is None


def test_eco_quota_binds_the_margin_eco_option():
    """``actions.EcoOneAction`` (the margin arbiter's eco option) obeys the same quota and counter."""
    from bloonsim.decision.actions import Actuation, EcoOneAction
    from bloonsim.players.scripted import _Budget

    p = _quota_line_player()

    def emit(tick, rnd):
        act = Actuation(player=p, budget=_Budget(5000.0), out=[])
        a = EcoOneAction(bloonsets=("RedGroup1",), choice="one", reserve=0.0, max_sends=5, open=True)
        return len(a.emit(h.obs(tick=tick, round_=rnd, phase="in_round", cash=5000), act))

    assert emit(0, 2) == 1 and emit(1000, 2) == 0 and emit(2000, 3) == 2 and emit(3000, 3) == 0
    c = p._eco_candidate(h.obs(tick=3000, round_=3, phase="in_round", cash=5000))
    assert c.max_sends == 0 and not c.open  # the candidate shows the used-up quota
    assert emit(4000, 4) == 1


def test_queue_full_rejection_backs_off():
    p = _eco_only()
    sends = p.act(h.obs(tick=0, round_=2, phase="in_round", cash=100))
    assert len(sends) == 4
    res = [h.accepted(a, 1) for a in sends[:3]] + [h.rejected(sends[3], 1, RejectReason.QUEUE_FULL)]
    assert p.act(h.obs(tick=40, round_=2, phase="in_round", cash=500, results=res)) == ()
    assert p.act(h.obs(tick=200, round_=2, phase="in_round", cash=500))  # backoff over, queue drained


# ---------------------------------------------------------------------------------------------- rushes

def _rush_cfg(**rush) -> ScriptConfig:
    base = dict(round=13, save_from_round=12, delay_s=2.0, min_cash=2000.0, bloon_boost=True,
                sends=(RushSend("ZebraGroup1", regrow=True, count=6),))
    base.update(rush)
    return ScriptConfig(towers=("DartMonkey",), rushes=(Rush(**base),), eco=EcoPolicy(start_round=2))


def test_rush_saves_then_fires_with_bloon_boost_first():
    p = make(_rush_cfg(), towers=("DartMonkey",))
    assert of_type(p.act(h.obs(tick=100, round_=11, phase="in_round", cash=500)), SendBloons)  # eco before saving
    assert p.act(h.obs(tick=200, round_=12, phase="in_round", cash=1500)) == ()  # saving: no eco
    assert p.act(h.obs(tick=300, round_=13, phase="in_round", cash=3000)) == ()  # round start, delay 2 s
    acts = p.act(h.obs(tick=300 + 121, round_=13, phase="in_round", cash=3000))
    assert acts[0] == ActivatePower("BloonPower_Boost")
    assert list(acts[1:]) == [SendBloons("ZebraGroup1", regrow=True)] * 4  # 4 queue slots, 396 each
    # the remaining two go out when the queue drains, still inside the window
    res = [h.accepted(a, 422) for a in acts]
    # each grouped zebra send blocks the queue ~ (3+1) x 0.1 s: after 90 ticks three slots are free again
    acts = p.act(h.obs(tick=300 + 121 + 90, round_=13, phase="in_round", cash=1500, results=res))
    sends = of_type(acts, SendBloons)
    assert sends[:2] == [SendBloons("ZebraGroup1", regrow=True)] * 2
    assert sends[2:] == [SendBloons("PinkGroup1")]  # rush complete: eco takes the last free slot
    assert not of_type(acts, ActivatePower)
    assert p._rush_state[0].phase == "done"


def test_rush_waits_for_min_cash_then_fires_after_max_wait():
    p = make(_rush_cfg(min_cash=5000.0, max_wait_s=10.0, bloon_boost=False), towers=("DartMonkey",))
    p.act(h.obs(tick=300, round_=13, phase="in_round", cash=1000))
    assert p.act(h.obs(tick=430, round_=13, phase="in_round", cash=1000)) == ()
    acts = p.act(h.obs(tick=430 + 601, round_=13, phase="in_round", cash=1000))
    assert of_type(acts, SendBloons) == [SendBloons("ZebraGroup1", regrow=True)] * 2  # what 1000 buys


def test_rush_sells_towers_and_drops_unavailable_modifiers():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                       build=(BuildStep("place", "DartMonkey", "d1"),),
                       rushes=(Rush(round=9, sends=(RushSend("PinkSpaced1", camo=True),), sell_refs=("d1",)),))
    p = make(cfg, towers=("DartMonkey",))
    place = p.act(h.obs(tick=0))[0]
    d1 = h.tower(4, "DartMonkey", place.x, place.y)
    p.act(h.obs(tick=1, towers=[d1], results=[h.accepted(place, 1, tower_id=4)]))
    acts = p.act(h.obs(tick=500, round_=9, phase="in_round", cash=100, towers=[d1]))
    assert acts == (SellTower(4), SendBloons("PinkSpaced1"))  # camo not unlocked in round 9


def test_missed_rush_is_dropped():
    p = make(_rush_cfg(), towers=("DartMonkey",))
    p.act(h.obs(tick=0, round_=15, phase="in_round", cash=100))
    assert p._rush_state[0].phase == "done"


# ---------------------------------------------------------------------------------------------- powers

def _power_cfg(**tb) -> ScriptConfig:
    return ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False),
                        tower_boost=PowerPolicy(danger_fraction=0.5, min_rbe=40, **tb),
                        red_hot_spikes=PowerPolicy(enabled=False))


def test_tower_boost_fires_when_bloons_are_deep():
    p = make(_power_cfg(), towers=("DartMonkey",))
    d = h.tower(1, "DartMonkey", 100, 100)
    deep = [h.bloon(1, "Ceramic", 0.7), h.bloon(2, "Red", 0.9)]
    assert p.act(h.obs(tick=0, round_=15, phase="in_round", towers=[d], bloons=[h.bloon(3, "Ceramic", 0.2)])) == ()
    assert p.act(h.obs(tick=1, round_=15, phase="in_round", towers=[d], bloons=deep)) == (ActivatePower("TowerPower_Boost"),)
    assert p.act(h.obs(tick=2, round_=15, phase="in_round", towers=[d], bloons=deep)) == ()  # pending, no double cast


def test_tower_boost_not_ready_no_towers_and_last_use_kept():
    deep = [h.bloon(1, "Ceramic", 0.7)]
    d = h.tower(1, "DartMonkey", 100, 100)
    p = make(_power_cfg(), towers=("DartMonkey",))
    assert p.act(h.obs(tick=0, round_=15, phase="in_round", towers=[d], bloons=deep,
                       power_views=h.powers(tb=(3, 4.0)))) == ()
    p = make(_power_cfg(), towers=("DartMonkey",))
    assert p.act(h.obs(tick=0, round_=15, phase="in_round", towers=[], bloons=deep)) == ()
    p = make(_power_cfg(keep_one_until_round=22, emergency_lives=40), towers=("DartMonkey",))
    assert p.act(h.obs(tick=0, round_=15, phase="in_round", towers=[d], bloons=deep,
                       power_views=h.powers(tb=(1, 0.0)))) == ()
    assert p.act(h.obs(tick=1, round_=15, phase="in_round", towers=[d], bloons=deep, lives=30,
                       power_views=h.powers(tb=(1, 0.0)))) == (ActivatePower("TowerPower_Boost"),)
    p = make(_power_cfg(keep_one_until_round=22), towers=("DartMonkey",))
    assert p.act(h.obs(tick=0, round_=23, phase="in_round", towers=[d], bloons=deep,
                       power_views=h.powers(tb=(1, 0.0)))) == (ActivatePower("TowerPower_Boost"),)


def test_red_hot_spikes_on_leak_goes_on_the_path_near_the_exit():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False), tower_boost=PowerPolicy(enabled=False),
                       red_hot_spikes=PowerPolicy(danger_fraction=0.8, min_rbe=1e9, path_fraction=0.85))
    p = make(cfg, towers=("DartMonkey",))
    leak = Event(EventKind.LIVES_LOST, tick=50, player=0, side=0, data={"amount": 5})
    acts = p.act(h.obs(tick=55, round_=6, phase="in_round", events=[leak]))
    assert len(acts) == 1 and acts[0].power == "TrackPower_RedHotSpikes"
    assert h.fake_on_path(acts[0].x, acts[0].y) and abs(acts[0].y - 0.85 * h.H) < 3.0
    other = Event(EventKind.LIVES_LOST, tick=50, player=1, side=1, data={"amount": 5})
    p = make(cfg, towers=("DartMonkey",))
    assert p.act(h.obs(tick=55, round_=6, phase="in_round", events=[other])) == ()  # the opponent's leak


def test_red_hot_spikes_insurance_round_once():
    cfg = ScriptConfig(towers=("DartMonkey",), eco=EcoPolicy(enabled=False), tower_boost=PowerPolicy(enabled=False),
                       red_hot_spikes=PowerPolicy(min_rbe=1e9, on_leak=False, insurance_rounds=(13,)))
    p = make(cfg, towers=("DartMonkey",))
    assert p.act(h.obs(tick=0, round_=12, phase="in_round")) == ()
    assert p.act(h.obs(tick=10, round_=13, phase="between")) == ()
    acts = p.act(h.obs(tick=20, round_=13, phase="in_round"))
    assert len(acts) == 1 and acts[0].power == "TrackPower_RedHotSpikes"
    assert p.act(h.obs(tick=200, round_=13, phase="in_round", power_views=h.powers(rhs=(2, 0.0)))) == ()


# ---------------------------------------------------------------------------------------------- bananas

def test_bananas_clicked_once_settled_and_grouped():
    p = make(ScriptConfig(towers=("BananaFarm",), eco=EcoPolicy(enabled=False)), towers=("BananaFarm",))
    c1, c2 = h.collectable(1, 50, 50), h.collectable(2, 60, 55)
    assert p.act(h.obs(tick=0, round_=5, phase="in_round", collectables=[c1, c2])) == ()  # still moving?
    acts = p.act(h.obs(tick=6, round_=5, phase="in_round", collectables=[c1, c2]))
    assert acts == (CollectAt(50, 50),)  # one click covers both
    assert p.act(h.obs(tick=12, round_=5, phase="in_round", collectables=[c1, c2])) == ()  # no spam
    moving = h.collectable(3, 150, 150)
    p.act(h.obs(tick=18, round_=5, phase="in_round", collectables=[moving]))
    moved = h.collectable(3, 170, 150)
    assert p.act(h.obs(tick=24, round_=5, phase="in_round", collectables=[moved])) == ()
    expiring = h.collectable(4, 200, 30, expires_in=1.0)
    assert p.act(h.obs(tick=30, round_=5, phase="in_round", collectables=[expiring])) == (CollectAt(200, 30),)


def test_bananas_disabled():
    p = make(ScriptConfig(towers=("BananaFarm",), collect_bananas=False, eco=EcoPolicy(enabled=False)),
             towers=("BananaFarm",))
    c = h.collectable(1, 50, 50, expires_in=0.5)
    assert p.act(h.obs(tick=0, round_=5, phase="in_round", collectables=[c])) == ()


# ---------------------------------------------------------------------------------------------- misc

def test_easy_thinks_slowly():
    p = make(load_strategy("easy"), towers=("DartMonkey", "TackTower", "BananaFarm"))
    place = p.act(h.obs(tick=0))[0]
    assert place.tower == "DartMonkey"
    dart = h.tower(1, "DartMonkey", place.x, place.y)
    res = [h.accepted(place, 1, tower_id=1)]
    assert p.act(h.obs(tick=6, cash=450, towers=[dart], results=res)) == ()
    acts = p.act(h.obs(tick=30, cash=450, towers=[dart]))
    assert of_type(acts, PlaceTower)[0].tower == "TackTower"
    assert p.stats["accepted"] == 1  # results are read even when not thinking


def test_match_over_and_opponent_results_ignored():
    p = _eco_only()
    assert p.act(h.obs(tick=0, round_=5, phase="in_round", cash=500, match_over=True)) == ()
    other = h.accepted(SendBloons("RedGroup1"), 1, player=1)
    p.act(h.obs(tick=1, round_=5, phase="in_round", cash=0, results=[other]))
    assert p.stats["accepted"] == 0


def test_decisions_are_deterministic():
    def run():
        p = make(load_strategy("meta"))
        out = []
        place = p.act(h.obs(tick=0))
        out.append(place)
        chip = h.tower(1, "Bloonchipper", place[0].x, place[0].y)
        out.append(p.act(h.obs(tick=6, cash=50, towers=[chip], results=[h.accepted(place[0], 1, tower_id=1)])))
        for i, (rnd, cash) in enumerate([(2, 180), (2, 300), (3, 900), (4, 1300), (5, 2000)]):
            out.append(p.act(h.obs(tick=360 * rnd + 6 * i, round_=rnd, phase="in_round", cash=cash, towers=[chip],
                                   collectables=[h.collectable(1, 40, 40)])))
        return out, dict(p.stats["by_kind"])

    assert run() == run()


def test_second_player_uses_its_own_index():
    p = make(load_strategy("meta"), player=1)
    acts = p.act(h.obs(tick=0, player=1))
    assert isinstance(acts[0], PlaceTower)
    res = [h.accepted(acts[0], 1, player=1, tower_id=2)]
    p.act(h.obs(tick=6, player=1, cash=50, towers=[h.tower(2, "Bloonchipper", acts[0].x, acts[0].y)], results=res))
    assert p.stats["accepted"] == 1
