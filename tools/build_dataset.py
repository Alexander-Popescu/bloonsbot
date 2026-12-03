"""Build, grow, check and validate the real-match dataset (``bloonsim.trace.dataset`` / ``dataset_tables``).

Run from any checkout (``<repo>`` = the checkout root)::

    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py              # all human traces
    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --ingest game_data/traces/battles_tv/X.btrace
    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --check      # coverage report
    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/build_dataset.py --validate [MATCH_ID ...] [--max-ticks N]

* Default: every ``battles_tv/*.btrace`` and ``private/*.btrace`` under the traces root (``--traces``, default
  ``game_data/traces`` of the first checkout above that has one), plus the auto-recorder's root-level traces that
  carry a sidecar ``<stem>.meta.json``, is extracted unless the manifest already holds it with the same sha256,
  extractor version and attribution entry (``--force`` re-extracts), then the tables are rebuilt: ``tables.json`` /
  ``priors.json`` over every human player, ``pro_tables.json`` / ``pro_priors.json`` over the players ranked at most
  ``--rank-max`` (default 100) on the leaderboard (the auto-recorder's attribution: sidecars and session logs,
  ``bloonsim.trace.dataset.read_session_log``). A later recording of an already recorded match (same players, map,
  rules, loadouts, tick span and behaviour: ``dataset_tables.duplicates``) stays in ``matches.jsonl`` but is left
  out of every table; the build and ``--check`` print it.
* Replay files (2026-10-29, the dataset source; ``bloonsim.replay.record``): the default build also extracts every
  ``<traces>/replays/*.btdbreplay`` (``--replays DIR``) not yet in the manifest with the same sha256, ``.meta.json``
  and replay extractor version, as ``kind battles_tv_replay`` records of the same schema. A replay of a match that
  was also traced (same map and player names, the same placements / upgrades / sells) is a duplicate of the trace
  record: the trace is kept (the verified one). ``--ingest-replay FILE ...`` extracts just these.
* ``--rooms NAMES`` (default ``dataset_tables.PRO_ROOMS_EXACT``, ``ZOMG``): every replay build (default,
  ``--ingest-replay``, ``--v6``) takes only the replay files whose ``.meta.json`` ``room_name`` is exactly one of the
  comma-separated names; it prints the files found and taken per room, and for each club room (``*_Club``) named
  that its records carry club rules (``CLUB_RULES.md``) and are not pool records. ``--dry-run``: list what a build
  would take, write nothing.
* ``--pro-rooms NAMES`` (default ``dataset_tables.PRO_ROOMS``, [zomg-only] ``ZOMG``): the pro tables take a match
  only when its arena room name is exactly one of the comma-separated names (a match without a room, "room unknown",
  is left out); ``--pro-rooms ""`` turns the filter off. ``--check`` prints the matches per room.
  ``--pro-only`` (with ``--tables-only``): rebuild ``pro_tables.json`` / ``pro_priors.json`` only.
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
from collections import Counter
from pathlib import Path

from bloonsim.replay import record as RR
from bloonsim.replay.parser import sidecar_path
from bloonsim.trace import dataset as DS
from bloonsim.trace import dataset_tables as DT

print = functools.partial(print, flush=True)  # noqa: A001 - progress lines while long validations run


def rebuild_tables(ds: Path, rank_max: int | None = None, pro_rooms: str | None = DT.PRO_ROOMS,
                   pro_only: bool = False) -> dict:
    """``tables.json`` / ``priors.json`` (every human player; not with ``pro_only``) and ``pro_tables.json`` /
    ``pro_priors.json`` (players ranked at most ``rank_max``, matches whose arena room name is one of ``pro_rooms``).
    Returns the unfiltered tables (the pro tables with ``pro_only``)."""
    recs = DS.load_matches(ds)
    out = {}
    builds = (("", None, None), ("pro_", rank_max, pro_rooms))
    for prefix, rmax, rooms in (builds[1:] if pro_only else builds):
        tables = DT.build_tables(recs, rank_max=rmax, pro_rooms=rooms)
        priors = DT.build_priors(recs, tables)
        DS._write_atomic(ds / f"{prefix}tables.json", json.dumps(tables, indent=1, sort_keys=True))
        DS._write_atomic(ds / f"{prefix}priors.json", json.dumps(priors, indent=1, sort_keys=True))
        out[prefix] = tables
    return out["pro_" if pro_only else ""]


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
    for sub in ("battles_tv", "private", "validation", "replays", "."):
        q = traces / sub / p.name
        if q.is_file():
            return q
    return None


def _is_replay(e: dict) -> bool:
    return e.get("source_kind") == RR.SOURCE_KIND


def stale_entries(ds: Path, traces: Path, att: Attributions | None = None) -> list[str]:
    man = DS.load_manifest(ds)
    att = att or Attributions()
    out = []
    for mid, e in sorted(man.get("matches", {}).items()):
        p = find_trace(e, traces)
        what = "replay file" if _is_replay(e) else "trace"
        if p is None:
            out.append(f"{mid}: source {what} missing ({e['source']})")
        elif p.stat().st_size != e["source_size"] or DS.sha256_file(p) != e["source_sha256"]:
            out.append(f"{mid}: source {what} changed")
        elif _is_replay(e):
            if e.get("extractor_version") != RR.REPLAY_EXTRACTOR_VERSION:
                out.append(f"{mid}: extracted with replay extractor v{e.get('extractor_version')} "
                           f"(current v{RR.REPLAY_EXTRACTOR_VERSION})")
            elif e.get("sidecar_sha256") != _sidecar_sha(p):
                out.append(f"{mid}: replay metadata (.meta.json) changed")
        elif e.get("extractor_version") != DS.EXTRACTOR_VERSION:
            out.append(f"{mid}: extracted with extractor v{e.get('extractor_version')} (current v{DS.EXTRACTOR_VERSION})")
        elif e.get("attribution_entry_sha256") != att.sha(p):
            out.append(f"{mid}: attribution (sidecar / session log) changed")
    return out


def _sidecar_sha(p: Path) -> str | None:
    sc = sidecar_path(p)
    return DS.sha256_file(sc) if sc.is_file() else None


def ingest_replays(ds: Path, paths: list[Path], force: bool) -> tuple[int, list[str]]:
    """Extract every replay file not already in the manifest with the same sha256, sidecar and replay extractor
    version. Returns (ingested, failures)."""
    man = DS.load_manifest(ds).get("matches", {})
    by_source = {Path(e["source"]).name: e for e in man.values() if _is_replay(e)}
    gd = None
    n, failed = 0, []
    for p in paths:
        p = p.resolve()
        e = by_source.get(p.name)
        if (not force and e is not None and e.get("extractor_version") == RR.REPLAY_EXTRACTOR_VERSION
                and e.get("source_size") == p.stat().st_size and e.get("source_sha256") == DS.sha256_file(p)
                and e.get("sidecar_sha256") == _sidecar_sha(p)):
            print(f"up to date: {p.name}")
            continue
        t0 = time.time()
        try:
            if gd is None:
                from bloonsim.data.gamedata import load_game_data

                gd = load_game_data()
            rec = RR.ingest(p, ds, gd)
        except Exception as ex:  # one bad file must not stop the batch: reported, exit 1 at the end
            failed.append(f"{p.name}: {type(ex).__name__}: {ex}")
            print(f"FAILED {p.name}: {type(ex).__name__}: {ex}")
            continue
        n += 1
        res = rec["result"]
        room = (rec.get("room") or {}).get("name") or "?"
        print(f"ingested replay {rec['match_id']}: {rec['map']} {rec['mode']}/{rec['ruleset']} room {room}, "
              f"players {[pl['name'] for pl in rec['players']]}, rounds {res['final_round']}, "
              f"{len(rec['actions'])} decisions, {len(rec['sends'])} sends, winner {res['winner']} ({res['ended']}) "
              f"({time.time() - t0:.1f} s)")
    return n, failed


def select_replays(replays: list[Path], rooms: tuple[str, ...]) -> list[Path]:
    """The replay files whose room (``RR.replay_room``) is exactly one of ``rooms`` (no substring match: ``ZOMG_Club``
    is not ``ZOMG``; a file without a room is left out). Prints the files found and taken per room, and one line per
    club room (a name ending in ``_Club``) in ``rooms``."""
    room = {p: RR.replay_room(p) for p in replays}
    taken = [p for p in replays if room[p] in rooms]
    took = Counter(room[p] for p in taken)
    for r, n in sorted(Counter(room.values()).items()):
        print(f"replays room {r or '(none)'}: {n} found, {took[r]} taken")
    for r in rooms:
        if r.endswith("_Club"):
            print(f"club room {r}: its records carry club rules (game_data/traces/replays/CLUB_RULES.md) and are not "
                  f"pool records")
    return taken


def dry_run(paths: list[Path], replays: list[Path]) -> int:
    """``--dry-run``: the traces and replay files a build would take (each still skipped when up to date); nothing
    is written."""
    for p in paths:
        print(f"would take trace {p.name}")
    for p in replays:
        print(f"would take replay {p.name} (room {RR.replay_room(p)})")
    print(f"dry run: {len(paths)} traces, {len(replays)} replay files; nothing written")
    return 0


def cmd_build(ds: Path, paths: list[Path], force: bool, rank_max: int | None = None,
              replays: list[Path] | None = None, pro_rooms: str | None = DT.PRO_ROOMS) -> int:
    ds.mkdir(parents=True, exist_ok=True)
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
    failed: list[str] = []
    if replays:
        _, failed = ingest_replays(ds, replays, force)
    tables = rebuild_tables(ds, rank_max, pro_rooms)
    print_duplicates(tables, "", DS.load_matches(ds))
    for g, tg in tables["groups"].items():
        print(f"tables {g}: {len(tg['matches'])} matches, {len(tg['rushes'])} rush events, "
              f"{len(tg['reaction']['samples'])} reaction samples, {len(tg['placements'])} placements, "
              f"{len(tg['sequences'])} sequences")
    pro = json.loads((ds / "pro_tables.json").read_text(encoding="utf-8"))
    print(f"pro tables (rooms {pro_rooms!r}): {sum(len(tg['matches']) for tg in pro['groups'].values())} matches in "
          f"{len(pro['groups'])} groups, {len(pro.get('room_excluded') or [])} left out by room")
    print(f"dataset: {ds}")
    return 1 if failed else 0


def print_duplicates(tables: dict, indent: str, recs: list) -> None:
    kinds = {r["match_id"]: r.get("kind") for r in recs}
    for dup, orig in (tables.get("duplicates") or {}).items():
        what = ("the replay file of the traced match" if kinds.get(dup) == RR.KIND
                else "a later recording of")
        print(f"{indent}duplicate: {dup} is {what} {orig} (kept in matches.jsonl, left out of the tables)")


def _load_or_build(ds: Path, name: str, recs: list, rank_max: int | None, pro_rooms: str | None = None) -> dict:
    f = ds / name
    t = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
    if (t is None or t.get("version") != DT.TABLES_VERSION or t.get("rank_max") != rank_max
            or t.get("pro_rooms") != pro_rooms):
        t = DT.build_tables(recs, rank_max=rank_max, pro_rooms=pro_rooms)
    return t


def cmd_check(ds: Path, traces: Path, rank_max: int | None = None, pro_rooms: str | None = DT.PRO_ROOMS) -> int:
    recs = DS.load_matches(ds)
    if not recs:
        print(f"empty dataset: {ds}")
        return 1
    tables = _load_or_build(ds, "tables.json", recs, None)
    cov = DT.coverage(recs, tables)
    kinds = dict(sorted(Counter(r.get("kind") for r in recs).items()))
    print(f"dataset {ds}: {cov['matches']} matches ({cov['assault_matches']} Assault), kinds {kinds}")
    dups = tables.get("duplicates") or {}
    print(f"  rooms (pro room names {pro_rooms!r}, exact; duplicates not counted):")
    rooms = DT.known_rooms(recs, dups)  # a trace without a room: its replay twin's
    for room, e in DT.room_counts([r for r in recs if r["match_id"] not in dups], pro_rooms or "", rooms).items():
        state = {True: "pro", False: "not pro", None: "room unknown (left out of the pro tables)"}[e["pro"]]
        print(f"    {room}: {e['matches']} matches, {state}, kinds {e['kinds']}")
    for m, e in cov["maps"].items():
        print(f"  map {m}: {e['matches']} matches, rounds up to {e['max_round']}, groups {e['groups']}, kinds {e['kinds']}")
    for g, e in cov["groups"].items():
        print(f"  group {g}: {e['matches']} matches, {e['sender_rounds']} sender-rounds, {e['rush_events']} rush events "
              f"{e['rush_families']}, rush rounds {e['rush_rounds']}, {e['reaction_samples']} reaction samples")
    print(f"  competitive maps with no match: {', '.join(cov['missing_maps']) or 'none'}")
    print(f"  ranked matches {cov['ranked_matches']}, unranked matches {cov['unranked_matches']}; ranked players "
          f"{cov['ranked_players']} ({cov['pro_players']} top-{DT.PRO_RANK_MAX}); attribution {cov['attribution']}")
    print_duplicates(tables, "  ", recs)
    for r in sorted(recs, key=lambda r: r["match_id"]):
        a = r.get("attribution") or {}
        pls = ", ".join(f"{pl.get('side')} {pl.get('name') or '?'} rank {pl.get('rank')}" for pl in r["players"])
        print(f"    {r['match_id']}: {r.get('kind')} {r.get('mode')}/{r.get('ruleset')} room "
              f"{DT.room_text(r) or '?'}; {a.get('status', 'none')} ({a.get('source') or 'no sidecar / log row'}); "
              f"{pls}")
    pro = _load_or_build(ds, "pro_tables.json", recs, rank_max, pro_rooms)
    print(f"  pro tables: {sum(len(tg['matches']) for tg in pro['groups'].values())} matches, "
          f"{len(pro.get('room_excluded') or [])} left out by room: {', '.join(pro.get('room_excluded') or [])}")
    for label, tb in (("every human player", tables),
                      (f"pro tables (rank <= {rank_max}, rooms {pro_rooms!r}; unknown rooms left out)", pro)):
        print(f"  {label}:" + ("" if tb["groups"] else " no match"))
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
        if rec is not None and rec.get("kind") == RR.KIND:
            if ids:
                print(f"{mid}: a replay record (no trace to re-derive; tools/replay/crosscheck.py checks a replay "
                      "against the trace record of the same match)")
            continue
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


#: [v6] where ``--v6`` writes its re-extracted replay records (inside the git-ignored positions_v6 tree, so the main
#: dataset other workstreams read is left as it is until the coordinator promotes the v6 records)
V6_SUBDIR = ("positions_v6", "dataset")


def _v6_one(path: str) -> tuple[str, dict | None, dict | None, str]:
    """[v6] One replay file -> (file name, record, inputs JSON, error)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.replay.parser import load_replay

    p = Path(path)
    try:
        rec, inputs_json = RR.extract(load_replay(p), p, load_game_data())
    except Exception as ex:  # noqa: BLE001 - one bad file must not stop the batch
        return p.name, None, None, f"{type(ex).__name__}: {ex}"
    return p.name, rec, inputs_json, ""


