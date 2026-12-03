"""Strong-mode target scan over real traces (audit item E5, test T5; read-only).

Usage (from a checkout, through the venv runner):
  PYTHONHASHSEED=0 python3 tools/venv_run.py <checkout> tools/trace/scan_strong_ties.py [TRACE ...]
With no TRACE the three Battles TV traces of ``docs/review/python_reference_audit_2026-10-18.md`` are scanned (paths
relative to the traces root, resolved like ``tests.conftest.trace_path``).

Question (E5): the sim's tower Strong mode takes the global maximum of (file RBE, then smaller distToEnd) among the
bloons in range (``engine.targeting.find_target``), while the game's ``CBloonManager::GetStrongestBloon(pos, r)``
@0x100107fbe walks the strength-sorted grid cells and takes, per cell, the first node that beats the best so far by
the live ``BloonCompare_StrengthThenDistance``. The two differ only when two equal-RBE bloons in one cell changed
distance order after the grid rebuild. This scanner looks for real cases.

For every frame, every tower in Strong mode (target-mode flag 0x8) and every weapon slot whose recorded target
(``weapon+0xc8``, found by FindTarget this tick) is set, it rebuilds the candidates from the frame: bloons not removed,
``d^2 <= (range + HitAddon)^2`` (float32, world coordinates, the weapon record's range), accepted by the weapon's
``TargetingFilter`` (resolved spec, the frame's status mask), not camo unless the tower is seen targeting a camo bloon
in the trace, not spawned in this tick (first seen at distance 0: the game adds them in ``CRoundManager::Process``,
after the towers) and not at health 0 unless it is the recorded target (a bloon popped in this tick's TASKS phase is
gone for FindTarget; an instant-damage tower may pop its own target after FindTarget). The sim's pick is the maximum
of (RBE, -distToEnd), distToEnd = route length - distance. Each evaluation is classified:

* ``agree``: the recorded target is the sim's pick;
* ``tie_same_cell``: a different bloon of equal RBE in the same grid cell as the sim's pick (the E5 signature);
* ``tie_other_cell``: equal RBE, different cell (not E5: the cell order cannot explain it);
* ``other``: the recorded target has a different RBE, or is not a candidate by the frame's values (popped or moved
  later in the tick, a range edge, a bloon that left the field).

Frame positions are end-of-tick values, so a bloon knocked back after the towers ran (or a target popped before them)
shows up as ``other`` or a tie; every non-``agree`` row is listed with the values needed to check it by hand.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BATTLES_TV = ("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace",
              "battles_tv/btdb_20261017_170603_park_Arena_m1.btrace",
              "battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
F32 = np.float32


@dataclass
class ScanResult:
    trace: str
    evaluations: int = 0  # (frame, tower, slot) with a recorded target, tower in Strong mode
    shots: int = 0  # shot-counter increments of those weapons
    towers: dict[tuple[int, int], str] = field(default_factory=dict)  # (slot, tower id) -> "Type x/y"
    counts: dict[str, int] = field(default_factory=lambda: {"agree": 0, "tie_same_cell": 0, "tie_other_cell": 0,
                                                            "other": 0})
    #: evaluations where another candidate of the pick's RBE sat in the pick's grid cell (an E5 tie was possible)
    contested: int = 0
    rows: list[dict[str, Any]] = field(default_factory=list)  # every non-agree evaluation


def _cell(x: float, y: float, radius: float) -> int:
    from bloonsim import constants as C

    if F32(radius) > F32(min(C.GRID_CELL_PX)):
        return C.GRID_COLS * C.GRID_ROWS  # the overflow list
    cw, ch = C.GRID_CELL_PX
    cx = min(max(int(math.floor(F32(F32(x) / F32(cw)))), 0), C.GRID_COLS - 1)
    cy = min(max(int(math.floor(F32(F32(y) / F32(ch)))), 0), C.GRID_ROWS - 1)
    return cx * C.GRID_ROWS + cy


def _filter_ok(flt: dict | None, name: str, mask: int) -> bool:
    """``TargetingFilter {Include/Exclude: {BloonType, StatusEffect}}`` on a recorded bloon (type name, status mask),
    the rule of ``engine.targeting.filter_accepts``."""
    from bloonsim.constants import STATUS_FLAGS

    if not flt:
        return True

    def has(statuses: list[str]) -> bool:
        return any(mask & STATUS_FLAGS.get(s, 0) for s in statuses)

    inc, exc = flt.get("Include") or {}, flt.get("Exclude") or {}
    if "BloonType" in inc and name not in inc["BloonType"]:
        return False
    if "StatusEffect" in inc and not has(inc["StatusEffect"]):
        return False
    if "BloonType" in exc and name in exc["BloonType"]:
        return False
    return not ("StatusEffect" in exc and has(exc["StatusEffect"]))


def scan_trace(path: str | Path, game_data_root: Any = None, *, label: str | None = None) -> ScanResult:
    from bloonsim.constants import STATUS_FLAGS, TARGET_MODE_FLAGS
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine import paths
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.setup import resolve_mode_ruleset
    from bloonsim.trace.view import bloon_name
    from bloonsim.unknowns import UnknownsConfig

    strong = TARGET_MODE_FLAGS["Strong"]
    camo_bit = STATUS_FLAGS["Camo"]
    tr = Trace.open(str(path))
    res = ScanResult(trace=label or Path(path).name)
    unk = UnknownsConfig()
    for slot in (0, 1):
        su = tr.setup(slot)
        mode, ruleset, _ = resolve_mode_ruleset(su["game_mode_name"], su["rules"], game_data_root)
        gd = load_game_data(game_data_root, mode, ruleset)
        side = "left" if int(su["side"]) == 0 else "right"
        routes = paths.side_routes(gd, su["map"], side, unk.link_flag_underground_bit)
        lens = {k: F32(r.length) for k, r in routes.items()}
        defs = {n: gd.bloons[n] for n in gd.bloon_order}
        sees_camo: set[int] = set()
        prev_ids: set[int] = set()
        prev_shots: dict[tuple[int, int], int] = {}
        pending: list[tuple] = []
        for fr in tr.frames(slot):
            live = [b for b in fr.bloons if not b["removed"]]
            by_id = {b["id"]: b for b in live}
            fresh = {b["id"] for b in live if b["id"] not in prev_ids and b["distance"] == 0.0}
            for t in fr.towers:
                if t["removed"] or not (t["target_mode"] & strong):
                    continue
                tname = tr.tower_name(t["type"])
                res.towers[(slot, t["id"])] = f"{tname} {t['ul0']}/{t['ul1']}"
                spec_w = gd.resolved(tname, (0,) * t["ul0"] + (1,) * t["ul1"]).weapons
                for w in t["weapons"]:
                    key = (t["id"], w["slot"])
                    if key in prev_shots and w["shots"] > prev_shots[key]:
                        res.shots += w["shots"] - prev_shots[key]
                    prev_shots[key] = w["shots"]
                    tid = int(w["target_id"])
                    if not tid:
                        continue
                    tb = by_id.get(tid)  # None: the target left the frame within the tick
                    if tb is not None and tb["status_mask"] & camo_bit:
                        sees_camo.add(t["id"])
                    ws = spec_w[w["slot"]] if w["slot"] < len(spec_w) else None
                    flt = ws.params.get("TargetingFilter") if ws is not None else None
                    pending.append((fr.tick, slot, t, w, tb, live, fresh, flt))
            prev_ids = set(by_id)
        for tick, slot_, t, w, tb, live, fresh, flt in pending:
            res.evaluations += 1
            r = F32(w["range"])
            tx, ty = F32(t["x"]), F32(t["y"])
            cand = []
            for b in live:
                if b["id"] in fresh:
                    continue
                if b["health"] <= 0 and (tb is None or b["id"] != tb["id"]):
                    continue  # popped in this tick's TASKS phase, before the towers' FindTarget
                name = bloon_name(b["type"])
                d = defs[name]
                if b["status_mask"] & camo_bit and t["id"] not in sees_camo:
                    continue
                if not _filter_ok(flt, name, int(b["status_mask"])):
                    continue
                dx, dy = F32(F32(b["x"]) - tx), F32(F32(b["y"]) - ty)
                rr = F32(r + F32(d.hit_addon))
                if not math.isinf(float(r)) and F32(dx * dx + dy * dy) > F32(rr * rr):
                    continue
                d2e = F32(lens.get(int(b["path_index"]), F32(0.0)) - F32(b["distance"]))
                cand.append((int(d.rbe), float(d2e), b, name, float(d.radius)))
            if not cand:
                pick = None
            else:
                pick = min(cand, key=lambda c: (-c[0], c[1]))
                pcell = _cell(pick[2]["x"], pick[2]["y"], pick[4])
                if any(c is not pick and c[0] == pick[0] and _cell(c[2]["x"], c[2]["y"], c[4]) == pcell
                       for c in cand):
                    res.contested += 1
            if pick is not None and tb is not None and pick[2]["id"] == tb["id"]:
                res.counts["agree"] += 1
                continue
            rec = next((c for c in cand if tb is not None and c[2]["id"] == tb["id"]), None)
            kind = "other"
            if rec is not None and pick is not None and rec[0] == pick[0]:
                same = _cell(rec[2]["x"], rec[2]["y"], rec[4]) == _cell(pick[2]["x"], pick[2]["y"], pick[4])
                kind = "tie_same_cell" if same else "tie_other_cell"
            res.counts[kind] += 1
            res.rows.append({
                "tick": tick, "slot": slot_, "tower": t["id"], "weapon": w["slot"], "kind": kind,
                "recorded": None if tb is None else (tb["id"], bloon_name(tb["type"]), round(tb["distance"], 3),
                                                    tb["health"], rec is not None),
                "sim_pick": None if pick is None else (pick[2]["id"], pick[3], round(pick[2]["distance"], 3),
                                                      pick[2]["health"]),
                "n_candidates": len(cand),
            })
    return res


def main(argv: list[str]) -> int:
    from bloonsim.data.locate import try_find_game_data_root
    from tests.conftest import trace_path

    names = argv or list(BATTLES_TV)
    root = try_find_game_data_root()
    total = {"evaluations": 0, "shots": 0}
    for name in names:
        res = scan_trace(trace_path(name), root, label=name)
        total["evaluations"] += res.evaluations
        total["shots"] += res.shots
        print(f"{name}: Strong towers {res.towers or 'none'}; evaluations {res.evaluations}, shots {res.shots}, "
              f"contested {res.contested}, {res.counts}")
        for row in res.rows[:40]:
            print("   ", row)
        if len(res.rows) > 40:
            print(f"    ... {len(res.rows) - 40} more")
    print(f"total: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
