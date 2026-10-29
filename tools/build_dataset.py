"""Build, grow, check and validate the real-match dataset (``bloonsim.trace.dataset`` / ``dataset_tables``).

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py              # all human traces
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --ingest game_data/traces/battles_tv/X.btrace
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --check      # coverage report
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --validate [MATCH_ID ...] [--max-ticks N]

* Default: every ``battles_tv/*.btrace`` and ``private/*.btrace`` under the traces root (``--traces``, default
  ``game_data/traces`` of the first checkout above that has one), plus the auto-recorder's root-level traces that
  carry a sidecar ``<stem>.meta.json``, is extracted unless the manifest already holds it with the same sha256,
  extractor version and attribution entry (``--force`` re-extracts), then the tables are rebuilt: ``tables.json`` /
  ``priors.json`` over every human player, ``pro_tables.json`` / ``pro_priors.json`` over the players ranked at most
  ``--rank-max`` (default 100) on the leaderboard (the auto-recorder's attribution: sidecars and session logs,
  ``bloonsim.trace.dataset.read_session_log``). A later recording of an already recorded match (same players, map,
  rules, loadouts, tick span and behaviour: ``dataset_tables.duplicates``) stays in ``matches.jsonl`` but is left
  out of every table; the build and ``--check`` print it.
* ``--ingest PATH ...``: extract just these traces (any kind; Sandbox / Training traces are stored but left out of
  the tables), then rebuild the tables.
* ``--check``: coverage (maps, rounds, groups, rush events, reaction samples, missing competitive maps), ranked /
  unranked matches and the attribution status, placements per map / side / tower and sequences per loadout of the
  pro tables, and stale entries (source changed or missing, older extractor, attribution changed). Exit 1 when the
  dataset is empty or stale.
* ``--validate``: for each match (default all): stored-inputs integrity, the deriver's sends against the queue scan,
  a fresh re-extraction (same fingerprints) and a simulator replay of the stored inputs against the trace (spectator
  mode for Battles TV) compared with a replay of the freshly derived inputs. ``--max-ticks`` bounds the replay,
  ``--no-sim`` / ``--no-rederive`` skip parts. Exit 1 on any failure.
* ``--out DIR``: dataset directory (default ``game_data/datasets/real_matches`` next to the traces root).
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from pathlib import Path

from bloonsim.trace import dataset as DS
from bloonsim.trace import dataset_tables as DT

print = functools.partial(print, flush=True)  # noqa: A001 - progress lines while long validations run


def rebuild_tables(ds: Path, rank_max: int | None = None) -> dict:
    """``tables.json`` / ``priors.json`` (every human player) and ``pro_tables.json`` / ``pro_priors.json`` (players
    ranked at most ``rank_max``). Returns the unfiltered tables."""
    recs = DS.load_matches(ds)
    out = {}
    for prefix, rmax in (("", None), ("pro_", rank_max)):
        tables = DT.build_tables(recs, rank_max=rmax)
        priors = DT.build_priors(recs, tables)
        DS._write_atomic(ds / f"{prefix}tables.json", json.dumps(tables, indent=1, sort_keys=True))
        DS._write_atomic(ds / f"{prefix}priors.json", json.dumps(priors, indent=1, sort_keys=True))
        out[prefix] = tables
    return out[""]


class Attributions:
    """The auto-recorder's attribution entries per traces root (``DS.session_entries``), read once per root."""

    def __init__(self) -> None:
        self.by_root: dict[Path, dict] = {}

    def entries(self, trace: Path) -> dict:
        root = DS.traces_root_of(trace)
        if root not in self.by_root:
            self.by_root[root] = DS.session_entries(root)
        return self.by_root[root]

    def sha(self, trace: Path) -> str | None:
        return DS.entry_sha256(self.entries(trace).get(trace.stem))


def find_trace(man_entry: dict, traces: Path) -> Path | None:
    p = Path(man_entry["source"])
    if p.is_file():
        return p
    for sub in ("battles_tv", "private", "validation", "."):
        q = traces / sub / p.name
        if q.is_file():
            return q
    return None


