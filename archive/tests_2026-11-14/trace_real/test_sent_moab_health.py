"""A9: a sent MOAB-class bloon spawns at half top-layer health before DifficultyMOABFullStrengthRound (30), its
children at full health, and from round 30 on a sent one is at full health times the MOAB health ramp
(ROADMAP A9, ES §8.3 step 4, §3.6).

Sim: ``engine.bloons.initial_health`` (``x SENT_MOAB_HEALTH_FACTOR`` for ``sent and round < full strength``; the
ramp ``1 + (round - DifficultyMOABHealthRound) x DifficultyMOABHealthIncreasePerRound`` for MOAB-class above round
31, 0.4 per round), called by ``add_bloon(sent=True)`` for a send and with ``sent=False`` for children.

Evidence (``max_health`` of the bloon in the first frame that lists it; a send starts at the path start, a child at
its parent's distance):

* trace 4 (Sandbox, snowy_castle, round 0; HUD spawns are sends): MOAB 100 (frame 465), BFB 350 (499), ZOMG 2000
  (513); children MOAB 200 (2938), BFB 700 (4744);
* mine (Battles TV): sent MOAB at round 18 on both fields, 100 (20301 field 0, 20422 field 1);
* park (Battles TV): sent MOAB at round 19, 100 (21491 field 1);
* swamp (Battles TV, Speed Bananza): sent ZOMG at full health x the ramp: 5600 = 4000 x 1.4 (round 32, 31201),
  7200 = x 1.8 (round 33, 31432), 8800 = x 2.2 (round 34, 33501); their children BFB 1260 / MOAB 360 (round 33,
  31483 / 31573) and BFB 1540 / MOAB 440 (round 34, 33461 / 33405).

Every MOAB-class bloon of those four traces (499 on swamp) has the sim's sent or unsent value for its round
(:func:`test_every_moab_class_spawn_has_a_sim_value`); no engine change was needed.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import pytest

from tests.trace_real._traces import needs, path

MOAB_CLASS = ("MOAB", "BFB", "ZOMG", "DDT")

#: (trace key, frame, field, bloon, max_health, kind) kind: "sent" (distance 0) or "child"
FRAMES = (
    ("sandbox_snowy_castle", 465, 1, "MOAB", 100.0, "sent"),
    ("sandbox_snowy_castle", 499, 1, "BFB", 350.0, "sent"),
    ("sandbox_snowy_castle", 513, 1, "ZOMG", 2000.0, "sent"),
    ("sandbox_snowy_castle", 2938, 1, "MOAB", 200.0, "child"),
    ("sandbox_snowy_castle", 4744, 1, "BFB", 700.0, "child"),
    ("tv_mine_arena", 20301, 0, "MOAB", 100.0, "sent"),
    ("tv_mine_arena", 20422, 1, "MOAB", 100.0, "sent"),
    ("tv_park_arena", 21491, 1, "MOAB", 100.0, "sent"),
    ("tv_swamp_speed_bananza", 31201, 0, "ZOMG", 5600.0, "sent"),
    ("tv_swamp_speed_bananza", 31432, 1, "ZOMG", 7200.0, "sent"),
    ("tv_swamp_speed_bananza", 33501, 0, "ZOMG", 8800.0, "sent"),
    ("tv_swamp_speed_bananza", 31483, 0, "BFB", 1260.0, "child"),
    ("tv_swamp_speed_bananza", 31573, 0, "MOAB", 360.0, "child"),
    ("tv_swamp_speed_bananza", 33461, 1, "BFB", 1540.0, "child"),
    ("tv_swamp_speed_bananza", 33405, 1, "MOAB", 440.0, "child"),
)


@lru_cache(maxsize=None)
def scan(key: str) -> tuple[Any, tuple[tuple[int, int, int, str, float, float, float], ...]]:
    """(GameData of the trace's rules, every first-seen MOAB-class bloon as (frame, field, round, type, distance,
    health, max_health))."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import bloon_name

    if key == "sandbox_snowy_castle":  # version 1: no setup record; test_verify1_sandbox runs it as Sandbox / Sandbox
        tr, gd = Trace.open(path(key)), load_game_data(None, "Sandbox", "Sandbox")
    else:
        from bloonsim.trace import dataset as DS

        ctx = DS.open_context(path(key))
        tr, gd = ctx.trace, ctx.gd
    seen: list[set[int]] = [set(), set()]
    rnd = [0, 0]
    out = []
    for fr in tr.frames():
        s = fr.slot
        if s not in (0, 1):
            continue
        if fr.round is not None:
            rnd[s] = int(fr.round.get("round", 0))
        for b in fr.bloons:
            if b["id"] in seen[s]:
                continue
            seen[s].add(b["id"])
            name = bloon_name(b["type"])
            if name in MOAB_CLASS and not b["removed"]:
                out.append((fr.tick, s, rnd[s], name, float(b["distance"]), float(b["health"]),
                            float(b["max_health"])))
    return gd, tuple(out)


