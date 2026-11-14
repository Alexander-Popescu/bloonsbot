"""Local CI: the fast test gate through the project venv, with a guard against all-skip runs.

Usage:
  python3 -I "<main checkout>/tools/venv_run.py" <checkout> tools/ci_local.py [--max-skip-fraction F]
      [--golden-gate auto|always|never] [--golden-base REF] [-- pytest args]
  python3 -I "<main checkout>/tools/venv_run.py" <checkout> tools/ci_local.py --streams [fast|slow] [-- tool args]

``tests/ci`` holds the fast engine-diff streams (C6, docs/simulator/PERFORMANCE.md §12); ``--streams`` runs
``tools/diff_streams.py`` instead of pytest and prints its per-stream table.

Runs ``pytest -q -m "not slow"`` over SUITES of the checkout this file is in (through ``tools/venv_run.py``, so a
worktree uses the main checkout's venv), streams the output, parses pytest's summary line and prints
passed / failed / skipped / xfailed. Exit code 1 on any failure or error, on an unreadable summary, or when the
skipped share of the run tests exceeds ``--max-skip-fraction`` (default 0.5): a checkout without the git-ignored
game data or traces skips most of the suite, and that must not look like a green run. ``BLOONSIM_REQUIRE_TRACES=1``
in the environment turns missing traces into failures instead (tests/conftest.py).

[H4] Golden gate: when ``tests/conformance/golden_digests.json`` in the checkout (working tree, so an uncommitted
regeneration counts) differs from ``--golden-base`` (default ``main``; ``git diff --quiet <base> -- <file>``), the
real-trace suite ``tests/trace_real`` runs as a second pass with every test, slow ones included, and
``BLOONSIM_REQUIRE_TRACES=1`` (a missing trace fails); the first pass then leaves ``tests/trace_real`` out. A git
error (no such ref, not a repository) counts as "differ". ``--golden-gate always`` / ``never`` force it on / off.
The policy is in docs/simulator/CONFORMANCE.md "Golden regeneration policy".
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
#: the former ``tests/decision`` suite, dissolved 2026-11-07 into its subjects' test dirs (the files in tests/fast and
#: tests/analysis run with those dirs)
DECISION_TESTS = [f"tests/fork/{n}.py" for n in (
    "test_robust", "test_kill_income_cash_m17", "test_kill_takedown", "test_m9_zomg", "test_field_scan",
    "test_scan_cycle", "test_native_guard", "test_lattice_coverage")] + \
    [f"tests/opponent/{n}.py" for n in (
        "test_aircraft_ability", "test_counters", "test_farm_policy", "test_sell_gate", "test_power_scarcity",
        "test_rush_reactions", "test_trigger")] + \
    [f"tests/rush/{n}.py" for n in (
        "test_dec_powers", "test_dec_powers_2", "test_dec_rush", "test_human_timing", "test_lattice_native")] + \
    [f"tests/search/{n}.py" for n in ("test_decision", "test_decision_horizon", "test_live_positions")] + \
    [f"tests/players/{n}.py" for n in (
        "test_line_step_bound_m19", "test_pro_spots_side_m17", "test_placement_water", "test_spot_margin")] + \
    ["tests/match/test_own_field_sends.py", "tests/match/test_dartling_aim.py", "tests/maps_ai/test_aircraft_spots.py"]
SUITES = ["tests/test_smoke.py", "tests/fast", "tests/conformance", *DECISION_TESTS, "tests/analysis",
          "tests/trace", "tests/verify", "tests/trace_real", "tests/ci"]
#: [H4] the stored golden digests and the real-trace suite their regeneration must pass
GOLDENS = "tests/conformance/golden_digests.json"
REAL_TRACE_SUITE = "tests/trace_real"
GOLDEN_BASE = "main"
#: pytest's words in the summary line -> our keys
KEYS = {"passed": "passed", "failed": "failed", "skipped": "skipped", "xfailed": "xfailed", "xpassed": "xpassed",
        "error": "errors", "errors": "errors", "deselected": "deselected", "warning": "warnings",
        "warnings": "warnings"}
SUMMARY = re.compile(r"^=*\s*(?:\d+ \w+(?:, )?)+.* in [\d.]+s")


def parse_summary(lines: list[str]) -> dict[str, int] | None:
    """Counts from the last pytest summary line (``1426 passed, 13 deselected, 24 xfailed in 157.23s``)."""
    for line in reversed(lines):
        s = line.strip()
        if SUMMARY.match(s) or s.startswith("no tests ran"):
            counts = {k: 0 for k in set(KEYS.values())}
            for n, word in re.findall(r"(\d+) (\w+)", s.split(" in ")[0]):
                if word in KEYS:
                    counts[KEYS[word]] += int(n)
            return counts
    return None


def goldens_differ(root: Path = ROOT, base: str = GOLDEN_BASE, path: str = GOLDENS) -> tuple[bool, str]:
    """[H4] Does ``path`` in the working tree of ``root`` differ from ``base``? Returns (differ, reason).

    ``git diff --quiet <base> -- <path>``: exit 0 = same, 1 = differs; anything else (unknown ref, not a git
    checkout) is reported and counts as a difference, so the real-trace pass runs rather than being skipped."""
    try:
        rc = subprocess.run(["git", "-C", str(root), "diff", "--quiet", base, "--", path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except OSError as e:
        return True, f"git not runnable ({e}): treated as differing"
    if rc == 0:
        return False, f"{path} equals {base}"
    if rc == 1:
        return True, f"{path} differs from {base}"
    return True, f"git diff {base} -- {path} exited {rc}: treated as differing"


def plan_passes(gate: bool, pytest_args: list[str]) -> list[tuple[str, list[str], dict[str, str]]]:
    """The pytest passes to run: (label, pytest arguments, extra environment). [H4] with the golden gate on, the
    real-trace suite leaves the first pass and runs alone with every test (slow included) and missing traces
    failing."""
    if not gate:
        return [("suite", ["-q", "-m", "not slow", *SUITES, *pytest_args], {})]
    first = [s for s in SUITES if s != REAL_TRACE_SUITE]
    return [("suite", ["-q", "-m", "not slow", *first, *pytest_args], {}),
            ("real-trace (goldens changed)", ["-q", REAL_TRACE_SUITE], {"BLOONSIM_REQUIRE_TRACES": "1"})]


def run_pytest(label: str, pytest_args: list[str], env_extra: dict[str, str], max_skip_fraction: float) -> bool:
    """One pytest pass through the venv; prints its counts and returns True when it is green."""
    cmd = [sys.executable, "-I", str(HERE / "venv_run.py"), str(ROOT), "-m", "pytest", *pytest_args]
    env = {**os.environ, **env_extra} if env_extra else None
    extra = " ".join(f"{k}={v}" for k, v in env_extra.items())
    print(f"ci_local [{label}]:", (extra + " ") if extra else "", " ".join(cmd[3:]), flush=True)
    lines: list[str] = []
    with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True) as p:
        assert p.stdout is not None
        for line in p.stdout:
            sys.stdout.write(line)
            lines.append(line.rstrip("\n"))
        rc = p.wait()

    c = parse_summary(lines)
    if c is None:
        print(f"ci_local [{label}]: FAIL: no pytest summary line found (pytest exit code {rc})")
        return False
    ran = c["passed"] + c["failed"] + c["errors"] + c["skipped"] + c["xfailed"] + c["xpassed"]
    frac = c["skipped"] / ran if ran else 1.0
    print(f"ci_local [{label}]: passed={c['passed']} failed={c['failed']} errors={c['errors']} "
          f"skipped={c['skipped']} xfailed={c['xfailed']} xpassed={c['xpassed']} deselected={c['deselected']} "
          f"skip fraction={frac:.1%} (max {max_skip_fraction:.0%}) pytest exit={rc}")
    problems = []
    if c["failed"] or c["errors"]:
        problems.append(f"{c['failed']} failed, {c['errors']} errors")
    if ran == 0:
        problems.append("no tests ran")
    elif frac > max_skip_fraction:
        problems.append(f"{c['skipped']}/{ran} tests skipped (> {max_skip_fraction:.0%}): missing game_data/ or "
                        "traces? (set BLOONSIM_GAME_DATA / BLOONSIM_TRACES)")
    if rc != 0 and not problems:
        problems.append(f"pytest exit code {rc}")
    if problems:
        print(f"ci_local [{label}]: FAIL: " + "; ".join(problems))
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--max-skip-fraction", type=float, default=0.5,
                    help="fail when skipped / (passed + failed + errors + skipped + xfailed + xpassed) exceeds this")
    ap.add_argument("--streams", nargs="?", const="fast", default=None, metavar="PRESET",
                    help="[C6] run tools/diff_streams.py --preset PRESET (fast | slow; default fast) instead of pytest: "
                         "the engine-diff stream table (native-tick share, fallback reasons vs the allowlist); extra "
                         "arguments after -- go to the tool")
    ap.add_argument("--golden-gate", choices=("auto", "always", "never"), default="auto",
                    help=f"[H4] run {REAL_TRACE_SUITE} (slow included, traces required) as its own pass: auto = when "
                         f"{GOLDENS} differs from --golden-base")
    ap.add_argument("--golden-base", default=GOLDEN_BASE, help="git ref the goldens are compared with (default main)")
    ap.add_argument("pytest_args", nargs="*", help="extra pytest arguments (after --)")
    a = ap.parse_args(argv)

    if a.streams:
        cmd = [sys.executable, "-I", str(HERE / "venv_run.py"), str(ROOT), "tools/diff_streams.py", "--preset",
               a.streams, *a.pytest_args]
        print("ci_local:", " ".join(cmd[3:]), flush=True)
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        print(f"ci_local: streams {'OK' if rc == 0 else f'FAIL (exit {rc})'}")
        return 0 if rc == 0 else 1

    if a.golden_gate == "auto":
        gate, why = goldens_differ(ROOT, a.golden_base)
    else:
        gate, why = a.golden_gate == "always", f"--golden-gate {a.golden_gate}"
    print(f"ci_local: golden gate {'ON' if gate else 'off'} ({why})", flush=True)

    failed = [label for label, args, env in plan_passes(gate, a.pytest_args)
              if not run_pytest(label, args, env, a.max_skip_fraction)]
    if failed:
        print("ci_local: FAIL: " + ", ".join(failed))
        return 1
    print("ci_local: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
