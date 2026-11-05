"""[t8-aircraft] Aircraft coverage (docs/decision/OVERHAUL_PLAN_2026-11-05.md T8).

Match 6 placed the Ace at (30, 18), the top-left corner of glacier's left field: ``players.scripted._tower_range``
read 0.0 (the Ace has no weapon of its own: ``gd.resolved("MonkeyAce").weapons == []``), so
``SpotPlanner.choose(..., "coverage", 0.0)`` scored every cell 0 and took the first legal grid cell; the plane's
figure-8 was half off the field. Now the plane's pattern comes from the game data (``AcePlane.tower``:
``AircraftRadius`` 120, ``DefaultFlightPath`` 0 = the engine's vertical figure-8, strafe ``TargetRange`` 87.5), the
coverage score averages the track under the plane over its pattern, every loadout tower has a positive range,
and a zero range never scores every cell 0.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bloonsim.maps_ai import spots as SP
from bloonsim.players import scripted as S

LOADOUTS = Path(S.__file__).resolve().parents[1] / "decision" / "loadouts.json"
#: match 6's Ace spot (left field, side-local) and the live margin
M6_ACE = (30.0, 18.0)
TOWERS = ("MonkeyAce", "BananaFarm", "Bloonchipper", "HeliPilot")


def _loadout_towers() -> list[str]:
    lo = json.loads(LOADOUTS.read_text())
    out: set[str] = set()
    for rows in lo["maps"].values():
        for v in rows.values():
            if isinstance(v, list):
                for row in v:
                    out.update(row.get("towers", []))
    return sorted(out)


def test_every_loadout_tower_has_a_positive_range(gd):
    towers = _loadout_towers()
    assert "MonkeyAce" in towers and "HeliPilot" in towers and len(towers) >= 20
    for t in towers:
        assert S._tower_range(gd, t) > 1.0, t
        assert SP.tower_range(gd, t) > 1.0, t
        assert S._tower_range(gd, t) == SP.tower_range(gd, t), t
    kn = S.GameKnowledge.from_game_data(gd, "glacier", "left", towers)
    assert all(r > 1.0 for r in kn.tower_range.values())
    # every tier of the aircraft towers too (the layout / precompute ranges)
    for t in ("MonkeyAce", "HeliPilot"):
        assert all(r > 0 for r in SP.tier_ranges(gd, t).values()), t


def test_aircraft_ranges_come_from_the_plane(gd):
    assert not gd.resolved("MonkeyAce", ()).weapons  # the cause of match 6's 0.0
    ace = SP.aircraft_reach(gd, "MonkeyAce")
    assert ace.mode == "FollowPath" and ace.reach == 87.5  # strafe; the radial darts fire untargeted
    assert ace.pattern_radius == pytest.approx(120.0)
    assert S._tower_range(gd, "MonkeyAce") == pytest.approx(120.0)
    # the engine's unit path 0 (vertical figure-8) x AircraftRadius 120 around the runway
    assert ace.offsets[:, 0].min() == pytest.approx(-60.0, abs=0.5) and ace.offsets[:, 0].max() == pytest.approx(
        60.0, abs=0.5)
    assert ace.offsets[:, 1].min() == pytest.approx(-120.0, abs=0.5) and ace.offsets[:, 1].max() == pytest.approx(
        120.0, abs=0.5)
    assert np.abs(ace.offsets.mean(axis=0)).max() < 1.0  # centred on the runway
    heli = SP.aircraft_reach(gd, "HeliPilot")
    assert heli.mode == "FollowPlayer" and heli.reach == 78.125 and heli.pattern_radius == 0.0
    assert heli.offsets.tolist() == [[0.0, -15.0]]  # hovers at its movement target, the pad + (0, -15)
    assert S._tower_range(gd, "HeliPilot") == 78.125
    assert SP.aircraft_reach(gd, "DartMonkey") is None
    # a first weapon that hits nothing (the sentry spawner, 0.625) yields to the nail gun
    assert S._tower_range(gd, "MonkeyEngineer") == 81.25


@pytest.mark.parametrize("side", ["left", "right"])
def test_glacier_ace_spot_covers_most_of_the_track(gd, side):
    geom = S.FieldGeometry.from_game_data(gd, "glacier", side, TOWERS)
    assert "MonkeyAce" in geom.aircraft and "HeliPilot" in geom.aircraft
    kn_range = S._tower_range(gd, "MonkeyAce")
    for margin in (0.0, S.SPOT_MARGIN_PX):
        sp = S.SpotPlanner(geom, 4.0, margin=margin)
        p = sp.choose("MonkeyAce", "coverage", kn_range)
        assert p is not None
        share = sp.track_share("MonkeyAce", p)
        assert share >= 0.60, (side, margin, p, share)
        assert sp.track_share("MonkeyAce", M6_ACE) < 0.60 or side == "right"
        assert np.hypot(p[0] - M6_ACE[0], p[1] - M6_ACE[1]) > 40.0
        # the pattern sits on the field: the runway's figure-8 spans y +- 120
        assert 100.0 <= p[1] <= geom.height - 100.0


def test_glacier_left_match6_corner_is_poor(gd):
    sp = S.SpotPlanner(S.FieldGeometry.from_game_data(gd, "glacier", "left", TOWERS), 4.0, margin=S.SPOT_MARGIN_PX)
    old = sp.track_share("MonkeyAce", M6_ACE)
    new = sp.track_share("MonkeyAce", sp.choose("MonkeyAce", "coverage", S._tower_range(gd, "MonkeyAce")))
    assert old < 0.30 and new >= 0.80


def test_pattern_coverage_is_the_time_average_of_the_discs(gd):
    """At one candidate the grid-shifted score equals the direct average over the pattern (offsets rounded to the
    grid) of the track length within the strafe reach."""
    geom = S.FieldGeometry.from_game_data(gd, "glacier", "left", TOWERS)
    sp = S.SpotPlanner(geom, 4.0)
    pc = sp.pattern_coverage("MonkeyAce")
    ar = geom.aircraft["MonkeyAce"]
    off = np.rint(ar.offsets / 4.0) * 4.0
    for i in (0, len(sp.cand) // 3, len(sp.cand) // 2 + 17):
        c = sp.cand[i]
        planes = c[None, :] + off
        d2 = ((planes[:, None, :] - sp.samples[None, :, :]) ** 2).sum(axis=2)
        want = (d2 <= ar.reach ** 2).sum(axis=1).mean() * sp.sample_step
        # [T11] the score is the best of the three flight paths; the default path's own score is the average
        assert sp._offsets_coverage(ar.offsets, float(ar.reach), "coverage")[i] == pytest.approx(want)
        assert pc[i] >= want - 1e-9
    assert sp.pattern_coverage("DartMonkey") is None


def test_zero_range_never_takes_the_first_legal_cell(gd):
    """A coverage request with range 0 (a tower the knowledge lacks) ranks by closeness to the track, not by grid
    order: no corner pick."""
    geom = S.FieldGeometry.from_game_data(gd, "glacier", "left", ("DartMonkey",))
    sp = S.SpotPlanner(geom, 4.0)
    p = sp.choose("DartMonkey", "coverage", 0.0)
    first = next((float(x), float(y)) for (x, y), ok in zip(sp.cand, sp.valid("DartMonkey")) if ok)
    assert p != first
    d = float(np.hypot(sp.samples[:, 0] - p[0], sp.samples[:, 1] - p[1]).min())
    assert d < 20.0
    assert np.array_equal(sp.score("coverage", 0.0), -sp.min_dist())
