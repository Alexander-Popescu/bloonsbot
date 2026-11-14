"""WS1: GameData memoization, fingerprint, digest, speed (WORK_BREAKDOWN §2 WS1 "Meta")."""

from __future__ import annotations

import time

import pytest

from bloonsim.data.gamedata import build_game_data, compute_fingerprint, load_game_data
from bloonsim.data.upgrades import ResolutionPolicy, legal_sequences


def test_load_is_memoized(gd, game_data_root):
    assert load_game_data(game_data_root) is gd
    assert load_game_data() is gd  # located the same root


@pytest.mark.needs_game_data
def test_fingerprint_stable(gd, game_data_root):
    assert len(gd.fingerprint) == 64
    assert compute_fingerprint(game_data_root) == gd.fingerprint == compute_fingerprint(game_data_root)


@pytest.mark.needs_game_data
def test_fresh_build_is_fast_and_equal(gd, game_data_root):
    t0 = time.perf_counter()
    fresh = build_game_data(game_data_root)
    assert time.perf_counter() - t0 < 5.0
    assert fresh.digest() == gd.digest() and fresh.fingerprint == gd.fingerprint


def test_digest_unchanged_after_resolving_everything(gd):
    before = gd.digest()
    for policy in (ResolutionPolicy(), ResolutionPolicy(swap_replay="replay"), ResolutionPolicy(swap_replay="rebuild")):
        for t in gd.player_towers:
            for s in legal_sequences(gd, t):
                gd.resolved(t, s, policy)
    for name, _, _ in gd.map_list:
        gd.map(name)
    assert gd.digest() == before


def test_summary(gd):
    s = gd.summary(known_task_types={"Projectile", "Damage"})
    assert (s["bloons"], s["sends"], s["rounds"], s["player_towers"], s["maps"]) == (14, 25, 44, 22, 66)
    assert s["fingerprint"] == gd.fingerprint
    assert "Projectile" in s["task_types"] and "AreaOfEffect" in s["unknown_task_types"]
    assert "Projectile" not in s["unknown_task_types"]


def test_map_loaded_once(gd):
    assert gd.map("park") is gd.map("park")
    with pytest.raises(KeyError):
        gd.map("no_such_map")
