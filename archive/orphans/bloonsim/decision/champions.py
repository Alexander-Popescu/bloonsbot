"""Champion registry (branch ``act-eval``; ``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §4 "Champion registry",
``docs/PLAN_2026-10-19_ACTIONS_AND_TRAINING.md`` G2): ``decision/champions.json`` names every behaviour the bot
has played as a champion, so a result, a decision log or a training run can say *which* bot produced it.

    python -m bloonsim.decision.champions show                 # the registry
    python -m bloonsim.decision.champions current              # the champion the checkout plays by default, or none
    python -m bloonsim.decision.champions stamp [--behaviour B] # what register would write (no write)
    python -m bloonsim.decision.champions register --note "..." [--behaviour B] [--commit C]

One entry per champion: ``id`` (0, 1, ...), ``date``, ``commit`` (the checkout that registered it), ``note``,
``behaviour`` (name, version, hash of ``decision/behaviours/<name>.json`` + weights), ``weights`` (the behaviour's
score functions by hook -> model hash; ``{}`` when it has none), ``compute_preset``, ``bounds`` (the opponent cash
model: ``default_preset`` and sha16 of every preset of ``decision/bounds.json`` and of its ``fit`` block),
``plans`` (map -> sha16 of ``decision/plans/<map>.json``, the stored lines) and ``counter_table`` (its hash when one
exists: none today). The hashes are the ones :mod:`bloonsim.decision.declog` / :mod:`bloonsim.decision.behaviour`
stamp into the records, so a log and the registry are joined on them.

API: :func:`register` (append an entry, write the file), :func:`lookup` (by id or behaviour hash),
:func:`current` (the entry whose behaviour, bounds and plans are exactly what this checkout plays; None when the
data moved since the last registration), :func:`champion_of` (the id a behaviour belongs to: the ``champion_id``
stamp of ``Decider.hashes`` and of the harness summaries). Champion 0 is the default behaviour of main ``e3d526a``
(the decisions of main ``bf0ade2`` before the ``act-*`` refactor, hash pinned in ``tests/decision/test_behaviour.py``).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

REGISTRY = Path(__file__).with_name("champions.json")
SCHEMA = 1

__all__ = ["REGISTRY", "SCHEMA", "bounds_hashes", "champion_of", "champions", "commit_date", "current",
           "lineage", "load_registry", "lookup", "register", "stamp"]


# ------------------------------------------------------------------------------------------------------------------
# the file
# ------------------------------------------------------------------------------------------------------------------

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def load_registry(path: str | Path = REGISTRY) -> dict[str, Any]:
    """The registry file (cached per path and modification time; an absent file is an empty registry)."""
    p = Path(path)
    try:
        mtime = os.stat(p).st_mtime
    except FileNotFoundError:
        return {"schema": SCHEMA, "champions": []}
    hit = _CACHE.get(str(p))
    if hit is not None and hit[0] == mtime:
        return hit[1]
    data = json.loads(p.read_text(encoding="utf-8"))
    data.setdefault("schema", SCHEMA)
    data.setdefault("champions", [])
    _CACHE[str(p)] = (mtime, data)
    return data


def champions(path: str | Path = REGISTRY) -> list[dict[str, Any]]:
    return [dict(e) for e in load_registry(path)["champions"]]


def _write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    _CACHE.pop(str(path), None)


# ------------------------------------------------------------------------------------------------------------------
# what the checkout plays now
# ------------------------------------------------------------------------------------------------------------------

def bounds_hashes() -> dict[str, Any]:
    """The opponent cash model of ``decision/bounds.json`` as hashes: ``default_preset``, sha16 per preset, sha16 of
    the ``fit`` block (the same canonical form as ``declog.opponent_model_hash``)."""
    from bloonsim.decision.bounds import load_bounds
    from bloonsim.decision.declog import sha

    b = load_bounds()
    presets = b.get("presets") or {}
    return {"default_preset": b.get("default_preset"),
            "presets": {name: sha(presets[name]) for name in sorted(presets)},
            "fit": sha(b.get("fit")) if b.get("fit") is not None else None}


def stamp(behaviour: Any = None, *, commit: str | None = None, compute_preset: str = "default") -> dict[str, Any]:
    """The entry body :func:`register` writes for ``behaviour`` (None = the default behaviour; a name / path or a
    ``Behaviour``) in this checkout: no ``id`` / ``date`` / ``note`` yet."""
    from bloonsim.decision.behaviour import behaviour_source, line_hashes
    from bloonsim.decision.declog import git_ref

    b = behaviour_source(behaviour)
    # [train-counter] the counter table the behaviour names ({name, sha16}; ``counter.table``, default v1 when a
    # counter hook is on); None when it names none (champion 0)
    table = b.get("counter.table")
    if table is None and any(b.get(f"counter.{k}", False) for k in ("seed_fixes", "reserve", "defender")):
        table = "v1"
    if table is not None:
        from bloonsim.decision.counters import table_stamp

        counter = table_stamp(str(table))
    else:
        counter = None
    return {"commit": commit or git_ref("HEAD", short=True),
            "behaviour": {"name": b.name, "version": int(b.version), "hash": b.hash},
            "weights": {k: getattr(v, "model_hash", "") for k, v in sorted(b.fns.items())},
            "compute_preset": compute_preset, "bounds": bounds_hashes(),
            "plans": dict(b.lines) if b.lines else line_hashes(), "counter_table": counter}


def commit_date(ref: str = "HEAD") -> str:
    """The commit date (``YYYY-MM-DD``) of ``ref`` in this checkout: the registry's default ``date`` (no wall clock
    in ``bloonsim/``, the conformance rule; ``register(date=...)`` / ``--date`` override it); "unknown" without git."""
    try:
        out = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[2]), "log", "-1", "--format=%cs", ref],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _same_data(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a.get("behaviour", {}).get("hash") == b.get("behaviour", {}).get("hash")
            and a.get("bounds") == b.get("bounds") and a.get("plans") == b.get("plans")
            and a.get("counter_table") == b.get("counter_table"))


# ------------------------------------------------------------------------------------------------------------------
# queries
# ------------------------------------------------------------------------------------------------------------------

def lookup(key: int | str, path: str | Path = REGISTRY) -> dict[str, Any] | None:
    """The entry with ``id == key`` (an int or a digit string), else the latest entry whose behaviour hash starts
    with ``key`` (at least 8 characters); None when there is none."""
    entries = champions(path)
    if isinstance(key, bool):
        return None
    if isinstance(key, int) or (isinstance(key, str) and key.isdigit()):
        want = int(key)
        return next((e for e in entries if int(e.get("id", -1)) == want), None)
    k = str(key)
    if len(k) < 8:
        return None
    hits = [e for e in entries if str(e.get("behaviour", {}).get("hash", "")).startswith(k)]
    return hits[-1] if hits else None


def champion_of(behaviour: Any, path: str | Path = REGISTRY) -> int | None:
    """The id of the latest champion whose behaviour is ``behaviour`` (a ``Behaviour``: same hash and, when the
    object carries line hashes, the same stored lines; a bare hash string: same hash); None when it is not a
    registered champion (an overlaid or new behaviour)."""
    h = getattr(behaviour, "hash", behaviour)
    if not isinstance(h, str) or not h:
        return None
    lines = getattr(behaviour, "lines", None)
    hit = None
    for e in champions(path):
        if e.get("behaviour", {}).get("hash") != h:
            continue
        if lines and e.get("plans") and dict(lines) != e.get("plans"):
            continue
        hit = int(e["id"])
    return hit


def current(path: str | Path = REGISTRY, behaviour: Any = None) -> dict[str, Any] | None:
    """The registered champion this checkout plays with ``behaviour`` (None = the default): behaviour hash, bounds
    hashes, plan hashes and counter table all equal to an entry's (the latest such). None = unregistered data."""
    now = stamp(behaviour)
    hits = [e for e in champions(path) if _same_data(e, now)]
    return hits[-1] if hits else None


