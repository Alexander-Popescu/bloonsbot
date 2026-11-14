"""Round 5 item 1: why his side reads dead in the line forks. Plays the smoke's game (the pool's first fixture, as
``tools/smoke.py`` starts it: its own process with ``PYTHONHASHSEED=0``) and, at the first line rows whose fork read
him dead (a rush scenario, or the natural rounds), forks that line again in process, the natural rounds and the
scenario side by side, and prints his field tick by tick from the fork's events (his lives lost and the bloons that
leaked, his purchases, sales, sends, our sends) against the live game's own his side at the same ticks.

    python tools/probe_his_fork.py [--cases N] [--min-round R] [--bucket TICKS]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _timeline(ms, me: int, start: int, bucket: int) -> list[str]:
    from bloonsim.match.events import EventKind as K

    him = 1 - int(me)
    rows: dict[int, dict] = {}
    for e in ms.events.events:
        if e.tick < start:
            continue
        b = rows.setdefault((int(e.tick) - start) // bucket, {"lost": 0, "leaked": {}, "his": [], "ours": [],
                                                                "our_lost": 0, "rounds": []})
        d = e.data or {}
        if e.kind is K.LIVES_LOST and e.player == him:
            b["lost"] += int(d.get("amount", 0) or 0)
        elif e.kind is K.LIVES_LOST and e.player == me:
            b["our_lost"] += int(d.get("amount", 0) or 0)
        elif e.kind is K.BLOON_LEAKED and e.player == him:
            nm = str(d.get("bloon") or d.get("type") or d.get("name") or d)[:40]
            b["leaked"][nm] = b["leaked"].get(nm, 0) + 1
        elif e.kind in (K.TOWER_PLACED, K.TOWER_UPGRADED, K.TOWER_SOLD, K.SEND_PURCHASED, K.POWER_ACTIVATED,
                        K.ABILITY_USED):
            tag = f"{e.kind.value}:{d.get('tower') or d.get('type') or d.get('bloonset') or d.get('power') or ''}"
            (b["his"] if e.player == him else b["ours"]).append(f"t{e.tick} {tag}"[:60])
        elif e.kind is K.ROUND_STARTED:
            b["rounds"].append(f"t{e.tick} r{d.get('round')}")
    out = []
    for k in sorted(rows):
        b = rows[k]
        out.append(f"      +{k * bucket:5d}: his lost {b['lost']:4d} leaked {dict(sorted(b['leaked'].items()))} | his "
                   f"{b['his'][:6]} | ours {b['ours'][:4]} lost {b['our_lost']} | {b['rounds']}")
    return out


def child(a: argparse.Namespace) -> int:
    from bloonsim.fork import forker as F
    from bloonsim.lab import defence as D
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R
    from bloonsim.decision_core.value import NAT

    live: list[tuple] = []  # (tick, his lives, his towers, his cash, his tower ids) of the live game
    orig_sample = R.Sampler.sample

    def sample(self, ms):
        b = int(getattr(self, "bot", getattr(self, "_bot", 0)) or 0)
        p = 1 - b
        live.append((int(ms.tick), int(ms.players[p].lives), len(ms.sides[p].towers), round(float(ms.players[p].cash)),
                     sum(1 for t in ms.sides[p].towers.values() if getattr(t, "kind", "tower") == "tower")))
        return orig_sample(self, ms)

    R.Sampler.sample = sample
    cap: dict = {"on": False, "ms": None, "start": 0}
    orig_read = F.read_side

    def read_side(ms, side, gd, *, start, death_tick=None):
        if cap["on"]:
            cap["ms"], cap["start"] = ms, int(start)
        return orig_read(ms, side, gd, start=start, death_tick=death_tick)

    F.read_side = read_side
    done = {"n": 0, "nat": 0}
    orig_row = D.DefenceLab._line_row

    def fork(lab, g, key, end, s):
        o, pol = g.openings[key]
        ours = tuple((int(g.tick) + int(off), x) for off, x in (getattr(o, "rush_acts", ()) or ()))
        plan = None if s == NAT else g.line_threats[s].plan
        cap.update(on=True, ms=None)
        try:
            rec = g.forker.run_plan(ours, plan, (), int(end), set_key="probe", me=g.me, policy=pol)
        finally:
            cap["on"] = False
        return rec, cap["ms"], cap["start"]

    def show(lab, g, key, end, s):
        print(f"\n== root t{g.tick} r{g.rnd} line {key} scenario {s} (end t{end})", flush=True)
        for sc in ([NAT, s] if s != NAT else [NAT]):
            rec, ms, st = fork(lab, g, key, end, sc)
            h, o = getattr(rec, "his", None), getattr(rec, "ours", None)
            print(f"  -- {sc}: verdict {getattr(rec, 'verdict', None)} end t{getattr(rec, 'end_tick', None)} his lives "
                  f"{getattr(h, 'lives', None)} dead {getattr(h, 'dead', None)} death t{getattr(h, 'death_tick', None)}"
                  f" cash {getattr(h, 'cash', None)}; ours lives {getattr(o, 'lives', None)}")
            if ms is not None:
                him = 1 - int(g.me)
                print(f"     his board at the end: {len(ms.sides[him].towers)} towers, engine lives "
                      f"{int(ms.players[him].lives)}, game_over {bool(ms.players[him].game_over)}")
                for ln in _timeline(ms, int(g.me), st, int(a.bucket)):
                    print(ln)
        sys.stdout.flush()

    def patched(self, g, key, end, recs, scen=("nat",)):
        out = orig_row(self, g, key, end, recs, scen)
        try:
            rl = list(recs) if isinstance(recs, (list, tuple)) else [recs]
            for s, rec in zip(list(scen) or [NAT], rl):
                h = getattr(rec, "his", None)
                if h is None or not bool(getattr(h, "dead", False)) or int(g.rnd) < int(a.min_round):
                    continue
                if s == NAT and done["nat"] < int(a.cases):
                    done["nat"] += 1
                    show(self, g, key, end, NAT)
                elif s != NAT and done["n"] < int(a.cases):
                    done["n"] += 1
                    show(self, g, key, end, s)
                break
        except Exception as e:  # noqa: BLE001 - the probe never stops the game
            print(f"probe error: {type(e).__name__}: {e}", flush=True)
        return out

    D.DefenceLab._line_row = patched
    pool = P.load_pool()
    fid = P.schedule(pool)[0]["fid"]
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))
    print(f"fixture {fid} opp_kind {fixture['opp_kind']}", flush=True)
    row = G.run_game(fixture, G.resolve_version("worktree", None, None), "fast", None)
    print(f"\ngame: {row.get('result')} ({row.get('reason')}) r{row.get('end_round')} lives {row.get('lives')} "
          f"crash {str(row.get('crash'))[:300]}")
    print("live his side every ~600 ticks (tick, engine lives, board objects, cash, towers):")
    for x in live[::10]:
        print(f"  {x}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=int, default=2)
    ap.add_argument("--min-round", type=int, default=8)
    ap.add_argument("--bucket", type=int, default=120)
    ap.add_argument("--child", action="store_true")
    a = ap.parse_args(argv)
    if a.child:
        return child(a)
    from bloonsim.league import version as V

    cmd = V.game_cmd(ROOT, "tools/probe_his_fork.py", "--child", "--cases", str(a.cases), "--min-round",
                     str(a.min_round), "--bucket", str(a.bucket))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
    print(proc.stdout[-60000:])
    if proc.returncode:
        print(proc.stderr[-3000:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