def stale_entries(ds: Path, traces: Path, att: Attributions | None = None) -> list[str]:
    man = DS.load_manifest(ds)
    att = att or Attributions()
    out = []
    for mid, e in sorted(man.get("matches", {}).items()):
        p = find_trace(e, traces)
        if p is None:
            out.append(f"{mid}: source trace missing ({e['source']})")
        elif p.stat().st_size != e["source_size"] or DS.sha256_file(p) != e["source_sha256"]:
            out.append(f"{mid}: source trace changed")
        elif e.get("extractor_version") != DS.EXTRACTOR_VERSION:
            out.append(f"{mid}: extracted with extractor v{e.get('extractor_version')} (current v{DS.EXTRACTOR_VERSION})")
        elif e.get("attribution_entry_sha256") != att.sha(p):
            out.append(f"{mid}: attribution (sidecar / session log) changed")
    return out


def cmd_build(ds: Path, paths: list[Path], force: bool, rank_max: int | None = None) -> int:
    man = DS.load_manifest(ds).get("matches", {})
    att = Attributions()
    for p in paths:
        p = p.resolve()
        e = man.get(p.stem)
        if (not force and e is not None and e.get("extractor_version") == DS.EXTRACTOR_VERSION
                and e.get("source_size") == p.stat().st_size and e.get("source_sha256") == DS.sha256_file(p)
                and e.get("attribution_entry_sha256") == att.sha(p)):
            print(f"up to date: {p.stem}")
            continue
        t0 = time.time()
        rec = DS.ingest(p, ds, entries=att.entries(p))
        res = rec["result"]
        ranks = [pl.get("rank") for pl in rec["players"]]
        print(f"ingested {rec['match_id']}: {rec['kind']} {rec['map']} {rec['mode']}/{rec['ruleset']}, "
              f"rounds {res['final_round']}, {len(rec['actions'])} decisions, {len(rec['sends'])} sends, "
              f"final lives {res['final_lives']}, ranks {ranks} ({rec['attribution']['status']}) "
              f"({time.time() - t0:.0f} s)")
    tables = rebuild_tables(ds, rank_max)
    for dup, orig in (tables.get("duplicates") or {}).items():
        print(f"duplicate: {dup} is a later recording of {orig} (kept in matches.jsonl, left out of the tables)")
    for g, tg in tables["groups"].items():
        print(f"tables {g}: {len(tg['matches'])} matches, {len(tg['rushes'])} rush events, "
              f"{len(tg['reaction']['samples'])} reaction samples, {len(tg['placements'])} placements, "
              f"{len(tg['sequences'])} sequences")
    print(f"dataset: {ds}")
    return 0


def _load_or_build(ds: Path, name: str, recs: list, rank_max: int | None) -> dict:
    f = ds / name
    t = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
    if t is None or t.get("version") != DT.TABLES_VERSION or t.get("rank_max") != rank_max:
        t = DT.build_tables(recs, rank_max=rank_max)
    return t


def cmd_check(ds: Path, traces: Path, rank_max: int | None = None) -> int:
    recs = DS.load_matches(ds)
    if not recs:
        print(f"empty dataset: {ds}")
        return 1
    tables = _load_or_build(ds, "tables.json", recs, None)
    cov = DT.coverage(recs, tables)
    print(f"dataset {ds}: {cov['matches']} matches ({cov['assault_matches']} Assault)")
    for m, e in cov["maps"].items():
        print(f"  map {m}: {e['matches']} matches, rounds up to {e['max_round']}, groups {e['groups']}, kinds {e['kinds']}")
    for g, e in cov["groups"].items():
        print(f"  group {g}: {e['matches']} matches, {e['sender_rounds']} sender-rounds, {e['rush_events']} rush events "
              f"{e['rush_families']}, rush rounds {e['rush_rounds']}, {e['reaction_samples']} reaction samples")
    print(f"  competitive maps with no match: {', '.join(cov['missing_maps']) or 'none'}")
    print(f"  ranked matches {cov['ranked_matches']}, unranked matches {cov['unranked_matches']}; ranked players "
          f"{cov['ranked_players']} ({cov['pro_players']} top-{DT.PRO_RANK_MAX}); attribution {cov['attribution']}")
    for dup, orig in cov.get("duplicates", {}).items():
        print(f"  duplicate: {dup} = a later recording of {orig} (left out of the tables)")
    for r in sorted(recs, key=lambda r: r["match_id"]):
        a = r.get("attribution") or {}
        pls = ", ".join(f"{pl.get('side')} {pl.get('name') or '?'} rank {pl.get('rank')}" for pl in r["players"])
        print(f"    {r['match_id']}: {a.get('status', 'none')} ({a.get('source') or 'no sidecar / log row'}); {pls}")
    pro = _load_or_build(ds, "pro_tables.json", recs, rank_max)
    for label, tb in (("every human player", tables), (f"pro tables (rank <= {rank_max})", pro)):
        print(f"  {label}:" + ("" if tb["groups"] else " no ranked player yet"))
        for g, tg in tb["groups"].items():
            print(f"   group {g}: {len(tg['matches'])} matches, {len(tg['placements'])} placements, "
                  f"{len(tg['sequences'])} sequences")
            for k, v in DT.placement_summary(tg["placements"]).items():
                print(f"    placements {k}: {v['n']} ({v['kept']} kept), weight {v['weight']:g}, {v['matches']} matches")
            for k, v in DT.sequence_summary(tg["sequences"]).items():
                print(f"    sequences {k}: {v['players']} players, weight {v['weight']:g}, maps {v['maps']}")
    st = stale_entries(ds, traces)
    for s in st:
        print(f"  stale: {s}")
    return 1 if st else 0


