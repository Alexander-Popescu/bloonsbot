"""Scratch (not committed): scratch_push.py list | ID: the P6/P7 games of push8_base, or one push game replayed (bot
seat, LATE_SET the kept values): boards at rounds 18/20/22/24 and at the push's entry, the late set's open step, every
defence purchase from the push round on, the death."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
if sys.argv[1] == "list":
    for g in json.loads((ROOT / "game_data/test/push8_base.json").read_text())["games"]:
        if g["id"].split("|")[1] in ("P6", "P7"):
            print(g["id"], g["result"], g["why"], g["round"], g["lives"], g.get("push"))
    sys.exit(0)
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_push.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.decision_core import plan as P  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from league_lib.arena import BOT  # noqa: E402

_k, name, mp, _s = sys.argv[1].split("|")
p = next(x for x in net.push_specs()[0] if x["name"] == name)
opp = {"kind": "push", "how": "arena", "opp": p, "map": mp, "seed": 0, "cut_s": 600, "push_round": p["push_round"]}
flags = {"LATE_SET": ((13, "MonkeyApprentice", 1, 3, 2, 0), (21, "MonkeyApprentice", 1, 3, 4, 0),
                      (24, "Bloonchipper", 0, 4, 1, 2)), **{k.split("=")[0]: k.split("=")[-1] != "False" for k in sys.argv[2:]}}
orig, seen, last = R.defend, set(), {}


def board(state, me, why, pl):
    tw = {}
    for t in state.sides[me].towers.values():
        if getattr(t, "kind", "tower") == "tower":
            tw.setdefault(P.NAMES.get(t.type_name, t.type_name), []).append(
                f"{tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)}")
    s = state.players[me]
    pw = [f"{str(x.power).split('_')[-1]} {getattr(x, 'uses', '?')}/{getattr(x, 'max_uses', '?')}" for x in s.powers]
    late = None
    if pl is not None:
        nx = P.next(pl.steps, state, me, pl.gd, pl.dropped)
        late = pl._late(state, me, nx, price=True)
        late = None if late is None else (repr(late[0][0])[:60], late[1])
    print(f"{why} t{int(state.tick)}: lives {int(s.lives)} cash {float(s.cash):,.0f} income {float(s.income):,.0f} "
          f"{ {k: sorted(v, reverse=True) for k, v in sorted(tw.items())} } powers {pw} | late set next: {late} "
          f"pending {len(pl._pending) if pl else '?'}", flush=True)


def defend(state, me, gd, towers, steps, sold, rows, *a, **kw):
    fr = sys._getframe(1)
    live = fr.f_code.co_filename.endswith("player.py")
    if not live:
        return orig(state, me, gd, towers, steps, sold, rows, *a, **kw)
    pl = fr.f_locals.get("self")
    rnd = P.clock(state)[0]
    sd = state.sides[me]
    n = int(sd.bloons.n)
    sent = bool(n and (sd.bloons.sent[:n] & sd.bloons.alive[:n]).any())
    if rnd == 8 and "spot" not in seen and pl is not None:
        seen.add("spot")
        from bloonsim import constants as C
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.maps_ai.placement import legal, nearest_legal

        buys = [s for s in pl.steps.economy if s.kind == "buy" and s.tower in ECO_TOWERS]
        print("FARM SPOTS r8: plan farm spots", [(s.tower, s.spot, nearest_legal(sd, gd, str(s.tower), *s.spot))
                                                 for s in buys], flush=True)
        typ = str(buys[0].tower) if buys else "BananaFarm"
        grid = [(x, y) for x in range(0, int(C.SIDE_WIDTH), 4) for y in range(0, int(C.SIDE_HEIGHT), 4)
                if legal(sd, gd, typ, float(x), float(y))]
        print(f"FARM SPOTS r8: legal {typ} points on a 4 px grid over the side ({C.SIDE_WIDTH}x{C.SIDE_HEIGHT}): "
              f"{len(grid)}, e.g. {grid[:5]}; MonkeyApprentice points: "
              f"{sum(legal(sd, gd, 'MonkeyApprentice', float(x), float(y)) for x in range(0, 240, 4) for y in range(0, 320, 4))}",
              flush=True)
        sys.exit(0)
    if 6 <= rnd <= 24 and rnd not in seen:
        seen.add(rnd)
        board(state, me, f"r{rnd}", pl)
    if sent and "push" not in seen:
        seen.add("push")
        board(state, me, f"PUSH ENTERS r{rnd}", pl)
    last["t"], last["lives"] = int(state.tick), int(state.players[me].lives)
    ans = orig(state, me, gd, towers, steps, sold, rows, *a, **kw)
    if ans is not None and rnd >= p["push_round"] - 1:
        print(f"   r{rnd} t{int(state.tick)} lives {int(state.players[me].lives)} cash {float(state.players[me].cash):,.0f}"
              f" BUY {ans.label}" + (f" (sells {list(ans.sells)})" if ans.sells else ""), flush=True)
    return ans


R.defend = defend
print(sys.argv[1], "push round", p["push_round"], "sends", p.get("sends"), flush=True)
res = net._botlive_game((None, None, 0, True, False, opp, {**BOT, "params": flags}))
print("RESULT", res["id"], res["winner"], res["why"], "round", res["round"], "lives", res["lives"], "secs",
      res["seconds"], "errors", res["errors"], "push", res.get("push"), "last think", last)
