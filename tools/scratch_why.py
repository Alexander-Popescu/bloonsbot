"""scratch_why.py list | ID [last_n]: list the t3_bot draws/losses, or replay one test game (net._botlive_game, bot seat)
with the bot's decision rows, its board per round and the opponent's actions per round printed."""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
if sys.argv[1] == "split":
    gs = json.loads(Path(sys.argv[2]).read_text())["games"]
    for g in gs:
        if g["result"] == "loss":
            print("LOSS", g["id"], "round", g["round"], g["lives"])
    d = [g for g in gs if g["result"] == "draw"]
    print("draws", len(d), dict(Counter((g["id"].split("|")[0], g["why"]) for g in d)))
    avail = []
    for g in sorted(d, key=lambda g: g["id"]):
        lv, at = g["lives"] or [None, None], g["at"]
        last = at[max(at, key=int)] if at else {}
        ok = int(g["round"] or 0) >= 13 and not g["id"].startswith("long|") and lv[1] is not None and lv[1] < 150
        avail += [g["id"]] * ok
        print(f"{'*' if ok else ' '} {g['id']} {g['why']} r{g['round']} lives us/him {lv} our income "
              f"{last.get('income')} cash {last.get('cash')}")
    print("kill available (r>=13, his lives < 150, not long):", len(avail))
    sys.exit(0)
T = json.loads((ROOT / "game_data/test/t3_bot.json").read_text())

if sys.argv[1] == "list":
    gs = T["games"]
    for g in gs:
        if g["result"] == "loss":
            print("LOSS", g["id"], g["round"], g["lives"])
    for grp in sorted({g["id"].split("|")[0] for g in gs}):
        d = sorted((g for g in gs if g["id"].startswith(grp + "|") and g["result"] == "draw"),
                   key=lambda g: -int(g["round"] or 0))
        print(grp, "draws", len(d), [(g["id"].split("|")[1], g["round"], g["why"], g["lives"]) for g in d[:6]])
    sys.exit(0)

gid, last_n = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_why.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from bloonsim.league import game as G  # noqa: E402
from league_lib.arena import BOT  # noqa: E402
from net_lib import ppo  # noqa: E402

import ladder_lib.game as LG  # noqa: E402

grp, name = gid.split("|")[:2]
if grp == "humans_train":
    opp = next({"kind": "humans_train", "how": "seat", "opp": e, "seed": 0} for e in ppo.pools()[1] if e["name"] == name)
else:
    opp = next(j for j in net._check_jobs("", net.gate_maps(False)[::2]) if j["kind"] == grp
               and str(j["opp"].get("name")) == name and str(j.get("map") or "seat") == gid.split("|")[2]
               and str(j["seed"]) == gid.split("|")[3])

recs, board, his_acts, cur = [], {}, {}, {"r": 0, "st": None, "me": 0}


class Sink:
    def write(self, rec):
        recs.append(rec)

    def close(self):
        pass


keep = G.make_player


def mp(spec, gd, sd):
    p = keep(spec, gd, sd)
    if spec.get("kind") == "bot":
        p.log_sink = Sink()
        cur["p"] = p
        orig = p._think

        def think(st, me, tick):
            r = int(st.round.current or 0)
            cur.update(r=r, me=me)
            if r not in board:
                s = LG.snapshot(st, me, gd)
                board[r] = {"cash": round(float(st.players[me].cash)), "income": round(float(st.players[me].income)),
                            "lives": int(st.players[me].lives), "his_lives": int(st.players[1 - me].lives),
                            "his_cash": round(float(st.players[1 - me].cash)),
                            "towers": [f"{x[0]}{x[1]}{x[2]}" for x in s["towers"]]}
            return orig(st, me, tick)

        p._think = think
    elif spec.get("kind") == "seat":
        oa = p.act

        def act(obs):
            out = oa(obs)
            for a in out or ():
                n = type(a).__name__
                if n == "SendBloons":
                    his_acts.setdefault(cur["r"], Counter())[f"{a.bloonset}{' camo' if a.camo else ''}{' regrow' if a.regrow else ''}"] += 1
                elif n == "ActivatePower":
                    his_acts.setdefault(cur["r"], Counter())[f"POWER {a.power}"] += 1
            return out

        p.act = act
    return p


G.make_player = mp
res = net._botlive_game((None, None, 0, True, False, opp, {**BOT, "params": {}}))
G.make_player = keep
print("RESULT", res["id"], res["winner"], res["why"], "round", res["round"], "lives", res["lives"], "kills", res["kills"],
      "secs", res["seconds"], "errors", res["errors"])
end = int(res["round"] or 0)
rounds = sorted(board)
for r in rounds:
    if r < max(rounds) - last_n - 1:
        continue
    b = board[r]
    print(f"r{r}: lives {b['lives']} his {b['his_lives']} cash {b['cash']} inc {b['income']} his_cash {b['his_cash']} "
          f"towers {b['towers']}")
    print(f"   his sends r{r}: {dict(his_acts.get(r, {}))}")
p = cur.get("p")
print("kills started", getattr(p, "kills", None))
lo = max(rounds) - last_n + 1 if rounds else 0
for r in range(lo, max(rounds) + 1 if rounds else 0):
    rr = [rec for rec in recs if rec.get("type") == "plan" and int(rec["round"]) == r]
    side, taken, best, kills, acts, thinks = Counter(), Counter(), {}, [], Counter(), set()
    for rec in rr:
        if rec["think"] in thinks:
            continue
        thinks.add(rec["think"])
        acts.update(a.split(",")[0] for a in rec["acts"])
        for row, w in zip(rec["rows"], rec["weighing"]):
            if row["kind"] == "attack":
                side[w.split(" (")[0]] += 1
            elif row["kind"] == "answer" and row["state"] == "taken":
                taken[w] += 1
            elif row["kind"] == "answer":
                k = ("held" if "holds" == row["state"] or row["state"].startswith("holds") else "no") + \
                    (" wait" if str(row["what"]).startswith("wait") else "")
                if k not in best or row["lost"] < best[k][0]:
                    best[k] = (row["lost"], w)
            elif row["kind"] == "kill":
                kills.append((row.get("damage") or 0, row["need"], w))
    print(f"== r{r}: thinks {len(thinks)}; our side: {dict(side)}; taken: {dict(taken)}")
    for k, (lost, w) in best.items():
        print(f"   best answer ({k}): {w[:260]}")
    if kills:
        g = [x for x in kills if "GUARANTEED" in x[2]]
        top = max(kills, key=lambda x: x[0])
        print(f"   kill rows {len(kills)}, guaranteed {len(g)}; most damage: {top[2][:300]}")
        aff = [x for x in kills if " sells " not in x[2]]
        if aff:
            print(f"   most damage on cash only: {max(aff, key=lambda x: x[0])[2][:300]}")
    print(f"   acts: {dict(acts)}")
lv = [(rec["round"], rec["tick"], rec["state"]["me"]["lives"], rec["state"]["them"]["lives"]) for rec in recs
      if rec.get("type") == "plan" and int(rec["round"]) >= lo]
print("lives (round, tick, ours, his) at records:", lv[:: max(1, len(lv) // 25)])
