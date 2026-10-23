"""The opponent-type prior: rows, fit, evaluate, tables, export (branch ``train-optype-data``; G4_STAGES45_PLAN §3.4 /
§5.2, ``docs/training/OPTYPE.md``, ``bloonsim/train/optype.py``).

    python tools/train_optype.py rows --streams A.streams.pkl[,B...] [--human DIR] --out rows.npz [--workers W]
                                      [--every-s 4.0] [--max-round R] [--limit N]
        replays every stream (the bot side's belief from tick 0), one row every --every-s seconds from round 2;
        labels from the stream tags' pool members (bloonsim/eval/exploiters.json for genomes); --human adds the
        ReplayLog recordings of DIR with the unknown label. Prints the rows / matches per type.
    python tools/train_optype.py fit --rows rows.npz[,...] --out optype_t1.npz [--split train|holdout|all]
                                     [--seed 1] [--threads 1] [--epochs 300] [--lr 3e-3] [--hidden 32]
                                     [--class-weights balanced|none]
        fits the classifier (hook optype, kind classify; the per-type tables of the same rows in its spec);
        deterministic bytes with --threads 1.
    python tools/train_optype.py eval --rows HOLDOUT.npz[,...] --npz optype_t1.npz [--split holdout] [--alpha 0.3]
                                      [--human-labels docs/training/optype_human_labels.json] [--json OUT] [--md OUT]
        per round bucket: accuracy, macro-F1, log loss vs the base rates, ECE, farmer-vs-rusher (raw and smoothed),
        the confusion at r13, the top type at r13 per match.
    python tools/train_optype.py tables --rows rows.npz[,...] --out stage5_tables.json
        the per-type tables (P(rush within 1/3/6 payouts), cost over income, banked payouts, families, by_type).
    python tools/train_optype.py export --npz optype_t1.npz --name t1_data [--base default] [--out-dir DIR]
        writes the behaviour (optype.enabled true); needs train-optype-hooks (behaviour.HOOKS with optype).

``tables`` takes rows (the rush events ride in them) rather than streams: one replay serves both.
Offline work on data the coordinator produced (AGENT_RULES §1: no evaluation run here).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _paths(text: str) -> list[str]:
    return [p.strip() for p in str(text).split(",") if p.strip()]


def _load(a: argparse.Namespace):
    from bloonsim.train import optype as to

    ds = to.load_rows_many(_paths(a.rows))
    return to.select_split(ds, getattr(a, "split", "all"), a.holdout_frac)


def _counts(ds) -> str:
    return f"rows {ds.counts()}; matches {ds.match_counts()}"


def cmd_rows(a: argparse.Namespace) -> int:
    from bloonsim.decision.positions import read_streams
    from bloonsim.eval.harness import load_exploiter_entries
    from bloonsim.train import optype as to

    t0 = time.perf_counter()
    parts = []
    pool = load_exploiter_entries()
    for p in _paths(a.streams or ""):
        streams = read_streams(p)
        if a.limit:
            streams = streams[: int(a.limit)]
        ds = to.rows(streams, every_s=a.every_s, workers=a.workers, max_round=a.max_round, pool=pool)
        print(f"{p}: {len(streams)} streams, {ds.n} rows ({time.perf_counter() - t0:.1f} s)")
        parts.append(ds)
    if a.shards:
        raise SystemExit("--shards: self-play shards carry features, not action streams; not readable yet "
                         "(docs/training/OPTYPE.md)")
    if a.human:
        ds = to.human_rows(a.human, every_s=a.every_s, workers=a.workers, max_round=a.max_round)
        print(f"{a.human}: {len(ds.matches)} human views, {ds.n} rows")
        parts.append(ds)
    if not parts:
        raise SystemExit("rows: give --streams and/or --human")
    ds = to.concat(parts)
    out = to.save_rows(a.out, ds)
    print(f"rows: {_counts(ds)}; data {ds.digest()} in {time.perf_counter() - t0:.1f} s -> {out}")
    return 0


def cmd_fit(a: argparse.Namespace) -> int:
    from bloonsim.train import optype as to

    t0 = time.perf_counter()
    ds = _load(a)
    res = to.fit(ds, seed=a.seed, threads=a.threads, epochs=a.epochs, lr=a.lr, hidden=a.hidden,
                 class_weights=a.class_weights)
    out = to.save_fit(a.out, res)
    print(f"fit: {res.rows} rows ({_counts(ds)}), data {res.digest}, loss {res.losses[0]:.4f} -> "
          f"{res.losses[-1]:.4f} in {time.perf_counter() - t0:.1f} s -> {out}")
    return 0


def cmd_eval(a: argparse.Namespace) -> int:
    from bloonsim.decision.optype import load_optype_fn
    from bloonsim.train import optype as to

    ds = _load(a)
    fn = load_optype_fn(a.npz)
    if fn is None:
        raise SystemExit(f"{a.npz}: no optype weights")
    labels = None
    if a.human_labels and Path(a.human_labels).exists():
        labels = dict(json.loads(Path(a.human_labels).read_text(encoding="utf-8")).get("labels") or {})
    rep = to.evaluate(ds, fn, alpha=a.alpha, human_labels=labels)
    text = to.format_report(rep)
    print(text)
    if a.json:
        Path(a.json).write_text(to.report_json(rep) + "\n", encoding="utf-8")
        print(f"report -> {a.json}")
    if a.md:
        cmd = "python3 -I tools/venv_run.py . tools/train_optype.py " + " ".join(sys.argv[1:])
        Path(a.md).write_text(f"# Opponent-type classifier\n\nCommand: `{cmd}`; weights `{a.npz}` "
                              f"(model {fn.model_hash}).\n\n```\n{text}\n```\n", encoding="utf-8")
        print(f"markdown -> {a.md}")
    return 0


def cmd_tables(a: argparse.Namespace) -> int:
    from bloonsim.train import optype as to

    ds = _load(a)
    tab = to.fit_tables(ds)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tab, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"tables: {sorted(tab['types'])}; by_type {json.dumps(tab['by_type'], sort_keys=True)} -> {out}")
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    from bloonsim.train import optype as to

    path = to.export(a.npz, a.name, base=a.base, out_dir=a.out_dir, overwrite=a.overwrite)
    print(f"behaviour -> {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rows")
    r.add_argument("--streams", default=None, help="stream pickles (comma-separated)")
    r.add_argument("--shards", default=None, help="self-play shards (not readable yet)")
    r.add_argument("--human", default=None, help="a directory of ReplayLog JSON recordings")
    r.add_argument("--out", required=True)
    r.add_argument("--workers", type=int, default=0)
    r.add_argument("--every-s", type=float, default=4.0)
    r.add_argument("--max-round", type=int, default=None)
    r.add_argument("--limit", type=int, default=0, help="the first N streams of each file (0 = all)")

    def rows_arg(p: argparse.ArgumentParser, split: str) -> None:
        p.add_argument("--rows", required=True, help="rows files (comma-separated)")
        p.add_argument("--split", default=split, choices=("train", "holdout", "all"))
        p.add_argument("--holdout-frac", type=float, default=0.5)

    f = sub.add_parser("fit")
    rows_arg(f, "train")
    f.add_argument("--out", required=True)
    f.add_argument("--seed", type=int, default=1)
    f.add_argument("--threads", type=int, default=1)
    f.add_argument("--epochs", type=int, default=300)
    f.add_argument("--lr", type=float, default=3e-3)
    f.add_argument("--hidden", type=int, default=32)
    f.add_argument("--class-weights", default="balanced", choices=("balanced", "none"))
    e = sub.add_parser("eval")
    rows_arg(e, "holdout")
    e.add_argument("--npz", required=True)
    e.add_argument("--alpha", type=float, default=0.3)
    e.add_argument("--human-labels", default=str(ROOT / "docs" / "training" / "optype_human_labels.json"))
    e.add_argument("--json", default=None)
    e.add_argument("--md", default=None)
    t = sub.add_parser("tables")
    rows_arg(t, "all")
    t.add_argument("--out", required=True)
    x = sub.add_parser("export")
    x.add_argument("--npz", required=True)
    x.add_argument("--name", required=True)
    x.add_argument("--base", default="default")
    x.add_argument("--out-dir", default=None)
    x.add_argument("--overwrite", action="store_true")
    a = ap.parse_args(argv)
    return {"rows": cmd_rows, "fit": cmd_fit, "eval": cmd_eval, "tables": cmd_tables, "export": cmd_export}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
