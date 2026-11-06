"""The harness / arena / player plumbing of the per-map loadout (``decision/loadouts.py``, brief B0): the
``loadout=map`` spec param, the jobs it builds (the table's loadout for the bot, the opponent's own), byte-equal
jobs without it, and the decision player following the match's loadout at reset."""

from __future__ import annotations

import pytest

from bloonsim.decision import loadouts as L
from bloonsim.eval.harness import EvalConfig, build_jobs, parse_spec, variant_spec

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
NINJA = ("BananaFarm", "BoomerangThrower", "NinjaMonkey")
GLUE = ("BananaFarm", "DartlingGun", "GlueGunner")


def _row(towers, weight, n, playable=True):
    key = L.loadout_key(towers)
    return {"key": key, "towers": sorted(towers), "weight": weight, "n": n, "wins": n, "losses": 0, "unknown": 0,
            "lottery_seen": {}, "playable": playable, "refused": [], "lines": f"pro/park/{key}"}


def _table(split=False):
    park = {"n": 12, "any": [_row(NINJA, 8.0, 8), _row(GLUE, 4.0, 4)]}
    if split:
        park["left"] = [_row(GLUE, 6.0, 6), _row(NINJA, 1.0, 1)]
        park["right"] = [_row(NINJA, 7.0, 7)]
    return {"version": 1, "params": {"min_n": 5}, "maps": {"park": park}}


@pytest.fixture
def table(monkeypatch):
    def use(t):
        monkeypatch.setattr(L, "_TABLE", t)
        return t
    return use


def test_parse_spec_loadout_param():
    (label, params), = parse_spec("search:default,behaviour=default,loadout=map")
    assert label == "search:default,behaviour=default,loadout=map"
    assert params == {"kind": "search", "preset": "default,behaviour=default", "loadout": "map"}
    assert parse_spec("search:loadout=map")[0][1] == {"kind": "search", "preset": "default", "loadout": "map"}
    assert parse_spec("search:default,loadout=map@default")[0][1] == {
        "kind": "search", "preset": "default,behaviour=default", "loadout": "map"}
    assert parse_spec("search:default")[0][1] == {"kind": "search", "preset": "default"}  # no param: as before
    with pytest.raises(ValueError):
        parse_spec("search:default,loadout=any")
    # an ablation arm keeps the loadout
    assert variant_spec("search:default,loadout=map", "vuln_finder=0") == "search:default,vuln_finder=0,loadout=map"
    assert variant_spec("search:default", "vuln_finder=0") == "search:default,vuln_finder=0"
    # [pro-defaults] the ablation may set the variant's loadout param: ``loadout=none`` drops it (champion 0's arm of
    # the paired run keeps the strategy's fixed loadout), ``loadout=map`` adds it; other values are refused
    v = variant_spec("search:default,behaviour=pro,loadout=map", "behaviour=default,loadout=none")
    assert v == "search:default,behaviour=pro,behaviour=default"  # the preset's last behaviour= wins: default
    assert parse_spec(v)[0][1] == {"kind": "search", "preset": "default,behaviour=pro,behaviour=default"}
    assert variant_spec("search:default", "loadout=map") == "search:default,loadout=map"
    assert variant_spec("search:default,loadout=map", "loadout=") == "search:default"
    with pytest.raises(ValueError, match="loadout"):
        variant_spec("search:default", "loadout=side")


def _jobs(gd, bot, maps=("park", "the_rift"), opponent="meta", n=4):
    cfg = EvalConfig(bot=bot, opponent=opponent, maps=maps, seed=5)
    return build_jobs(cfg, gd, 0, n)


@pytest.mark.needs_game_data
def test_jobs_carry_the_table_loadout_for_the_bot_and_the_opponents_own(gd, table):
    table(_table())
    jobs, metas = _jobs(gd, "search:default,loadout=map")
    seen = set()
    for job, m in zip(jobs, metas):
        bot, opp = job.config.loadouts[m.bot_side], job.config.loadouts[1 - m.bot_side]
        assert opp.towers == META  # the opponent's strategy loadout
        assert dict(job.players[m.bot_side].params)["loadout"] == "map"
        assert "loadout" not in dict(job.players[1 - m.bot_side].params)
        # park has a row: the table's top playable loadout; the_rift has none (and no pool): the fixed loadout
        assert bot.towers == (NINJA if m.map_name == "park" else META), (m.map_name, m.bot_side)
        seen.add((m.map_name, m.bot_side))
    assert seen == {("park", 0), ("park", 1), ("the_rift", 0), ("the_rift", 1)}
    # the per-side lists decide on a split map: slot 0 defends the left field
    table(_table(split=True))
    jobs, metas = _jobs(gd, "search:default,loadout=map", maps=("park",), n=2)
    got = {m.bot_side: job.config.loadouts[m.bot_side].towers for job, m in zip(jobs, metas)}
    assert got == {0: GLUE, 1: NINJA}


