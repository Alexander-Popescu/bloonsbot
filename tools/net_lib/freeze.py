"""The freeze (``docs/PLAN_2026-11-26_GENERATE.md`` "Nothing is redone"): ``game_data/net/FREEZE.json`` records the
hash of every tracked file a training game depends on (:data:`DEPENDS`, less :data:`EXCLUDE`; ``league_lib.loop.
code_hash`` over them), each file's sha256, the git commit, the time and the precheck rows left open on purpose.

:func:`make` (``tools/net.py freeze``) refuses while one of those files has uncommitted changes, or while a row of
:data:`PRECHECK` whose last cell starts with ``open`` is not named by ``--allow-open``, or one named is not open.
:func:`require` (``collect``, ``train``, ``gate``, ``selfplay``) refuses unless the freeze exists and its hash is the
current one, naming the files changed since. :func:`tag` is the freeze in ``Env.sig`` (so data, weights, gate
folders and self-play state of another freeze are refused on load): the env variable :data:`VAR` when set (a
``--no-freeze`` check run: :data:`UNUSABLE`), else the freeze's hash, else None.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "game_data" / "net" / "FREEZE.json"
PRECHECK = ROOT / "docs" / "league" / "SELFPLAY_PRECHECK_2026-11-26.md"
DEPENDS = ("bloonsim/", "tools/net_lib/", "tools/ladder_lib/", "tools/league_lib/arena.py",
           "tools/league_lib/seed_league.json", "tools/league_lib/real_league.json", "tools/league_lib/humans.json")
EXCLUDE = ("bloonsim/live/",)
VAR = "BTDB_NET_FREEZE"
UNUSABLE = "no-freeze: a check run, unusable for training"
#: a ``--no-freeze`` run plays at most this many games and runs at most this many minutes
CHECK_GAMES, CHECK_MINUTES = 20, 2.0


def tag() -> str | None:
    if os.environ.get(VAR):
        return os.environ[VAR]
    return json.loads(FILE.read_text(encoding="utf-8"))["hash"] if FILE.is_file() else None


def files() -> list[str]:
    """The tracked files of :data:`DEPENDS` less :data:`EXCLUDE`, sorted."""
    from bloonsim.league import version as V

    rc, out = V._git(ROOT, "ls-files", "-z")
    if rc != 0:
        raise SystemExit(f"git ls-files failed in {ROOT}: {out}")
    return sorted(f for f in out.split("\0") if f.startswith(DEPENDS) and not f.startswith(EXCLUDE))


def current() -> tuple[str, dict[str, str]]:
    """(the hash, {file: its sha256}) of the working tree."""
    from league_lib.loop import code_hash

    fs = files()
    per = {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() if (ROOT / f).is_file() else "missing" for f in fs}
    return code_hash(ROOT, {}, files=fs), per


def open_rows() -> list[int]:
    """The rows of :data:`PRECHECK`'s table whose last cell starts with ``open``."""
    out = []
    for ln in PRECHECK.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if ln.startswith("|") and cells[0].isdigit() and cells[-1].startswith("open"):
            out.append(int(cells[0]))
    return out


def make(allow_open: str) -> None:
    from bloonsim.league import version as V
    from league_lib.loop import dirty

    fs = files()
    if d := dirty(ROOT, fs):
        raise SystemExit(f"freeze refused: uncommitted changes in files training depends on: {d}")
    rows, allowed = open_rows(), sorted({int(x) for x in re.findall(r"\d+", allow_open or "")})
    if rows != allowed:
        raise SystemExit(f"freeze refused: open rows of {PRECHECK.name}: {rows}; --allow-open names {allowed} "
                         f"(it must name exactly the open rows)")
    h, per = current()
    rec = {"hash": h, "commit": V.git_head(ROOT), "time": time.strftime("%Y-%m-%d %H:%M:%S"), "allowed_open": allowed,
           "files": per}
    V.write_json(FILE, rec)
    print(f"freeze {h[:16]} at commit {rec['commit']}: {len(per)} files, open rows allowed {allowed} -> {FILE}")


def require(no_freeze: bool, minutes: float, games: int | None = None) -> None:
    """Refuse (``SystemExit``) a long command unless the freeze holds (module docstring); ``no_freeze``: a check
    run of at most :data:`CHECK_GAMES` games and :data:`CHECK_MINUTES` minutes, its output signed :data:`UNUSABLE`."""
    if no_freeze:
        if minutes > CHECK_MINUTES or (games is not None and games > CHECK_GAMES):
            raise SystemExit(f"--no-freeze: at most {CHECK_GAMES} games and {CHECK_MINUTES:g} minutes "
                             f"(asked {games} games, {minutes:g} minutes)")
        os.environ[VAR] = UNUSABLE
        print(f"--no-freeze: the output is signed '{UNUSABLE}'")
        return
    if not FILE.is_file():
        raise SystemExit(f"no freeze ({FILE}): tools/net.py freeze first, not started")
    fz = json.loads(FILE.read_text(encoding="utf-8"))
    h, per = current()
    if h != fz["hash"]:
        old = fz["files"]
        ch = sorted(f for f in set(per) | set(old) if per.get(f) != old.get(f))
        raise SystemExit(f"the code differs from the freeze {fz['hash'][:16]} of {fz['time']} (commit "
                         f"{str(fz['commit'])[:10]}), not started; changed since: {ch}")
    print(f"freeze {h[:16]} holds (commit {str(fz['commit'])[:10]}, {fz['time']})")


__all__ = ["make", "require", "tag"]
