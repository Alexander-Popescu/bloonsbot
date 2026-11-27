"""The smoke check.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/smoke.py [--skip-game] [--skip-live]

1. ``import bloonsim``; the bot's plan and the map spots of both sides of :data:`MAPS` (``step_maps``);
2. one round-1 ladder game on the first ladder seat (``ladder.py one``, about 20 s, under
   ``game_data/league/smoke/ladder``); with ``--full`` instead one fast-tier league game (5 minutes) on the first fixture of the schedule with this working tree as the version, as its own
   process started as the runner starts games (``tools/league.py game``, ``PYTHONHASHSEED=0``), its row written to
   ``<this worktree>/game_data/league/smoke/game.jsonl`` and its decision log under ``.../smoke/logs`` (replaced each
   run; inside the worktree that ran it, never shared; never into ``games/``); it passes when the row has no
   ``crash``;
3. ``bloonsim.live.loop`` replay mode (``run_trace``, the trace's tick clock, in-process labs) started on the newest
   recorded session under the main checkout's ``game_data/live_sessions/`` and run for :data:`LIVE_TICKS` ticks
   without an exception.

One line per step; exit 0 when every step passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: the live loop's replay runs this many engine ticks after its first frame
LIVE_TICKS = 180
#: the maps whose plan and spots the smoke check builds (``step_maps``)
MAPS = ("marsh", "leaky_pipes", "temple", "interchange")


def _fail(e: BaseException) -> str:
    return f"{type(e).__name__}: {e} | " + traceback.format_exc().strip().splitlines()[-1][:200]


def step_import() -> tuple[bool, str]:
    import bloonsim  # noqa: F401
    from bloonsim.decision_core.plan import searchable
    from bloonsim.fast import compiled_problem

    n = len(searchable(ROOT / "tools" / "league_lib" / "params.json"))  # raises when it and plan.Params drift
    why = compiled_problem()
    return not why, why or (f"bloonsim from {Path(bloonsim.__file__).parent}, compiled engines loaded, "
                            f"{n} searched parameters match plan.Params")


def step_maps() -> tuple[bool, str]:
    """The bot's plan (``plan.plan_for``) and the spots (``map_spots.spots``) of both sides of each of
    :data:`MAPS`: every plan has steps, every side farm spots and spots of each defence type."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core.map_spots import spots
    from bloonsim.engine.state import SideState

    gd, bad, rows = load_game_data(), [], []
    for m in MAPS:
        for i, side in enumerate(("left", "right")):
            sd = SideState(index=i, map_name=m, map_side=side)
            s, pl = spots(gd, sd), P.plan_for(gd, sd)
            if not pl.all or not s.farms or not all(s.defence.values()):
                bad.append(f"{m} {side}")
            rows.append(f"{m} {side} {len(s.farms)} farms")
    return not bad, (f"no plan or spots: {bad}; " if bad else "") + ", ".join(rows)


def step_game(core: str | None = None, tag: str | None = None, fixture: str | None = None,
              full: bool = False) -> tuple[bool, str]:
    """One fast game as its own process, started as the runner starts games (``version.game_cmd`` / ``game_env``:
    ``PYTHONHASHSEED=0``); ``core``: the version's params as a JSON object (the plan bot takes none: a non-empty
    one raises, ``league.bots.make_bot``); ``tag``: the decision log goes to ``logs/<tag>/`` (its name carries the
    commit hash: no run overwrites another's); ``fixture``: this pool fixture id instead of the schedule's first."""
    import subprocess

    from bloonsim.league import pool as P
    from bloonsim.league import row as R
    from bloonsim.league import version as V

    if not full:  # the short game: one round-1 ladder seat (about half a minute), as ``ladder.py run`` starts it
        sys.path.append(str(ROOT / "tools"))
        from ladder_lib.game import survival_fids

        fid = str(fixture) if fixture else survival_fids()[0]
        od = ROOT / "game_data" / "league" / "smoke" / "ladder"
        cmd = V.game_cmd(ROOT, "tools/ladder.py", "one", "--fid", fid, "--version", "worktree", "--round", "1",
                         "--out-root", str(od), *(("--core", core) if core else ()))
        proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
        out = (proc.stdout + proc.stderr).strip()
        return proc.returncode == 0 and "crash" not in out and "forks None" not in out, out[-400:]
    pool = P.load_pool()
    fx = P.schedule(pool)
    if not fx:
        return False, "the pool has no fixtures"
    # the run's own files inside the worktree that ran it (never a file shared between worktrees)
    smoke = ROOT / "game_data" / "league" / "smoke"
    smoke.mkdir(parents=True, exist_ok=True)
    out = smoke / "game.jsonl"
    if out.is_file():
        out.unlink()
    logs = smoke / "logs" / tag if tag else smoke / "logs"
    fid = str(fixture) if fixture else str(fx[0]["fid"])
    cmd = V.game_cmd(ROOT, "tools/league.py", "game", "--fid", fid, "--version", "worktree", "--tier",
                     "fast", "--out", str(out), "--log-dir", str(logs), "--keep-log",
                     *(("--core", core) if core else ()))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=V.game_env(), check=False)
    rows = R.read_rows(out)
    if not rows:
        return False, f"no row (exit {proc.returncode}): {(proc.stdout + proc.stderr)[-400:]}"
    row = rows[-1]
    hr = [w for ln in proc.stdout.splitlines() if "hash_randomization" in ln
          for w in [ln.split("hash_randomization", 1)[1].split()[0]]]
    if hr != ["0"]:
        return False, f"the game process ran with hash_randomization {hr or '?'} (PYTHONHASHSEED=0 not in effect)"
    lives = row.get("lives") or [None, None]
    msg = (f"{row['fid']} ({row['map']}, {row['ruleset']}): {row['result']} ({row['reason']}) round "
           f"{row['end_round']} lives {lives[0]}-{lives[1]} forks {row['forks']} wall {row['wall_s']} s, "
           f"hash_randomization 0, digest {str(row.get('digest'))[:16]} -> {out}")
    if row.get("crash"):
        return False, msg + " crash: " + str(row["crash"]).splitlines()[0]
    return True, msg


