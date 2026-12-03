"""Forecast against the game, from a ladder game's round-2 state: the game replayed (both sides' recorded actions at
their ticks); at each think of its decision log the logged base-fork loss (1200 ticks), the base fork recomputed on
the replay (``react.defend``'s first row), the base fork cut at the game's end, the fork with our real purchases of
the window issued at their ticks, the replay without his actions of the window, and the replay (the game).

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/fc_check.py <game.ladder.json> [--from 2]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


def act(row: list) -> object:
    from bloonsim.match.actions import PlaceTower, SendBloons, SetTargeting, UpgradeTower

    k, a = row[2], row[3:-1]
    return {"PlaceTower": lambda: PlaceTower(a[0], float(a[1]), float(a[2])),
            "UpgradeTower": lambda: UpgradeTower(int(a[1]), int(a[2])),
            "SendBloons": lambda: SendBloons(a[0], camo=bool(a[1]), regrow=bool(a[2])),
            "SetTargeting": lambda: SetTargeting(int(a[1]), str(a[2]))}[k]()


def main(argv: list[str] | None = None) -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast.rollout import Rollout
    from bloonsim.fork.pool import loads
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.live.declog import iter_log
    from bloonsim.match.actions import CollectAt, UpgradeTower
    from bloonsim.match.snapshot import clone_state

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("game")
    ap.add_argument("--from", dest="frm", default="2")
    a = ap.parse_args(argv)
    gd = load_game_data()
    g = json.loads(Path(a.game).read_text())
    base = Path(a.game).parent
    me, him = int(g["bot_slot"]), 1 - int(g["bot_slot"])
    ms = loads((base / g["states"][a.frm]).read_bytes(), gd)
    end = int(g["end"]["tick"])
    ours = [(int(x[0]), act(x)) for x in g["bot_actions"] if x[-1]]
    his = [(int(x[0]), act(x)) for x in g["pro_actions"] if x[-1]]
    logs = {int(r["tick"]): r for r in iter_log(g["log"]) if r.get("type") == "plan"}
    sd = ms.sides[me]
    steps = P.load(str(sd.map_name), str(sd.map_side))

    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    sys.path.append(str(ROOT / "tools"))
    from ladder_lib.clock import ClockRollout, record_clock

    mid = str(g["fid"]).split("/")[0]
    rstarts, seeds = record_clock(load_records(str(paths.records_dataset(mid)))[mid])

    def replay(state, acts, until, clock=True):
        """``state`` stepped to ``until`` with ``acts`` (side, tick, action) submitted at their ticks, bananas
        collected every 30 ticks, on the record's clock as the ladder game (``clock`` False: the engine's own, as
        a fork); (rollout, round start ticks seen)."""
        r = Rollout(clone_state(state), gd, copy=False, require_native=False)
        if clock:
            r = ClockRollout(r, rstarts, seeds, {k for k in seeds if k <= int(r.round) + 1})
        for s, t, x in acts:
            if t >= int(r.tick):
                r.submit(s, x, t)
        starts, rnd = [], int(r.round)
        while int(r.tick) < until and not r.over:
            for x, y in R.bananas(r.state, me):
                r.submit(me, CollectAt(x, y))
            r.step(min(30, until - int(r.tick)))
            if int(r.round) != rnd:
                rnd = int(r.round)
                starts.append((rnd, int(r.tick)))
        return r, starts

    game, _ = replay(ms, [], 0)
    tick0 = int(game.tick)
    # a tower placed after the saved state has another id in the replay than in the game: the n-th new id of a
    # (side, type) in the game's upgrade rows is the n-th new tower of that (side, type) in the replay
    rows = {me: g["bot_actions"], him: g["pro_actions"]}
    old = {s: set(ms.sides[s].towers) for s in (me, him)}
    for _pass in range(2):
        allacts = [(me, t, x) for t, x in ours] + [(him, t, x) for t, x in his]
        full, _ = replay(ms, allacts, end)
        ids = {}
        for s in (me, him):
            new = {}
            for i, t in sorted(full.state.sides[s].towers.items()):
                if i not in old[s] and getattr(t, "kind", "tower") == "tower":
                    new.setdefault(str(t.type_name), []).append(int(i))
            seen: dict = {}
            for x in rows[s]:
                if x[2] == "UpgradeTower" and int(x[4]) not in old[s]:
                    lst = seen.setdefault(x[3], [])
                    if int(x[4]) not in lst:
                        lst.append(int(x[4]))
                    if len(new.get(x[3], [])) >= len(lst):
                        ids[(s, int(x[4]))] = new[x[3]][lst.index(int(x[4]))]
        fix = lambda s, x: UpgradeTower(ids.get((s, int(x.tower_id)), int(x.tower_id)), int(x.path)) \
            if type(x).__name__ == "UpgradeTower" else x  # noqa: E731
        ours = [(t, fix(me, x)) for t, x in ((int(y[0]), act(y)) for y in g["bot_actions"] if y[-1])]
        his = [(t, fix(him, x)) for t, x in ((int(y[0]), act(y)) for y in g["pro_actions"] if y[-1])]
    print(f"  tower ids game -> replay: {ids}")
    allacts = [(me, t, x) for t, x in ours] + [(him, t, x) for t, x in his]
    print(f"{g['fid']} from tick {tick0}, game end {end}, game round ticks {g['round_ticks']}, end lives "
          f"{g['end']['bot_lives']}")
    full, fstarts = replay(ms, allacts, end)
    print(f"  replay to the end: lives {full.lives(me)} (game {g['end']['bot_lives']}), round starts {fstarts}")
    print("  think | logged | recomputed | base replayed 1200 | base fork cut | +our buys cut | game w/o his | game | "
          "bought in window | "
          "base fork round starts")
    for t in sorted(k for k in logs if k >= tick0):
        rec = logs[t]
        w = (rec.get("weighing") or [""])[0]
        m = re.search(r"\((\d+) lives lost", w)
        logged = int(m.group(1)) if m else (0 if "holds" in w else None)
        # the game at t: the replay with every action landing before t
        st, _ = replay(ms, [x for x in allacts if x[1] < t], t)
        st = st.state
        lives = int(st.players[me].lives)
        pend = [(x, land) for land, x in ours if land - R.delay(x) <= t < land]
        rows: list = []
        R.defend(st, me, gd, list(BOT_TOWERS), steps, set(), rows, pending=pend)
        cut = min(R.HOLD_TICKS, end - t)
        b = R.run(st, me, gd, steps=steps, ticks=cut, issued=pend, money=False)[0]
        buys = [(x, land) for land, x in ours if t < land <= t + R.HOLD_TICKS and land - R.delay(x) > t]
        f2 = R.run(st, me, gd, steps=steps, ticks=cut, issued=pend + buys, money=False)[0]
        _bf, bstarts = replay(st, [(me, l, x) for x, l in pend], t + R.HOLD_TICKS, clock=False)
        rc, _ = replay(st, [(me, l, x) for x, l in pend], t + R.HOLD_TICKS)
        rcc, _ = replay(st, [(me, l, x) for x, l in pend], t + cut)
        nohis, _ = replay(st, [(me, l, x) for x, l in pend + buys], t + cut)
        real, _ = replay(st, [x for x in allacts if x[1] >= t], t + cut)
        print(f"  t{t} lives {lives} | {logged} | {rows[0]['lost']} | {lives - _bf.lives(me)} engine clock, "
              f"{lives - rc.lives(me)} record clock, cut {lives - rcc.lives(me)} | {b} | {f2} | {lives - nohis.lives(me)} | "
              f"{lives - real.lives(me)} | {[f'{type(x).__name__[:-5]}@{l}' for x, l in buys]} | {bstarts}",
              flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
