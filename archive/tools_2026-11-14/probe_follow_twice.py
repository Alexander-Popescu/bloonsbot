"""Round 6 item 3: a step the followed line issued whose action has not landed is not issued twice. Plays the smoke's
game (its own process, ``PYTHONHASHSEED=0``) with a hook: right after the followed line issues a step, the line is
ended (a trigger at the next call, 6 ticks later, before the action lands 9 ticks after it was sent) and the core's
decision at that trigger is forced to issue the same action again. The game's submitted actions then show whether the
action went out once or twice; ``--cases`` forced cases, ``--off`` runs the same hook with the guard switched off (the
double issue it prevents).

    python tools/probe_follow_twice.py [--cases N] [--off]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def child(a: argparse.Namespace) -> int:
    from dataclasses import replace

    from bloonsim.decision_core import player as PL
    from bloonsim.decision_core import rules as RU
    from bloonsim.lab.answers import action_from_dict, action_to_dict
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R

    cases: list[dict] = []
    force: dict = {}
    orig_follow = PL.TablesPlayer._follow

    def follow(self, obs):
        out = orig_follow(self, obs)
        if out and self._line is not None and len(cases) < int(a.cases) and not force:
            t = int(obs.tick)
            force.update(tick=t, acts=[action_to_dict(x) for x in out])
            cases.append({"tick": t, "acts": list(force["acts"]), "forced": False})
            self._line["end_tick"] = t  # the next call ends the line ("end"): a decision before the action lands
            self._next = t + 1
            if a.off:
                self._line_out.clear()  # the guard's memory gone: what the guard prevents
        return out

    orig_decide = RU.RuleCoreV2.decide

    def decide(self, snap, **kw):
        d = orig_decide(self, snap, **kw)
        t = int(kw.get("tick") or 0)
        if force and t - int(force["tick"]) <= 30 and d is not None:
            acts = tuple((i, action_from_dict(x)) for i, x in enumerate(force["acts"]))
            d = replace(d, kind="answer", actions=acts)
            cases[-1]["forced"] = t
            force.clear()
        elif force and t - int(force["tick"]) > 30:
            force.clear()
        return d

    PL.TablesPlayer._follow = follow
    RU.RuleCoreV2.decide = decide
    pool = P.load_pool()
    fid = P.schedule(pool)[0]["fid"]
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))
    row = G.run_game(fixture, G.resolve_version("worktree", None, None), "fast", None)
    acts = row.get("actions") or []
    print(f"game: {row.get('result')} ({row.get('reason')}) r{row.get('end_round')} crash {str(row.get('crash'))[:200]}")
    for c in cases:
        t0 = int(c["tick"])
        near = [x for x in acts if t0 - 2 <= int(x[0]) <= t0 + 40]
        print(f"case t{t0}: line step(s) {c['acts']}; decision forced at {c['forced']}; submitted t{t0}..t{t0 + 40}: "
              f"{near}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cases", type=int, default=3)
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--child", action="store_true")
    a = ap.parse_args(argv)
    if a.child:
        return child(a)
    from bloonsim.league import version as V

    cmd = V.game_cmd(ROOT, "tools/probe_follow_twice.py", "--child", "--cases", str(a.cases),
                     *(("--off",) if a.off else ()))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
    print(proc.stdout[-20000:])
    if proc.returncode:
        print(proc.stderr[-3000:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
