"""Session P, powers and the Heli on an authoritative online client (ROADMAP A7, A11, A14 R8).  [sim-p-audit]

Trace ``tests/trace_real/_traces.py`` ``private_wattle_P1`` (wattle_resorts, Assault + ClassicRules + Private, the
recording client is the guest slot 1; ``private_park_P1`` names the same file). ClassicRules has no Boosts Only
power list: each loadout keeps its own three powers and the global power cooldown is 4.0 s. Local loadout: Monkey
Glue, Eco Boost, Improved Bloon Boost; opponent: Tower Boost, Slow, Bloon Boost. What the trace holds (read from the
trackers' ``uses`` and the frames):

* local uses: Monkey Glue at 9298 (a Track power: the press and the global lock 3.9833 in the use frame, the tasks
  after the tick's phases), Improved Bloon Boost at 17461; Eco Boost unused;
* the opponent used no power (the mirror's three trackers never count), so Tower Boost on the local field, Bloon
  Boost on the opponent's sends and Red Hot Spikes (not in either loadout) are not in this recording;
* the Heli (tower 611, aircraft 612): FollowPlayer 10049-13860 with the v4 movement target recorded every frame
  (the owner's cursor; ``player.cursor_x/y`` holds the cursor only while the mouse button is down, (0, 0) otherwise),
  LockInPlace 13861-13888, Pursuit from 13889 with 239 pursuit changes: 237 step-0 re-picks after a pop and the two
  regrow redirects 16809 (Yellow 4359 -> Pink 4429, step (0.1136, -1.9968)) and 17039 (Red 4476 -> Blue 4479, step
  (1.5871, 1.2170)), the R8 case ([p-pursuit], ``tests/verify/test_heli_pursuit_regrow.py``).

The whole-trace diff (``test_private_wattle_session_p.py``) covers the power windows and the Heli's flight; the tests
here read the facts and skip, with the reason, for what the recording cannot show.
"""

from __future__ import annotations

import math

import pytest

from tests.trace_real._traces import needs, trace

KEY = "private_wattle_P1"
GLUE, ECO, IBB = "TrackPower_MonkeyGlue", "EconomyPower_EcoBoost", "BloonPower_ImprovedBoost"
TB, SLOW, BB, RHS = "TowerPower_Boost", "SabotagePower_Slow", "BloonPower_Boost", "TrackPower_RedHotSpikes"
HELI_AIRCRAFT = 612
FOLLOW_SPAN = (10049, 13860)
PURSUIT_FROM = 13889
REGROW_REDIRECTS = {16809: (4359, 4429), 17039: (4476, 4479)}

pytestmark = needs(KEY)


def _open():  # noqa: ANN202
    from bloonsim.trace.reader import Trace

    p = trace(KEY)
    assert p is not None
    return Trace.open(str(p))


def _local_slot(tr) -> int:  # noqa: ANN001
    slot = (tr.match or {}).get("local_slot")
    assert slot in (0, 1), f"P must be recorded as a player, not spectating (local_slot {slot})"
    return int(slot)


def _uses() -> dict[tuple[int, str], list[int]]:
    from tests.trace_real._powers import power_uses

    out: dict[tuple[int, str], list[int]] = {}
    for frame, s, power in power_uses(trace(KEY)):
        out.setdefault((s, power), []).append(frame)
    return out


def test_loadouts_are_the_lobby_powers_not_boosts_only():
    from tests.trace_real._powers import trace_config

    cfg, gd, offset = trace_config(trace(KEY))
    assert cfg.local_slot == 1 and offset == 1
    assert cfg.loadouts[1].powers == (GLUE, ECO, IBB) and cfg.loadouts[0].powers == (TB, SLOW, BB)
    assert gd.rules.ruleset != "FreePowerups_BoostsOnly"


def test_local_player_used_glue_and_improved_boost_once():
    """A7 under ClassicRules: the local uses are Monkey Glue 9298 and Improved Bloon Boost 17461; the opponent used
    none of its three."""
    uses = _uses()
    assert uses == {(1, GLUE): [9298], (1, IBB): [17461]}


