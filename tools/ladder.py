"""The round ladder's command line (``docs/league/ROUND_LADDER.md`` §2.7): a dispatcher to ``ladder_lib``.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/ladder.py <subcommand> [args...]

Subcommands: one, run (``ladder_lib.game``), ref (``ladder_lib.ref``), table (``ladder_lib.table``), diff
(``ladder_lib.diff``), search (``ladder_lib.search``). ``ref-one`` is the child of ``ref``, ``search-one`` of
``search``. A version is played by ``run`` in child processes started
with ``version.game_cmd`` (PYTHONHASHSEED=0, no ``-I``), the version's pinned worktree as the root and this file as
the script, so ``import bloonsim`` is the version's and ``import ladder_lib`` is this folder's: ``tools/`` is
appended to ``sys.path`` AFTER the root that ``venv_run.py`` put first.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))

SUBCOMMANDS = {"one": "game:main_one", "run": "game:main_run", "ref": "ref:main_ref", "ref-one": "ref:main_ref_one",
               "table": "table:main_table", "diff": "diff:main_diff", "search": "search:main_search",
               "search-one": "search:main_search_one", "search-show": "search:main_search_show"}
SUBCOMMANDS["search2"] = "search2:main_search2"
SUBCOMMANDS["search2-one"] = "search2:main_search2_one"
SUBCOMMANDS["search2-show"] = "search2:main_search2_show"
SUBCOMMANDS["spots"] = "spots2:main_spots"
SUBCOMMANDS["frontier-one"] = "search2:main_frontier_one"
SUBCOMMANDS["psource"] = "precord:main_psource"
SUBCOMMANDS["search2-covers"] = "search2:main_search2_covers"
SUBCOMMANDS["drill-defence"] = "drill_core:main_drill"
SUBCOMMANDS["loadouts2"] = "loadouts2:main_loadouts"
SUBCOMMANDS["table2"] = "table2:main_table2"
SUBCOMMANDS["same"] = "same:main_same"


def usage() -> str:
    return "usage: tools/ladder.py {" + ",".join(SUBCOMMANDS) + "} [args...]  (--help after a subcommand for its own)"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__.strip() + "\n\n" + usage())
        return 0
    cmd, rest = args[0], args[1:]
    if cmd not in SUBCOMMANDS:
        print(usage(), file=sys.stderr)
        return 2
    mod, fn = SUBCOMMANDS[cmd].split(":")
    try:
        m = importlib.import_module(f"ladder_lib.{mod}")
    except ImportError as e:
        if e.name and e.name.startswith("ladder_lib"):
            print(f"tools/ladder.py {cmd}: not built yet ({e})", file=sys.stderr)
            return 3
        raise
    try:
        rc = getattr(m, fn)(rest)
    except SystemExit as e:  # argparse --help / errors
        return int(e.code or 0) if isinstance(e.code, int) or e.code is None else 2
    return int(rc or 0)


if __name__ == "__main__":
    sys.exit(main())
