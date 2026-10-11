"""Run a module or script with the project venv's packages, from any worktree (git worktrees cannot start the venv
python directly).

Usage:
  python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" <worktree_root> -m pytest -q tests
  python3 -I "/Users/alex/Documents/Programming Projects/bloonsBot/tools/venv_run.py" <worktree_root> path/to/script.py args...

The worktree root is put first on sys.path and becomes the working directory, so `import bloonsim` resolves to that
worktree's code.
"""
import os
import runpy
import sys

VENV_SITE = "/Users/alex/Documents/Programming Projects/bloonsBot/.venv/lib/python3.14/site-packages"


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    root = os.path.abspath(sys.argv[1])
    os.chdir(root)
    sys.path[:0] = [root, VENV_SITE]
    if sys.argv[2] == "-m":
        sys.argv = [sys.argv[3]] + sys.argv[4:]
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    else:
        script = os.path.join(root, sys.argv[2]) if not os.path.isabs(sys.argv[2]) else sys.argv[2]
        sys.argv = [script] + sys.argv[3:]
        runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
