"""The pro rush profile (ROADMAP B9 forward plan (a) / (b); ``docs/data/PRO_DATA_TO_DEFAULTS.md`` §3b):
per round, what pros actually send and lose, from the real-match dataset's rush events.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" -m bloonsim.rush.profiles build [--dataset DIR] [--out FILE]
        [--rulesets Default,...] [--modes Arena]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" -m bloonsim.rush.profiles show [--file FILE]

**Records** (:func:`select`): the records of ``matches.jsonl`` that are pro data and played under normal rules (owner
decision 2026-11-01, ROADMAP decisions log "All top arenas, normal rules"):

* a pro arena room (``dataset_tables.room_is_pro``: [zomg-only] the room name is exactly one of
  ``dataset_tables.PRO_ROOMS_EXACT``, ``"ZOMG"``) and never a boss arena (the room text holds none of
  :data:`BOSS_WORDS`: boss rounds are special rules);
* game mode in ``modes`` (default ``Arena``) and ruleset in ``rulesets`` (default :data:`NORMAL_RULESETS`:
  ``Default`` only, the standard Arena ruleset; Boosts Only, Play With Fire, Speed, Bananza, Random Trio and the
  other modifiers are special rules);
* its sends attributed to a sender (``dataset_tables.sends_attributed``; Play With Fire has none) and not a later
  recording of an already recorded match (``dataset_tables.duplicates``).

Every left-out record is counted by reason in the file's ``skipped``.

**Per round r** (1 .. the last round any kept slot played), over both slots of every kept record:

* ``player_rounds``: slots that played round r (``round_state[slot][r]`` present);
* ``rushes``: the rush events (``dataset_tables.rush_events``: one sender's send cluster of at least
  max($250, 1 x its income)) whose first send is in round r, ``rate`` = rushes / player_rounds;
* ``size``: the rush cost over the sender's income before its first send (quantiles and the sorted values, so a
  consumer can ask what share of the round's rushes reach a size);
* ``families``: rush counts per composition family (``dataset_tables.FAMILIES``: the bloon carrying the largest share
  of the rush's cost);
* ``lives_lost``: lives a slot alive at the round start (lives > 0) lost during round r (the lives at the next round's
  start, else the record's final lives), median / p75 / mean, and the share of slots that lost any;
* ``n`` of every statistic.

The file also stamps the dataset's ``manifest.json`` sha256, the filter, the rush definition and the build commit.

**Consumers** (:class:`RushProfile`, behaviour keys in ``behaviour/spec.py``): the threat classes' *watch* test
(:meth:`RushProfile.outside`: a plan whose family or size fewer than ``pct`` % of the round's pro rushes reach) and
the leak tolerance from the profile (:meth:`RushProfile.tolerance_table`: the per-round p75 of the lives pros lost,
0 from ``behaviour.TOLERANCE_ZERO_FROM_ROUND``). A round with fewer than ``min_rushes`` rushes is pooled with its
neighbours (one round further each side at a time) until it has them; a profile that never reaches them answers
"unknown" (never *watch*).
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

PROFILE_PATH = Path(__file__).resolve().parents[1] / "rush" / "rush_profile.json"
SCHEMA = "bloonsim-rush-profile"
VERSION = 1
#: room words of the boss arenas (special rules: boss rounds), never in the profile
BOSS_WORDS: tuple[str, ...] = ("boss", "bloonarius", "dreadbloon", "lych", "phayze", "vortex", "blastapopoulos")
#: the normal-rules rulesets (the standard Arena ruleset)
NORMAL_RULESETS: tuple[str, ...] = ("Default",)
NORMAL_MODES: tuple[str, ...] = ("Arena",)
#: the size / lives quantiles stored per round
QUANTILES: tuple[float, ...] = (0.1, 0.25, 0.5, 0.75, 0.9)
#: the profile's leak tolerance quantile (B9 (b): "lives pros lose by round", p75)
TOLERANCE_Q = "p75"
#: the threat classes' defaults (behaviour keys ``threat.profile_pct`` / ``threat.profile_min_rushes``)
DEFAULT_PCT = 10.0
DEFAULT_MIN_RUSHES = 20


# ------------------------------------------------------------------------------------------------------------------
# build
# ------------------------------------------------------------------------------------------------------------------

def is_boss_room(rec: dict[str, Any]) -> bool:
    from bloonsim.trace.dataset_tables import room_text

    low = room_text(rec).lower()
    return any(w in low for w in BOSS_WORDS)


def select(recs: Sequence[dict[str, Any]], *, rulesets: Sequence[str] = NORMAL_RULESETS,
           modes: Sequence[str] = NORMAL_MODES) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """(kept records, left-out counts by reason): module docstring "Records"."""
    from bloonsim.trace import dataset_tables as T

    dups = T.duplicates(recs)
    rooms = T.known_rooms(recs, dups)
    kept: list[dict[str, Any]] = []
    skipped: Counter[str] = Counter()
    for r in recs:
        rr = {**r, "room": rooms.get(r["match_id"])}
        if r["match_id"] in dups:
            skipped["duplicate"] += 1
        elif r.get("mode") in T.NON_PRO_MODES or r.get("mode") not in set(modes):
            skipped[f"mode {r.get('mode')}"] += 1
        elif T.room_is_pro(rr) is not True:
            skipped["room unknown" if T.room_is_pro(rr) is None else "not a pro room"] += 1
        elif is_boss_room(rr):
            skipped["boss arena"] += 1
        elif r.get("ruleset") not in set(rulesets):
            skipped[f"ruleset {r.get('ruleset')}"] += 1
        elif not T.sends_attributed(r):
            skipped["sends not attributed"] += 1
        else:
            kept.append(r)
    return kept, dict(sorted(skipped.items()))


def _quantiles(xs: Sequence[float]) -> dict[str, Any]:
    from bloonsim.trace.dataset_tables import quantiles

    q = quantiles(xs, QUANTILES)
    if q is None:
        return {"n": 0}
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in q.items()}


def _slot_rounds(rec: dict[str, Any], slot: int) -> list[tuple[int, int, int | None]]:
    """(round, lives at its start, lives at the next round's start or the record's final lives) of every round the
    slot played (``round_state``)."""
    rs = (rec.get("round_state") or {}).get(str(slot)) or {}
    rounds = sorted(int(k) for k in rs)
    fin = ((rec.get("result") or {}).get("final_lives") or [None, None])
    out = []
    for i, r in enumerate(rounds):
        lv = rs[str(r)].get("lives")
        if lv is None:
            continue
        if i + 1 < len(rounds):
            nxt = rs[str(rounds[i + 1])].get("lives")
        else:
            nxt = fin[slot] if slot < len(fin) else None
        out.append((r, int(lv), None if nxt is None else int(nxt)))
    return out


def build_profile(recs: Sequence[dict[str, Any]], *, rulesets: Sequence[str] = NORMAL_RULESETS,
                  modes: Sequence[str] = NORMAL_MODES, manifest_sha256: str | None = None,
                  dataset: str | None = None, commit: str | None = None) -> dict[str, Any]:
    """The profile dict (module docstring) of ``recs`` (every record of the dataset: the filter is applied here)."""
    from bloonsim.behaviour.spec import TOLERANCE_ZERO_FROM_ROUND
    from bloonsim.trace import dataset_tables as T

    kept, skipped = select(recs, rulesets=rulesets, modes=modes)
    pr: Counter[int] = Counter()
    lost: dict[int, list[int]] = defaultdict(list)
    sizes: dict[int, list[float]] = defaultdict(list)
    costs: dict[int, list[float]] = defaultdict(list)
    fams: dict[int, Counter[str]] = defaultdict(Counter)
    rushes: Counter[int] = Counter()
    for rec in kept:
        for slot in (0, 1):
            for r, lv, nxt in _slot_rounds(rec, slot):
                pr[r] += 1
                if lv > 0 and nxt is not None:
                    lost[r].append(max(0, lv - nxt))
        for e in T.rush_events(rec):
            r = int(e["round"])
            rushes[r] += 1
            fams[r][str(e["family"])] += 1
            costs[r].append(float(e["cost"]))
            inc = e.get("income_before")
            if inc:
                sizes[r].append(float(e["cost"]) / float(inc))
    last = max([*pr, *rushes, 0])
    rounds: dict[str, Any] = {}
    for r in range(1, last + 1):
        n = int(pr.get(r, 0))
        k = int(rushes.get(r, 0))
        ll = lost.get(r, [])
        sz = sorted(round(x, 4) for x in sizes.get(r, []))
        rounds[str(r)] = {
            "player_rounds": n, "rushes": k, "rate": round(k / n, 4) if n else None,
            "size": {**_quantiles(sz), "sorted": sz},
            "cost": _quantiles(costs.get(r, [])),
            "families": {f: int(fams[r].get(f, 0)) for f in T.FAMILIES if fams[r].get(f, 0)},
            "lives_lost": {**_quantiles(ll), "any": round(sum(1 for x in ll if x > 0) / len(ll), 4) if ll else None},
        }
    prof = {"schema": SCHEMA, "version": VERSION,
            "dataset": {"dir": dataset, "manifest_sha256": manifest_sha256, "records": len(recs),
                        "kept": len(kept), "slots": 2 * len(kept)},
            "filter": {"modes": list(modes), "rulesets": list(rulesets), "pro_rooms": T.PRO_ROOMS,
                       "exclude_room_words": list(BOSS_WORDS), "dedupe": True, "sends_attributed": True},
            "skipped": skipped,
            "rush_definition": {"gap_ticks": T.RUSH_GAP_TICKS, "min_cost": T.RUSH_MIN_COST,
                                "income_mult": T.RUSH_INCOME_MULT, "window_ticks": T.RUSH_WINDOW_TICKS,
                                "families": list(T.FAMILIES)},
            "code_commit": commit, "rounds": rounds}
    prof["tolerance"] = {"quantile": TOLERANCE_Q, "zero_from_round": TOLERANCE_ZERO_FROM_ROUND,
                         "lives": RushProfile(prof).tolerance_table()}
    return prof


def write_profile(prof: dict[str, Any], path: Path = PROFILE_PATH) -> Path:
    path = Path(path)
    path.write_text(json.dumps(prof, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    load_profile.cache_clear()
    return path


# ------------------------------------------------------------------------------------------------------------------
# the consumer
# ------------------------------------------------------------------------------------------------------------------

class RushProfile:
    """Read-only queries on a profile dict (module docstring "Consumers")."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.rounds: dict[int, dict[str, Any]] = {int(k): v for k, v in (data.get("rounds") or {}).items()}
        self.sha16 = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]

    def pooled(self, round_: int, min_rushes: int = DEFAULT_MIN_RUSHES) -> dict[str, Any] | None:
        """The rushes of ``round_`` pooled with its neighbours (one more round each side at a time, within the
        profile's rounds) until there are ``min_rushes``: {"rounds": (lo, hi), "rushes": n, "families": Counter,
        "sizes": sorted list}; None when even the whole profile has fewer."""
        if not self.rounds:
            return None
        lo_all, hi_all = min(self.rounds), max(self.rounds)
        r = min(max(int(round_), lo_all), hi_all)
        lo = hi = r
        while True:
            rows = [self.rounds[x] for x in range(lo, hi + 1) if x in self.rounds]
            n = sum(int(x.get("rushes", 0)) for x in rows)
            if n >= int(min_rushes):
                fam: Counter[str] = Counter()
                sizes: list[float] = []
                for x in rows:
                    fam.update({k: int(v) for k, v in (x.get("families") or {}).items()})
                    sizes.extend(float(s) for s in (x.get("size") or {}).get("sorted") or [])
                return {"rounds": (lo, hi), "rushes": n, "families": fam, "sizes": sorted(sizes)}
            if lo <= lo_all and hi >= hi_all:
                return None
            lo, hi = max(lo_all, lo - 1), min(hi_all, hi + 1)

    def reach(self, round_: int, family: str, size: float | None,
              min_rushes: int = DEFAULT_MIN_RUSHES) -> dict[str, Any] | None:
        """The share of the round's pro rushes of ``family`` and the share whose size (cost / sender income) is at
        least ``size`` (None: not asked), in %; None when the profile has too few rushes."""
        p = self.pooled(round_, min_rushes)
        if p is None:
            return None
        n = p["rushes"]
        fam = 100.0 * p["families"].get(str(family), 0) / n
        sz = None
        if size is not None and p["sizes"]:
            k = len(p["sizes"]) - bisect.bisect_left(p["sizes"], float(size) - 1e-9)
            sz = 100.0 * k / len(p["sizes"])
        return {"rounds": p["rounds"], "rushes": n, "family_pct": round(fam, 2),
                "size_pct": None if sz is None else round(sz, 2)}

    def outside(self, round_: int, family: str, size: float | None, pct: float = DEFAULT_PCT,
                min_rushes: int = DEFAULT_MIN_RUSHES) -> tuple[bool | None, dict[str, Any] | None]:
        """(outside, the :meth:`reach` row): a plan is outside the profile when fewer than ``pct`` % of the round's
        pro rushes are of its family or reach its size; None (unknown, never *watch*) without enough rushes."""
        rc = self.reach(round_, family, size, min_rushes)
        if rc is None:
            return None, None
        out = rc["family_pct"] < float(pct) or (rc["size_pct"] is not None and rc["size_pct"] < float(pct))
        return bool(out), rc

    def lives_lost_q(self, round_: int, q: str = TOLERANCE_Q) -> int | None:
        row = self.rounds.get(int(round_))
        if not row:
            return None
        v = (row.get("lives_lost") or {}).get(q)
        return None if v is None else int(round(float(v)))

    def tolerance_table(self, q: str = TOLERANCE_Q) -> str:
        """The leak-tolerance table (``"from_round:lives,..."``, ``config.leak_tolerance``'s format) of the
        per-round ``q`` of the lives pros lost, every round of the profile, 0 from
        ``behaviour.TOLERANCE_ZERO_FROM_ROUND`` on (the behaviour validator's hard rule); a round without data keeps
        the previous round's value."""
        from bloonsim.behaviour.spec import TOLERANCE_ZERO_FROM_ROUND

        parts = []
        prev = 0
        for r in sorted(x for x in self.rounds if x < TOLERANCE_ZERO_FROM_ROUND):
            v = self.lives_lost_q(r, q)
            v = prev if v is None else max(0, v)
            parts.append(f"{r}:{v}")
            prev = v
        parts.insert(0, f"0:{int(self.lives_lost_q(min(self.rounds), q) or 0) if self.rounds else 0}")
        parts.append(f"{TOLERANCE_ZERO_FROM_ROUND}:0")
        return ",".join(parts)


