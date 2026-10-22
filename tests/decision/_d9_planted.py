"""The planted headless match of the D9 tests (``tests/decision/test_d9_humanpos.py``): a fresh park match from tick 0
exported with ``trace.sim_export`` as the recorder writes it, with setup records so ``trace.dataset.open_context``
rebuilds its configuration (seed 0, Assault / FreePowerups_BoostsOnly).

Script (engine ticks; measured on the Python engine, 2026-10-21):

* tick 900: player 0 places a Bloonchipper and a Monkey Apprentice, player 1 a Monkey Apprentice only; tick 2300:
  player 0 a second Bloonchipper;
* tick 1900: player 1 sends 14 x RedGroup1, one every 40 ticks ($350 >= max($250, income $250): a D5 rush) at player
  0, who holds it: no life lost;
* frames 4031-4319: player 1 leaks 13 lives to the natural round 4 (no rush against it before): a leak episode;
* tick 4400: player 0 sends 12 x BlueGroup1, one every 30 ticks ($504): player 1 dies at frame 6022 (lethal).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bloonsim.trace import format as F

RULES = ["Default/Default", "Difficulty/Medium", "Modes/Assault", "Modes/FreePowerups", "Modes/BoostsOnly"]
TOWERS = ("Bloonchipper", "MonkeyApprentice", "BananaFarm")
TICKS = 6100
PLACE = {900: [(0, "Bloonchipper", 0), (0, "MonkeyApprentice", 0), (1, "MonkeyApprentice", 0)],
         2300: [(0, "Bloonchipper", 1)]}
#: (sender, bloonset, first tick, count, gap)
RUSHES = ((1, "RedGroup1", 1900, 14, 40), (0, "BlueGroup1", 4400, 12, 30))


def config() -> Any:
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(TOWERS)
    return MatchConfig(map_name="park", loadouts=(lo, lo), seed=0, mode="Assault", ruleset="FreePowerups_BoostsOnly")


def script(delay: dict[tuple[int, str, int], int] | None = None) -> dict[int, list[tuple[int, Any]]]:
    """``{tick: [(player, action)]}``; ``delay[(tick, tower, k)]`` moves that placement (a perturbed replay)."""
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower, SendBloons

    book = load_book()
    out: dict[int, list[tuple[int, Any]]] = {}
    for t, rows in PLACE.items():
        for p, tw, k in rows:
            tt = t + (delay or {}).get((t, tw, k), 0)
            out.setdefault(tt, []).append((p, PlaceTower(tw, *side_spots(book, "park", ("left", "right")[p])[tw][k])))
    for p, bs, t0, n, gap in RUSHES:
        for i in range(n):
            out.setdefault(t0 + i * gap, []).append((p, SendBloons(bs)))
    return out


def export(gd: Any, path: Path, ticks: int = TICKS) -> tuple[Path, Any]:
    """Run the planted match and write it as a trace; returns (path, the finished Match)."""
    from bloonsim.match.match import Match
    from bloonsim.trace.sim_export import SimExporter, install_dead_task_recorder
    from bloonsim.trace.writer import TraceWriter

    m = Match.new(config(), gd)
    sc = script()
    ex = SimExporter(gd, dead=install_dead_task_recorder(m))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "live_online": False, "source": "bloonsim"}}) as w:
        w.records(ex.header_records(m.state))
        for s in (0, 1):
            w.record(F.R_SETUP, {"slot": s, "side": s, "game_mode": F.GAME_MODES.index("Assault"), "game_type": 1,
                                 "difficulty": 1, "map": "park", "rules": RULES, "towers": list(TOWERS),
                                 "powers": []})
        for _ in range(ticks):
            if m.result is not None:
                break
            for p, a in sc.get(m.state.tick, ()):
                m.submit(p, [a], at_tick=m.state.tick)
            m.step()
            for s in (0, 1):
                w.records(_wave_ids(ex.frame_records(m.state, s)))
    return path, m


def _wave_ids(records: list) -> list:
    """The recorder's sent-wave ``id`` (v5: the game's wave serial; ``sim_export`` writes 0 and keeps its serial in
    ``ptr``): the D5 state scan keys the sent waves by id."""
    for t, v in records:
        if t == F.R_WAVE and int(v.get("sent", 0)):
            v["id"] = int(v["ptr"])
    return records