def register(path: str | Path = REGISTRY, *, behaviour: Any = None, note: str = "", commit: str | None = None,
             compute_preset: str = "default", counter_table: str | None = None, champion_id: int | None = None,
             date: str | None = None, allow_duplicate: bool = False, parent: int | None = None,
             generation: int | None = None, mixture: str | None = None,
             acceptance: dict[str, Any] | None = None) -> dict[str, Any]:
    """Append the champion of ``behaviour`` in this checkout to the registry at ``path`` and return the entry.
    ``champion_id`` None = the next id; ``date`` None = the commit date of ``HEAD`` (:func:`commit_date`); a
    registration equal in data to an existing entry is refused unless ``allow_duplicate`` (``ValueError`` names the
    entry). ``counter_table``: a table name overriding the one the behaviour names (``{name, sha16}`` is
    recorded; None = the behaviour's, :func:`stamp`).

    [train-league] ``parent`` (the champion id it was trained from; it must be registered), ``generation`` (the
    league generation), ``mixture`` (the opponent mixture it was re-planned against) and ``acceptance`` (the
    league's gate record) go into the entry's ``lineage`` block, with the league lines' hashes when the behaviour
    names ``plans.suffix`` (``decision/plans/<suffix>/``); an entry without any of them has no ``lineage`` key (the
    entries of champions 0 and 1 are unchanged)."""
    p = Path(path)
    data = load_registry(p)
    entries = list(data["champions"])
    body = stamp(behaviour, commit=commit, compute_preset=compute_preset)
    if counter_table is not None:  # [train-counter]
        from bloonsim.decision.counters import table_stamp

        body["counter_table"] = table_stamp(str(counter_table))
    dup = next((e for e in entries if _same_data(e, body)), None)
    if dup is not None and not allow_duplicate:
        raise ValueError(f"champion {dup['id']} already has this behaviour / bounds / plans ({dup.get('note', '')!r})")
    cid = int(champion_id) if champion_id is not None else (max((int(e["id"]) for e in entries), default=-1) + 1)
    if any(int(e["id"]) == cid for e in entries):
        raise ValueError(f"champion id {cid} is taken")
    entry = {"id": cid, "date": date or commit_date(), "note": note, **body}
    if parent is not None or generation is not None or mixture is not None or acceptance is not None:
        if parent is not None and not any(int(e["id"]) == int(parent) for e in entries):
            raise ValueError(f"parent champion {parent} is not registered")
        lin: dict[str, Any] = {"parent": None if parent is None else int(parent),
                               "generation": None if generation is None else int(generation),
                               "mixture": mixture}
        from bloonsim.decision.behaviour import PLANS_DIR, behaviour_source, line_hashes

        suffix = behaviour_source(behaviour).get("plans.suffix")
        if suffix:
            lin["plans_suffix"] = str(suffix)
            lin["plans"] = line_hashes(PLANS_DIR / str(suffix))
        if acceptance is not None:
            lin["acceptance"] = json.loads(json.dumps(acceptance, default=str))
        entry["lineage"] = lin
    entries.append(entry)
    out = {"schema": SCHEMA, "doc": data.get("doc", _DOC), "champions": entries}
    _write(p, out)
    return entry