def test_track_power_press_sets_the_global_lock_in_the_use_frame():
    """§9.1: the use frame shows the tracker used (uses 1, elapsed 0) and ``global_cd`` 4.0 - dt (the press and the
    lock before the tick's decrement, the tasks after the phases, [s-late])."""
    from bloonsim.constants import DT
    from bloonsim.trace.view import Names

    tr = _open()
    nm = Names.of_trace(tr)
    slot = _local_slot(tr)
    seen = {}
    for fr in tr.frames(slot):
        if fr.tick in (9297, 9298, 9299):
            seen[fr.tick] = (fr.player["global_cd"],
                             {nm.power(p["key"]): (p["uses"], p["elapsed"]) for p in fr.powers})
        if fr.tick > 9299:
            break
    assert seen[9297][0] == 0.0 and seen[9297][1][GLUE][0] == 0
    assert abs(seen[9298][0] - (4.0 - DT)) < 1e-6 and seen[9298][1][GLUE] == (1, 0.0)
    assert abs(seen[9299][0] - (4.0 - 2 * DT)) < 1e-6


def test_boosts_only_powers_twice_each_not_in_this_recording():
    """The plan's A7 letter (Tower Boost x2 while towers fire, Bloon Boost x2 while a send spawns, Red Hot Spikes x2,
    one pile before camo bloons) needs a Boosts Only lobby or a player who uses them: the private lobby ran
    ClassicRules and the opponent never pressed a power."""
    uses = _uses()
    assert not any(p in (TB, BB, RHS) for _, p in uses)
    pytest.skip("Tower Boost / Bloon Boost / Red Hot Spikes: ClassicRules private lobby (no Boosts Only), Red Hot "
                "Spikes in neither loadout, the opponent used none of its powers; a Boosts Only private match or a "
                "session-T Battles TV trace is needed for the twice-each windows and the RHS camo pile")


def test_heli_follow_player_span_has_the_recorded_target():
    """A11: a FollowPlayer Heli outside Sandbox for 3812 frames with the v4 movement target recorded (the cursor the
    owner's client applied, ``CAircraftManager::Input``); the local ``cursor_x/y`` is only the pressed cursor."""
    from bloonsim.trace import format as F

    tr = _open()
    assert tr.has_aircraft and tr.version >= 4
    slot = _local_slot(tr)
    follow = []
    pressed = 0
    for fr in tr.frames(slot):
        for a in fr.aircraft or []:
            if a["id"] == HELI_AIRCRAFT and int(a["mode"]) == 4:
                follow.append(fr.tick)
                cur = (fr.player or {}).get("cursor_x", 0.0), (fr.player or {}).get("cursor_y", 0.0)
                pressed += cur != (0.0, 0.0)
    assert F.FLIGHT_MODES[4] == "FollowPlayer"
    assert (follow[0], follow[-1], len(follow)) == (*FOLLOW_SPAN, FOLLOW_SPAN[1] - FOLLOW_SPAN[0] + 1)
    assert 0 < pressed < len(follow)  # the mouse was down for part of the span only


