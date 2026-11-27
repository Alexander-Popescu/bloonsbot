"""Scratch (not committed): scratch_defend.py KIND NAME MAP MAX_ROUND [PARAM=VALUE ...]: one game (net._botlive_game,
the bot seat, a push or long opponent): per round the board at its first think, and every live defence purchase."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_defend.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.decision_core import plan as P  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from league_lib.arena import BOT  # noqa: E402
from net_lib.data import PASSIVE  # noqa: E402

kind, name, mp, top = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
flags = {k: (True if v == "True" else float(v) if "." in v else int(v)) for k, v in (x.split("=") for x in sys.argv[5:])}
if kind == "push":
    p = next(x for x in net.push_specs()[0] if x["name"] == name)
    opp = {"kind": "push", "how": "arena", "opp": p, "map": mp, "seed": 0, "cut_s": 600, "push_round": p["push_round"]}
else:
    opp = {"kind": "long", "how": "arena", "opp": {**PASSIVE, "max_round": top}, "map": mp, "seed": 0, "cut_s": 600}
orig, seen = R.defend, set()


def board(state, me, rnd):
    tw = {}
    for t in state.sides[me].towers.values():
        if getattr(t, "kind", "tower") == "tower":
            k = P.NAMES.get(t.type_name, t.type_name)
            tw.setdefault(k, []).append(f"{tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)}")
    pl = state.players[me]
    print(f"r{rnd}: lives {int(pl.lives)} cash {float(pl.cash):,.0f} income {float(pl.income):,.0f} "
          f"{ {k: sorted(v, reverse=True) for k, v in sorted(tw.items())} }", flush=True)


def defend(state, me, gd, towers, steps, sold, rows, *a, **kw):
    live = sys._getframe(1).f_code.co_filename.endswith("player.py")
    rnd = P.clock(state)[0]
    if live and rnd not in seen:
        seen.add(rnd)
        board(state, me, rnd)
    ans = orig(state, me, gd, towers, steps, sold, rows, *a, **kw)
    if live and ans is not None:
        print(f"   r{rnd} t{int(state.tick)} BUY {ans.label}" + (f" (sells {list(ans.sells)})" if ans.sells else ""),
              flush=True)
    return ans


orig_lic = R.licensed
lic_n: dict = {}


def licensed(state, me, gd, acts, steps, sold, *a, **kw):
    v = orig_lic(state, me, gd, acts, steps, sold, *a, **kw)
    rnd = P.clock(state)[0]
    if sys._getframe(1).f_code.co_filename.endswith("player.py") and 4 <= rnd <= 12 and lic_n.get(rnd, 0) < 6:
        lic_n[rnd] = lic_n.get(rnd, 0) + 1
        pr = kw.get("pr", R.DEFAULT)
        st2 = steps
        for x in acts:
            st2 = P.claim(st2, state, me, x, sold)[0]
        f = R.run(state, me, gd, ours=acts, steps=st2, sold=sold, ticks=R.next_end(state, gd, pr),
                  issued=kw.get("issued", ()), money=False, sent=True, hush=kw.get("hush", -1), pr=pr)
        print(f"   r{rnd} t{int(state.tick)} licensed {v}: {[repr(x)[:50] for x in acts]} cost "
              f"{P.cost(list(acts), state, me, gd):,.0f} cash {float(state.players[me].cash):,.0f}: fork lost {f[0]}, "
              f"to his sends {f[5]}, our lives {int(state.players[me].lives)}", flush=True)
    return v


R.defend = defend
print(kind, name, mp, "params", flags, flush=True)
res = net._botlive_game((None, None, 0, True, False, opp, {**BOT, "params": flags}))
print("RESULT", res["id"], res["winner"], res["why"], "round", res["round"], "lives", res["lives"], "secs",
      res["seconds"], "errors", res["errors"], "push", res.get("push"))
