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
    tools/net.py collect [--games G] [--dir D] [--weights W]  net_lib.data's games on --workers processes for
                                                         --minutes (resumable): today's bot, or with W the network
                                                         playing while the bot shadows it
    tools/net.py toy                                     the trainer's known-answer check
    tools/net.py train [--dirs D1,D2] [--epochs E] [--out F]  supervised training (net_lib.train), a tenth held out
    tools/net.py gate --weights W                        today's bot and the network each against the nine scripts
                                                         on 10 maps x 4 cells (resumable): deaths, kills, lives
    tools/net.py ppotoy                                  the PPO trainer's known-answer check (net_lib.ppo.toy)
    tools/net.py selfplay --weights W [--minutes M]      stage 4 (net_lib.ppo.run): self-play from the start weights
                                                         W, resumed from game_data/net/selfplay/state.pkl when there;
                                                         checks on 5 of the gate maps; --bot: only the 40 games
                                                         against today's bot (the 10 gate maps x 4 cells)
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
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
                k = env.name(k) if isinstance(k, int) else k
                if k is not None:
                    counts[k] = counts.get(k, 0) + 1
        return out

    A._Seat.act = act
    from net_lib.data import scripts

    sc = scripts()
    res = []
    for g in range(part, games, of):
        b, m, seed = sc[g % len(sc)], MAPS[g % len(MAPS)], g // len(sc)
        out = A.play(dict(A.BOT), b, m, seed, int(b.get("max_round") or 30))
        res.append({"game": g, "opp": b["name"], "map": m, "seed": seed, "winner": out["winner"], "why": out["why"],
                    "round": out.get("round"), "errors": out["errors"][:2]})
        print(json.dumps(res[-1]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"mapcheck_{part}.json").write_text(json.dumps({"games": res, "counts": counts}, indent=1))


def collect(games: range, workers: int, minutes: float, out: Path, weights: str | None, passive: bool) -> None:
    """``net_lib.data.run_one`` for the games not stored yet (``passive``: only the passive ones) on ``workers``
    processes, one shared queue, the passive games first; no game started after ``minutes``, no passive game within
    ``PASSIVE_SECONDS`` of the 14 minutes of a ``bg.py`` run; then the store's totals."""
    import multiprocessing as mp

    from net_lib.data import is_passive, load, run_one

    t0 = time.time()
    todo = sorted((g for g in games if not (out / f"g{g:05d}.npz").exists() and (is_passive(g) or not passive)),
                  key=lambda g: (not is_passive(g), g))  # the long games first
    with mp.get_context("spawn").Pool(workers) as pool:
        for _ in pool.imap_unordered(run_one, [(g, str(out), weights, t0 + 60 * minutes, t0 + 830) for g in todo]):
            pass
    x, _m, y, _g, metas = load([out])
    print(f"{out}: {len(metas)} games stored, {len(y)} rows; unmapped actions "
          f"{sum(sum(m['unmapped'].values()) for m in metas)}, label masked {sum(m['masked'] for m in metas)}, "
          f"points {sum(m['points'] for m in metas)}, wait {sum(m['wait'] for m in metas)}")


def train(dirs: list[str], epochs: int, out: str, wait: float) -> None:
    """The supervised network on the stores ``dirs`` (under game_data/net/), every tenth game held out, "wait"
    rows weighted ``wait`` times (``train.weights_of``); saved to game_data/net/``out``. Held-out accuracy on the
    bot's own games and on the correction games (the network playing, the bot's labels)."""
    import numpy as np

    from ladder_lib.search import arena

    from net_lib.data import PASSIVE_EVERY, load
    from net_lib.env import Env
    from net_lib.train import fit, missed, report, weights_of

    env = Env(arena()[0])
    x, m, y, gi, metas = load([OUT / d for d in dirs])
    # by schedule number (stable): every tenth block of PASSIVE_EVERY games (each block holds one passive game)
    test = np.array([int(meta["g"]) // PASSIVE_EVERY % 10 == 0 for meta in metas], dtype=bool)[gi]
    shadow = np.array([metas[g].get("weights") is not None for g in gi], dtype=bool)
    passive = np.array([meta["opp"] == "passive30" for meta in metas], dtype=bool)[gi]
    print(f"{len(metas)} games, {len(y)} rows ({int(test.sum())} held out), wait weight {wait}")
    yi = y.astype(np.int64)
    if epochs == 0:  # only the numbers of the network in ``out``
        from net_lib.mlp import MLP

        net = MLP.load(OUT / out)
    else:
        net = fit(x[~test], m[~test], yi[~test], epochs=epochs, rw=weights_of(yi[~test], len(env.moves), wait),
                  log=lambda s: None)
    names = [env.name(j) for j in range(len(env.moves))]
    report(net, x[~test], m[~test], yi[~test], names, "train")
    for sel, what in ((test & ~shadow, "held out, the bot's games"), (test & shadow, "held out, correction games"),
                      (test & passive & (x[:, 0] <= 4 / 30 + 1e-6), "held out, passive games, rounds 0-4")):
        report(net, x[sel], m[sel], yi[sel], names, what)
        if sel.any():
            missed(net, x[sel], m[sel], yi[sel], names)
    if epochs:
        net.save(OUT / out)
    print(f"weights: {OUT / out}")


GATE_MAPS = 10


def gate_maps(other: bool) -> list[str]:
    """The gate's 10 maps: every (M // 10)-th plan map; ``other``: 10 spread over the rest."""
    from net_lib.data import plan_maps

    from ladder_lib.search import arena

    pm = plan_maps(arena()[0])
    first = pm[::max(1, len(pm) // GATE_MAPS)][:GATE_MAPS]
    rest = [m for m in pm if m not in first]
    return rest[::max(1, len(rest) // GATE_MAPS)][:GATE_MAPS] if other else first


#: the gate's folders: <GATE>_bot (today's bot), <GATE>_<weights name>; a new teacher gets a new prefix
GATE = "gate3"


def gate_games() -> int:
    """The number of gate games: 10 against the passive opponent, then 9 scripts x 10 maps x 4 cells."""
    from net_lib.data import scripts

    return GATE_MAPS + GATE_MAPS * len(scripts()) * 4


def gate_game(g: int, weights: str | None, other: bool) -> dict:
    """Gate game ``g``: ``g < 10``: the passive opponent (``net_lib.data.PASSIVE``, the game to round 30) on map
    ``g`` of :func:`gate_maps`, cell 0 (first: the longest games); else ``h = g - 10``: map ``h % 10``, script
    ``(h // 10) % 9``, cell ``h // 90``; the arena's result."""
    from league_lib import arena as A

    from net_lib.data import PASSIVE, scripts

    sc, h = scripts(), g - GATE_MAPS
    b, m, seed = (PASSIVE, gate_maps(other)[g], 0) if h < 0 else \
        (sc[(h // GATE_MAPS) % len(sc)], gate_maps(other)[h % GATE_MAPS], h // (GATE_MAPS * len(sc)))
    a = dict(A.BOT) if weights is None else {"kind": "net", "name": "net", "weights": weights}
    return {"g": g, "map": m, "opp": b["name"], "seed": seed, **A.play(a, b, m, seed, int(b.get("max_round") or 30))}


def _gate_one(args: tuple) -> None:
    """Gate game ``g`` (:func:`gate_game`) for ``weights`` (None: today's bot) to game_data/net/<tag>/g.json,
    unless stored or past ``end``."""
    g, weights, tag, end, other = args
    f = OUT / tag / f"g{g:04d}.json"
    if f.exists() or time.time() > end:
        return
    res = gate_game(g, weights, other)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({k: res.get(k) for k in ("g", "map", "opp", "seed", "winner", "why", "round", "lives",
                                                     "errors", "rounds")}))


def gate(weights: str | None, workers: int, minutes: float, other: bool = False) -> None:
    """Both players' gate games (module docstring) on one shared queue (the passive games first), then the table."""
    import multiprocessing as mp

    sfx = "_other" if other else ""
    runs = [(None, f"{GATE}_bot{sfx}")] + ([(weights, f"{GATE}_{Path(str(weights)).stem}{sfx}")] if weights else [])
    end = time.time() + 60 * minutes
    jobs = sorted(((g, w, tag, end, other) for w, tag in runs for g in range(gate_games())), key=lambda j: j[0] >= GATE_MAPS)
    with mp.get_context("spawn").Pool(workers) as pool:
        for _ in pool.imap_unordered(_gate_one, jobs):
            pass
    if not weights:  # the bot's games only
        return lives_table([OUT / runs[0][1]])
    rows = {}
    both = set.intersection(*({int(f.stem[1:]) for f in (OUT / tag).glob("g*.json")} for _w, tag in runs))
    for w, tag in runs:
        rs = [json.loads((OUT / tag / f"g{g:04d}.json").read_text()) for g in sorted(both)]  # the games both played
        n = len(rs)
        deaths = sum(r["why"] == "death" and r["winner"] == 1 for r in rs)
        kills = sum(r["why"] == "death" and r["winner"] == 0 for r in rs)
        errs = sum(r["why"] == "error" for r in rs)
        lives = sum(int((r["lives"] or [0])[0]) for r in rs) / max(1, n)
        rows[tag] = (n, deaths, kills, errs, lives)
        print(f"{tag}: {n} games, deaths {deaths}, kills {kills}, errors {errs}, mean lives left {lives:.1f}" +
              "".join(f"; game {r['g']}: {r['errors'][0][:300]}" for r in [r for r in rs if r["errors"]][:2]))
    lives_table([OUT / tag for _w, tag in runs])
    nb, db, _kb, _eb, lb = rows[runs[0][1]]
    nn, dn, _kn, _en, ln = rows[runs[1][1]]
    ok = nn == gate_games() and dn <= db and ln >= lb - 5
    print(f"gate: {'PASS' if ok else 'FAIL'} (the network dies {dn} times against {db}, mean lives {ln:.1f} against "
          f"{lb:.1f}; games both played {nn} of {gate_games()})")


def lives_table(dirs: list[Path]) -> None:
    """Per script, the mean lives each player of ``dirs`` (the bot's gate games, the network's) has at the end; per
    round, the mean lives lost in it (from the games' round-start lives; a player's games without them are left out)."""
    rs = [[json.loads(f.read_text()) for f in sorted(d.glob("g*.json"))] for d in dirs]
    names = [d.name for d in dirs]
    print("lives left by script: " + "; ".join(
        f"{s} " + " / ".join(f"{sum(int(r['lives'][0]) for r in x if r['opp'] == s) / max(1, sum(r['opp'] == s for r in x)):.0f}"
                             for x in rs) for s in dict.fromkeys(r["opp"] for r in rs[0])) + f" ({' / '.join(names)})")
    for name, x in zip(names, rs):
        lost: dict[int, list[int]] = {}
        for r in x:
            rd = r.get("rounds") or []
            for a, b in zip(rd, rd[1:] + [[None, None, int(r["lives"][0])]]):
                lost.setdefault(int(a[0]), []).append(int(a[2]) - int(b[2]))
        if lost:
            print(f"lives lost by round ({name}): " + ", ".join(f"r{k} {sum(v) / len(v):.1f}"
                                                                for k, v in sorted(lost.items())))


def deaths(weights: str) -> None:
    """Each gate game the network died in, replayed: script, map, cell, lives at each round start (network, script)
    and the network's moves in its last two rounds (tick, round, move, cash)."""
    for f in sorted((OUT / f"{GATE}_{Path(weights).stem}").glob("g*.json")):
        r = json.loads(f.read_text())
        if not (r["why"] == "death" and r["winner"] == 1):
            continue
        res = gate_game(int(r["g"]), weights, False)
        last = int(res["round"])
        mv = [m for m in (res.get("stats") or [{}])[0].get("moves", []) if m[1] >= last - 1]
        print(f"game {r['g']}: {r['opp']} on {r['map']} cell {r['seed']}: died in round {last} (replay: {res['why']}, "
              f"winner {res['winner']}); lives at round starts {[x[2:] for x in res['rounds']]}")
        print(f"  its moves in rounds {last - 1}-{last}: {mv if mv else 'none'}")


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
    ap.add_argument("cmd", choices=("layout", "speed", "tracecheck", "mapcheck", "collect", "train", "toy", "gate",
                                    "deaths", "ppotoy", "selfplay"))
    ap.add_argument("--other", action="store_true", help="gate: 10 other maps")
    ap.add_argument("--bot", action="store_true", help="selfplay: only the 40 games against today's bot")
    ap.add_argument("--passive", action="store_true", help="collect: only the passive games of the range")
    ap.add_argument("--start", type=int, default=0, help="collect: the first game of the schedule")
    ap.add_argument("trace", nargs="?", default=None)
    ap.add_argument("--games", type=int, default=None)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--map", default=MAPS[0])
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--sum", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--minutes", type=float, default=12.5)
    ap.add_argument("--dir", default="bot", help="collect: the store under game_data/net/")
    ap.add_argument("--weights", default=None, help="collect: the network (a weights file under game_data/net/) "
                                                    "plays, the bot shadows it; gate: the network")
    ap.add_argument("--dirs", default="bot", help="train: stores under game_data/net/, comma-separated")
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--out", default="copy.npz", help="train: the weights file under game_data/net/")
    ap.add_argument("--wait-weight", type=float, default=1.0, help="train: the weight of a wait row (times)")
    a = ap.parse_args(argv)
    if a.weights is not None:
        a.weights = str(OUT / a.weights)
    if a.cmd == "layout":
        layout()
    elif a.cmd == "toy":
        from net_lib.train import toy

        toy()
    elif a.cmd == "ppotoy":
        from net_lib.ppo import toy as ppo_toy

        ppo_toy()
    elif a.cmd == "train":
        train(a.dirs.split(","), a.epochs, a.out, a.wait_weight)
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
        if a.cmd == "collect":
            collect(range(a.start, a.games or 5000), a.workers, a.minutes, OUT / a.dir, a.weights, a.passive)
        elif a.cmd == "gate":
            gate(a.weights, a.workers, a.minutes, a.other)
        elif a.cmd == "deaths":
            deaths(a.weights)
        elif a.cmd == "selfplay":
            from net_lib.ppo import run

            gm = gate_maps(False)
            run(a.weights, a.minutes, a.workers, gm[::2], gm, a.bot)
        else:
            mapcheck(a.part, a.of, a.games or 40)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
