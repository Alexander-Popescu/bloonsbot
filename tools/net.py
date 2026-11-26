"""The network player's checks (``docs/PLAN_2026-11-26_GENERATE.md`` stages 0 and 1; code in ``tools/net_lib/``).

    tools/net.py layout                                  the observation's index ranges and the move list
    tools/net.py speed [--games N] [--rounds R] [--map M]  random NetPlayer against random NetPlayer (net_lib.play),
                                                         one core: games a second, rounds reached, the time split
    tools/net.py tracecheck [TRACE]                      a recorded live trace through the live importer: the
                                                         observation's cash, lives, round and tower counts against
                                                         the trace's own at 20 sampled ticks (default: the newest
                                                         session trace, smoke's)
    tools/net.py mapcheck --part K --of N [--games G]    games K, K + N, ... of G (default 40): today's bot (the
                                                         arena's ``bot`` spec) against the scripts of
                                                         league_lib/seed_league.json; each of its actions mapped onto
                                                         a move (``Env.move_of``); written to game_data/net/mapcheck_K.json
    tools/net.py mapcheck --sum                          the parts' share mapped and the unmapped kinds
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = ROOT / "game_data" / "net"
MAPS = ("snowy_castle", "battle_sands")


def layout() -> None:
    from bloonsim.league.game import BOT_POWERS

    from ladder_lib.search import arena

    from net_lib.env import Env

    env = Env(arena()[0])
    print(f"observation: {env.n_obs} numbers")
    for a, b, name in env.layout:
        print(f"  [{a}:{b}) {name}")
    print(f"moves: {len(env.moves)}")
    print("  " + ", ".join("_".join(str(v) for v in m) for m in env.moves))
    from power_use import support

    for p in BOT_POWERS:
        pd = env.gd.powers.get(p)
        py, cpp = support(p)
        print(f"power {p}: category {getattr(pd, 'category', None)}, placement {getattr(pd, 'placement_mode', None)}, "
              f"python {py}, cpp {cpp}")


def speed(games: int, rounds: int, map_name: str) -> None:
    from ladder_lib.search import arena

    from net_lib.play import play

    ar = arena()
    spec = {"kind": "net", "name": "random", "weights": None}
    tot: dict[str, float] = {}
    wall, rnds, dec, ticks = 0.0, [], 0, 0
    for g in range(games):
        out = play(spec, spec, map_name, g, rounds, ar)
        wall += out["seconds"]
        rnds.append(out["round"])
        ticks += out["tick"]
        dec += out["decisions"]
        for k, v in out["time"].items():
            tot[k] = tot.get(k, 0.0) + v
        print(f"game {g}: round {out['round']} tick {out['tick']} lives {out['lives']} winner {out['winner']} "
              f"{out['seconds']:.2f} s python ticks {out['python_ticks']}", flush=True)
    rest = wall - sum(tot.values())
    print(f"{games} games in {wall:.1f} s: {games / wall:.2f} games/s on one core; rounds reached {rnds} "
          f"(mean {sum(rnds) / len(rnds):.1f}); {ticks / wall:.0f} ticks/s; {dec} decisions "
          f"({1e3 * wall / max(1, dec):.2f} ms each, both players)")
    print("time: " + ", ".join(f"{k} {v:.1f} s ({100 * v / wall:.0f}%)" for k, v in tot.items())
          + f", other {rest:.1f} s ({100 * rest / wall:.0f}%)")


def tracecheck(path: str | None) -> None:
    from bloonsim.live.feed import local_slot
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS

    from net_lib.env import DECIDE_TICKS, HIS_CASH_LAG, Env

    if path is None:
        from smoke import _newest_session_trace

        path = str(_newest_session_trace()[1])
    tc = DS.open_context(path)
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    me = local_slot(ctx)
    he = 1 - me
    env = Env(ctx.gd)
    rows, cash_at, nxt = [], {}, 0
    for s in snapshots_of(tc.trace.frames()):
        st = imp.update(s)
        fr = s.frames
        if he in fr and fr[he].player:
            cash_at[int(s.tick)] = float(fr[he].player["cash"])
        if int(s.tick) < nxt or me not in fr or he not in fr or not fr[me].player or not fr[he].player:
            continue
        nxt = int(s.tick) + DECIDE_TICKS
        x = env.obs(st, me)
        rec = {"tick": int(s.tick)}
        for p, o in ((me, 2), (he, 5)):
            rec[f"lives{p}"] = (int(fr[p].player["lives"]), round(float(x[o + 2]) * 150))
            rec[f"towers{p}"] = (sum(1 for t in fr[p].towers if not t.get("removed")),
                                 round(10 * float(x[8 + (0 if p == me else 4 * len(env.types)):][:4 * len(env.types):4].sum())))
        rec[f"cash{me}"] = (float(fr[me].player["cash"]), math.expm1(float(x[2]) * 10))
        late = max((t for t in cash_at if t <= int(s.tick) - HIS_CASH_LAG), default=min(cash_at))
        rec[f"cash{he} late"] = (cash_at[late], math.expm1(float(x[5]) * 10))
        rec["round"] = (int((fr[me].round or {}).get("round", -1)), round(float(x[0]) * 30))
        rows.append(rec)
    pick = [rows[round(i * (len(rows) - 1) / 19)] for i in range(20)] if len(rows) >= 20 else rows
    bad = 0
    print(f"{Path(path).name}: slot {me}, {len(rows)} observations, 20 sampled; (trace, obs) where they differ")
    for rec in pick:
        miss = {k: v for k, v in rec.items() if k != "tick" and (abs(v[0] - v[1]) > max(1.0, 1e-3 * abs(v[0]))
                                                                  if k.startswith("cash") else v[0] != v[1])}
        bad += bool(miss)
        print(f"  t{rec['tick']}: " + ("ok " + str({k: v[0] for k, v in rec.items() if k != 'tick'}) if not miss
                                      else "MISMATCH " + str(miss)))
    print(f"{len(pick) - bad} of {len(pick)} sampled ticks match")


def _scripts() -> list[dict]:
    d = json.loads((ROOT / "tools" / "league_lib" / "seed_league.json").read_text(encoding="utf-8"))
    return [p for p in d["players"] if p.get("kind") == "script"]


def mapcheck(part: int, of: int, games: int) -> None:
    from league_lib import arena as A

    from net_lib.env import Env

    from ladder_lib.search import arena

    env = Env(arena()[0])
    counts: dict[str, int] = {}
    seat = A._Seat.act

    def act(self, obs):  # noqa: ANN001 - the bot's actions, mapped on the state it decided on
        out = seat(self, obs)
        if self.who == "a" and out:
            st = self.player.view.state
            for x in out:
                k = env.move_of(st, self.i, x)
                if k is not None:
                    counts[k] = counts.get(k, 0) + 1
        return out

    A._Seat.act = act
    sc = _scripts()
    res = []
    for g in range(part, games, of):
        b, m, seed = sc[g % len(sc)], MAPS[g % len(MAPS)], g // len(sc)
        out = A.play(dict(A.BOT), b, m, seed, int(b.get("max_round") or 30))
        res.append({"game": g, "opp": b["name"], "map": m, "seed": seed, "winner": out["winner"], "why": out["why"],
                    "round": out.get("round"), "errors": out["errors"][:2]})
        print(json.dumps(res[-1]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"mapcheck_{part}.json").write_text(json.dumps({"games": res, "counts": counts}, indent=1))


def mapsum() -> None:
    counts: dict[str, int] = {}
    n = 0
    for f in sorted(OUT.glob("mapcheck_*.json")):
        d = json.loads(f.read_text())
        n += len(d["games"])
        for k, v in d["counts"].items():
            counts[k] = counts.get(k, 0) + v
    mapped = sum(v for k, v in counts.items() if not k.startswith("unmapped"))
    allc = sum(counts.values())
    print(f"{n} games, {allc} actions (banana clicks left out): {mapped} mapped ({100 * mapped / max(1, allc):.1f}%)")
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {v:6d} {k}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tools/net.py")
    ap.add_argument("cmd", choices=("layout", "speed", "tracecheck", "mapcheck"))
    ap.add_argument("trace", nargs="?", default=None)
    ap.add_argument("--games", type=int, default=None)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--map", default=MAPS[0])
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--sum", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "layout":
        layout()
    elif a.cmd == "speed":
        speed(a.games or 10, a.rounds, a.map)
    elif a.cmd == "tracecheck":
        tracecheck(a.trace)
    elif a.sum:
        mapsum()
    else:
        from bloonsim.league import game as G
        from bloonsim.league import version as V

        if G.hash_seed_problem() is not None:  # the arena needs fixed string hashes: run again as a game process
            p = subprocess.run(V.game_cmd(ROOT, "tools/net.py", *argv), env=V.game_env(), check=False)
            return p.returncode
        mapcheck(a.part, a.of, a.games or 40)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
