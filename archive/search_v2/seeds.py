"""Round 6 decision 2: placed towers' seeds (``docs/league/SEARCH_V2.md``).

In a real game the bot does not choose a placed tower's seed (``PlaceTower.rng_state``: the tower's own MINSTD RNG,
``engine.towers``; drawn by random spread (``SpreadAngle``), random delays and orientation, aircraft movement, the
Engineer's sentries, a farm's banana positions). A line is not judged on one lucky seed: every placement of a
seed-dependent type (:func:`seed_dependent_types`) is given each of ``SEED_LIST[:SEED_SAMPLES]`` in turn and the line
is replayed; its vector is the worst on lives and the mean on wealth (:func:`robust`).

``seed_dependent_types(gd)``: the tower types whose data (any upgrade) holds a key that draws the tower RNG (a key
with "Random" in its name and a true / non-zero value, ``SpreadAngle`` non-zero), a sub-tower spawn (the Engineer's
sentry) or an aircraft (``TowerWithAircraft`` style keys), with the keys found as the reason.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

#: a fixed list of tower seeds (MINSTD states); SEED_SAMPLES of them are used
SEED_LIST: tuple[int, ...] = (48271, 1043618065, 1914837113, 676129645, 1137172128)

_KEY_HINTS = ("Random", "SpreadAngle", "Sentry", "SubTower", "Aircraft", "Heli", "Collectable", "Banana")


def _walk(x: Any, path: str, out: dict[str, Any], depth: int = 0) -> None:
    if depth > 12:
        return
    if isinstance(x, Mapping):
        for k, v in x.items():
            ks = str(k)
            if any(h in ks for h in _KEY_HINTS):
                if isinstance(v, (bool, int, float)):
                    if v:
                        out.setdefault(ks, v)
                elif isinstance(v, str):
                    if v:
                        out.setdefault(ks, v[:40])
                elif v:
                    out.setdefault(ks, type(v).__name__)
            _walk(v, f"{path}.{ks}", out, depth + 1)
    elif isinstance(x, (list, tuple)):
        for k, v in enumerate(x):
            _walk(v, f"{path}[{k}]", out, depth + 1)
    elif isinstance(x, str):
        if any(h in x for h in ("Sentry", "Aircraft", "Heli", "RandomFire")):
            out.setdefault(f"value:{x[:40]}", True)


def _plain(x: Any, depth: int = 0) -> Any:
    """Dataclass / object trees as dicts and lists (for :func:`_walk`)."""
    if depth > 14:
        return None
    if isinstance(x, Mapping):
        return {str(k): _plain(v, depth + 1) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v, depth + 1) for v in x]
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    d = getattr(x, "__dict__", None)
    if d is None and hasattr(x, "__dataclass_fields__"):
        d = {k: getattr(x, k, None) for k in x.__dataclass_fields__}
    if d is None:
        return None
    return {str(k): _plain(v, depth + 1) for k, v in d.items()}


def seed_dependent_types(gd: Any, types: Iterable[str] | None = None) -> dict[str, list[str]]:
    """{type: [the keys that make it seed-dependent]} over ``types`` (default every tower of ``gd``)."""
    cache = getattr(gd, "_seed_dep_cache", None)
    if cache is None:
        cache = {}
        try:
            gd._seed_dep_cache = cache
        except Exception:  # noqa: BLE001
            pass
    out: dict[str, list[str]] = {}
    for t in (types if types is not None else list(gd.towers)):
        t = str(t)
        if t not in cache:
            found: dict[str, Any] = {}
            try:
                _walk(getattr(gd.towers[t], "raw", None) or {}, t, found)
            except Exception:  # noqa: BLE001
                found = {}
            # the weapons in the tower's folder (WeaponDefinitions/<tower>: random spread / delay / orientation live
            # in the weapon data and its tasks)
            for (folder, file), w in (getattr(gd, "weapons", {}) or {}).items():
                if str(folder) != t:
                    continue
                wf: dict[str, Any] = {}
                try:
                    _walk(_plain(w), t, wf)
                except Exception:  # noqa: BLE001
                    pass
                for k, v in wf.items():
                    if "Random" in k or k == "SpreadAngle":
                        found.setdefault(f"{file}:{k}", v)
            cache[t] = sorted(found)
        if cache[t]:
            out[t] = list(cache[t])
    return out


def robust(vectors: Sequence[Sequence[float]]) -> tuple:
    """(worst lives, mean FW near, mean FW end[, the rest from the first]) of the per-seed vectors."""
    vs = [tuple(v) for v in vectors]
    if not vs:
        raise ValueError("robust: no vector")
    n = float(len(vs))
    out = [min(int(v[0]) for v in vs), round(sum(float(v[1]) for v in vs) / n, 2),
           round(sum(float(v[2]) for v in vs) / n, 2)]
    return tuple(out) + tuple(vs[0][3:])


__all__ = ["SEED_LIST", "robust", "seed_dependent_types"]
