"""A stand-in plan per map side, until the optimiser writes them: the best ladder game of that map side, its accepted
actions up to its first sale or Tower Boost (where it starts reacting to its opponent) as plan steps
(``bloonsim/decision_core/plan.py``).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/plan_from_ladder.py --version nh-wiz [--round 1]

Best = the largest ``20 x lives + liquid + 5 x farm rate`` of the bot's last snapshot (the ladder's W, near horizon),
among the games whose bot towers are the bot's loadout. Writes ``bloonsim/decision_core/plans/<map>.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.append(p)

KIND = {"PlaceTower": "buy", "UpgradeTower": "upgrade", "SellTower": "sell", "SetTargeting": "target",
        "SendBloons": "eco", "ActivatePower": "power"}


def steps_of(g: dict, gd) -> list:  # noqa: ANN001
    """The accepted actions of one ladder game as plan steps. A tower id is bound to its placement by order (ids
    grow with placements)."""
    from bloonsim.decision_core.plan import Step

    rows = [r for r in g["bot_actions"] if r[6] and r[2] in KIND]
    spot: dict[int, tuple[float, float]] = {}
    for typ in {r[3] for r in rows if r[2] == "PlaceTower"}:
        placed = [r for r in rows if r[2] == "PlaceTower" and r[3] == typ]
        ids = sorted({int(r[4]) for r in rows if r[2] in ("UpgradeTower", "SellTower", "SetTargeting") and r[3] == typ})
        spot.update({i: (float(r[4]), float(r[5])) for i, r in zip(ids, placed)})
    out, tiers, income = [], {}, float((g.get("start") or {}).get("income", [250.0, 250.0])[int(g["bot_slot"])])
    for tick, rnd, name, what, a, b, _ok in rows:
        if name == "SellTower" or what == "TowerPower_Boost":
            break  # that game's reaction to its opponent starts here: the quiet plan ends before it
        start = int((g.get("round_ticks") or {}).get(str(int(rnd)), 0))
        kw = {"kind": KIND[name], "round": int(rnd), "offset": max(0, int(tick) - start)}
        if name == "PlaceTower":
            kw.update(tower=what, spot=(float(a), float(b)))
        elif name == "SendBloons":
            income += float(gd.send(what).income_change)
            kw.update(what=what, income=round(income, 2))
            if out and out[-1].kind == "eco" and out[-1].what == what:
                out.pop()
        elif name == "ActivatePower":
            kw.update(what=what, spot=None if a is None else (float(a), float(b)))
        else:
            if int(a) not in spot:
                break  # a tower this game did not place in order: the plan ends before it
            kw.update(tower=what, spot=spot[int(a)])
            if name == "UpgradeTower":
                tiers[(int(a), int(b))] = tiers.get((int(a), int(b)), 0) + 1
                kw.update(path=int(b), tier=tiers[(int(a), int(b))])
            elif name == "SetTargeting":
                kw.update(what=str(b))
        out.append(Step(**kw))
    return out


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.league.game import BOT_TOWERS

    from ladder_lib.game import _fixture
    from ladder_lib.params import out_dir

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", required=True, help="the ladder result folder's name")
    ap.add_argument("--round", type=int, default=1, dest="k")
    a = ap.parse_args(argv)
    gd = load_game_data()
    best: dict[tuple[str, str], tuple[float, dict]] = {}
    for f in sorted(out_dir(a.version, "own", a.k).glob("*.ladder.json")):
        g = json.loads(f.read_text(encoding="utf-8"))
        snaps = g.get("snaps") or {}
        if g.get("crash") or not snaps or tuple(g.get("bot_towers") or ()) != tuple(BOT_TOWERS):
            continue
        s = snaps[max(snaps, key=int)]["bot"]
        side = "right" if str(_fixture(g["fid"])["seat_row"]["side"]) == "left" else "left"
        w = 20.0 * s["lives"] + float(s["liquid"]) + 5.0 * float(s["farm_rate"] or 0.0)
        if (g["map"], side) not in best or w > best[(g["map"], side)][0]:
            best[(g["map"], side)] = (w, g)
    for (m, side), (w, g) in sorted(best.items()):
        steps = steps_of(g, gd)
        P.save(m, side, steps)
        print(f"{m} {side}: {len(steps)} steps from {g['fid']} (W {w:.0f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
