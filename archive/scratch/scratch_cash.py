"""Scratch (not committed): scratch_cash.py ID r0 r1: one push game (bot seat, plan.py as it is); at every call in
rounds r0..r1 with cash above 500 that issues nothing, why: the eco sends, the late set, the plan / farms-first
step; repeats collapsed (reason, rounds, calls)."""
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
from bloonsim.league import game as G  # noqa: E402
from bloonsim.league import version as V  # noqa: E402

if G.hash_seed_problem() is not None:
    import subprocess

    sys.exit(subprocess.run(V.game_cmd(ROOT, "tools/scratch_cash.py", *sys.argv[1:]), env=V.game_env(),
                            check=False).returncode)
import net  # noqa: E402
from bloonsim.decision_core import plan as P  # noqa: E402
from bloonsim.decision_core import player as PL  # noqa: E402
from bloonsim.decision_core import react as R  # noqa: E402
from league_lib.arena import BOT  # noqa: E402

_k, name, mp, _s = sys.argv[1].split("|")
r0, r1 = int(sys.argv[2]), int(sys.argv[3])
p = next(x for x in net.push_specs()[0] if x["name"] == name)
opp = {"kind": "push", "how": "arena", "opp": p, "map": mp, "seed": 0, "cut_s": 600, "push_round": p["push_round"]}
tr: list = []
out = defaultdict(lambda: [set(), 0])
W = lambda a: repr(a)[:46]  # noqa: E731

o_lic, o_run, o_ms = R.licensed, R.run, R.money_step


def licensed(state, me, gd, acts, *a, **kw):
    got = []

    def run(*x, **y):
        f = o_run(*x, **y)
        got.append(f)
        return f
    R.run = run
    try:
        v = o_lic(state, me, gd, acts, *a, **kw)
    finally:
        R.run = o_run
    f = got[0] if got else None
    tr.append(f"licensed {'yes' if v else 'NO'} ({W(acts[0])} x{len(acts)}: fork lost {f and f[0]}, his {f and f[5]})")
    return v


def money_step(thought, short, think, ok=None):
    s = short()
    v = o_ms(thought, short, think, ok)
    if s:
        tr.append("money_step: short (position not holding / sale round)")
    return v


R.licensed, R.money_step = licensed, money_step
o_eco, o_late, o_plan, o_step, o_more = (PL.PlanPlayer._eco, PL.PlanPlayer._late, PL.PlanPlayer._plan,
                                         PL.PlanPlayer._step, PL.PlanPlayer._more)


def eco(self, st, me, tick, thought, nx):
    e, op = self.steps.economy, self._open(st, me)
    why = None
    if not self.steps.curve:
        why = "no curve"
    elif nx is not None and nx[0] >= len(e):
        why = "a defence step is due"
    elif P._room(st, me) <= 0:
        why = "send queue full"
    elif tick - self._eco_no.get(-1, -self.pr.ECO_RETRY_TICKS) < self.pr.ECO_RETRY_TICKS:
        why = f"licensed refused < {self.pr.ECO_RETRY_TICKS} ticks ago"
    else:
        top = max((float(s.income or 0) for s in e[:op[0] if op else len(e)] if s.kind == "eco"), default=0.0)
        tgt = max(top, P.eco_target(P.Step("eco"), st, self.steps.curve))
        inc = float(st.players[me].income)
        if inc + 1e-6 >= tgt:
            why = f"income {inc:.0f} >= target {tgt:.0f}"
        else:
            s = P.Step("eco", income=tgt)
            acts = P.actions(s, st, me, self.gd)
            per = P.cost(acts[:1], st, me, self.gd) if acts else float("inf")
            late = self._late(st, me, nx, price=True)
            low = self._pick(st, me, True) if late is None and self.low_off is None and self._low(st, me, nx) else None
            nxt = P.actions(e[op[0]], st, me, self.gd) if op else ()
            keep = late[1] if late else low[1] if low else P.cost(nxt, st, me, self.gd) if nxt else 0.0
            for_ = "late set" if late else "farms first" if low else (P.words(self.steps, op[0]) if op else "-")
            k = int((float(st.players[me].cash) - self.pr.ECO_HOLD * (keep if keep < float("inf") else 0)) // per) \
                if per < float("inf") else 0
            why = f"target {tgt:.0f} income {inc:.0f}, send ${per:.0f}, holds ${keep:,.0f} for {for_}: k={k}"
    n0 = len(tr)
    v = o_eco(self, st, me, tick, thought, nx)
    tr.insert(n0, f"eco: {why}" + (f" -> issued {len(v)}" if v else ""))
    return v


def plan(self, st, me, tick, thought, nx):
    low = self.low_off is None and self._low(st, me, nx)
    pk = self._pick(st, me, True) if low else None
    tr.append(f"farms first: {'on' if low else 'off'}" + (f", pick {W(pk[0][0])} ${pk[1]:,.0f}" if pk else "")
              + (f" (low_off {self.low_off})" if self.low_off else ""))
    return o_plan(self, st, me, tick, thought, nx)


def step(self, st, me, tick, thought, nx):
    if nx is None:
        tr.append("plan: no step (nx None)")
    else:
        tr.append(f"plan step {nx[0]} {P.words(self.steps, nx[0])} ${P.cost(nx[1], st, me, self.gd):,.0f}"
                  + (" (waits: refused before)" if self._wait(nx[0], tick) else ""))
    return o_step(self, st, me, tick, thought, nx)


def more(self, st, me, tick, thought, more=None, low=False):
    pk = self._pick(st, me, low, more)
    tr.append(f"more(low={low}): pick {pk and (W(pk[0][0]), pk[1])}")
    return o_more(self, st, me, tick, thought, more, low)


o_act = PL.PlanPlayer._act


def act(self, obs, urgent=False):
    tr.clear()
    res = o_act(self, obs, urgent)
    st = self._fork_state()
    if st is None:
        return res
    me = int(getattr(obs, "player", self.index or 0))
    rnd = P.clock(st)[0]
    real = [a for a in res if type(a).__name__ != "CollectAt"]
    if r0 <= rnd <= r1 and float(st.players[me].cash) > 500 and not real:
        late = self._late(st, me, P.next(self.steps, st, me, self.gd, self.dropped), price=True)
        key = " | ".join([*tr, f"late set: {late and (W(late[0][0]), late[1])}",
                          f"pending {len(self._pending)} stream {len(self._stream)}"])
        key = key.replace(f"{float(st.players[me].cash):,.0f}", "C")
        out[key][0].add(rnd)
        out[key][1] += 1
    return res


PL.PlanPlayer._eco, PL.PlanPlayer._plan, PL.PlanPlayer._step, PL.PlanPlayer._more = eco, plan, step, more
PL.PlanPlayer._act = act
res = net._botlive_game((None, None, 0, True, False, opp, dict(BOT)))
print("RESULT", res["id"], res["why"], "round", res["round"], "lives", res["lives"])
for k, (rs, n) in sorted(out.items(), key=lambda kv: -kv[1][1]):
    print(f"[{n} calls, rounds {sorted(rs)}] {k}")
