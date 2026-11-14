"""WS1: lenient JSON and mode/ruleset layering (WORK_BREAKDOWN §2 WS1 "Rules", "JSON")."""

from __future__ import annotations

import pytest

from bloonsim.data import jsonc
from bloonsim.data.rules import RulesInfo, UnknownRuleset, compose_rules, mode_file_stack

JSON_SUFFIXES = {".json", ".bloon", ".mode", ".rounds", ".ruleset", ".bloonset", ".upgrades", ".map", ".props",
                 ".path", ".tower", ".power", ".weapon"}


def test_jsonc_comments_strings_and_trailing_commas():
    text = '''﻿{
        // a line comment
        "url": "http://example.com//path", /* block */ "sprite": "a/*b*/c.json",
        "esc": "quote \\" // still string",
        "list": [1, 2, 3,],
        "dup": 1, "dup": 2,
    }'''
    d = jsonc.loads(text)
    assert d["url"] == "http://example.com//path"
    assert d["sprite"] == "a/*b*/c.json"
    assert d["esc"] == 'quote " // still string'
    assert d["list"] == [1, 2, 3]
    assert d["dup"] == 2


def test_jsonc_strict_fast_path():
    assert jsonc.loads('{"a": [1, {"b": null}]}') == {"a": [1, {"b": None}]}
    assert jsonc.loads('"// not a comment"') == "// not a comment"


@pytest.mark.needs_game_data
def test_every_json_file_parses(game_data_root):
    parsed, failures, binary = 0, [], []
    for p in sorted(game_data_root.rglob("*")):
        if not p.is_file() or p.suffix not in JSON_SUFFIXES:
            continue
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            binary.append(p.relative_to(game_data_root).as_posix())  # not JSON-format (encrypted blobs)
            continue
        try:
            jsonc.loads(text)
            parsed += 1
        except ValueError as e:
            failures.append((p.relative_to(game_data_root).as_posix(), str(e)[:80]))
    assert failures == []
    assert parsed > 3500
    assert all(b.startswith("SKUCache/") for b in binary), binary


@pytest.mark.needs_game_data
def test_mode_file_stack(game_data_root):
    assert mode_file_stack(game_data_root, "Assault", "FreePowerups_BoostsOnly") == (
        "Default/Default.mode", "Difficulty/Medium.mode", "Modes/Assault.mode", "Modes/FreePowerups.mode",
        "Modes/BoostsOnly.mode")
    with pytest.raises(UnknownRuleset):
        mode_file_stack(game_data_root, "Assault", "NoSuchRuleset")


@pytest.mark.conformance
def test_rules_assault_boosts_only(gd):
    r: RulesInfo = gd.rules
    assert r.files == ("Default/Default.mode", "Difficulty/Medium.mode", "Modes/Assault.mode",
                       "Modes/FreePowerups.mode", "Modes/BoostsOnly.mode")
    # economy
    assert (r.start_cash, r.start_lives, r.give_cash_amount, r.give_cash_timer) == (650, 150, 250, 6.0)
    assert (r.min_give_cash_amount, r.max_give_cash_amount, r.sell_price_modifier) == (0, -1, 0.8)
    # rounds
    assert r.initial_round_delay == 6 and r.pause_between_rounds is True and r.bloon_spawn_time_mul == 0.666666
    # sends
    assert r.bloon_unlock_round_offset == 2
    assert (r.camo_unlock_round, r.camo_cost_mod, r.regen_unlock_round, r.regen_cost_mod) == (12, 2.2, 8, 1.8)
    # powers
    assert r.power_energy_cost == 0 and r.power_global_cooldown == 0.0
    assert r.source("power_global_cooldown") == "Modes/BoostsOnly.mode"
    assert r.maximum_powers == 3
    assert r.forced_powers == ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
    assert r.banned_powers == ()
    # difficulty layer
    assert r.target_round == 43 and r.source("target_round") == "Difficulty/Medium.mode"
    assert r.speed_modifier == 0.05 and r.source("speed_modifier") == "Difficulty/Medium.mode"


def test_rules_types_and_provenance(gd):
    r = gd.rules
    assert isinstance(r.start_lives, int) and isinstance(r.start_cash, float)
    assert isinstance(r.pause_between_rounds, bool)
    assert r.round_files == ("Default/Default.rounds", "Difficulty/Medium.mode")  # appended, not replaced
    assert r.raw["Rules"]["BloonSendQueueSize"] == 5  # untyped keys stay in raw
    assert r.sources["Rules.GiveCashAmount"] == "Modes/Assault.mode"
    assert r.mode == "Assault" and r.ruleset == "FreePowerups_BoostsOnly"


@pytest.mark.needs_game_data
def test_other_ruleset_layers(game_data_root):
    d = compose_rules(game_data_root, "Assault", "Default")
    assert d.power_global_cooldown == 4.0 and d.source("power_global_cooldown") == "Default/Default.mode"
    assert d.banned_powers == ("TowerPower_MegaBoost", "BloonPower_MegaBoost")
