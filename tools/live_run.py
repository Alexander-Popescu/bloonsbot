"""The live runner, ``bloonsim.live.run.main``, as a tools script: ``venv_run.py <root> tools/live_run.py <cmd> ...``
(``live`` / ``practice`` / ``arena`` / ``probe`` / ``replay``; the arguments are the runner's own)."""
import sys

from bloonsim.live.run import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