@pytest.mark.needs_game_data
def test_jobs_without_the_param_are_unchanged(gd, table):
    """Without ``loadout=map`` the table is never read: the jobs equal those of an empty table, every loadout is the
    player's strategy tower list (the rule before the branch), and the cache keys are the params alone."""
    from bloonsim.eval.players import loadout
    from bloonsim.match.pool import PlayerSpec

    table({"version": 1, "params": {"min_n": 5}, "maps": {}})
    for bot, opp in (("search", "br"), ("search:default,behaviour=default", "exploiters"), ("meta", "easy")):
        cfg = EvalConfig(bot=bot, opponent=opp, maps=("park", "the_rift"), seed=3)
        cache: dict = {}
        a, ma = build_jobs(cfg, gd, 0, 8, _loadouts=cache)
        table(_table(split=True))
        b, mb = build_jobs(cfg, gd, 0, 8)
        table({"version": 1, "params": {"min_n": 5}, "maps": {}})
        assert a == b and ma == mb, bot
        assert all("|" not in k for k in cache)  # no map / side in the key
        for job in a:
            for slot, ps in enumerate(job.players):
                p = dict(ps.params)
                assert "loadout" not in p
                base = {k: v for k, v in p.items() if k not in ("log_dir", "log_game", "log_seed")}
                if base.get("kind") == "search":
                    base["preset"] = base["preset"].split(",react_stamp_ticks=")[0]
                want = loadout(PlayerSpec(factory=ps.factory, params=tuple(sorted(base.items()))), gd)
                assert job.config.loadouts[slot].towers == want


@pytest.mark.needs_game_data
def test_players_loadout_takes_the_map(gd, table):
    from bloonsim.eval.harness import FACTORY
    from bloonsim.eval.players import loadout
    from bloonsim.match.pool import PlayerSpec

    table(_table(split=True))
    spec = PlayerSpec(factory=FACTORY, params=(("kind", "search"), ("loadout", "map"), ("preset", "default")))
    assert loadout(spec, gd) == META  # no map: the strategy's list
    assert loadout(spec, gd, map_name="park", side="left") == GLUE
    assert loadout(spec, gd, map_name="park", side="right") == NINJA
    assert loadout(spec, gd, map_name="offside", side="left") == META
    plain = PlayerSpec(factory=FACTORY, params=(("kind", "search"), ("preset", "default")))
    assert loadout(plain, gd, map_name="park", side="left") == META
    with pytest.raises(ValueError, match="loadout"):
        loadout(PlayerSpec(factory=FACTORY, params=(("kind", "scripted"), ("loadout", "map"),
                                                    ("strategy", "meta"))), gd)


def _info(gd, towers, side="left"):
    from bloonsim.players.base import MatchInfo

    return MatchInfo(player=0 if side == "left" else 1, map_name="park", my_map_side=side,
                     opponent_map_side="right" if side == "left" else "left", my_towers=tuple(towers), my_powers=(),
                     opponent_towers=None, opponent_powers=None, mode="Assault", ruleset="FreePowerups_BoostsOnly",
                     dt=1 / 60, is_host=side == "left", data_fingerprint=gd.fingerprint)


@pytest.mark.needs_game_data
def test_the_decision_player_plays_the_match_loadout(gd):
    from bloonsim.eval.harness import FACTORY
    from bloonsim.eval.players import player
    from bloonsim.match.pool import PlayerSpec

    spec = PlayerSpec(factory=FACTORY, params=(("kind", "search"), ("loadout", "map"), ("preset", "default")))
    rec = player(spec, gd)
    assert rec.follow_loadout and rec.inner.line_planner is None
    rec.reset(_info(gd, GLUE))
    assert rec.inner.cfg.towers == GLUE
    assert {s.tower for s in rec.inner.cfg.build if s.kind == "place"} <= set(GLUE)
    # the planner resolves plans/pro/park/<key>.json, then plans/pro/_pool/<key>.json, then [B1] no line prior
    # ("none", never a strategy's line); since the 2026-10-31 build the park line of this loadout exists on main
    from bloonsim.decision.lines import PLANS_DIR

    def expected(towers):
        key = L.loadout_key(towers)
        return (f"pro:park/{key}" if (PLANS_DIR / "pro" / "park" / f"{key}.json").is_file()
                else f"pro:_pool/{key}" if (PLANS_DIR / "pro" / "_pool" / f"{key}.json").is_file()
                else "none")

    assert rec.inner.line_planner.source == expected(GLUE)
    # [B1 2026-11-05] the base's own loadout follows too: the base carries no build, the pro line does
    rec2 = player(spec, gd)
    rec2.reset(_info(gd, META))
    assert rec2.inner.line_planner is not None and sorted(rec2.inner.cfg.towers) == sorted(META)
    assert rec2.inner.line_planner.source == expected(META) and "meta" not in rec2.inner.line_planner.source
    # without the param nothing follows
    plain = player(PlayerSpec(factory=FACTORY, params=(("kind", "search"), ("preset", "default"))), gd)
    assert not plain.follow_loadout


@pytest.mark.needs_game_data
def test_arena_loadout_towers_takes_the_map(gd, table):
    from bloonsim.decision.arena import loadout_towers, make_player

    table(_table())
    p = make_player("search:default,loadout=map", gd)
    assert p.loadout_param == "map"
    assert loadout_towers(p) == META and loadout_towers(p, "park", "left") == NINJA
    q = make_player("search:default", gd)
    assert not hasattr(q, "loadout_param") and loadout_towers(q, "park", "left") == META
