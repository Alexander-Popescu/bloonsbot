"""Scratch (not committed): scratch_race.py ID [r0 r1 per_round]: replay one test game (net._botlive_game, bot seat)
and, for vetoed kill races in rounds r0..r1, print how the race goes."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_race.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.decision_core import plan as P  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from league_lib.arena import BOT  # noqa: E402
from net_lib import ppo  # noqa: E402

gid = sys.argv[1]
r0, r1, per = (int(x) for x in (sys.argv[2:5] if len(sys.argv) > 4 else (18, 21, 2)))
detail = "--no-detail" not in sys.argv
grp, name = gid.split("|")[:2]
if grp == "humans_train":
    opp = next({"kind": "humans_train", "how": "seat", "opp": e, "seed": 0} for e in ppo.pools()[1] if e["name"] == name)
else:
    opp = next(j for j in net._check_jobs("", net.gate_maps(False)[::2]) if j["kind"] == grp
               and str(j["opp"].get("name")) == name and str(j.get("map") or "seat") == gid.split("|")[2]
               and str(j["seed"]) == gid.split("|")[3])
opp = {**opp, "cut_s": 3000 if detail else 300}
orig = R._race
done: dict = {}
races = {"n": 0, "won": 0}


def fork(state, me, gd, stream, need, lag, sales, until, pr, **kw):
    him = 1 - int(me)
    words, counter = R._counter(state, me, gd, sales, until, pr)
    farms = R._sold(R._farm_sales(state, him, gd))
    t0 = int(state.tick)
    ob = {"his_on_us": None, "ours_on_him": None, "we_hit": None, "he_hit": None}
    l0 = (int(state.players[me].lives), int(state.players[him].lives))

    def obs(r, t):
        if ob["his_on_us"] is None and r.sent_alive(me):
            ob["his_on_us"] = t
        if ob["ours_on_him"] is None and r.sent_alive(him):
            ob["ours_on_him"] = t
        if ob["we_hit"] is None and int(r.lives(me)) < l0[0] + (kw.get("sent") and R._EXTRA_LIVES or 0):
            ob["we_hit"] = t
        ob["last"] = (t, int(r.lives(me)), int(r.lives(him)), float(r.state.players[him].cash))

    out = R.run(state, me, gd, ours=sales, his=farms if counter else (), stream=stream, by=int(me), lag=lag,
                counter=counter, foe=True, ticks=lag + pr.RUSH_TICKS, answer=obs, pr=pr, **kw)
    r = out[3]
    acc = [x for x in r.state.action_results if int(x.tick) >= t0 and type(x.action).__name__ == "SendBloons"]
    mine = [int(x.tick) - t0 for x in acc if int(x.player) == me and x.accepted]
    his = [int(x.tick) - t0 for x in acc if int(x.player) == him and x.accepted]
    return out, words, counter, ob, mine, his


def race(state, me, gd, stream, need, lag, sales=(), until=0, pr=R.DEFAULT):
    res = orig(state, me, gd, stream, need, lag, sales=sales, until=until, pr=pr)
    rnd = P.clock(state)[0]
    won = res[1] >= need and res[0] * pr.DEFEND_MARGIN < int(state.players[me].lives)
    races["n"] += 1
    races["won"] += won
    if won and races["won"] <= 2:
        print(f"WON r{rnd}: {res[2]}", flush=True)
    if won or not detail or not r0 <= rnd <= r1 or done.get(rnd, 0) >= per:
        return res
    done[rnd] = done.get(rnd, 0) + 1
    him = 1 - int(me)
    p = state.players[him]
    n = P.payouts(gd, float(p.income_timer), until)
    fs = sum(v for _i, v, _w in R._farm_sales(state, him, gd))
    out, words, counter, ob, mine, his = fork(state, me, gd, stream, need, lag, sales, until, pr)
    print(f"\n=== r{rnd} t{int(state.tick)} race: {res[2]}")
    print(f"  our stream {len(stream)} sends cost {P.cost(stream, state, me, gd):,.0f}, our cash "
          f"{float(state.players[me].cash):,.0f}, {len(sales)} sales; until {until} ticks")
    print(f"  his rush: {words}: {len(counter)} sends cost {P.cost(counter, state, him, gd):,.0f}; his cash "
          f"{float(p.cash):,.0f} + farm sales {fs:,.0f} + income {float(p.income):,.0f} x {n} payouts = "
          f"{float(p.cash) + fs + float(p.income) * n:,.0f}; his defence towers {len(R._defence(state, him))}, farms "
          f"{len(R._farm_sales(state, him, gd))}")
    print(f"  fork: lost {out[0]} hurt {out[1]} ticks {out[2]}; our sends issued at {mine[:3]}..{mine[-1:]} "
          f"({len(mine)}); his issued at {his[:3]}..{his[-1:]} ({len(his)} of {len(counter)}); his bloons on our track "
          f"from t{ob['his_on_us']}, we lose lives from t{ob['we_hit']}, our bloons on his track from "
          f"t{ob['ours_on_him']}; last (t, our lives, his lives, his cash) {ob.get('last')}")
    out2 = fork(state, me, gd, stream, None, lag, sales, until, pr, sent=True)
    print(f"  same race, we cannot die, no stop at need: lost {out2[0][0]} hurt {out2[0][1]}, our death at tick "
          f"{out2[0][2]}, ours on his track from t{out2[3]['ours_on_him']}, his on ours from t{out2[3]['his_on_us']}")
    out3 = fork(state, me, gd, stream, need, lag, sales, until, pr, towers=tuple(G.BOT_TOWERS))
    print(f"  same race, our defence answers played: lost {out3[0][0]} hurt {out3[0][1]} ticks {out3[0][2]}")
    return res


R._race = race
res = net._botlive_game((None, None, 0, True, False, opp, {**BOT, "params": {}}))
print("RESULT", res["id"], res["winner"], res["why"], "round", res["round"], "lives", res["lives"], "kills", res["kills"],
      "secs", res["seconds"], "errors", res["errors"], "races", races)
