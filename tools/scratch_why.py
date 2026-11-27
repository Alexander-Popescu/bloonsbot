"""scratch_why.py ID [last_n]: replay one push test game (net._botlive_game, bot seat) with the bot's decision rows,
its board per round (camo sight per tower), the opponent's actions and the MOAB-class bloons on our track."""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
gid, last_n = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_why.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.engine.bloons import tables  # noqa: E402
from bloonsim.engine.weapons import tower_camo  # noqa: E402
from bloonsim.decision_core import plan as PLN  # noqa: E402
from league_lib.arena import BOT  # noqa: E402

import ladder_lib.game as LG  # noqa: E402

print("LATE_SET", PLN.LATE_SET if hasattr(PLN, "LATE_SET") else "?")
_, name, m, _s = gid.split("|")
p = next(x for x in net.push_specs()[0] if x["name"] == name)
opp = {"kind": "push", "how": "arena", "opp": p, "map": m, "seed": 0, "cut_s": net.LONG_CUT_S, "push_round": p["push_round"]}
PR = int(p["push_round"])
recs, board, cur, big = [], {}, {}, {}


class Sink:
    def write(self, rec):
        recs.append(rec)

    def close(self):
        pass


keep = G.make_player


def mp(spec, gd, sd):
    pl = keep(spec, gd, sd)
    if spec.get("kind") == "bot":
        pl.log_sink = Sink()
        cur["p"] = pl
        orig = pl._think
        names = {v: k for k, v in tables(gd).index.items()}

        def think(st, me, tick):
            r = int(st.round.current or 0)
            if r not in board:
                s = LG.snapshot(st, me, gd)
                cam = []
                for t in st.sides[me].towers.values():
                    try:
                        c = tower_camo(gd, t)
                    except Exception as e:  # noqa: BLE001
                        c = f"?{type(e).__name__}"
                    cam.append(f"{t.type_name}{''.join(map(str, getattr(t, 'upgrade_seq', ())))}:{'camo' if c is True else c}")
                board[r] = {"cash": round(float(st.players[me].cash)), "income": round(float(st.players[me].income)),
                            "lives": int(st.players[me].lives),
                            "towers": [f"{x[0]}{x[1]}{x[2]}" for x in s["towers"]], "camo": cam}
            if r >= PR:
                b = st.sides[me].bloons
                n = int(b.n)
                c = Counter(names[int(b.type_idx[i])] for i in range(n) if b.alive[i])
                big[tick] = {k: v for k, v in c.items() if k in ("ZOMG", "BFB", "MOAB", "DDT", "Ceramic")}
            return orig(st, me, tick)

        pl._think = think
    return pl


G.make_player = mp
res = net._botlive_game((None, None, 0, True, False, opp, {**BOT, "params": {}}))
G.make_player = keep
print("RESULT", res["id"], res["winner"], res["why"], "round", res["round"], "lives", res["lives"], "push", res.get("push"))
rounds = sorted(board)
for r in rounds:
    b = board[r]
    print(f"r{r}: lives {b['lives']} cash {b['cash']} inc {b['income']} towers {b['towers']}")
    if r >= PR - 1:
        print(f"   camo sight: {b['camo']}")
pl = cur.get("p")
for r in range(PR, max(rounds) + 1 if rounds else 0):
    rr = [rec for rec in recs if rec.get("type") == "plan" and int(rec["round"]) == r]
    side, taken, offered, acts, thinks = Counter(), Counter(), {}, Counter(), set()
    for rec in rr:
        if rec["think"] in thinks:
            continue
        thinks.add(rec["think"])
        acts.update(a.split(", rng")[0] for a in rec["acts"])
        for row, w in zip(rec["rows"], rec["weighing"]):
            if row["kind"] == "attack":
                side[w.split(" (")[0]] += 1
            elif row["kind"] == "answer" and row["state"] == "taken":
                taken[w] += 1
            elif row["kind"] == "answer":
                k = w.split(":")[0]
                if k not in offered or row["lost"] < offered[k][0]:
                    offered[k] = (row["lost"], w)
    print(f"== r{r}: thinks {len(thinks)}; our side: {dict(side)}; taken: {dict(taken)}")
    for lost, w in sorted(offered.values())[:14]:
        print(f"   offered: {w[:200]}")
    print(f"   acts: {dict(acts)}")
lv = [(rec["round"], rec["tick"], rec["state"]["me"]["lives"], rec["state"]["me"]["cash"]) for rec in recs
      if rec.get("type") == "plan" and int(rec["round"]) >= PR]
print("lives/cash (round, tick, ours, cash):", lv[:: max(1, len(lv) // 20)])
ks = sorted(big)
print("big bloons on our track by think tick:", [(k, big[k]) for k in ks[:: max(1, len(ks) // 25)]])
