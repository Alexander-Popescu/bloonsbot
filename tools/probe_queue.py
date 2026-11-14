"""Round 8 item 3 / 4: the player's queue and in-flight runs at chosen ticks of a fixture's game (its own process,
``PYTHONHASHSEED=0``): per decision call inside the window, the queued rows (due tick, action, token), each run of
an enacted decision (its actions issued / ran / not run, and why), the in-flight view the core is handed, and the
cash. No change to the game.

    python tools/probe_queue.py --fixture DUDOFVR/1#0 --from 11530 --to 11800 [--every 30]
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
    from bloonsim.decision_core import player as PL
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R

    last = {"t": -10 ** 9}
    orig = PL.TablesPlayer._decide

    def dump(self, obs) -> None:
        t = int(obs.tick)
        q = getattr(self, "_queue", None) or []
        print(f"\n-- t{t} cash {round(float(getattr(obs.me, 'cash', 0) or 0))} lives {getattr(obs.me, 'lives', None)}"
              f" queue {len(q)}", flush=True)
        for p in list(q)[:12]:
            print(f"   queued {str(p)[:200]}")
        for tok, run in list((getattr(self, "_runs", None) or {}).items())[-6:]:
            acts = run.get("actions") or []
            iss, ran = run.get("issued") or set(), run.get("ran") or set()
            nr = {id(x) for x in run.get("notrun") or ()}
            st = ["ran" if id(x) in ran else "notrun" if id(x) in nr else "issued" if id(x) in iss else "due"
                  for x in acts]
            print(f"   run {tok} kind {self._tx_kind.get(tok)}: " + "; ".join(
                f"{type(x).__name__}({getattr(x, 'tower', getattr(x, 'tower_id', ''))}) {s}" for x, s in zip(acts, st))
                + f" | why {run.get('why')} landed {run.get('landed')}")
        try:
            print(f"   inflight view {self._inflight_view(t)}")
        except Exception as e:  # noqa: BLE001
            print(f"   inflight view error {type(e).__name__}: {e}")
        print(f"   notes {[n for n in list(self.notes)[-6:]]}")

    def decide(self, obs, *args, **kw):
        t = int(obs.tick)
        if int(a.frm) <= t <= int(a.to) and t - last["t"] >= int(a.every):
            last["t"] = t
            dump(self, obs)
        return orig(self, obs, *args, **kw)

    PL.TablesPlayer._decide = decide
    pool = P.load_pool()
    fid = str(a.fixture)
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))
    row = G.run_game(fixture, G.resolve_version("worktree", None, None), "fast", None)
    print(f"\ngame: {row.get('result')} ({row.get('reason')}) r{row.get('end_round')} lives {row.get('lives')} crash "
          f"{str(row.get('crash'))[:300]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fixture", default="DUDOFVR/1#0")
    ap.add_argument("--from", dest="frm", type=int, default=0)
    ap.add_argument("--to", type=int, default=10 ** 9)
    ap.add_argument("--every", type=int, default=30)
    ap.add_argument("--child", action="store_true")
    a = ap.parse_args(argv)
    if a.child:
        return child(a)
    from bloonsim.league import version as V

    cmd = V.game_cmd(ROOT, "tools/probe_queue.py", "--child", "--fixture", a.fixture, "--from", str(a.frm), "--to",
                     str(a.to), "--every", str(a.every))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
    print(proc.stdout[-40000:])
    if proc.returncode:
        print(proc.stderr[-3000:])
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
