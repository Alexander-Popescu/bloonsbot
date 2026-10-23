"""The league of exploiters, stage 4 of G4 (bloonsim/train/league.py; docs/training/G4_STAGES45_PLAN_2026-10-23.md
§3.3, §5.1; docs/training/LEAGUE.md). The coordinator's runs (docs/AGENT_RULES.md §1): agents never start them.

    python3 -I tools/venv_run.py . tools/league.py generation --run league_a --gen 1 --champion c1 \\
        --phase oracle,replan --replan lines,counters --workers 8 --resume          # day job (3-4.5 h)
    python3 -I tools/venv_run.py . tools/league.py generation --run league_a --gen 1 \\
        --phase measure,accept --workers 8 --resume                                 # night job (about 9-10 h)
    python3 -I tools/venv_run.py . tools/league.py loop --run league_a --generations 5 --workers 8 --resume
    python3 -I tools/venv_run.py . tools/league.py report --run league_a
    python3 -I tools/venv_run.py . tools/league.py final --run league_a --games 120 --workers 8

--run: a name (docs/training/runs/league/<name>/) or a directory. The first command of a run creates
<DIR>/league.json with the run's config (LeagueCfg defaults, --set key=value to change one at creation, e.g.
--set seed=3); later commands need --resume and may not change it. Every phase resumes from its own files (the
search's search.json, the exploitability member files, one pair json per member, the counter-label file, the
stage-3 loop.json). --g1 pass|fail records the unit gate instead of running it (default: run the G1 test set at
this checkout with pytest). Every generation command rewrites docs/training/results/league_<run>.md and
docs/training/results/league/<run>_g<g>.md. Wall times go to the log only, never to the state.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim.train.league import (G1_TESTS, PHASES, REPLAN_MODES, League, LeagueCfg, Locations,  # noqa: E402
                                   Runner, run_dir_of, write_reports)

_MODS: dict[str, Any] = {}


def tool(name: str) -> Any:
    """``tools/<name>.py`` as a module (loaded once, by path: the tools are scripts, not a package)."""
    if name not in _MODS:
        spec = importlib.util.spec_from_file_location(f"_league_tool_{name}", ROOT / "tools" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        _MODS[name] = mod
    return _MODS[name]


def _after(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


class ToolRunner(Runner):
    """The tools in-process (exploitability, evaluate, counter_table, train_value, death_audit) and the unit gate as
    a pytest subprocess; wall-clock stamps on every log line."""

    def __init__(self, *, workers: int | None = None) -> None:
        self.t0 = time.perf_counter()
        super().__init__(workers=workers, log=lambda m: print(f"[{time.perf_counter() - self.t0:9.1f}s] {m}",
                                                             flush=True))

    def stamp(self) -> dict[str, Any]:
        from bloonsim.eval.harness import git_commit

        return {"date": _dt.date.today().isoformat(), "commit": git_commit()}

    def _main(self, name: str, argv: list[str]) -> None:
        self.log(f"{name}.py {' '.join(argv)}")
        rc = tool(name).main(list(argv))
        if rc:
            raise RuntimeError(f"tools/{name}.py exited {rc}: {' '.join(argv)}")

    def counter_label(self, argv: list[str]) -> None:
        self._main("counter_table", argv)

    def counter_build(self, argv: list[str]) -> None:
        self._main("counter_table", argv)

    def train_value(self, argv: list[str]) -> None:
        self._main("train_value", argv)

    def exploitability(self, argv: list[str]) -> dict[str, Any]:
        self.log(f"exploitability.py {' '.join(argv)}")
        mod = tool("exploitability")
        return mod.run(mod._args(list(argv)), argv=list(argv), gd=self.gd(), say=self.log)

    def evaluate(self, argv: list[str]) -> dict[str, Any]:
        self._main("evaluate", argv)
        return json.loads(Path(_after(argv, "--json")).read_text(encoding="utf-8"))

    def death_audit(self, summary: Any, logs: str | None) -> dict[str, Any]:
        lp = Path(logs) if logs and Path(logs).is_dir() else None
        return tool("death_audit").audit(summary, lp)

    def unit_gate(self, behaviour: str) -> dict[str, Any]:
        from bloonsim.decision.behaviour import load_behaviour
        from bloonsim.eval.harness import git_commit

        b = load_behaviour(behaviour)
        # through venv_run: this interpreter sees the venv's packages only on its sys.path, a child would not
        cmd = [sys.executable, "-I", str(ROOT / "tools" / "venv_run.py"), str(ROOT), "-m", "pytest", "-q", "-p",
               "no:cacheprovider", "-m", "not slow", *G1_TESTS]
        self.log(f"G1: {' '.join(cmd[3:])} (candidate {b.name} {b.hash[:16]})")
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True)
        tail = (r.stdout or "").strip().splitlines()[-1:] or [""]
        return {"passed": r.returncode == 0, "commit": git_commit(), "tests": list(G1_TESTS),
                "returncode": r.returncode, "source": "pytest", "detail": tail[0], "behaviour_hash": b.hash}


def _sets(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for it in items or ():
        k, _, v = it.partition("=")
        if not k or not _:
            raise SystemExit(f"--set {it!r}: key=value")
        try:
            out[k.strip()] = json.loads(v)
        except json.JSONDecodeError:
            out[k.strip()] = [x.strip() for x in v.split(",")] if "," in v else v
    return out


def _args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(s: argparse.ArgumentParser) -> None:
        s.add_argument("--run", required=True)
        s.add_argument("--workers", type=int, default=None)
        s.add_argument("--resume", action="store_true")
        s.add_argument("--champion", default=None, help="the start champion's behaviour (a new run only)")
        s.add_argument("--set", action="append", default=[], help="key=value of the run's config (a new run)")

    g = sub.add_parser("generation")
    common(g)
    g.add_argument("--gen", type=int, required=True)
    g.add_argument("--phase", default=",".join(PHASES))
    g.add_argument("--replan", default=None, help=f"modes of {REPLAN_MODES} (default the run's config)")
    g.add_argument("--g1", default="run", choices=("run", "pass", "fail"))
    lp = sub.add_parser("loop")
    common(lp)
    lp.add_argument("--generations", type=int, default=None, help="accepted generations to stop at (a new run)")
    lp.add_argument("--max-generations", type=int, default=None)
    lp.add_argument("--replan", default=None)
    lp.add_argument("--g1", default="run", choices=("run", "pass", "fail"))
    r = sub.add_parser("report")
    r.add_argument("--run", required=True)
    f = sub.add_parser("final")
    f.add_argument("--run", required=True)
    f.add_argument("--games", type=int, default=None)
    f.add_argument("--workers", type=int, default=None)
    return ap.parse_args(argv)


def _csv(s: str | None) -> list[str] | None:
    return None if s is None else [x.strip() for x in s.split(",") if x.strip()]


def _header(argv: list[str] | None) -> list[str]:
    from bloonsim.decision.declog import engine_stamp, sha
    from bloonsim.eval.harness import git_commit

    cmd = "python3 -I tools/venv_run.py . tools/league.py " + " ".join(argv if argv is not None else sys.argv[1:])
    return [f"Commit `{git_commit()}`, engine stamp `{sha(engine_stamp())}`. Command: `{cmd}`", ""]


def main(argv: list[str] | None = None) -> int:
    A = _args(argv)
    run_dir = run_dir_of(A.run)
    loc = Locations()
    if A.cmd == "report":
        from bloonsim.train.league import load_state

        for p in write_reports(load_state(run_dir), loc, header=_header(argv)):
            print(f"wrote {p}")
        return 0
    runner = ToolRunner(workers=getattr(A, "workers", None))
    if A.cmd == "final":
        lg = League(run_dir, runner, loc=loc, resume=True)
        res = lg.final(games=A.games)
        write_reports(lg.state, loc, header=_header(argv))
        print(json.dumps(res, indent=1, sort_keys=True, default=str))
        return 0
    new = not (run_dir / "league.json").is_file()
    sets = _sets(A.set)
    if A.cmd == "loop" and A.generations is not None:
        sets["generations"] = A.generations
    cfg = LeagueCfg().with_(**sets) if (new or sets) else None
    if not new and cfg is not None:
        from bloonsim.train.league import load_state

        cfg = load_state(run_dir).cfg.with_(**sets)
    lg = League(run_dir, runner, cfg=cfg, loc=loc, resume=A.resume, start_champion=A.champion if new else None,
                run=Path(A.run).name)
    g1 = None if A.g1 == "run" else A.g1
    try:
        if A.cmd == "generation":
            lg.generation(A.gen, _csv(A.phase) or list(PHASES), replan=_csv(A.replan), g1=g1)
            print(f"generation {A.gen}: phases done "
                  f"{sorted(k for k, v in (lg.state.gen(A.gen) or {}).get('phases', {}).items() if v.get('done'))}")
        else:
            why = lg.loop(replan=_csv(A.replan), g1=g1, max_generations=A.max_generations)
            print(f"loop stopped: {why}")
    finally:
        for p in write_reports(lg.state, loc, header=_header(argv)):
            print(f"wrote {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
