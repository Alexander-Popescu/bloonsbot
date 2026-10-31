"""The per-map loadout table (``bloonsim/decision/loadouts.py``, design PRO_DATA_TO_DEFAULTS section 1A, brief B0):
builder on synthetic dataset records, weights, the per-side split rule, ``playable`` from the compile verdicts, the
choice with its fallbacks, the spec param, the line retarget and ``Planner.line_for(map, towers)``. No game data,
no engine."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from bloonsim.decision import loadouts as L
from bloonsim.decision.lines import save_line, strategy_line
from bloonsim.decision.planner import Planner

NINJA = ["NinjaMonkey", "BananaFarm", "BoomerangThrower"]
GLUE = ["GlueGunner", "BananaFarm", "DartlingGun"]
K_NINJA = "BananaFarm+BoomerangThrower+NinjaMonkey"
K_GLUE = "BananaFarm+DartlingGun+GlueGunner"
K_APPR = "BananaFarm+GlueGunner+MonkeyApprentice"
K_TACK = "GlueGunner+NinjaMonkey+TackTower"
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _rec(mid, map_name, p0, p1, winner=None, kind="battles_tv", ruleset="Default", room="ZOMG Superdome",
         mode="Arena"):
    """A dataset record with only the fields the table reads; ``p0`` / ``p1`` = (towers, rank)."""
    return {"match_id": mid, "kind": kind, "map": map_name, "sides": ["left", "right"], "mode": mode,
            "ruleset": ruleset, "room": {"name": room, "icon": ""} if room else None,
            "players": [{"slot": 0, "side": "left", "towers": list(p0[0]), "rank": p0[1]},
                        {"slot": 1, "side": "right", "towers": list(p1[0]), "rank": p1[1]}],
            "result": {"winner": winner, "final_round": 20, "ended": "lives" if winner is not None else "trace_end"}}


def _records():
    return [
        _rec("m1", "park", (NINJA, 5), (GLUE, 40), winner=0),
        _rec("m2", "park", (NINJA + ["HeliPilot"], 10), (["DartMonkey", "TackTower", "BananaFarm"], None)),  # lottery
        _rec("m3", "park", (["SuperMonkey", "BananaFarm", "IceTower"], 150), (GLUE, 3), winner=1),  # rank 150 out
        _rec("m4", "park", (NINJA, 1), (GLUE, 2), winner=0, kind="sandbox"),  # not a human match
        _rec("m5", "park", (NINJA, 1), (GLUE, 2), winner=0, ruleset="Speed_Bananza"),  # another group
        _rec("m6", "mine", (["MonkeyApprentice", "BananaFarm", "GlueGunner", "HeliPilot"], 1),
             (["NinjaMonkey", "TackTower", "GlueGunner", "MortarTower"], 2), winner=0),
    ]


def _verdicts(refuse: str | None = None):
    towers = {"NinjaMonkey", "BananaFarm", "BoomerangThrower", "GlueGunner", "DartlingGun", "MonkeyApprentice",
              "TackTower", "HeliPilot", "MortarTower"}
    out = {t: {"ok": ["-", "0", "1"]} for t in towers}
    if refuse:
        out[refuse] = {"ok": ["-", "0"], "spec: stub refusal": ["1"]}
    return out


def test_rows_weights_and_playable_flags():
    t = L.build_table(_records(), verdicts=_verdicts(refuse="DartlingGun"), manifest_sha256="abc", rank_max=100)
    assert t["source"] == {"dataset": "real_matches", "manifest_sha256": "abc",
                           "group": "Arena/Default,Arena/FreePowerups_BoostsOnly",
                           "groups": ["Arena/Default", "Arena/FreePowerups_BoostsOnly"],
                           "pro_rooms": L.PRO_ROOMS, "rank_max": 100, "matches": 4, "players": 6}
    park = t["maps"]["park"]
    assert park["n"] == 4 and "left" not in park and "right" not in park
    ninja, glue = park["any"]
    # m1 winner (1.0) + m2 no winner (0.5); the m2 lottery Heli counted apart, never in the key
    assert ninja == {"key": K_NINJA, "towers": sorted(NINJA), "weight": 1.5, "n": 2, "wins": 1, "losses": 0,
                     "unknown": 1, "lottery_seen": {"HeliPilot": 1}, "playable": True, "refused": [],
                     "lines": f"pro/park/{K_NINJA}"}
    # m1 loser (0.25) + m3 winner (1.0); the stub refuses DartlingGun at one purchase order
    assert glue == {"key": K_GLUE, "towers": sorted(GLUE), "weight": 1.25, "n": 2, "wins": 1, "losses": 1,
                    "unknown": 0, "lottery_seen": {}, "playable": False,
                    "refused": ["DartlingGun 1: spec: stub refusal"], "lines": f"pro/park/{K_GLUE}"}
    mine = t["maps"]["mine"]
    assert [(r["key"], r["weight"], r["lottery_seen"]) for r in mine["any"]] == [
        (K_APPR, 1.0, {"HeliPilot": 1}), (K_TACK, 0.25, {"MortarTower": 1})]
    pool = t["maps"]["*"]
    assert pool["n"] == 6
    assert [(r["key"], r["weight"], r["n"]) for r in pool["any"]] == [
        (K_NINJA, 1.5, 2), (K_GLUE, 1.25, 2), (K_APPR, 1.0, 1), (K_TACK, 0.25, 1)]
    assert all(r["lines"] == f"pro/_pool/{r['key']}" for r in pool["any"])


def test_the_optional_rank_filter_drops_unranked_and_out_of_rank_players():
    players = L.pro_players(_records(), rank_max=100)
    assert {(p["match"], p["slot"]) for p in players} == {("m1", 0), ("m1", 1), ("m2", 0), ("m3", 1), ("m6", 0),
                                                         ("m6", 1)}
    assert len(L.pro_players(_records(), rank_max=4)) == 3  # m3 slot 1 (3), m6 both (1, 2)


def test_pro_room_gate_is_the_default_and_ranks_are_not_needed():
    """[pro-rooms] Default: every player of a pro-room match of the pooled Arena groups, rank None or not; a
    Ceramic room, a roomless record and a Card Battle match never enter; ``pro_rooms=None`` drops the gate."""
    players = L.pro_players(_records())
    assert {(p["match"], p["slot"]) for p in players} == {(m, s) for m in ("m1", "m2", "m3", "m6") for s in (0, 1)}
    unranked = _rec("u1", "park", (NINJA, None), (GLUE, None), winner=0)
    boosts = _rec("u2", "park", (NINJA, None), (GLUE, None), ruleset="FreePowerups_BoostsOnly")
    assert len(L.pro_players([unranked, boosts])) == 4  # both Arena groups pooled
    assert len(L.pro_players([boosts], group="Arena/Default")) == 0
    out = [_rec("c1", "park", (NINJA, None), (GLUE, None), room="Ceramic Crucible"),
           _rec("c2", "park", (NINJA, None), (GLUE, None), room=None),
           _rec("c3", "park", (NINJA, None), (GLUE, None), mode="CardBattle", ruleset="Default")]
    assert L.pro_players(out) == []
    assert len(L.pro_players(out[:2], pro_rooms=None)) == 4  # no gate: the room does not matter
    t = L.build_table([unranked, boosts], verdicts=_verdicts())
    assert t["source"]["rank_max"] is None and t["source"]["players"] == 4 and t["maps"]["park"]["n"] == 4


def test_choice_rule_min_n_pool_and_fixed_fallback():
    t = L.build_table(_records(), verdicts=_verdicts(refuse="DartlingGun"), rank_max=100)
    # park has 4 players < MIN_N 5: the pooled row (6 players), the first playable one
    c = L.choice("park", "left", table=t)
    assert c["source"] == "pool" and c["towers"] == tuple(sorted(NINJA))
    assert L.choose("park", "left", fallback=META, table=t) == tuple(sorted(NINJA))
    # a map without data takes the pool too; without the pool (or with a thin one) the fixed loadout
    assert L.choose("offside", None, fallback=META, table=t) == tuple(sorted(NINJA))
    thin = {**t, "maps": {"park": t["maps"]["park"], "*": {**t["maps"]["*"], "n": 4}}}
    assert L.choice("park", "left", table=thin) is None
    assert L.choose("park", "left", fallback=META, table=thin) == META
    # enough players on the map: its own rows; an unplayable top row is skipped
    rows = [dict(t["maps"]["park"]["any"][1]), dict(t["maps"]["park"]["any"][0])]  # glue (unplayable) first
    own = {"version": 1, "params": {"min_n": 5}, "maps": {"park": {"n": 5, "any": rows}}}
    c = L.choice("park", "right", table=own)
    assert c["source"] == "map:park" and c["towers"] == tuple(sorted(NINJA))
    # a chosen row with the fallback's towers returns the fallback in its own order
    assert L.choose("park", None, fallback=("NinjaMonkey", "BoomerangThrower", "BananaFarm"), table=own) == (
        "NinjaMonkey", "BoomerangThrower", "BananaFarm")


def test_split_rule_fires_only_when_the_sides_differ():
    a, b = NINJA, GLUE
    differ = [_rec(f"d{i}", "differ", (a, 1), (b, 2)) for i in range(10)]
    agree = [_rec(f"g{i}", "agree", (a, 1), (a, 2)) for i in range(10)]
    thin = [_rec(f"t{i}", "thin", (a, 1), (b, 2)) for i in range(9)]  # 9 per side < SPLIT_MIN_N
    # mixed: left 6 A / 4 B, right 4 A / 6 B -> 20-point share difference, below 25
    mixed = [_rec(f"x{i}", "mixed", (a if i < 6 else b, 1), (a if i < 4 else b, 2)) for i in range(10)]
    t = L.build_table(differ + agree + thin + mixed, verdicts=_verdicts())
    d = t["maps"]["differ"]
    assert [r["key"] for r in d["left"]] == [K_NINJA] and [r["key"] for r in d["right"]] == [K_GLUE]
    assert d["left"][0]["n"] == 10 and d["left"][0]["weight"] == 5.0
    for m in ("agree", "thin", "mixed"):
        assert "left" not in t["maps"][m] and "right" not in t["maps"][m], m
    # the side list decides on a split map; the per-map list elsewhere
    assert L.choice("differ", "left", table=t) == {"towers": tuple(sorted(a)), "source": "side:differ/left",
                                                   "row": d["left"][0]}
    assert L.choice("differ", "right", table=t)["towers"] == tuple(sorted(b))
    assert L.choice("agree", "right", table=t)["source"] == "map:agree"


def test_every_recorded_loadout_is_playable_on_the_committed_verdicts():
    """Section 1.2: the loadouts of the three traces (lottery towers included) compile at every purchase order."""
    vd = L.load_verdicts()
    recorded = [
        ["MonkeyApprentice", "BananaFarm", "GlueGunner", "HeliPilot"],
        ["NinjaMonkey", "TackTower", "GlueGunner", "MortarTower"],
        ["NinjaMonkey", "BananaFarm", "BoomerangThrower"],
        ["GlueGunner", "BananaFarm", "DartlingGun"],
        ["MonkeyAce", "BananaFarm", "HeliPilot"],
        ["NinjaMonkey", "BananaFarm", "SuperMonkey"],
        list(META),
    ]
    for towers in recorded:
        assert L.playable(towers, vd) == (True, []), towers
    assert L.playable(["NinjaMonkey", "NoSuchTower"], vd) == (False, ["NoSuchTower: no compile verdict"])


def test_committed_table_is_a_pro_room_build_and_decides_the_choice():
    """Since 2026-10-31 the committed table is the real build from the pro-room matches (`loadouts build`): room
    gate on, no rank gate, the two Arena groups pooled, a pool row, and every row three sorted towers with a
    playable flag; a map in the table decides the choice, an unknown map falls back to the pool, and `choose` keeps
    the fallback's order when the choice is the fallback's loadout."""
    t = L.load_table()
    assert t["version"] == L.VERSION and t == json.loads(L.dumps(t))
    src = t["source"]
    assert src["pro_rooms"] == L.PRO_ROOMS and src["rank_max"] is None and src["matches"] > 0 and src["players"] > 0
    assert src["groups"] == list(L.split_groups(L.GROUP)) and src["group"] == ",".join(src["groups"])
    maps = t["maps"]
    assert L.POOL in maps and maps[L.POOL]["n"] == src["players"] and len(maps) > 10
    for m, entry in maps.items():
        for key in ("any", "left", "right"):
            for r in entry.get(key, ()):
                assert len(r["towers"]) == L.SELECTABLE and r["towers"] == sorted(r["towers"])
                assert isinstance(r["playable"], bool) and r["weight"] > 0 and r["n"] > 0
    for m in ("park", "the_rift", "offside"):
        c = L.choice(m, "left")
        assert c is not None and c["row"]["playable"] and len(c["towers"]) == L.SELECTABLE
        assert c["source"] in (f"map:{m}", f"side:{m}/left", "pool")
    assert L.choice("no_such_map", None)["source"] == "pool"
    pool_towers = L.choice("no_such_map", None)["towers"]
    assert L.choose("no_such_map", None, fallback=tuple(reversed(pool_towers))) == tuple(reversed(pool_towers))


def test_split_loadout_spec_param():
    assert L.split_loadout("search:default,behaviour=pro,loadout=map") == ("search:default,behaviour=pro", "map")
    assert L.split_loadout("search:loadout=map") == ("search", "map")
    assert L.split_loadout("search:anytime,loadout=map@test_alt") == ("search:anytime@test_alt", "map")
    for same in ("search", "search:default", "search@pro", "meta", "br:killfinder", "scripted:meta,rushes=false"):
        assert L.split_loadout(same) == (same, None)
    with pytest.raises(ValueError):
        L.split_loadout("search:default,loadout=side")


def test_retarget_line_drops_the_towers_outside_the_loadout():
    meta = strategy_line("meta")
    towers = ("NinjaMonkey", "BananaFarm", "GlueGunner")
    line = L.retarget_line(meta, towers)
    assert line.towers == towers and line.eco == meta.eco
    placed = {s.ref: s.tower for s in line.build if s.kind == "place"}
    assert set(placed.values()) <= set(towers) and "BananaFarm" in placed.values()
    assert all(s.ref in placed for s in line.build)
    dropped = {s.ref for s in meta.build if s.kind == "place" and s.tower not in towers}
    assert dropped and line.meta["loadout"] == {"key": "BananaFarm+GlueGunner+NinjaMonkey",
                                                "from": L.loadout_key(META), "dropped_refs": sorted(dropped)}
    assert [s for s in meta.build if s.ref not in dropped] == list(line.build)
    line.to_config()


def test_planner_line_for_resolves_map_then_pool_then_fallback(tmp_path):
    towers = ("GlueGunner", "BananaFarm", "NinjaMonkey")
    key = L.loadout_key(towers)
    meta = strategy_line("meta", rushes=False)
    pro_line = L.retarget_line(meta, tuple(sorted(towers)))
    plans = tmp_path / "plans"
    save_line(meta.with_(name="searched_park", map_name="park"), plans / "park.json")
    # 1. the (map, loadout) line
    save_line(pro_line.with_(name="pro_park"), plans / "pro" / "park" / f"{key}.json")
    save_line(pro_line.with_(name="pro_pool"), plans / "pro" / "_pool" / f"{key}.json")
    p = Planner(plans_dir=str(plans), pro_dir=str(plans / "pro"))
    assert p.line_for("park", towers).name == "pro_park" and p.source == f"pro:park/{key}"
    # 2. the pooled loadout line on a map without its own
    assert p.line_for("the_rift", towers).name == "pro_pool" and p.source == f"pro:_pool/{key}"
    # 3. no pro line for the loadout: the fallback strategy's line with base.towers replaced
    other = ("DartMonkey", "BananaFarm", "TackTower")
    line = p.line_for("park", other)
    assert p.source == f"strategy:meta+loadout:{L.loadout_key(other)}" and line.towers == other
    assert {s.tower for s in line.build if s.kind == "place"} <= set(other)
    # the stored searched line stays the line of its own loadout
    assert p.line_for("park", META).name == "searched_park" and p.source == "plan:park"
    assert p.line_for("the_rift", META).name == meta.name and p.source == "strategy:meta"
    # no towers: today's Planner exactly
    assert p.line_for("park").name == "searched_park" and p.source == "plan:park"
    # a pro file whose line brings another loadout is refused
    save_line(pro_line, plans / "pro" / "offside" / f"{L.loadout_key(other)}.json")
    with pytest.raises(ValueError, match="brings"):
        p.line_for("offside", other)


def test_planner_attach_follows_the_towers_it_was_given(tmp_path):
    class _P:
        def __init__(self):
            self.cfg = SimpleNamespace(towers=META)
            self.line = None

        def set_line(self, line):
            self.line = line
            self.cfg = line.to_config()

    p = Planner(plans_dir=str(tmp_path), pro_dir=str(tmp_path / "pro"))
    pl = _P()
    assert p.attach(pl, "park").towers == META and p.towers is None  # no towers: the line's own loadout
    towers = ("NinjaMonkey", "BananaFarm", "GlueGunner")
    p.towers = towers
    assert p.attach(pl, "park").towers == towers and pl.cfg.towers == towers
    assert p.changes == [f"line meta (strategy:meta+loadout:{L.loadout_key(towers)})"]


def test_follow_leaves_a_player_alone_when_its_loadout_is_the_choice():
    plain = SimpleNamespace(line_planner=None, cfg=SimpleNamespace(towers=META), set_line=lambda line: None,
                            scfg=SimpleNamespace(base="meta"))
    assert L.follow(plain, ("MonkeyApprentice", "Bloonchipper", "BananaFarm")) is False
    assert plain.line_planner is None
    assert L.follow(plain, ("NinjaMonkey", "BananaFarm", "GlueGunner")) is True
    assert isinstance(plain.line_planner, Planner) and plain.line_planner.fallback == "meta"
    assert plain.line_planner.towers == ("NinjaMonkey", "BananaFarm", "GlueGunner")
    with pytest.raises(ValueError, match="plays no line"):
        L.follow(SimpleNamespace(cfg=SimpleNamespace(towers=META)), ("NinjaMonkey", "BananaFarm", "GlueGunner"))