def test_pursuit_changes_are_repicks_except_the_two_regrow_redirects():
    """R8 (audit item 1): every pursuit-target change of the Heli in Pursuit is a step-0 re-pick after a pop, except
    when the pursued bloon regrew: then the new target is the regrown bloon (one layer up, same distance, new id)
    and the Heli flew that frame (``SPursuitInfo::HandleEvent(CBloonUpgradedEvent)``)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.view import bloon_name

    children = {n: set(d.children) for n, d in load_game_data(None).bloons.items()}
    tr = _open()
    slot = _local_slot(tr)
    prev_air: dict | None = None
    prev_b: dict[int, dict] = {}
    moved: dict[int, tuple[int, int, float, float]] = {}
    still = 0
    for fr in tr.frames(slot):
        cur_b = {b["id"]: b for b in fr.bloons if not b["removed"]}
        a = next((x for x in fr.aircraft or [] if x["id"] == HELI_AIRCRAFT), None)
        if a is not None and prev_air is not None and int(a["mode"]) == 32 and a["pursuit_id"] != prev_air["pursuit_id"]:
            dx, dy = a["x"] - prev_air["x"], a["y"] - prev_air["y"]
            if dx == 0.0 and dy == 0.0:
                still += 1
            else:
                moved[fr.tick] = (prev_air["pursuit_id"], a["pursuit_id"], round(dx, 4), round(dy, 4))
                ob, nb = prev_b.get(prev_air["pursuit_id"]), cur_b.get(a["pursuit_id"])
                assert ob is not None and nb is not None and nb["id"] not in prev_b and ob["id"] not in cur_b
                # the regrown bloon takes the old one's distance after its move of that tick (bloons move, then the
                # regrow timers run): one tick of the old bloon's speed ahead of its previous frame
                assert nb["path_index"] == ob["path_index"] and 0.0 <= nb["distance"] - ob["distance"] <= 3.0
                assert bloon_name(ob["type"]) in children[bloon_name(nb["type"])]  # one layer up: a regrow
        prev_air = a if a is not None else prev_air
        prev_b = cur_b
    assert {t: v[:2] for t, v in moved.items()} == REGROW_REDIRECTS
    assert moved[16809][2:] == (0.1136, -1.9968) and moved[17039][2:] == (1.5871, 1.217)
    assert still == 237


def test_regrow_redirect_step_is_the_pursuit_step_toward_the_new_bloon():
    """16809: the Heli's step from (367.4485, 296.2026) is the Pursuit step toward the Pink 4429's position in that
    frame (331.891, 29.514), not toward the old Yellow's last position: the redirect happened before UpdateMotion."""
    from bloonsim.constants import DT
    from bloonsim.engine import aircraft as air
    from bloonsim.f32 import f32

    tr = _open()
    slot = _local_slot(tr)
    F = {}
    for fr in tr.frames(slot):
        if fr.tick in (16808, 16809):
            F[fr.tick] = fr
        if fr.tick > 16809:
            break
    a0 = next(x for x in F[16808].aircraft if x["id"] == HELI_AIRCRAFT)
    a1 = next(x for x in F[16809].aircraft if x["id"] == HELI_AIRCRAFT)
    pink = next(b for b in F[16809].bloons if b["id"] == 4429)
    assert a0["pursuit_id"] == 4359 and a1["pursuit_id"] == 4429
    x0, y0 = f32(a0["x"]), f32(a0["y"])
    vx, vy = f32(f32(pink["x"]) - x0), f32(f32(pink["y"]) - y0)
    ln = f32(math.sqrt(f32(f32(vx * vx) + f32(vy * vy))))
    c = min(max(float(f32(air.PURSUIT_STANDOFF - ln)), air.PURSUIT_CLAMP_LO), air.PURSUIT_CLAMP_HI)
    m = f32(f32(1.0 / c) * air.PURSUIT_FACTOR)
    vx, vy = f32(m + vx), f32(m + vy)
    ln = f32(math.sqrt(f32(f32(vx * vx) + f32(vy * vy))))
    s = min(float(f32(ln * ln)), float(a1["speed"]))
    want = (f32(x0 + f32(f32(s * f32(f32(DT) * f32(vx / ln))))), f32(y0 + f32(f32(s * f32(f32(DT) * f32(vy / ln))))))
    assert (abs(f32(a1["x"]) - want[0]), abs(f32(a1["y"]) - want[1])) < (1e-3, 1e-3)


@pytest.mark.slow
def test_powers_and_heli_diff_clean(monkeypatch, capsys):
    """The diff through the Glue window, the whole Heli flight and the Improved Boost use (to frame 17900, inside
    the last round, before the game-over frame): no divergence on either slot; the sim applied the two local uses
    in the recorded frames."""
    from tests.trace_real._powers import accepted_power_uses, run_diff_capturing

    end = 17900
    args = [str(trace(KEY)), "--max-ticks", str(end)]
    cap = run_diff_capturing(args, monkeypatch)
    out = capsys.readouterr().out
    assert cap.code == 0, out
    assert "NO DIVERGENCE" in out and "aircraft: compared" in out and "client mode" in out
    sim_uses = sorted((f, p) for f, pl, p in accepted_power_uses(cap.match, cap.report.offset) if pl == 1)
    assert sim_uses == [(9298, GLUE), (17461, IBB)]
