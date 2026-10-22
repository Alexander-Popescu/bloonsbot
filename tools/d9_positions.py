"""D9 human positions: build the test set from the recorded human traces, label it with the batch forker, write the
agreement report (``bloonsim.trace.humanpos``; ROADMAP D9, ALPHAGO §3 stage 6; DESIGN "Human positions (D9)").

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py run
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py run --traces tv_mine_arena path/to/new.btrace
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/d9_positions.py report

* ``run``: for every trace (default: the four human traces of the recorder registry, ``humanpos.DEFAULT_TRACES``,
  under the traces root ``--root``, default ``game_data/traces`` of the first checkout above that has one; a registry
  key or a path; a missing trace is skipped and noted) the D5 extraction, the rush and leak events, one replay with
  the re-sync rule, and the labels (``run_forks`` on ``--workers`` fork workers, 0 = in-process); writes the positions
  (``--positions``, default the fixture ``tests/decision/fixtures/d9_human_positions.jsonl``), the fork records
  (``--forks``, default ``tests/decision/fixtures/d9_human_forks.jsonl.gz``) and the report (``--report-json`` /
  ``--report-md``, default ``docs/decision/results/d9_agreement.{json,md}``). ``--no-label`` stops after the
  positions. Minutes, not an evaluation: one Python replay per trace (about 40-60 s each) and a few forks per
  position.
* ``report``: the report again from the stored positions and fork records (no trace needed).
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from pathlib import Path

from bloonsim.trace import humanpos as H

print = functools.partial(print, flush=True)  # noqa: A001 - progress lines while the replays run


def _resolve(items: list[str], root: Path) -> list[tuple[str, Path, str]]:
    out = []
    for it in items:
        if it in H.DEFAULT_TRACES:
            rel = H.DEFAULT_TRACES[it]
            out.append((it, root / rel, rel))
        else:
            p = Path(it).expanduser().resolve()
            try:
                rel = str(p.relative_to(root.resolve()))
            except ValueError:
                rel = p.name
            out.append((p.stem, p, rel))
    return out


def _write_forks(path: Path, recs: list[dict], specs: list) -> None:
    from bloonsim.decision.declog import JsonlWriter, git_ref
    from bloonsim.match.forks import spec_dict

    path.parent.mkdir(parents=True, exist_ok=True)
    with JsonlWriter(path) as w:
        w.write({"type": "header", "schema": "bloonsim-d9-forks", "code_commit": git_ref("HEAD", short=True),
                 "specs": [spec_dict(s) for s in specs], "records": len(recs)})
        for r in recs:
            w.write(r)


def _read_forks(path: Path) -> list[dict]:
    from bloonsim.decision.declog import read_log

    return [r for r in read_log(path) if r.get("type") == "fork"]


def _report(lines: list[dict], forks: list[dict], header: dict, errors: list, a: argparse.Namespace) -> dict:
    from bloonsim.decision.declog import git_ref

    rep = H.agreement_report(lines, forks, header={**{k: header.get(k) for k in ("schema", "builder_version",
                                                                                  "params", "traces")},
                                                   "code_commit": git_ref("HEAD", short=True),
                                                   "positions_commit": header.get("code_commit")},
                             errors=errors)
    Path(a.report_json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report_json).write_text(json.dumps(rep, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    Path(a.report_md).write_text(H.report_markdown(rep), encoding="utf-8")
    for f, s in rep["agreement"].items():
        print(f"{f}: agree {s['agree']} disagree {s['disagree']} unjudged {s['unjudged']} rate "
              f"{'-' if s['rate'] is None else f'{100 * s['rate']:.0f} %'} causes {s['causes']}")
    print(f"wrote {a.report_json} and {a.report_md}")
    return rep


def cmd_run(a: argparse.Namespace) -> int:
    from bloonsim.trace.dataset import default_traces_root

    root = Path(a.root).expanduser() if a.root else default_traces_root()
    todo = _resolve(a.traces or list(H.DEFAULT_TRACES), root)
    specs = H.default_specs()
    builds, lines, forks, errors, skipped = [], [], [], [], []
    for key, path, rel in todo:
        if not path.is_file():
            print(f"{key}: missing ({path}); skipped")
            skipped.append({"key": key, "trace": rel, "reason": "missing"})
            continue
        t0 = time.perf_counter()
        b = H.build_trace(path, key, rel=rel)
        t1 = time.perf_counter()
        rep = sum(1 for x in b.lines if x["human"]["reproducible"])
        print(f"{key}: {len(b.lines)} positions ({b.replay['rushes']} rushes, {b.replay['leaks']} leaks), "
              f"{rep} reproducible, first divergence {b.replay.get('divergence') and b.replay['divergence'].get('frame')}"
              f", {len(b.states)} forkable; build {t1 - t0:.1f} s")
        if not a.no_label:
            recs, errs = H.label_positions(b, specs, workers=a.workers)
            print(f"{key}: {len(recs)} fork records, {len(errs)} labeller errors; label {time.perf_counter() - t1:.1f} s")
            forks += recs
            errors += errs
        builds.append(b)
        lines += b.lines
        b.states.clear()  # the fork bases are large; the lines and records are all the report needs
    header = H.file_header(builds, params={"skipped": skipped})
    pp = H.write_positions(a.positions, header, lines)
    print(f"wrote {len(lines)} positions to {pp}")
    if a.no_label:
        return 0
    _write_forks(Path(a.forks), forks, specs)
    print(f"wrote {len(forks)} fork records to {a.forks}")
    _report(lines, forks, header, errors, a)
    return 0


def cmd_report(a: argparse.Namespace) -> int:
    header, lines = H.read_positions(a.positions)
    forks = _read_forks(Path(a.forks)) if Path(a.forks).exists() else []
    _report(lines, forks, header, [], a)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "report"):
        p = sub.add_parser(name)
        p.add_argument("--positions", default=H.FIXTURE)
        p.add_argument("--forks", default=H.FORKS_FIXTURE)
        p.add_argument("--report-json", default=H.REPORT_JSON)
        p.add_argument("--report-md", default=H.REPORT_MD)
        if name == "run":
            p.add_argument("--traces", nargs="*", help="registry keys or trace paths (default: the four human traces)")
            p.add_argument("--root", default=None, help="traces root (default game_data/traces)")
            p.add_argument("--workers", type=int, default=0)
            p.add_argument("--no-label", action="store_true")
    a = ap.parse_args(argv)
    return cmd_run(a) if a.cmd == "run" else cmd_report(a)


if __name__ == "__main__":
    sys.exit(main())
