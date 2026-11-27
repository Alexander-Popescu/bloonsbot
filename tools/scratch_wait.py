"""Scratch (not committed): copyC on airfield / snowfall in the sim, and on the practice_net2 trace."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    sys.path.insert(0, str(p))

import numpy as np  # noqa: E402

W = str(ROOT / "game_data/net/copyC.npz")
GROUPS = ((0, "round/seconds"), (2, "cash/income/lives"), (8, "our towers"), (96, "his towers"), (184, "RBE"),
          (192, "camo/lead/regrow/moab"), (196, "queue room"), (197, "powers ready"), (200, "all-in"),
          (201, "track length"), (202, "coverage"))


def grp(i):
    return [g for lo, g in GROUPS if i >= lo][-1]


def top(net, env, x, m):
    p, _v = net.forward(x, m)
    o = np.argsort(-p)[:3]
    return [(env.name(j), round(float(p[j]), 3)) for j in o]


def sim(map_name):
    from league_lib import arena as A
    from net_lib import env as E
    from net_lib.data import scripts

    rec = []
    keep = E.Env.mask

    def mask(self, st, me):
        m = keep(self, st, me)
        rec.append((int(st.tick), int(st.round.current or 0), self.obs(st, me), m.copy()))
        return m

    E.Env.mask = mask
    try:
        sc = scripts()[0]
        print(f"opponent {sc['name']}")
        res = A.play({"kind": "net", "name": "n", "weights": W, "sample": False}, sc, map_name, 0,
                     int(sc.get("max_round") or 30))
    finally:
        E.Env.mask = keep
    return res, rec


def main():
    from bloonsim.league import game as G
    from bloonsim.league import version as V

    if G.hash_seed_problem() is not None:
        return subprocess.run(V.game_cmd(ROOT, "tools/scratch_wait.py"), env=V.game_env(), check=False).returncode
    from ladder_lib.search import arena
    from net_lib.env import Env
    from net_lib.mlp import MLP

    env = Env(arena()[0])
    net = MLP.load(W, env.sig)
    xs = {}
    for mp in ("battle_sands",):
        res, rec = sim(mp)
        xs[mp] = np.array([r[2] for r in rec])
        ch = {}
        for _t, _r, x, m in rec:
            j = int(np.argmax(net.forward(x, m)[0]))
            ch[env.name(j)] = ch.get(env.name(j), 0) + 1
        print(f"SIM {mp}: why {res.get('why')} round {res.get('round')} lives {res.get('lives')} errors "
              f"{res.get('errors')[:1]}; {len(rec)} mask calls; first picks (argmax at each mask call) {ch}")
        for i in np.linspace(0, len(rec) - 1, 5).astype(int):
            t, r, x, m = rec[i]
            print(f"  t{t} r{r}: top3 {top(net, env, x, m)}; allowed {[env.name(j) for j in np.flatnonzero(m) if j]}")
    # live
    from bloonsim.live.feed import local_slot
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS
    from net_lib.env import DECIDE_TICKS

    path = (ROOT / "game_data/live_sessions/arena_20261126h/traces/validation/"
            "btdb_20261126_163327_battle_sands_Arena_m1.btrace")
    tc = DS.open_context(str(path))
    ctx = LiveContext.from_trace_context(tc)
    imp, me = Importer(ctx), local_slot(ctx)
    lenv = Env(ctx.gd)
    rows, nxt = [], 0
    for s in snapshots_of(tc.trace.frames()):
        st = imp.update(s)
        if int(s.tick) < nxt or me not in s.frames or not s.frames[me].player:
            continue
        nxt = int(s.tick) + DECIDE_TICKS
        x = lenv.obs(st, me)
        try:
            m = lenv.mask(st, me)
        except Exception as e:  # noqa: BLE001
            m = None
            print(f"  live mask failed t{s.tick}: {type(e).__name__}: {e}")
        rows.append((int(s.tick), int(st.round.current or 0), x, m))
    sa = xs["battle_sands"]
    lo, hi = sa.min(0), sa.max(0)
    ch = {}
    for _t, _r, x, m in rows:
        if m is not None:
            j = int(np.argmax(net.forward(x, m)[0]))
            ch[env.name(j)] = ch.get(env.name(j), 0) + 1
    print(f"LIVE {path.name}: slot {me}, {len(rows)} decision points, rounds {rows[0][1]}-{rows[-1][1]}; picks {ch}")
    sends3 = sum(1 for _t, r, _x, m in rows if r >= 3 and m is not None
                 and any(m[j] for j in range(len(m)) if env.moves[j][0] in ("send", "all_in")))
    print(f"  decision points from round 3 with a send / all-in allowed: {sends3} of "
          f"{sum(1 for _t, r, *_ in rows if r >= 3)}")
    early = [rw for rw in rows if 1 <= rw[1] <= 9]
    for i in np.linspace(0, len(early) - 1, 6).astype(int):
        t, r, x, m = early[i]
        out = [(int(j), grp(j), round(float(x[j]), 3), (round(float(lo[j]), 3), round(float(hi[j]), 3)))
               for j in range(len(x)) if x[j] < lo[j] - 1e-6 or x[j] > hi[j] + 1e-6]
        print(f"  t{t} r{r}: top3 {top(net, env, x, m) if m is not None else None}; allowed "
              f"{[env.name(j) for j in np.flatnonzero(m) if j] if m is not None else None}")
        print(f"    inputs outside the sim airfield game's range (index, group, live, (sim min, max)): {out}")
    return 0


sim_rec = []
if __name__ == "__main__":
    sys.exit(main())
