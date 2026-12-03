"""Run a module or script with the project venv's packages, from any worktree (git worktrees cannot start the venv
python directly).

Usage:
  PYTHONHASHSEED=0 python3 "<main checkout>/tools/venv_run.py" <worktree_root> -m pytest -q tests
  PYTHONHASHSEED=0 python3 "<main checkout>/tools/venv_run.py" <worktree_root> path/to/script.py args...

Do not pass `-I` (isolated mode ignores `PYTHONHASHSEED=0`). The worktree root is put first on sys.path and becomes the working directory, so `import bloonsim` resolves to that
worktree's code. The venv is the first ``.venv`` directory above this file (``$BLOONSIM_VENV`` overrides); its
``lib/python3.*/site-packages`` is chosen to match the running interpreter's minor version (compiled packages such
as numpy only load in the Python they were built for).
"""
import glob
import os
import runpy
import sys


def find_venv() -> str:
    env = os.environ.get("BLOONSIM_VENV")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    d = os.path.dirname(os.path.abspath(__file__))
    while True:
        cand = os.path.join(d, ".venv")
        if os.path.isdir(cand):
            return cand
        parent = os.path.dirname(d)
        if parent == d:
            sys.exit(f"venv_run: no .venv above {__file__} (set BLOONSIM_VENV)")
        d = parent


def venv_site_packages(venv: str) -> str:
    want = os.path.join(venv, "lib", f"python{sys.version_info.major}.{sys.version_info.minor}", "site-packages")
    if os.path.isdir(want):
        return want
    found = sorted(glob.glob(os.path.join(venv, "lib", "python3.*", "site-packages")))
    if not found:
        sys.exit(f"venv_run: no lib/python3.*/site-packages in {venv}")
    print(f"venv_run: warning: {venv} has {', '.join(found)}, not one for this interpreter "
          f"(python{sys.version_info.major}.{sys.version_info.minor}); compiled packages may fail to import",
          file=sys.stderr)
    return found[-1]


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    root = os.path.abspath(sys.argv[1])
    site = venv_site_packages(find_venv())
    os.chdir(root)
    sys.path[:0] = [root, site]
    if sys.argv[2] == "-m":
        sys.argv = [sys.argv[3]] + sys.argv[4:]
        runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
    else:
        script = os.path.join(root, sys.argv[2]) if not os.path.isabs(sys.argv[2]) else sys.argv[2]
        sys.argv = [script] + sys.argv[3:]
        runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