@pytest.mark.slow
@pytest.mark.parametrize("key,frame,slot,bloon,max_health,kind",
                         [pytest.param(*f, marks=needs(f[0])) for f in FRAMES])
def test_moab_class_health_in_the_trace_and_the_sim(key, frame, slot, bloon, max_health, kind):
    from bloonsim.engine.bloons import initial_health

    gd, rows = scan(key)
    hits = [r for r in rows if r[0] == frame and r[1] == slot and r[3] == bloon]
    assert hits, f"no new {bloon} on field {slot} in frame {frame}"
    _t, _s, rnd, _n, dist, health, mx = hits[0]
    assert mx == max_health and all(r[6] == max_health for r in hits)
    if kind == "sent":
        # first frame of a send: at the path start (a Sandbox HUD spawn already took one tick's step, ES "Verified"
        # verify1), undamaged
        assert dist < 1.0 and health == mx
    else:
        assert dist > 0.0
    assert initial_health(gd, bloon, rnd, sent=(kind == "sent"), freeplay=False) == max_health


@pytest.mark.slow
@pytest.mark.parametrize("key", [pytest.param(k, marks=needs(k)) for k in
                                 ("sandbox_snowy_castle", "tv_mine_arena", "tv_park_arena", "tv_swamp_speed_bananza")])
def test_every_moab_class_spawn_has_a_sim_value(key):
    """No MOAB-class bloon of the trace has a max health outside {sent, unsent} of the sim for its round."""
    from bloonsim.engine.bloons import initial_health

    gd, rows = scan(key)
    assert rows
    bad = [r for r in rows if r[6] not in (initial_health(gd, r[3], r[2], sent=True, freeplay=False),
                                           initial_health(gd, r[3], r[2], sent=False, freeplay=False))]
    assert bad == []
    assert len(rows) == {"sandbox_snowy_castle": 19, "tv_mine_arena": 2, "tv_park_arena": 1,
                         "tv_swamp_speed_bananza": 499}[key]


# ---- unit checks under the target rules (Assault, Boosts Only) -------------------------------------------------------
def test_target_rules_moab_health_constants(gd):
    r = gd.rules
    assert (r.difficulty_moab_full_strength_round, r.difficulty_moab_health_round,
            r.difficulty_moab_health_increase_per_round) == (30, 31, pytest.approx(0.4))


@pytest.mark.parametrize("bloon,rnd,sent,want", [
    ("MOAB", 18, True, 100.0), ("MOAB", 18, False, 200.0), ("MOAB", 29, True, 100.0), ("MOAB", 30, True, 200.0),
    ("BFB", 19, True, 350.0), ("ZOMG", 0, True, 2000.0),
    ("ZOMG", 32, True, 5600.0), ("ZOMG", 33, True, 7200.0), ("ZOMG", 34, True, 8800.0),
    ("BFB", 33, False, 1260.0), ("MOAB", 33, False, 360.0), ("BFB", 34, False, 1540.0), ("MOAB", 34, False, 440.0),
])
def test_sim_spawn_health(gd, bloon, rnd, sent, want):
    from bloonsim.engine.bloons import initial_health

    assert initial_health(gd, bloon, rnd, sent=sent, freeplay=False) == want