def lineage(key: int | str, path: str | Path = REGISTRY) -> list[dict[str, Any]]:
    """[train-league] The champion ``key`` (:func:`lookup`) and its ancestors through ``lineage.parent``, newest
    first (an entry without a lineage block ends the chain); ``[]`` when ``key`` is not registered."""
    out: list[dict[str, Any]] = []
    e = lookup(key, path)
    seen: set[int] = set()
    while e is not None and int(e["id"]) not in seen:
        seen.add(int(e["id"]))
        out.append(e)
        p = (e.get("lineage") or {}).get("parent")
        e = lookup(int(p), path) if p is not None else None
    return out


_DOC = ("Champion registry (bloonsim/decision/champions.py): one entry per behaviour the bot has played as a "
        "champion. id -> the commit that registered it, the behaviour file's name / version / hash (+ weights per "
        "hook), the compute preset, the opponent cash model's preset hashes (bounds.json), the stored lines' hashes "
        "(decision/plans) and the counter table when one exists. Decider.hashes stamps champion_id into every "
        "decision / fork record and the harness summaries when the behaviour is a registered champion.")


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("show", "current", "stamp", "register"))
    ap.add_argument("--behaviour", default=None, help="behaviour name or path (default: the default behaviour)")
    ap.add_argument("--note", default="")
    ap.add_argument("--commit", default=None)
    ap.add_argument("--id", type=int, default=None)
    ap.add_argument("--date", default=None)
    ap.add_argument("--registry", default=str(REGISTRY))
    ap.add_argument("--allow-duplicate", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "show":
        print(json.dumps(load_registry(a.registry), indent=1))
        return 0
    if a.cmd == "current":
        e = current(a.registry, a.behaviour)
        print(json.dumps(e, indent=1) if e else "no registered champion matches this checkout's data")
        return 0 if e else 1
    if a.cmd == "stamp":
        print(json.dumps(stamp(a.behaviour, commit=a.commit), indent=1))
        return 0
    e = register(a.registry, behaviour=a.behaviour, note=a.note, commit=a.commit, champion_id=a.id, date=a.date,
                 allow_duplicate=a.allow_duplicate)
    print(f"registered champion {e['id']} ({e['behaviour']['name']} {e['behaviour']['hash'][:16]}) -> {a.registry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
