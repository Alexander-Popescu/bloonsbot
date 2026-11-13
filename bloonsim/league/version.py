"""League versions (``docs/league/DESIGN.md`` §5): one file ``versions/<id>.json`` per submitted bot.

A version is ``{id, name, worktree, source_worktree, commit, bot, params, params_sha256, parent, baseline, status,
stage, verdict}`` with ``id = <name>-<commit[:7]>-<params_sha256[:8]>``. ``source_worktree`` is the folder it was
submitted from (the main checkout or a folder under its ``wt/``, clean); ``commit`` is its ``HEAD`` at submit time.

**Pinned worktrees.** ``worktree`` is the version's own detached worktree of ``commit``,
``<main checkout>/wt/v-<id>`` (:func:`pinned_path`), made by :func:`pin` (``git -C <main> worktree add --detach
<path> <commit>``, then ``tools/build_core.py`` there); games always run from it, so a new commit in the source
worktree never makes a version stale. :func:`ensure_pinned` rebuilds a pinned worktree that went missing (or lost its
engine) the same way. A version file whose ``worktree`` is not its pinned path predates pinning: :func:`worktree_ok`
names it, and the runner marks a queued one ``stale`` and drops it.

``bot`` is ``"tables"`` or ``"search"``; ``params`` is
``{"core": {RuleCoreV2 field: value}, "runner_kw": {...}}`` (``{}`` = the code's defaults; the game builds the core
from it and an unknown field raises there, which is a crash row). ``parent`` is the champion at submit time.

``status``: ``queued`` (waiting or playing), ``champion``, ``retired`` (a former champion), ``dropped`` (failed a
stage), ``stale`` (not pinned, or its pinned worktree moved or got uncommitted changes), ``broken`` (crashed in its first three games),
``not_chosen`` (a baseline that did not become champion 0). ``stage``: the stage it is in or left at (``baseline``,
``position``, ``fast``, ``full``, ``scorecard``); ``verdict``: per stage the verdict dict (``verdict.py``).

Clean means ``git status --porcelain --untracked-files=no`` is empty: untracked files are not counted (the main
checkout always carries untracked folders such as ``wt/``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from bloonsim.league import paths

#: the bot kinds (``bots.KINDS``; repeated so this module imports without the engine)
BOTS = ("tables", "search")
#: a version name: used in file names
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]*(?:-[A-Za-z0-9_.]+)*")
STATUSES = ("queued", "champion", "retired", "dropped", "stale", "broken", "not_chosen")


# ------------------------------------------------------------------------------------------------------------------
# git
# ------------------------------------------------------------------------------------------------------------------
def _git(worktree: str | Path, *args: str) -> tuple[int, str]:
    try:
        out = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True, timeout=60,
                             check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, f"{type(e).__name__}: {e}"
    return out.returncode, (out.stdout if out.returncode == 0 else out.stderr).strip()


def git_head(worktree: str | Path) -> str | None:
    rc, s = _git(worktree, "rev-parse", "HEAD")
    return s if rc == 0 and re.fullmatch(r"[0-9a-f]{40}", s) else None


def git_changes(worktree: str | Path) -> list[str] | None:
    """Uncommitted changes to tracked files (``git status --porcelain --untracked-files=no`` lines); None when git
    fails."""
    rc, s = _git(worktree, "status", "--porcelain", "--untracked-files=no")
    if rc != 0:
        return None
    return [ln for ln in s.splitlines() if ln.strip()]


# ------------------------------------------------------------------------------------------------------------------
def params_sha256(params: Mapping[str, Any]) -> str:
    """sha256 of the canonical JSON of ``params`` (the same as ``game.params_sha256``)."""
    return hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def version_id(name: str, commit: str, psha: str) -> str:
    return f"{name}-{commit[:7]}-{psha[:8]}"


def check_worktree_place(worktree: str | Path) -> Path:
    """The resolved worktree when it is the main checkout or a folder under its ``wt/``; ValueError otherwise."""
    p = Path(worktree).expanduser().resolve()
    main = paths.main_checkout().resolve()
    if p != main and (main / "wt") not in p.parents:
        raise ValueError(f"{p}: a version's worktree is the repo root {main} or a folder under {main / 'wt'}")
    if not p.is_dir():
        raise ValueError(f"{p}: no such folder")
    return p


def load_params(params_path: str | Path | None) -> dict[str, Any]:
    """The params file (a JSON object), ``{}`` when None."""
    if params_path is None:
        return {}
    p = json.loads(Path(params_path).read_text(encoding="utf-8"))
    if not isinstance(p, dict):
        raise ValueError(f"{params_path}: params must be a JSON object ({{\"core\": ..., \"runner_kw\": ...}})")
    return p


def current_champion_id() -> str | None:
    f = paths.path(paths.CHAMPION)
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError):
        return None


def make_version(name: str, worktree: str | Path, bot: str = "tables",
                 params_path: str | Path | None = None) -> dict[str, Any]:
    """A new version of ``worktree`` at its ``HEAD`` (not saved, not pinned: :func:`pin` makes its worktree and
    ``queue.submit`` saves and queues it). ``worktree`` / ``source_worktree`` are the submitted folder until
    :func:`pin` points ``worktree`` at the pinned path."""
    if not NAME_RE.fullmatch(str(name)):
        raise ValueError(f"version name {name!r}: letters, digits, '_', '.', '-' only")
    if bot not in BOTS:
        raise ValueError(f"bot {bot!r}: one of {BOTS}")
    wt = check_worktree_place(worktree)
    commit = git_head(wt)
    if commit is None:
        raise ValueError(f"{wt}: git rev-parse HEAD failed")
    params = load_params(params_path)
    psha = params_sha256(params)
    return {"id": version_id(str(name), commit, psha), "name": str(name), "worktree": str(wt),
            "source_worktree": str(wt), "commit": commit, "bot": bot, "params": params, "params_sha256": psha,
            "parent": current_champion_id(), "baseline": False, "status": "queued", "stage": None, "verdict": {}}


# ------------------------------------------------------------------------------------------------------------------
# pinned worktrees
# ------------------------------------------------------------------------------------------------------------------
def pinned_path(vid: str) -> Path:
    """``<main checkout>/wt/v-<vid>``."""
    return paths.main_checkout().resolve() / "wt" / f"{paths.PINNED_PREFIX}{vid}"


def is_pinned(v: Mapping[str, Any]) -> bool:
    """The version's ``worktree`` is its pinned path."""
    wt = str(v.get("worktree") or "")
    if not wt or not v.get("id"):
        return False
    try:
        return Path(wt).expanduser().resolve() == pinned_path(str(v["id"]))
    except OSError:
        return False


