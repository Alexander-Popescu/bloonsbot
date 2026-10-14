"""Turn captured replay dumps into a dataset: openings per map, eco timing, rush timings and outcomes.

Reads ``replayDumps/*.btdbreplay`` (+ ``.meta.json``), writes ``replayDumps/dataset/`` as parquet when a parquet
engine is installed (pyarrow / fastparquet), else JSON (records orient, one file per table):

  matches   one row per replay: map, winner, end reason, duration, rounds, loadouts, action counts
  openings  first N actions per (match, player): tick, round, action type, tower, x, y, path, bloonset, power
  eco       per (match, player, round): income / cash at the first net tick of the round, sends, towers, farms
  rushes    send bursts (>= --rush-min sends within --rush-window s, or any MOAB-class send) with outcome:
            opponent lives lost in the next --outcome-window s, whether the opponent died then, match winner

Usage:
  python3 -I tools/venv_run.py <repo> tools/replay/build_dataset.py [--dumps DIR] [--out DIR] [--opening-n 15]
"""

from __future__ import annotations

import argparse
import bisect
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))

from bloonsim.match import actions as A  # noqa: E402
from bloonsim.replay import format as F  # noqa: E402
from bloonsim.replay.mapping import action_summary  # noqa: E402
from bloonsim.replay.parser import ParsedReplay, iter_dumps, load_replay  # noqa: E402

MOAB_SETS = ("MOAB", "BFB", "ZOMG")
FARM_TOWERS = ("BananaFarm", "MonkeyFarmer", "RoboFarmer")


def _main_checkout_root() -> Path:
    for p in HERE.parents:
        if (p / ".git").is_dir():
            return p
    return HERE.parents[2]


DEFAULT_DUMPS = _main_checkout_root() / "replayDumps"


class RoundLookup:
    """Round of a player at a recording time, from that player's GT net ticks (``round`` field)."""

    def __init__(self, rep: ParsedReplay, client: int) -> None:
        pts = [(m.time, m.net_tick.round) for m in rep.net_ticks(client)
               if m.net_tick is not None and m.net_tick.round is not None]
        self.times = [t for t, _ in pts]
        self.rounds = [r for _, r in pts]

    def at(self, time: float) -> int | None:
        i = bisect.bisect_right(self.times, time) - 1
        if i >= 0:
            return self.rounds[i]
        return self.rounds[0] if self.rounds else None


def match_row(name: str, rep: ParsedReplay) -> dict[str, Any]:
    m = rep.metadata
    per = rep.per_player()
    row: dict[str, Any] = {"match": name, "match_id": m.match_id, "sha256": m.sha256, "map": m.map,
                           "winner": m.winner, "end_reason": m.end_reason, "duration_s": round(m.duration, 2),
                           "rounds_reached": m.rounds_reached, "messages": m.message_count}
    for p in m.players:
        row[f"p{p.client}_name"] = p.name
        row[f"p{p.client}_towers"] = p.towers
        row[f"p{p.client}_powers"] = p.powers
        row[f"p{p.client}_final_lives"] = p.final_lives
        row[f"p{p.client}_actions"] = len(per.get(p.client, []))
    return row


def opening_rows(name: str, rep: ParsedReplay, n: int) -> list[dict[str, Any]]:
    rows = []
    for player, acts in rep.per_player().items():
        rl = RoundLookup(rep, player)
        for rank, a in enumerate(acts[:n]):
            r = action_summary(a)
            r.update({"match": name, "map": rep.metadata.map, "rank": rank, "round": rl.at(a.time),
                      "won": rep.metadata.winner == player if rep.metadata.winner is not None else None})
            rows.append(r)
    return rows


def eco_rows(name: str, rep: ParsedReplay) -> list[dict[str, Any]]:
    rows = []
    for player in (0, 1):
        rl = RoundLookup(rep, player)
        first_gt: dict[int, Any] = {}
        for msg in rep.net_ticks(player):
            nt = msg.net_tick
            if nt is not None and nt.round is not None and nt.round not in first_gt:
                first_gt[nt.round] = (msg.tick, nt)
        sends: Counter = Counter()
        towers: Counter = Counter()
        farms: Counter = Counter()
        for a in rep.per_player().get(player, []):
            rnd = rl.at(a.time)
            if isinstance(a.action, A.SendBloons):
                sends[rnd] += 1
            elif isinstance(a.action, A.PlaceTower):
                towers[rnd] += 1
                if a.action.tower in FARM_TOWERS:
                    farms[rnd] += 1
        farms_cum = 0
        for rnd in sorted(set(first_gt) | set(sends) | set(towers), key=lambda x: (x is None, x)):
            farms_cum += farms.get(rnd, 0)
            tick, nt = first_gt.get(rnd, (None, None))
            rows.append({"match": name, "map": rep.metadata.map, "player": player, "round": rnd,
                         "tick": tick, "income": None if nt is None else nt.income,
                         "cash": None if nt is None else nt.cash, "sends": sends.get(rnd, 0),
                         "towers_placed": towers.get(rnd, 0), "farms_total": farms_cum,
                         "won": rep.metadata.winner == player if rep.metadata.winner is not None else None})
    return rows


