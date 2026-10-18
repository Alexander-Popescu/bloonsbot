"""Local CI: the fast test gate through the project venv, with a guard against all-skip runs.

Usage:
  python3 -I "<main checkout>/tools/venv_run.py" <checkout> tools/ci_local.py [--max-skip-fraction F] [-- pytest args]
  python3 -I "<main checkout>/tools/venv_run.py" <checkout> tools/ci_local.py --streams [fast|slow] [-- tool args]

``tests/ci`` holds the fast engine-diff streams (C6, docs/simulator/PERFORMANCE.md §12); ``--streams`` runs
``tools/diff_streams.py`` instead of pytest and prints its per-stream table.

Runs ``pytest -q -m "not slow"`` over SUITES of the checkout this file is in (through ``tools/venv_run.py``, so a
worktree uses the main checkout's venv), streams the output, parses pytest's summary line and prints
passed / failed / skipped / xfailed. Exit code 1 on any failure or error, on an unreadable summary, or when the
skipped share of the run tests exceeds ``--max-skip-fraction`` (default 0.5): a checkout without the git-ignored
game data or traces skips most of the suite, and that must not look like a green run. ``BLOONSIM_REQUIRE_TRACES=1``
in the environment turns missing traces into failures instead (tests/conftest.py).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SUITES = ["tests/test_smoke.py", "tests/fast", "tests/conformance", "tests/decision", "tests/analysis",
          "tests/trace", "tests/verify", "tests/trace_real", "tests/ci"]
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--max-skip-fraction", type=float, default=0.5,
                    help="fail when skipped / (passed + failed + errors + skipped + xfailed + xpassed) exceeds this")
    ap.add_argument("--streams", nargs="?", const="fast", default=None, metavar="PRESET",
                    help="[C6] run tools/diff_streams.py --preset PRESET (fast | slow; default fast) instead of pytest: "
                         "the engine-diff stream table (native-tick share, fallback reasons vs the allowlist); extra "
                         "arguments after -- go to the tool")
    ap.add_argument("pytest_args", nargs="*", help="extra pytest arguments (after --)")
    a = ap.parse_args(argv)

    if a.streams:
        cmd = [sys.executable, "-I", str(HERE / "venv_run.py"), str(ROOT), "tools/diff_streams.py", "--preset",
               a.streams, *a.pytest_args]
        print("ci_local:", " ".join(cmd[3:]), flush=True)
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        print(f"ci_local: streams {'OK' if rc == 0 else f'FAIL (exit {rc})'}")
        return 0 if rc == 0 else 1

    cmd = [sys.executable, "-I", str(HERE / "venv_run.py"), str(ROOT), "-m", "pytest", "-q", "-m", "not slow",
           *SUITES, *a.pytest_args]
    print("ci_local:", " ".join(cmd[3:]), flush=True)
    lines: list[str] = []
    with subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as p:
        assert p.stdout is not None
        for line in p.stdout:
            sys.stdout.write(line)
            lines.append(line.rstrip("\n"))
        rc = p.wait()

    c = parse_summary(lines)
    if c is None:
        print(f"ci_local: FAIL: no pytest summary line found (pytest exit code {rc})")
        return 1
    ran = c["passed"] + c["failed"] + c["errors"] + c["skipped"] + c["xfailed"] + c["xpassed"]
    frac = c["skipped"] / ran if ran else 1.0
    print(f"ci_local: passed={c['passed']} failed={c['failed']} errors={c['errors']} skipped={c['skipped']} "
          f"xfailed={c['xfailed']} xpassed={c['xpassed']} deselected={c['deselected']} "
          f"skip fraction={frac:.1%} (max {a.max_skip_fraction:.0%}) pytest exit={rc}")
    problems = []
    if c["failed"] or c["errors"]:
        problems.append(f"{c['failed']} failed, {c['errors']} errors")
    if ran == 0:
        problems.append("no tests ran")
    elif frac > a.max_skip_fraction:
        problems.append(f"{c['skipped']}/{ran} tests skipped (> {a.max_skip_fraction:.0%}): missing game_data/ or "
                        "traces? (set BLOONSIM_GAME_DATA / BLOONSIM_TRACES)")
    if rc != 0 and not problems:
        problems.append(f"pytest exit code {rc}")
    if problems:
        print("ci_local: FAIL: " + "; ".join(problems))
        return 1
    print("ci_local: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
