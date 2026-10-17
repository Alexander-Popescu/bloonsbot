"""JSON parsing and bloon definitions: WORK_BREAKDOWN §2 WS1 "JSON", "Bloons"; research/bloons.md §1-4; ES §0."""

from __future__ import annotations

import pytest

from bloonsim.constants import BLOON_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG
from bloonsim.f32 import f32

from . import _oracle

pytestmark = pytest.mark.conformance

ORDER = ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra", "Rainbow", "Ceramic", "MOAB",
         "BFB", "ZOMG")
RBE = {"Red": 1, "Blue": 2, "Green": 3, "Yellow": 4, "Pink": 5, "Black": 11, "White": 11, "Lead": 23, "Zebra": 23,
       "Rainbow": 47, "Ceramic": 104, "MOAB": 616, "BFB": 3164, "ZOMG": 16656}
HP = {**{b: 1 for b in ORDER}, "Ceramic": 10, "MOAB": 200, "BFB": 700, "ZOMG": 4000}
HIT_ADDON = {**{b: 0 for b in ORDER}, "MOAB": 45, "BFB": 65, "ZOMG": 65}
CHILDREN = {"Red": (), "Blue": ("Red",), "Green": ("Blue",), "Yellow": ("Green",), "Pink": ("Yellow",),
            "Black": ("Pink", "Pink"), "White": ("Pink", "Pink"), "Lead": ("Black", "Black"),
            "Zebra": ("Black", "White"), "Rainbow": ("Zebra", "Zebra"), "Ceramic": ("Rainbow", "Rainbow"),
            "MOAB": ("Ceramic",) * 4, "BFB": ("MOAB",) * 4, "ZOMG": ("BFB",) * 4}
SPEED_MULT = {"Red": 1, "Blue": 1.4, "Green": 1.8, "Yellow": 3.2, "Pink": 3.5, "Black": 1.8, "White": 2.0,
              "Lead": 1.2, "Zebra": 1.8, "Rainbow": 2.2, "Ceramic": 2.5, "MOAB": 1, "BFB": 0.25, "ZOMG": 0.18}
RADIUS = {"Red": 10.4, "Blue": 11.05, "Green": 11.7, "Yellow": 12.35, "Pink": 13, "Black": 9.75, "White": 9.75,
          "Lead": 10, "Zebra": 10, "Rainbow": 13, "Ceramic": 13, "MOAB": 30, "BFB": 40, "ZOMG": 45}
_NON_MOAB_IMM = {"Juggernaut", "MOABMauler", "Foam"}
DAMAGE_IMMUNITY = {
    **{b: _NON_MOAB_IMM for b in ("Red", "Blue", "Green", "Yellow", "Pink", "Rainbow")},
    "Black": _NON_MOAB_IMM | {"Explosive"}, "White": _NON_MOAB_IMM | {"Ice"},
    "Lead": {"Piercing", "Fire", "Juggernaut", "MOABMauler"}, "Zebra": _NON_MOAB_IMM | {"Ice", "Explosive"},
    "Ceramic": {"MOABMauler", "Foam"}, **{b: {"Juggernaut", "Foam"} for b in ("MOAB", "BFB", "ZOMG")},
}
MOAB_STATUS_IMMUNITY = {"Slow", "Ice", "Glue", "Napalm", "Regen", "Camo", "MoveToPath", "TempestTornado", "Stun",
                        "Permafrost", "IceShards", "ViralFrost", "AbsoluteZero"}


# ---------------------------------------------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------------------------------------------

LENIENT_SAMPLES = [
    ('{"a": "http://x/y", // comment\n "b": 1,}', {"a": "http://x/y", "b": 1}),
    ('{"s": "a//b/*c*/d"}', {"s": "a//b/*c*/d"}),
    ('/* lead */ {"a": [1, 2, 3,], /* mid */ "b": {"c": true,},}', {"a": [1, 2, 3], "b": {"c": True}}),
    ('{"a": 1, "a": 2}', {"a": 2}),  # duplicate keys: last wins (MonkeySub/MonkeySubPulse.weapon)
    ('﻿{"a": "q\\"//"}', {"a": 'q"//'}),
]


@pytest.mark.parametrize("text,expected", LENIENT_SAMPLES)
def test_jsonc_lenient(text, expected):
    from bloonsim.data import jsonc

    assert jsonc.loads(text) == expected


@pytest.mark.needs_game_data
def test_every_json_file_parses(game_data_root):
    """WS1: every JSON-format file under game_data/Assets/JSON parses (0 failures), and agrees with the oracle."""
    from bloonsim.data import jsonc

    files = list(_oracle.iter_json_files(game_data_root))
    assert len(files) > 3000
    failures = []
    mismatches = []
    for p in files:
        try:
            v = jsonc.load(p)
        except NotImplementedError:
            raise
        except Exception as e:  # noqa: BLE001
            failures.append(f"{p.relative_to(game_data_root)}: {e!r}"[:200])
            continue
        if p.suffix != ".json" and v != _oracle.load(p):
            mismatches.append(str(p.relative_to(game_data_root)))
    assert failures == []
    assert mismatches == []


