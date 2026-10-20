"""ROADMAP A7 (the letter of "each power at least twice") and A11 (a FollowPlayer Heli outside Sandbox), from the
private match recording P1 (``docs/ground_truth/PHASE_A_PLAN_2026-10-19.md`` section 0, session P).

Pending: ``tests/trace_real/_traces.py`` key ``private_park_P1``; every test skips with the session name until the
recording exists. What the session asks for (and these tests check, reading every number from the trace):

* Tower Boost twice while towers fire, Bloon Boost twice while a send spawns, Red Hot Spikes twice, by the local
  (recorded, authoritative) player: :func:`test_p1_local_player_uses_each_power_twice`;
* one Red Hot Spikes pile in front of camo bloons the other account sends (audit R1; ES §9.4 "Camo"):
  :func:`test_p1_red_hot_spikes_hit_a_camo_bloon`;
* a Heli Pilot left in FollowPlayer for about a minute with the mouse over the field, on a v4 recorder (A11):
  :func:`test_p1_heli_follows_the_recorded_cursor`;
* the diff through the end of the second window of each power, the camo hit and the Heli span:
  :func:`test_p1_powers_and_heli_diff_clean` (``@slow``; about 3 s per 1000 ticks on the mine trace). Cash and income
  are not compared here (the opponent's field is a mirror; the economy is ``test_private_park_economy.py``'s).
"""

from __future__ import annotations

import math

import pytest

from tests.trace_real._traces import needs, trace

KEY = "private_park_P1"
TB, BB, RHS = "TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"
#: Tower / Bloon Boost window: 721 modifier updates from the use frame (tests/trace_real/test_tower_boost_window_mine.py)
WINDOW = 721
#: a pile hit counts as a camo hit when every bloon within this distance (game px) of the pile is camo
CAMO_HIT_RADIUS = 20.0
#: shortest FollowPlayer span accepted as "left in FollowPlayer" (frames; the session asks for about a minute)
MIN_FOLLOW_FRAMES = 600

pytestmark = needs(KEY)


def _open():  # noqa: ANN202
    from bloonsim.trace.reader import Trace

    path = trace(KEY)
    assert path is not None
    return Trace.open(str(path))


def _local_slot(tr) -> int:  # noqa: ANN001
    slot = (tr.match or {}).get("local_slot")
    assert slot in (0, 1), f"P1 must be recorded as a player, not spectating (local_slot {slot})"
    return int(slot)


def _local_uses() -> dict[str, list[int]]:
    from tests.trace_real._powers import power_uses

    tr = _open()
    slot = _local_slot(tr)
    out: dict[str, list[int]] = {}
    for frame, s, power in power_uses(trace(KEY)):
        if s == slot:
            out.setdefault(power, []).append(frame)
    return out


def _camo_hit() -> tuple[int, int] | None:
    """(frame, slot) of the first Red Hot Spikes pile pierce loss with only camo bloons within CAMO_HIT_RADIUS."""
    from bloonsim.constants import STATUS_FLAGS

    from tests.trace_real._powers import rhs_piles

    camo = STATUS_FLAGS["Camo"]
    hits: list[tuple[int, int]] = []

    def visit(fr, pile, old) -> None:  # noqa: ANN001
        near = [b for b in fr.bloons if not b["removed"]
                and math.hypot(b["x"] - pile.x, b["y"] - pile.y) <= CAMO_HIT_RADIUS]
        if near and all(b["status_mask"] & camo for b in near):
            hits.append((fr.tick, fr.slot))

    rhs_piles(trace(KEY), visit=visit)
    return min(hits) if hits else None


def _follow_span() -> tuple[int, int] | None:
    """(first, last) frame of the longest run of a local HeliPilot aircraft in FollowPlayer with a recorded cursor."""
    from bloonsim.trace import format as F
    from bloonsim.trace.view import Names

    tr = _open()
    assert tr.has_aircraft, f"P1 must be recorded with the v4 recorder (aircraft records); version {tr.version}"
    slot = _local_slot(tr)
    nm = Names.of_trace(tr)
    best, start, last = None, None, None
    for fr in tr.frames(slot):
        p = fr.player or {}
        cur = p.get("cursor_x")
        on = any(int(a["mode"]) == 4 and nm.tower(a["type"]).startswith("HeliPilot") and not a["removed"]
                 for a in (fr.aircraft or ())) and cur is not None and cur == cur
        if on:
            start = fr.tick if start is None else start
            last = fr.tick
        elif start is not None:
            if best is None or last - start > best[1] - best[0]:
                best = (start, last)
            start = None
    if start is not None and (best is None or last - start > best[1] - best[0]):
        best = (start, last)
    assert F.FLIGHT_MODES[4] == "FollowPlayer"
    return best


def test_p1_local_player_uses_each_power_twice():
    uses = _local_uses()
    assert {p: len(uses.get(p, [])) >= 2 for p in (TB, BB, RHS)} == {TB: True, BB: True, RHS: True}, uses


def test_p1_red_hot_spikes_hit_a_camo_bloon():
    assert _camo_hit() is not None, "no Red Hot Spikes pile lost pierce with only camo bloons near it"


def test_p1_heli_follows_the_recorded_cursor():
    span = _follow_span()
    assert span is not None and span[1] - span[0] + 1 >= MIN_FOLLOW_FRAMES, span


@pytest.mark.slow
def test_p1_powers_and_heli_diff_clean(monkeypatch, capsys):
    from tests.trace_real._powers import accepted_power_uses, run_diff_capturing

    uses = _local_uses()
    hit, span = _camo_hit(), _follow_span()
    assert all(len(uses.get(p, [])) >= 2 for p in (TB, BB, RHS)) and hit is not None and span is not None
    end = max(uses[TB][1] + WINDOW, uses[BB][1] + WINDOW, uses[RHS][1] + 1, hit[0] + 1, span[1])
    args = [str(trace(KEY)), "--ignore", "player.cash", "--ignore", "player.income", "--max-ticks", str(end)]
    cap = run_diff_capturing(args, monkeypatch)
    out = capsys.readouterr().out
    assert cap.code == 0, out
    assert "NO DIVERGENCE" in out and "aircraft: compared" in out
    slot = _local_slot(_open())
    sim_uses = [(f, p) for f, pl, p in accepted_power_uses(cap.match, cap.report.offset) if pl == slot]
    real_uses = sorted((f, p) for p, fs in uses.items() for f in fs if f <= end)
    assert sim_uses == real_uses
