"""The league's command line: a lazy dispatcher to ``bloonsim.league.<module>:<function>(argv)``.

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py <subcommand> [args...]

Subcommands: run, submit, status, report, reference, pool, game, throughput, takeover (``archive/docs/DESIGN.md``
§1); losses and scorecard (M1, design §7 and §9); ledger (M1, the live ledger docs/RESULTS.md); repin, crown, validity-stub, rows, verdict (maintenance and checks). A subcommand whose module is not built yet
prints "not built yet" and exits 3. ``game --a A --b B ...`` (no ``--fid``) is the arena's
(``tools/league_lib/arena.py``: two player specs in one game); ``loop <cmd>`` is the league loop
(``tools/league_lib/loop.py``). Where two subcommands share
one function (``run``, ``throughput``), that function gets the subcommand's name as its first argument.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUBCOMMANDS = {"run": "runner:main", "submit": "queue:main_submit", "status": "queue:main_status",
               "report": "report:main", "reference": "reference:main", "pool": "pool:main", "game": "game:main",
               "throughput": "runner:main", "takeover": "takeover:main",
               "validity": "validity:main", "losses": "losses:main", "scorecard": "scorecard:main",
               "ledger": "ledger:main"}
# maintenance and checks: re-pin the champion after a league-code change, a manual crown and a stub validity file
# (both for checks only, both shown as such), a version's rows with their scores, the verdict on the rows on disk
SUBCOMMANDS.update({"repin": "queue:main_repin", "crown": "queue:main_crown",
                    "validity-stub": "scoring:main_validity_stub", "rows": "report:main_rows",
                    "verdict": "verdict:main"})
#: subcommands whose function serves more than one subcommand (``run`` and ``throughput`` -> ``runner:main``): the
#: function gets the subcommand's name as its first argument
NAMED = tuple(sorted(c for c, t in SUBCOMMANDS.items() if list(SUBCOMMANDS.values()).count(t) > 1))


def usage() -> str:
    return "usage: tools/league.py {" + ",".join(list(SUBCOMMANDS) + ["loop"]) + "} [args...]"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(usage())
        return 0 if args else 2
    cmd, rest = args[0], args[1:]
    if cmd == "game" and "--a" in rest and "--fid" not in rest:  # the arena (tools/league_lib/arena.py)
        if str(ROOT / "tools") not in sys.path:
            sys.path.append(str(ROOT / "tools"))
        from league_lib.arena import main as arena_main

        return int(arena_main([cmd] + rest) or 0)
    if cmd == "loop":  # the league loop (tools/league_lib/loop.py): loop init | step | table | plan | --fake
        if str(ROOT / "tools") not in sys.path:
            sys.path.append(str(ROOT / "tools"))
        from league_lib.loop import main as loop_main

        return int(loop_main(rest) or 0)
    target = SUBCOMMANDS.get(cmd)
    if target is None:
        print(f"unknown subcommand {cmd!r}\n{usage()}", file=sys.stderr)
        return 2
    mod_name, fn_name = target.split(":")
    full = f"bloonsim.league.{mod_name}"
    try:
        mod = importlib.import_module(full)
    except ModuleNotFoundError as e:
        if e.name == full:
            print(f"{cmd}: not built yet ({full})")
            return 3
        raise
    fn = getattr(mod, fn_name, None)
    if fn is None:
        print(f"{cmd}: not built yet ({full}:{fn_name})")
        return 3
    if cmd in NAMED:
        rest = [cmd] + rest
    rc = fn(rest)
    return int(rc or 0)


if __name__ == "__main__":
    sys.exit(main())