def _newest_session_trace() -> tuple[Path, Path]:
    from bloonsim.league.paths import main_checkout

    root = main_checkout() / "game_data" / "live_sessions"
    sessions = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith("_")),
                      key=lambda d: d.stat().st_mtime, reverse=True)
    for s in sessions:
        tr = None
        summ = s / "summary.json"
        if summ.is_file():
            try:
                p = Path(str(json.loads(summ.read_text(encoding="utf-8")).get("trace") or ""))
                tr = p if p.is_file() else None
            except (OSError, ValueError):
                tr = None
        if tr is None:
            hits = sorted((s / "traces" / "validation").glob("*.btrace"))
            tr = hits[-1] if hits else None
        if tr is not None:
            return s, tr
    raise FileNotFoundError(f"{root}: no session with a trace")


def step_live(ticks: int = LIVE_TICKS) -> tuple[bool, str]:
    from bloonsim.live.loop import run_trace

    from bloonsim.live.declog import iter_log
    from bloonsim.live.overlay import OverlayModel

    session, trace = _newest_session_trace()
    log = ROOT / "game_data" / "league" / "smoke" / "live_dec.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = run_trace(str(trace), workers=0, fast=True, max_ticks=int(ticks), decision_log=str(log))
    rep = out.get("player_report") or {}
    errs = list(out.get("first_errors") or []) + ([out["warm_up_error"]] if out.get("warm_up_error") else [])
    if errs:  # a decision that raised is a row in the loop's log, not an exception here
        return False, f"{session.name}: {len(errs)} decision errors, first: {errs[0]}"
    # the overlay's two lists, from the decision log the replay wrote
    m = OverlayModel(clock=lambda: 0.0, budgets={})
    for rec in iter_log(log):
        m.on_decision_record(rec)
    panels = "".join(f"\n  [{p.title}]" + "".join(f"\n    {t}" for t, _l in p.lines)
                     for p in (m.plan_panel(0.0), m.weighing_panel(0.0)))
    if m.plan is None:
        return False, f"{session.name}: the replay wrote no plan record for the overlay"
    return True, (f"{session.name}: replay of {trace.name} ran {int(ticks)} ticks ({rep.get('decisions')} thinks, "
                  f"{rep.get('forks_run')} forks, {m.plan_n} plan records); the overlay shows:{panels}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="the smoke check: import, one fast league game, the live replay starts")
    ap.add_argument("--skip-game", action="store_true")
    ap.add_argument("--skip-live", action="store_true")
    ap.add_argument("--full", action="store_true", help="a whole fast-tier league game (minutes) instead of one "
                                                        "round-1 ladder seat")
    ap.add_argument("--core", default=None, help="the game with these RuleCoreV2 fields (a JSON object, or a JSON "
                                                 "file holding one) over the defaults: a switch's never-run path")
    ap.add_argument("--live-ticks", type=int, default=LIVE_TICKS, help="the live replay's engine ticks")
    ap.add_argument("--tag", default=None, help="the game's decision log under logs/<tag>/ (one name per run)")
    ap.add_argument("--fixture", default=None, help="a pool fixture id for the game (default: the schedule's first)")
    a = ap.parse_args(argv)
    if a.core and Path(a.core).is_file():  # a JSON file of the fields (no quoting on the command line)
        a.core = Path(a.core).read_text(encoding="utf-8").strip()
    steps = [("import", step_import), ("maps", step_maps)]
    if not a.skip_game:
        steps.append(("game", lambda: step_game(a.core, a.tag, a.fixture, a.full)))
    if not a.skip_live:
        steps.append(("live replay", lambda: step_live(int(a.live_ticks))))
    ok_all = True
    for name, fn in steps:
        t0 = time.perf_counter()
        try:
            ok, msg = fn()
        except Exception as e:  # noqa: BLE001 - a failed step is a line, not a traceback
            ok, msg = False, _fail(e)
        ok_all = ok_all and ok
        print(f"{'ok  ' if ok else 'FAIL'} {name} ({time.perf_counter() - t0:.0f} s): {msg}", flush=True)
    print("smoke: " + ("passed" if ok_all else "FAILED"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