def pin(v: dict[str, Any], build: bool = True) -> tuple[bool, str]:
    """Make (or reuse) the version's pinned worktree at ``commit`` and build its engine (``build``); on success
    ``v["worktree"]`` is the pinned path. Returns (ok, what was done or why not)."""
    commit = str(v.get("commit") or "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        return False, f"no commit to pin ({commit!r})"
    p = pinned_path(str(v["id"]))
    main = paths.main_checkout().resolve()
    did = []
    if not p.is_dir():
        rc, out = _git(main, "worktree", "add", "--detach", str(p), commit)
        if rc != 0 and "missing but" in out:
            # a pinned folder deleted by hand stays registered: re-add over the stale registration
            rc, out = _git(main, "worktree", "add", "--force", "--detach", str(p), commit)
        if rc != 0:
            return False, f"git worktree add {p} {commit[:7]} failed: {out[-400:]}"
        did.append(f"created {p} at {commit[:7]}")
    head = git_head(p)
    if head != commit:
        return False, f"{p} is at {str(head)[:7]}, not {commit[:7]}"
    if build and not engine_built(p):
        ok, tail = build_engine(p)
        if not ok:
            return False, f"the engine build failed in {p}:\n{tail}"
        did.append("built the engine")
    v["worktree"] = str(p)
    return True, "; ".join(did) or f"{p} already at {commit[:7]}"


def ensure_pinned(v: dict[str, Any]) -> tuple[bool, str]:
    """A pinned version whose worktree is missing or has no engine: rebuild it (:func:`pin`). An unpinned version is
    left alone (False). Returns (usable, note)."""
    if not is_pinned(v):
        return False, f"not pinned (worktree {v.get('worktree')} is not {pinned_path(str(v.get('id')))})"
    p = Path(str(v["worktree"]))
    if p.is_dir() and engine_built(p):
        return True, "present"
    return pin(v)


def version_file(vid: str) -> Path:
    return paths.path(paths.VERSIONS, f"{vid}.json")


def load_version(vid: str) -> dict[str, Any]:
    """``versions/<vid>.json``; FileNotFoundError when there is none."""
    f = version_file(vid)
    if not f.is_file():
        raise FileNotFoundError(f"{f}: no such version (tools/league.py submit)")
    v = json.loads(f.read_text(encoding="utf-8"))
    if not isinstance(v, dict) or v.get("id") != vid:
        raise ValueError(f"{f}: not the version {vid!r}")
    return v


def exists(vid: str) -> bool:
    return version_file(vid).is_file()


def write_json(path: Path, obj: Any) -> None:
    """Write ``obj`` as JSON atomically (a temporary file, then ``os.replace``)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def save_version(v: Mapping[str, Any]) -> Path:
    """Write ``versions/<id>.json``."""
    f = version_file(str(v["id"]))
    write_json(f, dict(v))
    return f


def worktree_ok(v: Mapping[str, Any]) -> str | None:
    """None when the version's worktree is its pinned path, still at ``commit`` with no uncommitted changes to
    tracked files, else the reason."""
    wt = Path(str(v.get("worktree") or ""))
    if not is_pinned(v):
        return (f"not pinned: worktree {wt} is not its pinned worktree {pinned_path(str(v.get('id')))} (submitted "
                "before versions were pinned)")
    if not wt.is_dir():
        return f"worktree {wt} is missing"
    head = git_head(wt)
    if head is None:
        return f"worktree {wt}: git rev-parse HEAD failed"
    if head != v.get("commit"):
        return f"worktree {wt} is at {head[:7]}, not {str(v.get('commit'))[:7]}"
    ch = git_changes(wt)
    if ch is None:
        return f"worktree {wt}: git status failed"
    if ch:
        return f"worktree {wt} has uncommitted changes ({len(ch)}: {'; '.join(ch[:3])})"
    return None


def engine_built(worktree: str | Path) -> bool:
    """Both compiled engine modules (``bloonsim/_cfull*.so``, ``bloonsim/_ccore*.so``) are present."""
    b = Path(worktree) / "bloonsim"
    return any(b.glob("_cfull*.so")) and any(b.glob("_ccore*.so"))


def venv_run_cmd(worktree: str | Path, *args: str) -> list[str]:
    """``python3 -I <main>/tools/venv_run.py <worktree> args...`` (the interpreter running this code)."""
    return [sys.executable, "-I", str(paths.main_checkout() / "tools" / "venv_run.py"), str(worktree), *args]


def build_engine(worktree: str | Path, timeout_s: float = 1800.0) -> tuple[bool, str]:
    """``tools/build_core.py`` in ``worktree`` (through ``venv_run.py``): (ok, the output's tail)."""
    try:
        out = subprocess.run(venv_run_cmd(worktree, "tools/build_core.py"), capture_output=True, text=True,
                             timeout=timeout_s, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}"
    tail = (out.stdout + out.stderr)[-1500:]
    return out.returncode == 0 and engine_built(worktree), tail


def all_versions() -> list[dict[str, Any]]:
    """Every version file, sorted by id (unreadable files skipped)."""
    d = paths.path(paths.VERSIONS)
    out = []
    if d.is_dir():
        for f in sorted(d.glob("*.json")):
            try:
                v = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(v, dict) and v.get("id"):
                out.append(v)
    return out


__all__ = ["BOTS", "all_versions", "build_engine", "current_champion_id", "engine_built", "ensure_pinned", "exists",
           "git_changes", "git_head", "is_pinned", "load_params", "load_version", "make_version", "params_sha256",
           "pin", "pinned_path", "save_version", "venv_run_cmd", "version_file", "version_id", "worktree_ok",
           "write_json"]