@pytest.mark.needs_game_data
def test_oracle_parses_every_json_file(game_data_root):
    bad = []
    for p in _oracle.iter_json_files(game_data_root):
        try:
            _oracle.load(p)
        except Exception as e:  # noqa: BLE001
            bad.append((p.name, repr(e)))
    assert bad == []


# ---------------------------------------------------------------------------------------------------------------
# Bloons: raw files vs research (runs without WS1)
# ---------------------------------------------------------------------------------------------------------------


def test_raw_bloon_cachelist(raw):
    files = raw("BloonDefinitions/CacheList.json")["Files"]
    assert "TestBloon.bloon" not in files
    assert "MOAB.bloon" not in files  # absent from CacheList but loaded anyway (rounds.md OQ 7)
    assert len(files) == 13


@pytest.mark.parametrize("name", ORDER)
def test_raw_bloon_matches_research(raw, name):
    d = raw(f"BloonDefinitions/{name}.bloon")
    assert d["RBE"] == RBE[name]
    assert d["InitialHealth"] == HP[name]
    assert d.get("HitAddon", 0) == HIT_ADDON[name]
    assert tuple(c.removesuffix(".bloon") for c in d["ChildBloons"]) == CHILDREN[name]
    assert (d["BaseSpeed"], d["SpeedMultiplier"]) == (70, SPEED_MULT[name])
    assert set(d["DamageImmunity"]) == DAMAGE_IMMUNITY[name]
    rbe_rec = d["InitialHealth"] + sum(RBE[c] for c in CHILDREN[name])
    assert rbe_rec == d["RBE"]


# ---------------------------------------------------------------------------------------------------------------
# WS1: BloonDef
# ---------------------------------------------------------------------------------------------------------------


def test_bloon_set_and_order(gd):
    assert set(gd.bloons) == set(ORDER)
    assert "TestBloon" not in gd.bloons
    assert tuple(gd.bloon_order) == ORDER
    assert list(gd.bloon_order) == sorted(ORDER, key=lambda b: BLOON_TYPE_FLAGS[b])


@pytest.mark.parametrize("name", ORDER)
def test_bloon_def(gd, name):
    b = gd.bloons[name]
    assert b.name == name
    assert b.rbe == RBE[name]
    assert b.initial_health == HP[name]
    assert b.hit_addon == HIT_ADDON[name] * 0.625  # [merge] world units: HitAddon x 0.625 at load (ES §1.5)
    assert tuple(b.children) == CHILDREN[name]
    # BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3): file 70 -> 45 world units/s
    assert (b.base_speed, b.speed_multiplier) == (pytest.approx(70 * 9 / 14), pytest.approx(SPEED_MULT[name]))
    assert b.radius == pytest.approx(RADIUS[name], abs=1e-4)
    assert set(b.damage_immunity) == DAMAGE_IMMUNITY[name]
    assert b.is_moab_class == (BLOON_TYPE_FLAGS[name] >= MOAB_CLASS_MIN_FLAG)
    assert b.can_go_underground == (not b.is_moab_class)
    if b.is_moab_class:
        assert MOAB_STATUS_IMMUNITY <= set(b.status_immunity)


@pytest.mark.parametrize("name", ORDER)
def test_bloon_rbe_recursion_equals_file(gd, name):
    b = gd.bloons[name]
    assert b.initial_health + sum(gd.bloons[c].rbe for c in b.children) == b.rbe


def test_radius_defaults_to_scale_times_13(game_data_root, tmp_path):
    """ES §0: SBloonInfo+0x38 Radius defaults to Scale x 13 when absent. Every 6.24 file has a Radius, so the
    default is checked on a copy of the bloon folder with Red's Radius removed (Red Scale 0.8 -> 10.4)."""
    import json

    from bloonsim.data.bloons import load_bloons

    src = game_data_root / "BloonDefinitions"
    dst = tmp_path / "BloonDefinitions"
    dst.mkdir()
    for f in src.iterdir():  # copy contents only (the game files are read-only; never touch them)
        if f.is_file():
            (dst / f.name).write_bytes(f.read_bytes())
    red = _oracle.load(dst / "Red.bloon")
    red.pop("Radius")
    (dst / "Red.bloon").write_text(json.dumps(red))
    defs, _ = load_bloons(tmp_path)
    assert defs["Red"].radius == pytest.approx(f32(0.8 * 13), abs=1e-4)
    # (the default of Scale itself when absent is UNKNOWN, bloons.md §1; not asserted)