def rush_rows(name: str, rep: ParsedReplay, min_sends: int, window: float, outcome_window: float
              ) -> list[dict[str, Any]]:
    rows = []
    lives = {c: [(m.time, int(m.event.fields["lives"])) for m in rep.events(F.EventType.OpponentSyncRetrieved,
                                                                              client=c) if m.event and m.event.ok]
             for c in (0, 1)}
    deaths = {c: [m.time for m in rep.messages if m.client == c and m.event_type in F.GAME_END_EVENTS]
              for c in (0, 1)}
    for player, acts in rep.per_player().items():
        opp = 1 - player
        rl = RoundLookup(rep, player)
        sends = [a for a in acts if isinstance(a.action, A.SendBloons)]
        i = 0
        while i < len(sends):
            j = i
            while j + 1 < len(sends) and sends[j + 1].time - sends[j].time <= window:
                j += 1
            burst = sends[i:j + 1]
            moab = any(s.action.bloonset.startswith(MOAB_SETS) for s in burst)
            if len(burst) >= min_sends or moab:
                t0, t1 = burst[0].time, burst[-1].time
                before = [lv for t, lv in lives[opp] if t <= t0]
                after = [lv for t, lv in lives[opp] if t0 < t <= t1 + outcome_window]
                lost = (before[-1] if before else (after[0] if after else None))
                lives_lost = None if lost is None or not after else max(0, lost - min(after))
                rows.append({
                    "match": name, "map": rep.metadata.map, "player": player, "start_tick": burst[0].tick,
                    "end_tick": burst[-1].tick, "round": rl.at(t0), "n_sends": len(burst),
                    "composition": dict(Counter(s.action.bloonset + ("+camo" if s.action.camo else "")
                                                + ("+regrow" if s.action.regrow else "") for s in burst)),
                    "moab_class": moab, "opp_lives_before": before[-1] if before else None,
                    "opp_lives_lost": lives_lost,
                    "opp_died_within_window": any(t0 <= t <= t1 + outcome_window for t in deaths[opp]),
                    "won_match": rep.metadata.winner == player if rep.metadata.winner is not None else None})
            i = j + 1
    return rows


def write_table(rows: list[dict[str, Any]], out: Path, name: str, fmt: str) -> Path:
    if fmt == "parquet":
        import pandas as pd

        path = out / f"{name}.parquet"
        df = pd.DataFrame(rows)
        for col in df.columns:  # nested values -> JSON text (parquet engines differ on nested types)
            if df[col].map(lambda v: isinstance(v, (list, dict))).any():
                df[col] = df[col].map(lambda v: json.dumps(v) if isinstance(v, (list, dict)) else v)
        df.to_parquet(path, index=False)
        return path
    path = out / f"{name}.json"
    path.write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")
    return path


def parquet_available() -> bool:
    for mod in ("pyarrow", "fastparquet"):
        try:
            __import__(mod)
            __import__("pandas")
            return True
        except ImportError:
            continue
    return False


def build(dumps: Path, out: Path, *, opening_n: int = 15, rush_min: int = 3, rush_window: float = 6.0,
          outcome_window: float = 30.0, fmt: str | None = None) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    fmt = fmt or ("parquet" if parquet_available() else "json")
    tables: dict[str, list[dict[str, Any]]] = defaultdict(list)
    errors = []
    for p in iter_dumps(dumps):
        try:
            rep = load_replay(p)
        except Exception as e:
            errors.append({"file": p.name, "error": str(e)})
            continue
        tables["matches"].append(match_row(p.name, rep))
        tables["openings"] += opening_rows(p.name, rep, opening_n)
        tables["eco"] += eco_rows(p.name, rep)
        tables["rushes"] += rush_rows(p.name, rep, rush_min, rush_window, outcome_window)
    written = {name: str(write_table(tables.get(name, []), out, name, fmt))
               for name in ("matches", "openings", "eco", "rushes")}
    summary = {"format": fmt, "replays": len(tables["matches"]), "errors": errors, "tables": written,
               "rows": {k: len(v) for k, v in tables.items()}}
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dumps", default=str(DEFAULT_DUMPS))
    ap.add_argument("--out", help="default: <dumps>/dataset")
    ap.add_argument("--opening-n", type=int, default=15)
    ap.add_argument("--rush-min", type=int, default=3)
    ap.add_argument("--rush-window", type=float, default=6.0)
    ap.add_argument("--outcome-window", type=float, default=30.0)
    ap.add_argument("--format", choices=["parquet", "json"])
    a = ap.parse_args(argv)
    dumps = Path(a.dumps)
    summary = build(dumps, Path(a.out) if a.out else dumps / "dataset", opening_n=a.opening_n,
                    rush_min=a.rush_min, rush_window=a.rush_window, outcome_window=a.outcome_window, fmt=a.format)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