@lru_cache(maxsize=4)
def load_profile(path: str | None = None) -> RushProfile:
    """The profile of ``path`` (default :data:`PROFILE_PATH`), cached."""
    p = Path(path) if path else PROFILE_PATH
    return RushProfile(json.loads(p.read_text(encoding="utf-8")))


def plan_family(plan: Any, gd: Any) -> str:
    """The composition family of a rush plan (``dataset_tables.family_of`` of the bloon carrying the largest share
    of its cost, as a rush event's ``family``)."""
    from bloonsim.trace.dataset_tables import family_of

    by: Counter[str] = Counter()
    for so in getattr(plan, "sends", ()) or ():
        try:
            d = gd.send(so.bloonset)
        except KeyError:
            continue
        by[str(d.bloon)] += float(d.cost)
    if not by:
        return "RBG"
    return family_of(max(sorted(by), key=lambda b: by[b]))


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------

def _sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def _split(s: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in str(s).split(",") if x.strip())


def show(prof: dict[str, Any]) -> str:
    L = [f"profile: {prof['dataset']}, filter {prof['filter']['modes']} / {prof['filter']['rulesets']}",
         f"skipped: {prof.get('skipped')}", f"tolerance ({prof['tolerance']['quantile']}): {prof['tolerance']['lives']}",
         "| round | player-rounds | rushes | rate | size p50 | size p90 | families | lives lost n | p50 | p75 | any |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r, x in sorted(((int(k), v) for k, v in prof["rounds"].items())):
        s, ll = x["size"], x["lives_lost"]
        fam = " ".join(f"{k}:{v}" for k, v in x["families"].items())
        L.append(f"| {r} | {x['player_rounds']} | {x['rushes']} | {x['rate']} | {s.get('p50', '-')} | "
                 f"{s.get('p90', '-')} | {fam} | {ll.get('n')} | {ll.get('p50', '-')} | {ll.get('p75', '-')} | "
                 f"{ll.get('any')} |")
    return "\n".join(L)


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--dataset", default=None)
    b.add_argument("--out", default=str(PROFILE_PATH))
    b.add_argument("--rulesets", default=",".join(NORMAL_RULESETS))
    b.add_argument("--modes", default=",".join(NORMAL_MODES))
    s = sub.add_parser("show")
    s.add_argument("--file", default=str(PROFILE_PATH))
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.cmd == "show":
        print(show(json.loads(Path(a.file).read_text(encoding="utf-8"))))
        return 0
    from bloonsim.live.declog import git_ref
    from bloonsim.trace import dataset as DS

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    recs = DS.load_matches(ds)
    prof = build_profile(recs, rulesets=_split(a.rulesets), modes=_split(a.modes),
                         manifest_sha256=_sha256(ds / DS.MANIFEST), dataset=ds.name,
                         commit=git_ref("HEAD", short=True))
    p = write_profile(prof, Path(a.out))
    print(show(prof))
    print(f"wrote {p}: {prof['dataset']['kept']} of {prof['dataset']['records']} records")
    return 0


__all__ = ["BOSS_WORDS", "NORMAL_RULESETS", "PROFILE_PATH", "RushProfile", "build_profile", "load_profile",
           "plan_family", "select", "write_profile"]

if __name__ == "__main__":
    sys.exit(main())
