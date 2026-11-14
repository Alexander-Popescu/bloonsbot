"""Positions dataset v6 (bloonsim.trace.positions, SPEC §2.1) and the v6 replay extractor's seeds (bloonsim.replay):
the row schema, one synthetic replay record end to end (rows, calib rows, byte-identical rebuild), the seeds from the
wire to the engine and back off, the banana table."""

from __future__ import annotations

import importlib.util
import json
import struct
from pathlib import Path

import pytest

from bloonsim.match import actions as A
from bloonsim.replay import load_replay
from bloonsim.replay import record as RR
from bloonsim.trace import dataset as DS
from bloonsim.trace import positions as POS
from bloonsim.trace import propos as PP

ROOT = Path(__file__).resolve().parents[2]
ROW_KEYS = {"type", "match_id", "tick", "frame", "round", "player", "map", "side", "boards", "cash", "income", "lives",
            "bank", "farm_rate", "banana_value", "sends", "powers", "abilities", "next", "rush", "fidelity", "native"}


def _synth():
    spec = importlib.util.spec_from_file_location("_pos_synth", ROOT / "tests" / "replay" / "synth.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _replay(d: Path) -> Path:
    """synth's scenario + a host schedule (round 2 at round 1's start, seed 7) + the PD pair, as a dump file
    (tests/replay/test_replay_record.py's ``_dump``)."""
    synth = _synth()
    m = synth.scenario_messages()
    m.append((12.6, 0, synth.ev(13, "dII", 28.66, 2, 7)))
    pd = lambda flag: synth.lstr("PD") + struct.pack("<BB", 3, flag)  # noqa: E731
    m += [(30.2, 1, pd(0)), (30.2, 0, pd(1))]
    m.sort(key=lambda x: x[0])
    d.mkdir(parents=True, exist_ok=True)
    p = d / "DUSYNTH.btdbreplay"
    data = synth.container(m)
    p.write_bytes(data)
    meta = {"format": "btdb-replay-dump", "version": 1, "source": "dylib", "match_id": "DUSYNTH", "map": "Park",
            "players": [{"name": "alice"}, {"name": "bob"}], "created_at_ms": 1793000000000, "room_name": "ZOMG_Club",
            "room_crc": 1234, "room_icon": "rules_zomg", "game_version": "6.24", "size": len(data)}
    (d / "DUSYNTH.btdbreplay.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return p


@pytest.fixture(scope="module")
def synth_rec(tmp_path_factory):
    p = _replay(tmp_path_factory.mktemp("replays"))
    rec, inputs = RR.extract(load_replay(p), p)
    actions, _ref = DS.I.from_json(inputs)
    return rec, actions


@pytest.fixture(scope="module")
def built(synth_rec, tmp_path_factory):
    rec, actions = synth_rec
    out = tmp_path_factory.mktemp("positions_v6")
    entry = POS.build_match(rec, actions, PP.game_data(rec), out=out, report=True)
    return rec, actions, out, entry


def test_v6_record_carries_seeds_and_bananas(synth_rec):
    rec, actions = synth_rec
    assert rec["extractor_version"] == RR.REPLAY_EXTRACTOR_VERSION == 6
    assert rec["host_schedule"] == [[126, 2, 0, 7]]
    places = [a.action for a in actions if isinstance(a.action, A.PlaceTower)]
    assert places and all(p.rng_state == 12345 for p in places)  # synth's event-15 seed
    assert set(rec["bananas"]) == {"0", "1"}
    # bob's BananaFarm stands from round 1 on: a banana row with the dropped bananas, no collects in the synth
    assert any(row[1] > 0 for row in rec["bananas"]["1"].values())


def test_seeds_round_trip_through_the_inputs_file_and_the_engine(synth_rec):
    """[seeds] the inputs JSON keeps PlaceTower.rng_state; the spectator replay applies the build seed to the mirror
    tower and the round seed to RoundState; stripped (seeds off) neither is applied."""
    rec, actions = synth_rec
    back, _ = DS.I.from_json(DS.I.to_json(actions, DS.I.REF_ORDINAL))
    assert [a.action for a in back] == [a.action for a in actions]
    off_rec, off_actions = POS.seedless(rec, actions)
    assert not any(getattr(a.action, "rng_state", None) for a in off_actions)
    assert all(isinstance(a.action, A.PlaceTower) is False or a.action.rng_state is None for a in RR.strip_seeds(actions))
    gd = PP.game_data(rec)
    on = PP.replay_record(rec, actions, gd, [127, 151], resync=True)
    off = PP.replay_record(off_rec, off_actions, gd, [127, 151], resync=True)
    assert on.states[127].round.round_seed == 7 and off.states[127].round.round_seed != 7
    # the build seed on a mirror tower (a spectator match: the record's own configuration)
    assert _placed_rng(PP.record_config(rec, gd), gd, 12345) == 12345
    assert _placed_rng(PP.record_config(rec, gd), gd, None) != 12345


def _placed_rng(cfg, gd, seed):
    """The rng_state of a DartMonkey placed at tick 0 on the first legal spot of slot 0's field (None: refused)."""
    from bloonsim.engine import placement
    from bloonsim.match.match import Match

    m = Match.new(cfg, gd)
    side = m.state.sides[0]
    spot = next((x, y) for y in range(20, 320, 8) for x in range(10, 240, 8)
                if placement.can_place(side, gd, cfg.map_name, "DartMonkey", float(x), float(y)).ok)
    m.submit(0, [A.PlaceTower("DartMonkey", float(spot[0]), float(spot[1]), rng_state=seed)], at_tick=0)
    m.step()
    res = [r for r in m.state.action_results if isinstance(r.action, A.PlaceTower)]
    assert res and res[0].accepted, res
    return m.state.sides[0].towers[res[0].info["tower_id"]].rng_state


def test_place_seed_ignored_on_an_authoritative_field():
    """[seeds] the event-15 seed is a mirror's copy: a participant match seeds its own tower."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig

    gd = load_game_data()
    lo = Loadout(("DartMonkey", "BananaFarm", "NinjaMonkey"), ())
    assert _placed_rng(MatchConfig(map_name="park", loadouts=(lo, lo), seed=0), gd, 12345) != 12345


def test_rows_schema_and_classes(built):
    rec, _actions, out, entry = built
    path = out / f"{rec['match_id']}.jsonl"
    header = POS.read_header(path)
    assert header["schema"] == POS.SCHEMA and header["version"] == POS.SCHEMA_VERSION == 6
    assert header["seeds"] == "on"
    rows = list(POS.iter_rows(path))
    assert rows and len(rows) == entry["rows"] == header["rows"]
    keys = POS.decision_ticks(rec)
    assert [(r["tick"], r["player"]) for r in rows] == keys
    for r in rows:
        assert set(r) == ROW_KEYS
        assert r["next"]["class"] in POS.CLASSES
        assert set(r["fidelity"]) == {"ok", "reasons"}
        for b in r["boards"]["me"] + r["boards"]["them"]:
            assert len(b) == 7 and isinstance(b[0], str)
        assert set(r["sends"]) == {"on_me", "on_them", "in_flight"}
    # every PlaceTower stamp of a player gives that player a row whose next action is it
    for a in rec["actions"]:
        if a["type"] == "PlaceTower":
            row = next(r for r in rows if r["tick"] == a["tick"] and r["player"] == a["p"])
            assert row["next"]["tick"] == a["tick"] and row["next"]["type"] in POS.DECISION_TICK_TYPES
    sends = [r for r in rows if r["next"]["type"] == "SendBloons"]
    assert all(r["next"]["class"] in ("attack", "eco_send") for r in sends)
    # the index entry
    assert entry["fidelity_ok_rows"] <= entry["rows"] and entry["seeds"] == "on"
    assert "first_divergence_tick_off" in entry and entry["extractor_version"] == 6


def test_row_at_matches_the_built_row(built):
    rec, actions, out, _entry = built
    rows = list(POS.iter_rows(out / f"{rec['match_id']}.jsonl"))
    r0 = rows[len(rows) // 2]
    gd = PP.game_data(rec)
    recon = PP.replay_record(rec, actions, gd, [r0["tick"]], resync=True)
    r1 = POS.row_at(rec, recon, r0["tick"], r0["player"], gd)
    assert set(r1) == ROW_KEYS
    for k in ("boards", "cash", "income", "lives", "sends", "powers", "next", "rush", "round"):
        assert r1[k] == r0[k], k


def test_rebuild_is_byte_identical(built, tmp_path):
    rec, actions, out, _entry = built
    POS.build_match(rec, actions, PP.game_data(rec), out=tmp_path)
    name = f"{rec['match_id']}.jsonl"
    assert (tmp_path / name).read_bytes() == (out / name).read_bytes()
    assert (tmp_path / POS.CALIB_DIR / name).read_bytes() == (out / POS.CALIB_DIR / name).read_bytes()


def test_calib_rows_and_index(built):
    rec, _actions, out, entry = built
    rows = list(POS.iter_calib(out))
    assert len(rows) == entry["calib_rows"]
    for r in rows:
        assert r["type"] == "calib" and r["kind"] in ("rush", "natural")
        assert r["fork_kill"] is None or r["fork_kill"] >= 0
        assert r["real"] is not None and r["band"] and r["family"]
    idx = {rec["match_id"]: entry}
    POS.write_index(out, idx)
    assert POS.load_index(out) == json.loads(json.dumps(idx))
    md = POS.fidelity_report(idx)
    assert "first-divergence tick" in md and rec["match_id"] in md


def test_action_class_and_banana_table():
    rush = [{"sender": 0, "tick": 100, "span": 60}]
    assert POS.action_class({"type": "PlaceTower", "tower_type": "BananaFarm", "tick": 1, "p": 0}, rush) == "economy"
    assert POS.action_class({"type": "UpgradeTower", "tower_type": "DartMonkey", "tick": 1, "p": 0}, rush) == "defence"
    assert POS.action_class({"type": "SendBloons", "tick": 130, "p": 0}, rush) == "attack"
    assert POS.action_class({"type": "SendBloons", "tick": 130, "p": 1}, rush) == "eco_send"
    assert POS.action_class({"type": "ActivatePower", "category": "Track", "tick": 1, "p": 0}, rush) == "defence"
    assert POS.action_class({"type": "ActivatePower", "category": "Bloon", "tick": 1, "p": 0}, rush) == "attack"
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    shots, value = RR.banana_drop(gd, "BananaFarm", 0, 0)
    assert shots > 0 and value > 0
    rec = {"rounds": [{"round": 1, "start": [360, 360]}, {"round": 2, "start": [1000, 1000]}],
           "actions": [{"tick": 10, "p": 0, "type": "PlaceTower", "tower": 0, "tower_type": "BananaFarm"}],
           "counts": {"0": {"1": {"CollectAt": int(shots) // 2}}, "1": {}}}
    t = RR.banana_table(rec, gd)
    c, n, share, v = t["0"]["1"]
    assert c == int(shots) // 2 and n == shots and share == pytest.approx(min(1.0, c / n), abs=1e-4)
    assert v == pytest.approx(value * share, abs=0.05)
    assert t["1"] == {}