def cmd_v6(out: Path, replays: list[Path], workers: int, limit: int | None, sidecars_from: Path | None = None) -> int:
    """[v6] Re-extract the replay files with the current replay extractor (v6: seeds, bananas; v7: ``tick_recv``) into
    ``out`` (``matches.jsonl``, ``inputs/``, ``manifest.json``; written once at the end, not per record as ``store``
    does). No trace ingest and no tables: the positions builder overlays these records on the main dataset.
    ``sidecars_from`` (``--sidecars-from DIR``): also copy that dataset's ``withdrawals/<id>.json`` of the extracted
    records, so ``out`` can be played as a pool dataset."""
    import multiprocessing as mp

    paths = sorted(p.resolve() for p in replays)[:limit] if limit else sorted(p.resolve() for p in replays)
    out.mkdir(parents=True, exist_ok=True)
    (out / DS.INPUTS_DIR).mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    recs: dict[str, dict] = {}
    man: dict[str, dict] = {}
    failed: list[str] = []
    by_name = {p.name: p for p in paths}
    if workers > 1:
        ctx = mp.get_context("spawn")
        with ctx.Pool(workers) as pool:
            results = pool.imap_unordered(_v6_one, [str(p) for p in paths])
            done = list(results)
    else:
        done = [_v6_one(str(p)) for p in paths]
    for name, rec, inputs_json, err in sorted(done, key=lambda x: x[0]):
        if rec is None:
            failed.append(f"{name}: {err}")
            print(f"FAILED {name}: {err}")
            continue
        mid = rec["match_id"]
        recs[mid] = rec
        DS._write_atomic(out / DS.INPUTS_DIR / f"{mid}.json", json.dumps(inputs_json, separators=(",", ":")))
        p = by_name[name]
        man[mid] = {"source": str(p), "source_sha256": DS.sha256_file(p), "source_size": p.stat().st_size,
                    "source_kind": RR.SOURCE_KIND, "extractor_version": RR.REPLAY_EXTRACTOR_VERSION,
                    "record_sha256": DS.sha256_json(rec), "inputs_sha256": rec["fingerprint"]["inputs_sha256"],
                    "kind": rec["kind"], "map": rec["map"], "mode": rec["mode"], "ruleset": rec["ruleset"],
                    "final_round": rec["result"]["final_round"], "sidecar_sha256": _sidecar_sha(p)}
    DS._write_atomic(out / DS.MATCHES, "".join(DS.canonical_json(recs[k]) + "\n" for k in sorted(recs)))
    DS._write_atomic(out / DS.MANIFEST, json.dumps({"schema": DS.SCHEMA + "-manifest",
                                                    "schema_version": DS.SCHEMA_VERSION,
                                                    "replay_extractor_version": RR.REPLAY_EXTRACTOR_VERSION,
                                                    "matches": man}, indent=1, sort_keys=True))
    if sidecars_from is not None:  # the bank-withdrawal sidecars of another dataset (trace.withdrawals), copied as is
        from bloonsim.trace import withdrawals as W

        src = Path(sidecars_from) / W.DIR
        n_sc = 0
        for f in sorted(src.glob("*.json")) if src.is_dir() else ():
            if f.stem in recs:
                (out / W.DIR).mkdir(parents=True, exist_ok=True)
                DS._write_atomic(out / W.DIR / f.name, f.read_text(encoding="utf-8"))
                n_sc += 1
        print(f"copied {n_sc} withdrawal sidecars from {src}")
    wall = time.time() - t0
    print(f"v6: {len(recs)} replay records -> {out} ({len(failed)} failed) in {wall:.1f} s "
          f"({wall / max(1, len(paths)):.2f} s per file, {workers} workers)")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/build_dataset.py", description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--traces", type=Path, default=None)
    ap.add_argument("--ingest", nargs="+", type=Path, metavar="TRACE")
    ap.add_argument("--ingest-replay", nargs="+", type=Path, metavar="REPLAY",
                    help="Battles TV replay files (<id>.btdbreplay + .meta.json) to extract (bloonsim.replay.record)")
    ap.add_argument("--replays", type=Path, default=None,
                    help="replay directory of the default build (default: <traces>/replays)")
    ap.add_argument("--rooms", default=DT.PRO_ROOMS,
                    help="replay files: only those whose room name is exactly one of these comma-separated names "
                         "(default: dataset_tables.PRO_ROOMS_EXACT, %(default)s)")
    ap.add_argument("--dry-run", action="store_true",
                    help="list the traces and replay files a build would take, write nothing")
    ap.add_argument("--pro-rooms", default=DT.PRO_ROOMS,
                    help="pro tables: only matches whose arena room name is exactly one of these comma-separated "
                         "names; a match without a room is left out (room unknown). Default: "
                         "dataset_tables.PRO_ROOMS (%(default)s)")
    ap.add_argument("--pro-only", action="store_true",
                    help="with --tables-only: rebuild pro_tables.json / pro_priors.json only")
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
    ap.add_argument("--v6", action="store_true",
                    help="re-extract every replay file with the v6 replay extractor into "
                         "<dataset>/positions_v6/dataset (or --out); no traces, no tables")
    ap.add_argument("--workers", type=int, default=1, help="--v6: extraction processes")
    ap.add_argument("--limit", type=int, default=None, help="--v6: only the first N replay files (timing)")
    ap.add_argument("--sidecars-from", type=Path, default=None,
                    help="--v6: copy this dataset's withdrawals/<id>.json sidecars of the extracted records into --out")
    a = ap.parse_args(argv)
    a.pro_rooms = a.pro_rooms if str(a.pro_rooms or "").strip() else None  # "" = no room filter
    traces = (a.traces or DS.default_traces_root()).resolve()
    rooms = DT.room_set(a.rooms)
    if a.v6:
        out = (a.out or (traces.parent / "datasets" / "real_matches").joinpath(*V6_SUBDIR)).resolve()
        replays = select_replays(RR.replay_files(a.replays or traces / "replays"), rooms)
        if a.dry_run:
            return dry_run([], replays)
        return cmd_v6(out, replays, max(1, a.workers), a.limit, a.sidecars_from)
    ds = (a.out or (traces.parent / "datasets" / "real_matches")).resolve()
    if a.check:
        return cmd_check(ds, traces, a.rank_max, a.pro_rooms)
    if a.validate is not None:
        return cmd_validate(ds, traces, list(a.validate), a.max_ticks, not a.no_sim, not a.no_rederive)
    if a.tables_only:
        t = rebuild_tables(ds, a.rank_max, a.pro_rooms, pro_only=a.pro_only)
        print(f"{'pro tables' if a.pro_only else 'tables'} rebuilt: {ds}"
              + (f" (rooms {t.get('pro_rooms')!r}: {sum(len(tg['matches']) for tg in t['groups'].values())} matches "
                 f"in {len(t['groups'])} groups, {len(t.get('room_excluded') or [])} left out by room)"
                 if a.pro_only else ""))
        return 0
    if a.ingest or a.ingest_replay:
        paths, replays = list(a.ingest or []), list(a.ingest_replay or [])
    else:
        paths, replays = DS.human_traces(traces), RR.replay_files(a.replays or traces / "replays")
    replays = select_replays(replays, rooms)
    if a.dry_run:
        return dry_run(paths, replays)
    if not paths and not replays:
        print(f"no traces under {traces}/battles_tv or {traces}/private and no replay files")
        return 1
    missing = [p for p in paths + replays if not p.is_file()]
    if missing:
        print("missing: " + ", ".join(map(str, missing)))
        return 2
    return cmd_build(ds, paths, a.force, a.rank_max, replays, a.pro_rooms)


if __name__ == "__main__":
    sys.exit(main())