def cmd_validate(ds: Path, traces: Path, ids: list[str], max_ticks: int | None, sim: bool, rederive: bool) -> int:
    recs = {r["match_id"]: r for r in DS.load_matches(ds)}
    man = DS.load_manifest(ds).get("matches", {})
    bad = 0
    for mid in ids or sorted(recs):
        rec = recs.get(mid)
        p = find_trace(man.get(mid, {"source": mid + ".btrace"}), traces) if rec else None
        if rec is None or p is None:
            print(f"{mid}: {'not in the dataset' if rec is None else 'trace missing'}")
            bad += 1
            continue
        t0 = time.time()
        rep = DS.validate(rec, ds, p, max_ticks=max_ticks, rederive=rederive, sim=sim)
        bad += not rep["ok"]
        print(f"{mid}: {'OK' if rep['ok'] else 'FAILED'} ({time.time() - t0:.0f} s)")
        print(f"  inputs integrity {rep['integrity']}; sends vs queue "
              + ", ".join(f"p{k} {v['derived_sends']}/{v['queue_sends']} {'same' if v['identical'] else 'DIFFER'}"
                          for k, v in rep["sends"].items()))
        if "rederive" in rep:
            print(f"  re-extraction fingerprints {rep['rederive']}")
        for k in ("sim_stored", "sim_fresh"):
            if k in rep:
                s = rep[k]
                state = f"first divergence trace tick {s['tick']}" if s["diverged"] else "no divergence"
                print(f"  {k}: {state}, {s['frames']} frames compared to tick {s['last_tick']}, "
                      f"{s['rejected']} rejected" + (f"; {s['first'][0]}" if s["first"] else ""))
        if "sim_same" in rep:
            print(f"  stored and fresh inputs replay identically: {rep['sim_same']}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/build_dataset.py", description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--traces", type=Path, default=None)
    ap.add_argument("--ingest", nargs="+", type=Path, metavar="TRACE")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--tables-only", action="store_true", help="rebuild tables.json / priors.json only")
    ap.add_argument("--validate", nargs="*", metavar="MATCH_ID")
    ap.add_argument("--max-ticks", type=int, default=None)
    ap.add_argument("--no-sim", action="store_true")
    ap.add_argument("--no-rederive", action="store_true")
    ap.add_argument("--rank-max", type=int, default=None,
                    help="pro tables: only players ranked at most this on the leaderboard (default: no rank filter; "
                         "the dataset holds pro games only by construction, the auto-recorder's arena-room filter, "
                         "2026-10-29)")
    a = ap.parse_args(argv)
    traces = (a.traces or DS.default_traces_root()).resolve()
    ds = (a.out or (traces.parent / "datasets" / "real_matches")).resolve()
    if a.check:
        return cmd_check(ds, traces, a.rank_max)
    if a.validate is not None:
        return cmd_validate(ds, traces, list(a.validate), a.max_ticks, not a.no_sim, not a.no_rederive)
    if a.tables_only:
        rebuild_tables(ds, a.rank_max)
        print(f"tables rebuilt: {ds}")
        return 0
    paths = list(a.ingest) if a.ingest else DS.human_traces(traces)
    if not paths:
        print(f"no traces under {traces}/battles_tv or {traces}/private")
        return 1
    missing = [p for p in paths if not p.is_file()]
    if missing:
        print("missing: " + ", ".join(map(str, missing)))
        return 2
    return cmd_build(ds, paths, a.force, a.rank_max)


if __name__ == "__main__":
    sys.exit(main())
