"""The harness's ``pro`` opponent (``bloonsim/eval/harness.py`` ``pro[:<match_id>/<slot>]``,
``bloonsim/players/pro.py``): the spec parser, the per-game seeded sample of the dataset's pro slots of the map (only
``pro_slots``, both slots, the recorded map side), the fixed record, the PoolError of a map without a record, and one
short in-process harness game on a planted dataset (the code path end to end, records and summary)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from bloonsim.eval.harness import BOT_POWERS, EvalConfig, build_jobs, evaluate, parse_spec, to_markdown
from bloonsim.match import actions as A
from bloonsim.match.pool import PoolError
from bloonsim.trace import dataset_tables as DT
from bloonsim.trace import inputs as I

META = ["Bloonchipper", "BananaFarm", "MonkeyApprentice"]
OTHER = ["BananaFarm", "BoomerangThrower", "NinjaMonkey"]
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


@pytest.fixture(scope="module")
def cgd():
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    return load_game_data()


def _rec(mid: str, map_name: str, room: str = "ZOMG Arena", attributed: bool = True) -> dict:
    return {"match_id": mid, "map": map_name, "kind": "battles_tv_replay", "mode": "Arena", "ruleset": "Default",
            "room": {"name": room, "icon": None}, "sides": ["left", "right"], "sends_attributed": attributed,
            "tick_offset": 0, "lottery_tower": False,
            "players": [{"slot": 0, "side": "left", "towers": META, "name": f"{mid}-left", "rank": None,
                         "lottery": None},
                        {"slot": 1, "side": "right", "towers": OTHER, "name": f"{mid}-right", "rank": 7,
                         "lottery": None, "powers_sim": list(POWERS)}]}


def _inputs() -> list[I.TimedAction]:
    """Both slots: a farm (it fits the harness's cash from tick 720 on), an upgrade on it, two sends in round 2 (the
    harness's rules lock RedGroup1 in round 1)."""
    out = []
    for p in (0, 1):
        out += [I.TimedAction(600, p, A.PlaceTower("BananaFarm", 50.0, 30.0)),  # legal on both park sides
                I.TimedAction(1000, p, A.UpgradeTower(I.ordinal_ref(0), 0)),
                I.TimedAction(1800, p, A.SendBloons("RedGroup1")),
                I.TimedAction(1900, p, A.SendBloons("RedGroup1"))]
    return out


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    recs = [_rec("PARKA", "park"), _rec("PARKB", "park"), _rec("CASUAL", "park", room="Casual"),
            _rec("RIFT", "the_rift"), _rec("FIRE", "park", attributed=False)]
    (tmp_path / "inputs").mkdir()
    with open(tmp_path / "matches.jsonl", "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
            (tmp_path / "inputs" / f"{r['match_id']}.json").write_text(json.dumps(I.to_json(_inputs())))
    return tmp_path


def test_parse_pro_spec() -> None:
    assert parse_spec("pro") == [("pro", {"kind": "pro", "match_id": None, "slot": None})]
    (label, p), = parse_spec("pro:DUDOBOO/1,max_defer_s=5,collect=0")
    assert label == "pro:DUDOBOO/1,max_defer_s=5,collect=0"
    assert p == {"kind": "pro", "match_id": "DUDOBOO", "slot": 1, "max_defer_s": 5, "collect": 0}
    assert parse_spec("pro,jitter=1")[0][1] == {"kind": "pro", "match_id": None, "slot": None, "jitter": 1}
    assert parse_spec("pro:")[0][1]["match_id"] is None
    for bad in ("pro:DUDOBOO", "pro:DUDOBOO/2", "pro:/1", "pro,nope=1", "pro,collect"):
        with pytest.raises(ValueError):
            parse_spec(bad)
    with pytest.raises(ValueError):
        parse_spec("progress")


def _opp(job, meta) -> tuple[dict, int]:
    slot = 1 - meta.bot_side
    return dict(job.players[slot].params), slot


@pytest.mark.needs_game_data
def test_seeded_sample_uses_only_pro_slots_and_the_recorded_side(cgd, dataset: Path) -> None:
    cfg = EvalConfig(bot="meta", opponent="pro", maps=("park",), seed=3, dataset=str(dataset))
    jobs, metas = build_jobs(cfg, cgd, 0, 16)
    again, metas2 = build_jobs(cfg, cgd, 0, 16)
    assert jobs == again and metas == metas2  # reproducible from the seed
    late, _ = build_jobs(cfg, cgd, 8, 8)
    assert late == jobs[8:]  # game i does not depend on the batch
    picked = set()
    recs = {r["match_id"]: r for r in (json.loads(x) for x in (dataset / "matches.jsonl").read_text().splitlines())}
    for job, m in zip(jobs, metas):
        p, slot = _opp(job, m)
        assert p["kind"] == "pro" and p["match_id"] in ("PARKA", "PARKB")  # not the casual room, not Play With Fire
        assert p["slot"] in DT.pro_slots(recs[p["match_id"]])
        side = recs[p["match_id"]]["players"][p["slot"]]["side"]
        assert job.config.map_sides[slot] == side == p["side"]  # the pro plays its recorded map side
        assert job.config.map_sides == ("left", "right")  # a candidate on the opponent's own side exists
        assert list(job.config.loadouts[slot].towers) == recs[p["match_id"]]["players"][p["slot"]]["towers"]
        spec = job.players[slot]
        assert (spec.decision_period_ticks, spec.decision_offset_ticks, spec.reaction_delay_ticks) == (1, 0, 0)
        assert m.jitter[slot] == (1, 0, 0) and m.opponent == "pro"
        assert p["dataset"] == str(dataset)
        picked.add(p["match_id"])
    assert picked == {"PARKA", "PARKB"}
    other, _ = build_jobs(dataclasses.replace(cfg, seed=4), cgd, 0, 16)
    assert [_opp(j, m)[0]["match_id"] for j, m in zip(other, metas)] != [
        _opp(j, m)[0]["match_id"] for j, m in zip(jobs, metas)]
    # the bot's draws (seed, sides, jitter) are those of any other opponent kind
    ref, rmetas = build_jobs(dataclasses.replace(cfg, opponent="easy"), cgd, 0, 16)
    assert [(m.seed, m.bot_side, m.jitter[m.bot_side]) for m in rmetas] == [
        (m.seed, m.bot_side, m.jitter[m.bot_side]) for m in metas]


@pytest.mark.needs_game_data
def test_fixed_record_swaps_sides_and_bad_maps_fail(cgd, dataset: Path) -> None:
    cfg = EvalConfig(bot="meta", opponent="pro:PARKA/1", maps=("park",), seed=3, dataset=str(dataset))
    jobs, metas = build_jobs(cfg, cgd, 0, 4)
    for job, m in zip(jobs, metas):
        p, slot = _opp(job, m)
        assert (p["match_id"], p["slot"], p["name"], p["rank"]) == ("PARKA", 1, "PARKA-right", 7)
        assert job.config.map_sides[slot] == "right"
        assert job.config.map_sides == (("left", "right") if slot == 1 else ("right", "left"))
        assert list(job.config.loadouts[slot].towers) == OTHER
    with pytest.raises(PoolError, match="shipwreck"):
        build_jobs(dataclasses.replace(cfg, opponent="pro", maps=("park", "shipwreck")), cgd, 0, 4)
    with pytest.raises(PoolError, match="the_rift"):
        build_jobs(dataclasses.replace(cfg, opponent="pro:RIFT/0"), cgd, 0, 2)
    with pytest.raises(PoolError, match="NOPE"):
        build_jobs(dataclasses.replace(cfg, opponent="pro:NOPE/0"), cgd, 0, 2)


def test_real_dataset_candidates_are_pro_slots() -> None:
    from bloonsim.players.pro import load_records, pro_candidates
    from bloonsim.trace.dataset import default_dataset_dir

    ds = default_dataset_dir()
    if not (ds / "matches.jsonl").is_file():
        pytest.skip(f"no dataset at {ds}")
    recs = load_records(ds)
    cands = pro_candidates(ds, "park")
    assert cands, "the dataset has pro park records"
    for c in cands:
        rec = recs[c["match_id"]]
        assert rec["map"] == "park" and c["slot"] in DT.pro_slots(rec) and DT.sends_attributed(rec)
        assert len(c["towers"]) == 3


@pytest.mark.needs_game_data
def test_one_short_harness_game_against_the_pro(cgd, dataset: Path) -> None:
    cfg = EvalConfig(bot="meta", opponent="pro", maps=("park",), seed=3, rounds=3, max_games=2, batch=2, workers=0,
                     sprt_stop=False, dataset=str(dataset))
    s = evaluate(cfg, cgd)
    assert s["games"] == 2
    for r in s["records"]:
        assert r["pro_match_id"] in ("PARKA", "PARKB") and r["pro_slot"] in (0, 1)
        assert r["pro_name"] == f"{r['pro_match_id']}-{r['pro_side']}"
        st = r["pro_stats"]
        # the farm waits for the cash (1100 in the harness's rules) and is bought, the upgrade on it (ordinal ref)
        # follows, both sends go: everything accepted by the C++ engine
        assert st["actions"] == 4 and st["submitted"] == st["accepted"] == 4
        assert st["deferred"] == st["deferred_done"] == 2 and st["dropped"] == st["refused"] == 0
        assert r["rejected"] == 0
    assert s["pro"]["games"] == 2 and 1 <= s["pro"]["records"] <= 2
    # no --mode / --ruleset: the record's own Arena / Default, stamped in the records and the header
    assert all((r["mode"], r["ruleset"], r["pro_mode"], r["pro_ruleset"]) == ("Arena", "Default", "Arena", "Default")
               for r in s["records"])
    assert s["rules"] == {"Arena/Default": 2}
    assert all(r["bot_powers"] == list(BOT_POWERS) for r in s["records"])
    assert s["bot_powers"] == {"+".join(BOT_POWERS): 2}
    md = to_markdown(s)
    assert "Pro opponent: " in md and "distinct records" in md and "Rules: Arena/Default (2 games)." in md
    assert f"Bot powers: {'+'.join(BOT_POWERS)} (2 games)." in md
    # --mode Assault: the pro game plays Assault (the record's ruleset kept), its record's rules still stamped
    s2 = evaluate(dataclasses.replace(cfg, mode="Assault"), cgd)
    assert all((r["mode"], r["ruleset"], r["pro_mode"]) == ("Assault", "Default", "Arena") for r in s2["records"])
    assert s2["rules"] == {"Assault/Default": 2}


# ------------------------------------------------------------------------------------------------- rules (mode / ruleset)

@pytest.mark.needs_game_data
def test_rules_flags_reach_the_match_config_and_defaults_are_unchanged(cgd, dataset: Path) -> None:
    from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
    from bloonsim.match.config import MatchConfig

    base = EvalConfig(bot="meta", opponent="br:greedy", maps=("park",), seed=3)
    jobs, metas = build_jobs(base, cgd, 0, 4)
    d = MatchConfig(map_name="park", loadouts=jobs[0].config.loadouts)
    for j, m in zip(jobs, metas):  # no flags: today's defaults, the configs equal to the ones built before the flags
        assert (j.config.mode, j.config.ruleset) == (d.mode, d.ruleset) == (DEFAULT_MODE, DEFAULT_RULESET)
        assert (m.mode, m.ruleset, m.pro_rules) == (DEFAULT_MODE, DEFAULT_RULESET, None)
        assert "mode=" not in repr(m)  # the pinned meta reprs (tests/decision/test_mixture.py) do not move
    arena, ametas = build_jobs(dataclasses.replace(base, mode="Arena", ruleset="Default"), cgd, 0, 4)
    assert {(j.config.mode, j.config.ruleset) for j in arena} == {("Arena", "Default")}
    assert [m.seed for m in ametas] == [m.seed for m in metas]  # only the rules change
    pro, pmetas = build_jobs(dataclasses.replace(base, opponent="pro", dataset=str(dataset)), cgd, 0, 4)
    assert {(j.config.mode, j.config.ruleset) for j in pro} == {("Arena", "Default")}
    assert all(m.pro_rules == ("Arena", "Default") for m in pmetas)
    # the pro slot keeps its recorded powers under the record's rules (Arena Default: free choice, up to 3)
    for j, m in zip(pro, pmetas):
        # Arena/Default forces no powers: the bot gets the three boosts its PowerPolicy uses
        assert tuple(j.config.loadouts[m.bot_side].powers) == BOT_POWERS == m.bot_powers
        opp = 1 - m.bot_side
        want = POWERS if dict(j.players[opp].params)["slot"] == 1 else ()
        assert tuple(j.config.loadouts[opp].powers) == want
    nop, nmetas = build_jobs(dataclasses.replace(base, opponent="pro", dataset=str(dataset), bot_powers=()), cgd, 0, 4)
    assert all(j.config.loadouts[m.bot_side].powers == () and m.bot_powers == () for j, m in zip(nop, nmetas))
    own, ometas = build_jobs(dataclasses.replace(base, mode="Arena", ruleset="Default",
                                                 bot_powers=("TowerPower_Boost",)), cgd, 0, 2)
    assert all(j.config.loadouts[m.bot_side].powers == ("TowerPower_Boost",) for j, m in zip(own, ometas))
    forced, fmetas = build_jobs(dataclasses.replace(base, opponent="pro", dataset=str(dataset), mode="Assault",
                                                    ruleset="FreePowerups_BoostsOnly", bot_powers=()), cgd, 0, 2)
    assert {(j.config.mode, j.config.ruleset) for j in forced} == {("Assault", "FreePowerups_BoostsOnly")}
    for j, m in zip(forced, fmetas):  # forcing rules: the forced set (an empty loadout entry, as before)
        assert j.config.loadouts[m.bot_side].powers == () and m.bot_powers == BOT_POWERS
    for m in metas:  # the default rules (BoostsOnly) force the same three: the default configs are unchanged
        assert m.bot_powers == BOT_POWERS
    assert all(j.config.loadouts[m.bot_side].powers == () for j, m in zip(jobs, metas))
    for bad, word in (("mode", "Nope"), ("ruleset", "Nope")):
        with pytest.raises(PoolError, match="Nope"):
            build_jobs(dataclasses.replace(base, **{bad: word}), cgd, 0, 2)
