"""WS1: bloons, sends, rounds (WORK_BREAKDOWN §2 WS1)."""

from __future__ import annotations

import pytest

from bloonsim.constants import BLOON_TYPE_FLAGS

RBE = {"Red": 1, "Blue": 2, "Green": 3, "Yellow": 4, "Pink": 5, "Black": 11, "White": 11, "Lead": 23, "Zebra": 23,
       "Rainbow": 47, "Ceramic": 104, "MOAB": 616, "BFB": 3164, "ZOMG": 16656}


@pytest.mark.conformance
def test_bloon_set_and_rbe(gd):
    assert set(gd.bloons) == set(RBE) and "TestBloon" not in gd.bloons
    for name, b in gd.bloons.items():
        assert b.rbe == RBE[name]
        assert b.rbe == b.initial_health + sum(gd.bloons[c].rbe for c in b.children)  # recursion == file value


@pytest.mark.conformance
def test_bloon_health_hitaddon_radius(gd):
    hp = {n: b.initial_health for n, b in gd.bloons.items()}
    assert (hp["Ceramic"], hp["MOAB"], hp["BFB"], hp["ZOMG"]) == (10, 200, 700, 4000)
    for n, b in gd.bloons.items():
        assert b.hit_addon == {"MOAB": 45, "BFB": 65, "ZOMG": 65}.get(n, 0) * 0.625  # ES §1.5 world units
        if "Radius" not in b.raw:
            assert b.radius == b.raw.get("Scale", 1.0) * 13
    assert gd.bloons["MOAB"].is_moab_class and not gd.bloons["Ceramic"].is_moab_class
    assert gd.bloons["Ceramic"].can_go_underground and not gd.bloons["MOAB"].can_go_underground
    assert gd.bloons["Zebra"].children == ("Black", "White")
    assert "Explosive" in gd.bloons["Black"].damage_immunity


def test_bloon_order_follows_type_flags(gd):
    assert gd.bloon_order == ("Red", "Blue", "Green", "Yellow", "Pink", "Black", "White", "Lead", "Zebra",
                              "Rainbow", "Ceramic", "MOAB", "BFB", "ZOMG")
    assert list(gd.bloon_order) == sorted(gd.bloon_order, key=BLOON_TYPE_FLAGS.__getitem__)
    assert tuple(gd.bloons) == gd.bloon_order


@pytest.mark.conformance
def test_sends(gd):
    assert len(gd.sends) == 25
    assert gd.sends[0].name == "RedGroup1" and gd.sends[-1].name == "ZOMGGroup1"
    assert [s.menu_index for s in gd.sends] == list(range(25))
    r = gd.rules
    red = gd.send("RedGroup1")
    assert (red.bloon, red.quantity, red.interval, red.cost, red.income_change) == ("Red", 8, 0.1, 25, 1)
    assert red.effective_unlock_round(r) == 2
    blue = gd.send("BlueGroup1")
    assert (blue.cost, blue.income_change, blue.effective_unlock_round(r)) == (42, 1.7, 4)
    cer = gd.send("CeramicGroup1")
    assert (cer.cost, cer.income_change, cer.effective_unlock_round(r)) == (450, -5, 18)
    zomg = gd.send("ZOMGGroup1")
    assert (zomg.cost, zomg.income_change, zomg.effective_unlock_round(r)) == (10000, -450, 24)
    with pytest.raises(KeyError):
        gd.send("NoSuchSend")


@pytest.mark.conformance
def test_round_rbe(gd):
    assert [r.index for r in gd.rounds] == list(range(44))
    assert gd.rounds[0].waves == ()
    rbe = {n: b.rbe for n, b in gd.bloons.items()}
    assert [gd.rounds[i].base_rbe(rbe) for i in (1, 14, 22, 40, 43)] == [20, 545, 1198, 45648, 16656]
    assert sum(r.base_rbe(rbe) for r in gd.rounds[1:44]) == 277593
    assert [(w.bloon, w.count) for w in gd.rounds[43].waves] == [("ZOMG", 1)]


@pytest.mark.conformance
def test_round_spawn_windows(gd):
    r = gd.rules
    assert gd.rounds[1].spawn_window(r) == pytest.approx(11.675, abs=1e-3)
    assert gd.rounds[23].spawn_window(r) == pytest.approx(52.667, abs=1e-3)
    assert gd.rounds[43].spawn_window(r) == pytest.approx(0.0667, abs=1e-4)
    assert gd.rounds[0].spawn_window(r) == 0.0


def test_wave_timing_is_float32(gd):
    from bloonsim.f32 import f32

    r = gd.rules
    w = gd.rounds[43].waves[0]
    assert w.eff_duration(r) == f32(f32(0.1) * f32(0.666666))  # Duration <= 0.1 clamps to 0.1
    w1 = gd.rounds[1].waves[0]
    times = w1.spawn_times(r)
    assert len(times) == w1.count and times[-1] == pytest.approx(w1.eff_start(r) + w1.eff_duration(r), abs=1e-4)
    assert all(t == f32(t) for t in times)
