"""The scanner (``docs/PLAN_2026-11-12_LEAGUE.md`` §5.0 item 1): every decision of a version's finished league games
that breaks a named check (``bloonsim/league/scan.py``), with the lives it cost.

    python tools/scan.py --version <id> [--fixture <match>/<slot>] [--out DIR] [--league DIR] [--compare <id2>]
    python tools/scan.py --version <id> --fixture <match>/<slot> --around TICK [--window N]
                         [--lines [--top N] [--full-keys K ...]]
    python tools/scan.py --logs <ladder>/<version>/<loadout>/r<K> [--max-round K] [--version <id>]

Reads ``<league>/logs/<version>/`` (the decision logs the league keeps) and ``<league>/games/<version>/<tier>.jsonl``;
writes ``games.jsonl`` (one line per hit) and ``SCAN.md`` (ranked table over the games, one table per game) to
``<league>/scan/<version>/`` (``--out``); prints the ranked table. ``--compare``: the two versions' class totals side
by side on the logged games both have (also written to ``compare_<id2>.md`` there). ``--league`` defaults to the main
checkout's ``game_data/league`` (``league.paths.league_dir``), also from a worktree. ``--around``: for reading a hit
by hand, the game's decisions and its submitted actions (with their engine result) near a tick; writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    from bloonsim.league import paths
    from bloonsim.league import scan

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--version", default=None, help="the version id (with --logs: a label, default the folder's)")
    ap.add_argument("--logs", default=None, help="read the decision logs of this folder instead of <league>/logs/"
                                                 "<version>/ (a ladder folder ladder/<version>/<loadout>/r<K>/)")
    ap.add_argument("--max-round", type=int, default=None, help="only decisions up to the end of round K")
    ap.add_argument("--fixture", default=None, help="one game, <match>/<slot> (e.g. DUEKGRF/0)")
    ap.add_argument("--out", default=None, help="output folder (default <league>/scan/<version>)")
    ap.add_argument("--league", default=None, help="league folder (default the main checkout's game_data/league)")
    ap.add_argument("--compare", default=None, help="a second version: class totals side by side on shared games")
    ap.add_argument("--around", type=int, default=None, help="with --fixture: print the decisions and the game row's "
                                                                  "actions near this tick, write nothing")
    ap.add_argument("--window", type=int, default=150, help="--around: ticks either side (default 150)")
    ap.add_argument("--lines", action="store_true", help="--around: after each decision, the line table it was made "
                                                         "on (header, values, full rows of wait and the chosen line)")
    ap.add_argument("--top", type=int, default=12, help="--lines: at most N value rows (wait and chosen always shown; "
                                                        "default 12)")
    ap.add_argument("--full-keys", nargs="+", default=(), help="--lines: also print these line keys' full rows")
    a = ap.parse_args(argv)
    league = Path(a.league) if a.league else paths.league_dir()
    logs = Path(a.logs) if a.logs else None
    if a.version is None:
        if logs is None:
            ap.error("--version is needed without --logs")
        # ladder/<version>/<loadout>/r<K>: the version is two levels up
        a.version = logs.resolve().parents[1].name if len(logs.resolve().parents) > 1 else logs.name
    if a.around is not None:
        if not a.fixture:
            ap.error("--around needs --fixture")
        ps = scan.log_paths(league, a.version, a.fixture, logs)
        if not ps:
            print(f"no log for {a.fixture}")
            return 1
        g = scan.load_game(ps[0], a.version, {}, league, a.max_round)
        print(f"{g.label}: {g.outcome}")
        print("\n".join(scan.around(g, a.around, a.window, lines=a.lines, top=a.top, full_keys=a.full_keys)))
        return 0
    out = Path(a.out) if a.out else (league / "scan" / a.version if logs is None else logs / "scan")
    if a.compare:
        if logs is not None:
            ap.error("--compare reads <league>/logs only (not --logs)")
        lines, common = scan.compare(league, a.version, a.compare)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"compare_{a.compare}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n".join(lines))
        return 0 if common else 1
    games, hits = scan.scan_version(league, a.version, a.fixture, logs_dir=logs, max_round=a.max_round)
    if not games:
        print(f"no logged games for {a.version}" + (f" fixture {a.fixture}" if a.fixture else "")
              + f" under {logs if logs is not None else league / 'logs' / a.version}")
        return 1
    tot = scan.write_out(out, a.version, games, hits)
    if logs is not None:  # [D2] a ladder folder: the bot against the pro in its chair, from his record
        seat = seat_lines(games, a.max_round)
        with open(out / "SCAN.md", "a", encoding="utf-8") as fh:
            fh.write("\n".join(seat) + "\n")
        print("\n".join(seat))
    died = sum(1 for g in games if g.died)
    print(f"{a.version}: {len(games)} games ({died} dead, {sum(1 for g in games if g.row is None)} without a game "
          f"row, {sum(1 for g in games if g.log_cut)} logs cut short), {len(hits)} hits")
    print("\n".join(scan.ranked_table(tot)))
    print(f"passing_row_not_bought refusals: {scan.why_breakdown(hits)}")
    part = [c.name for c in scan.CHECKS if c.partial]
    print(f"partial: {', '.join(part)}; left out: {', '.join(scan.LEFT_OUT)}")
    print(f"written: {out / 'games.jsonl'}, {out / 'SCAN.md'}")
    return 0


def seat_lines(games, max_round=None) -> list[str]:
    """[D2] Per survival game and round start r >= 2 (up to ``max_round`` + 1): the bot's first decision record of
    round r against P, the pro in the bot's chair (the record's other slot), at the record's start of round r
    (``tools/ladder_lib/precord.py``: lives, cash moved to the tick, income from the record)."""
    if str(ROOT / "tools") not in sys.path:
        sys.path.append(str(ROOT / "tools"))
    from bloonsim.data.gamedata import load_game_data
    from ladder_lib import precord as PR

    lines = ["", "## Seat comparison: the bot against P (his record) at each round start", "",
             "| game | round | lives B / P | cash B / P | income B / P | tick B / P | P notes |", "|---|---|---|---|---|---|---|"]
    cache: dict = {}
    for g in sorted(games, key=lambda g: g.label):
        if "~" in g.fixture or "/" not in g.fixture:
            continue
        mid, s = g.fixture.split("/")
        if mid not in cache:
            rec, why = PR.load_record(mid)
            cache[mid] = why if rec is None else PR.RecordP(rec, load_game_data(
                None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default")))
        rp = cache[mid]
        if not isinstance(rp, PR.RecordP):
            lines.append(f"| {g.label} | - | record not used: {rp} | | | | |")
            continue
        first: dict = {}
        for r in g.recs:
            first.setdefault(int(r.get("round") or 0), r)
        for rnd in sorted(first):
            if rnd < 2 or (max_round is not None and rnd > int(max_round) + 1):
                continue
            b, p = first[rnd], rp.row(1 - int(s), rnd - 1, 0.98)
            lines.append(f"| {g.label} | {rnd} | {(b.get('lives') or [None])[0]} / {p.get('lives')} | {b.get('cash')} / "
                         f"{p.get('cash')} | {b.get('income')} / {p.get('income')} | {b.get('tick')} / {p.get('T')} | "
                         f"{'; '.join(p.get('notes') or []) or p.get('why') or '-'} |")
    return lines


if __name__ == "__main__":
    sys.exit(main())
