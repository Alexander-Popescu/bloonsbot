"""scratch (not committed): one arena game, bot vs the passive opponent, snowy_castle seed 0 to round 20, with per
round cash / income / farms / open plan step, economy-step verdicts and spending by kind."""
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.append(str(ROOT / "tools"))

from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    p = subprocess.run(V.game_cmd(ROOT, "tools/scratch_fwc_game.py", *sys.argv[1:]), capture_output=True, text=True,
                       env=V.game_env(), check=False)
    print((p.stdout + p.stderr).strip()[-20000:])
    sys.exit(p.returncode)

from bloonsim.decision_core import plan as P  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from bloonsim.decision_core.player import PlanPlayer  # noqa: E402
from league_lib.arena import BOT, play  # noqa: E402
from net_lib.data import PASSIVE  # noqa: E402

ROWS = {}
VERD = defaultdict(Counter)
SPEND = defaultdict(Counter)
CUR = [None, 0]
PL = [None]
LIC = [None]


def rnd(st):
    return P.clock(st)[0]


o_begin = PlanPlayer._begin


def begin(self, obs, st, tick, me):
    o_begin(self, obs, st, tick, me)
    PL[0] = (self, st, me)
    r = rnd(st)
    self._st = st
    if r not in ROWS and getattr(self, "_me_mark", True):
        tw = [t for t in st.sides[me].towers.values() if getattr(t, "kind", "tower") == "tower"]
        nx = P.next(self.steps, st, me, self.gd, self.dropped)
        op = P.open_steps(self.steps, st, me, self.dropped)
        ROWS[r] = {"cash": round(float(st.players[me].cash)), "income": round(float(st.players[me].income)),
                   "lives": int(st.players[me].lives),
                   "farms": sorted(f"{t.p1}/{t.p2}" for t in tw if t.type_name == "BananaFarm"),
                   "other": sorted(f"{t.type_name[:6]} {t.p1}/{t.p2}" for t in tw if t.type_name != "BananaFarm"),
                   "open": P.words(self.steps, op[0]) if op else "plan done",
                   "past_plan": self._past_plan(st, me)}


PlanPlayer._begin = begin

o_ms = R.money_step


def money_step(thought, short, think, ok=None):
    if CUR[0] is None:
        return o_ms(thought, short, think, ok)
    s0 = bool(short())
    LIC[0] = None
    res = o_ms(thought, short, think, ok)
    r = CUR[1]
    if res is None:
        VERD[r][f"{CUR[0]} played"] += 1
    elif s0:
        VERD[r][f"{CUR[0]} waits: position not holding / sale round (short)"] += 1
    elif res:
        VERD[r][f"{CUR[0]} waits: think answer bought instead"] += 1
    elif LIC[0] is False:
        VERD[r][f"{CUR[0]} waits: licensed False"] += 1
    else:
        VERD[r][f"{CUR[0]} waits: other"] += 1
    return res


R.money_step = money_step
o_lic = R.licensed


def licensed(*a, **k):
    v = o_lic(*a, **k)
    LIC[0] = v
    return v


R.licensed = licensed


def wrap(name):
    o = getattr(PlanPlayer, name)

    def f(self, st, me, tick, thought, *a, **k):
        CUR[0], CUR[1] = name, rnd(st)
        try:
            res = o(self, st, me, tick, thought, *a, **k)
            if name == "_more" and not res:
                VERD[rnd(st)]["_more empty (cash short of cheapest, or waits)"] += 1
            return res
        finally:
            CUR[0] = None
    setattr(PlanPlayer, name, f)


wrap("_step")
wrap("_more")
o_issue = PlanPlayer._issue


def issue(self, st, me, tick, acts):
    r = rnd(st)
    for a in acts:
        n = type(a).__name__
        c = P.cost([a], st, me, self.gd)
        c = 0 if c == float("inf") else c
        if n == "SendBloons":
            k = "kill sends" if self._stream else "eco sends"
        elif any(a is b for b in self._answer):
            k = "defence answer"
        elif n == "PlaceTower":
            k = "farm" if a.tower == "BananaFarm" else "plan defence"
        elif n == "UpgradeTower":
            t = st.sides[me].towers.get(int(a.tower_id))
            k = "farm" if t is not None and t.type_name == "BananaFarm" else "other upgrade"
        else:
            k = n
        SPEND[r][k] += round(c)
    o_issue(self, st, me, tick, acts)


PlanPlayer._issue = issue

res = play(dict(BOT), dict(PASSIVE), sys.argv[1] if len(sys.argv) > 1 else "snowy_castle", 0, 20)
print(json.dumps({k: v for k, v in res.items() if k not in ("stats",)}, default=str)[:1500])
for r in sorted(ROWS):
    print(f"r{r}", ROWS[r], dict(SPEND.get(r, {})), dict(VERD.get(r, {})))
pl, st, me = PL[0]
print("low_off", pl.low_off, "dropped", sorted(pl.dropped))
for i, s in enumerate(pl.steps.economy):
    print(i, s.kind, s.tower, s.spot, s.path, s.tier, s.what, P.done(pl.steps, i, st, me, pl.dropped))
print("farms", [(round(t.x), round(t.y), t.p1, t.p2) for t in st.sides[me].towers.values() if t.type_name == "BananaFarm"])
print("notes", [n for n in getattr(pl, "notes", []) if "plan step" in str(n)][:20])
