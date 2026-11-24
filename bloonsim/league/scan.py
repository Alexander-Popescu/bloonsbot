"""The scanner: reads finished games of the plan bot (its decision logs, ``plan/1`` records written by
``decision_core.player``, and each game's row: the league's ``games/<version>/<tier>.jsonl`` or, for a ladder log,
the ``<fid>.ladder.json`` beside it) and reports every event that breaks a named check.

League logs: ``logs/<version>/<version>__<match>_<slot>_s__<tier>.jsonl.gz``; ladder logs:
``ladder/<version>/<loadout>/r<K>/<match>_<slot>_s.jsonl.gz``.

A check is a function ``check(game) -> [hit]`` registered in :data:`CHECKS`. A hit: ``game``, ``check``, ``tick``,
``round``, ``lives``, ``cash``, ``what``. The player's notes (a plan step dropped) are each record's ``notes``.
"""

from __future__ import annotations

import bisect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

SCHEMA, TYPE = "plan/1", "plan"


@dataclass
class Game:
    """One logged game: its ``plan`` records, its game row (``row`` None when not found) and the bot's submitted
    actions ``[tick, type, what, a, b, ok]`` (``league.game.action_row``; ``ok`` None: no engine result)."""

    label: str
    fixture: str
    tier: str
    path: Path
    header: dict[str, Any]
    recs: list[dict[str, Any]]
    row: dict[str, Any] | None
    actions: list[list[Any]] = field(default_factory=list)
    end_tick: int | None = None
    died: bool | None = None
    death_round: int | None = None
    crash: str | None = None
    outcome: str = "?"
    log_cut: bool = False

    def rec_at(self, t: float) -> dict[str, Any] | None:
        """The last record at or before ``t``."""
        i = bisect.bisect_right([int(r["tick"]) for r in self.recs], int(t)) - 1
        return None if i < 0 else self.recs[i]


def me(r: Mapping[str, Any] | None) -> dict[str, Any]:
    return dict(((r or {}).get("state") or {}).get("me") or {})


def fixture_of(path: Path, version: str) -> tuple[str, str]:
    """(``<match>/<slot>``, tier) of a log file name ``<version>__<match>_<slot>_<kind>__<tier>.jsonl.gz`` (tier
    ``ladder`` for a ladder log ``<match>_<slot>_<kind>.jsonl.gz``)."""
    name = path.name
    for suf in (".jsonl.gz", ".jsonl"):
        if name.endswith(suf):
            name = name[: -len(suf)]
    if name.startswith(version + "__"):
        name = name[len(version) + 2:]
    if "__" not in name:
        name = name + "__ladder"
    fid, _, tier = name.rpartition("__")
    parts = fid.split("_")
    fixture = f"{parts[0]}/{parts[1]}" if len(parts) >= 2 else fid
    if len(parts) >= 3 and parts[2] != "s":  # a fixture kind other than the survival seat ("~s")
        fixture += f"~{parts[2]}"
    return fixture, tier


def _league_row(path: Path, version: str, tier: str, header: Mapping[str, Any], rows_by_tier: dict,
                league: Path) -> dict[str, Any] | None:
    from bloonsim.league.row import read_rows

    if tier not in rows_by_tier:
        rows_by_tier[tier] = read_rows(league / "games" / version / f"{tier}.jsonl")
    fidpart = path.name[len(version) + 2:].rpartition("__")[0]
    cands = [g for g in rows_by_tier[tier] if str(g.get("fid", "")).replace("/", "_").replace("~", "_") == fidpart]
    seed = (header.get("match") or {}).get("seed")
    return next((g for g in cands if seed is not None and g.get("seed") == seed), cands[-1] if cands else None)


def load_game(path: Path, version: str, rows_by_tier: dict[str, list[dict[str, Any]]], league: Path,
              max_round: int | None = None) -> Game:
    """A :class:`Game` from one decision log and its game row. ``max_round``: only the records and actions before
    the first record of round K + 1."""
    from bloonsim.live.declog import iter_log

    fixture, tier = fixture_of(path, version)
    cut = False
    try:
        allr = list(iter_log(path))
    except (EOFError, ValueError, OSError):  # a log cut short (a game still writing, or killed): what is there
        cut = True
        allr = list(iter_log(path, live=True))
    header = next((r for r in allr[:1] if r.get("type") == "header"), {})
    recs = sorted((r for r in allr if r.get("type") == TYPE and r.get("schema") == SCHEMA),
                  key=lambda r: int(r.get("tick") or 0))
    if tier == "ladder":
        lp = path.with_name(path.name.split(".jsonl")[0] + ".ladder.json")
        try:
            row = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            row = None
        acts = [[a[0]] + list(a[2:]) for a in (row or {}).get("bot_actions") or ()]
    else:
        row = _league_row(path, version, tier, header, rows_by_tier, league)
        acts = [list(a) for a in (row or {}).get("actions") or ()]
    stop = None
    if max_round is not None:
        stop = next((int(r["tick"]) for r in recs if int(r.get("round") or 0) > int(max_round)), None)
        if stop is not None:
            recs = [r for r in recs if int(r["tick"]) < stop]
            acts = [a for a in acts if int(a[0]) < stop]
    label = fixture if tier == "fast" else f"{fixture}:{tier}"
    g = Game(label=label, fixture=fixture, tier=tier, path=path, header=header, recs=recs, row=row, actions=acts,
             log_cut=cut)
    if row is None:
        g.outcome = "no game row"
        g.end_tick = int(recs[-1]["tick"]) if recs else None
    elif tier == "ladder":
        end = row.get("end") or {}
        g.crash = row.get("crash")
        g.died = bool(end.get("bot_dead")) if end else None
        g.end_tick, g.death_round = end.get("tick"), end.get("round") if g.died else None
        g.outcome = f"{'dead' if g.died else 'alive'} r{end.get('round')} on {end.get('bot_lives')} ({end.get('why')})"
    else:
        rounds = row.get("rounds") or []
        surv = row.get("survival") or {}
        final = (rounds[-1] if rounds else {}).get("b_lives")
        g.died = (surv.get("alive") is False if surv else False) or (final is not None and int(final) <= 0)
        g.end_tick = int(row.get("end_tick") or (recs[-1]["tick"] if recs else 0))
        g.death_round = row.get("end_round") if g.died else None
        g.crash = row.get("crash")
        g.outcome = (f"{row.get('result')} ({row.get('reason')}), "
                     + (f"dead r{g.death_round}" if g.died else f"alive r{row.get('end_round')} on {final}"))
    if stop is not None and g.died and g.end_tick is not None and int(g.end_tick) >= stop:
        g.died = None  # the death is after round K
    if g.crash:
        tail = [x for x in str(g.crash).strip().splitlines() if x.strip()]
        g.outcome = f"crash ({(tail[-1] if tail else '').strip()[:120]})"
        g.died = None
    if cut:
        g.outcome += f" [log cut at t{recs[-1]['tick'] if recs else '?'}]"
    return g


def hit(g: Game, check: str, tick: int | None, what: str, r: Mapping[str, Any] | None = None) -> dict[str, Any]:
    r = r if r is not None else (g.rec_at(tick) if tick is not None else None)
    m = me(r)
    return {"game": g.label, "check": check, "tick": tick, "round": (r or {}).get("round"), "lives": m.get("lives"),
            "cash": m.get("cash"), "what": what}


# ---- the checks ----
def check_crash(g: Game) -> list[dict[str, Any]]:
    """The game crashed (the row's ``crash`` text), or its log was cut short."""
    out = []
    if g.crash:
        out.append(hit(g, "crash", g.end_tick, str(g.crash).strip().splitlines()[0][:300]))
    if g.log_cut:
        out.append(hit(g, "crash", int(g.recs[-1]["tick"]) if g.recs else None, "log cut short"))
    return out


def check_no_plan(g: Game) -> list[dict[str, Any]]:
    """The player found no plan for the map side (its queue says so)."""
    r = next((r for r in g.recs if str((r.get("queue") or [""])[0]).startswith("no plan for")), None)
    return [] if r is None else [hit(g, "no_plan", int(r["tick"]), str(r["queue"][0]), r)]


def check_refused(g: Game) -> list[dict[str, Any]]:
    """A submitted action the engine refused (``ok`` False)."""
    return [hit(g, "refused", int(a[0]), " ".join(str(x) for x in a[1:5])) for a in g.actions
            if len(a) >= 6 and a[5] is False]


def check_no_answer(g: Game) -> list[dict[str, Any]]:
    """A think whose fork with no answer does not hold, in which no answer was taken and no purchase waits for the
    cash (a ``keep`` row); a record repeats the last think's rows until the next think: one hit per change of the
    rows."""
    out, last = [], None
    for r in g.recs:
        rows = r.get("rows") or []
        new, last = rows != last, rows
        if (new and rows and rows[0].get("kind") == "attack" and rows[0].get("state") == "does not hold"
                and not any(x.get("state") == "taken" or x.get("keep") for x in rows)):
            out.append(hit(g, "no_answer", int(r["tick"]), f"{rows[0].get('lost')} lives lost in the fork, "
                           f"{sum(x.get('kind') == 'answer' for x in rows)} answers weighed", r))
    return out


def check_death(g: Game) -> list[dict[str, Any]]:
    """The game ended in death: the last record's cash and lives."""
    if not g.died:
        return []
    last = g.recs[-1] if g.recs else None
    h = hit(g, "death", g.end_tick, f"dead r{g.death_round}; last record t{(last or {}).get('tick')}", last)
    h["round"] = g.death_round
    return [h]


@dataclass(frozen=True)
class Check:
    name: str
    desc: str
    fn: Callable[[Game], list[dict[str, Any]]]


def check_dropped(g: Game) -> list[dict[str, Any]]:
    """A plan step the player dropped (refused for good, or not playable): a note of a record's ``notes``."""
    return [hit(g, "dropped", int(r["tick"]), str(n), r) for r in g.recs for n in r.get("notes") or ()
            if "the plan goes on without it" in str(n)]


CHECKS: tuple[Check, ...] = tuple(Check(f.__name__[6:], (f.__doc__ or "").strip().rstrip("."), f) for f in (
    check_crash, check_no_plan, check_refused, check_dropped, check_no_answer, check_death))
#: what a scan cannot read from the logs
LEFT_OUT: dict[str, str] = {}


def scan_game(g: Game) -> list[dict[str, Any]]:
    return [h for c in CHECKS for h in c.fn(g)]


# ---- the version ----
def log_paths(league: Path, version: str, fixture: str | None = None, logs_dir: Path | None = None) -> list[Path]:
    """The decision logs of ``version``: ``<league>/logs/<version>/<version>__*.jsonl*``, or with ``logs_dir`` every
    ``*.jsonl*`` directly in that folder (a ladder folder ``ladder/<version>/<loadout>/r<K>/``)."""
    if logs_dir is not None:
        d = Path(logs_dir)
        ps = sorted(p for p in d.glob("*.jsonl*") if p.is_file()) if d.is_dir() else []
    else:
        d = league / "logs" / version
        ps = sorted(d.glob(f"{version}__*.jsonl*")) if d.is_dir() else []
    if fixture:
        ps = [p for p in ps if fixture_of(p, version)[0] == fixture]
    return ps


def scan_version(league: Path, version: str, fixture: str | None = None, only: set[str] | None = None,
                 logs_dir: Path | None = None, max_round: int | None = None
                 ) -> tuple[list[Game], list[dict[str, Any]]]:
    rows_by_tier: dict[str, list[dict[str, Any]]] = {}
    games, hits = [], []
    for p in log_paths(league, version, fixture, logs_dir):
        g = load_game(p, version, rows_by_tier, league, max_round)
        if only is not None and g.label not in only:
            continue
        games.append(g)
        for h in scan_game(g):
            h["version"] = version
            hits.append(h)
    return games, hits


def totals(hits: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per check: games hit, hits, three examples from different games."""
    out: dict[str, dict[str, Any]] = {}
    for c in CHECKS:
        hs = [h for h in hits if h["check"] == c.name]
        picks: list[str] = []
        for h in hs:
            if len(picks) < 3 and not any(p.startswith(h["game"] + "@") for p in picks):
                picks.append(f"{h['game']}@t{h['tick']}")
        out[c.name] = {"games": len({h["game"] for h in hs}), "hits": len(hs), "examples": picks}
    return out


def ranked(tot: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return sorted(tot, key=lambda k: (-tot[k]["games"], -tot[k]["hits"], k))


def ranked_table(tot: Mapping[str, Mapping[str, Any]]) -> list[str]:
    lines = ["| check | games hit | hits | examples |", "|---|---|---|---|"]
    for k in ranked(tot):
        t = tot[k]
        lines.append(f"| {k} | {t['games']} | {t['hits']} | {', '.join(t['examples'])} |")
    return lines


def write_out(out: Path, version: str, games: Sequence[Game], hits: Sequence[Mapping[str, Any]]) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "games.jsonl", "w", encoding="utf-8") as fh:
        for h in hits:
            fh.write(json.dumps(h, sort_keys=True, default=str) + "\n")
    tot = totals(hits)
    md = [f"# Scan of `{version}`", "", f"{len(games)} logged games, {len(hits)} hits. Written by `tools/scan.py` "
          "(`bloonsim/league/scan.py`); one line per hit in `games.jsonl`.", "", "## Ranked over all games", ""]
    md += ranked_table(tot) + ["", "## Checks", ""]
    md += [f"- `{c.name}`: {c.desc}." for c in CHECKS] + [f"- `{k}`: **left out**: {v}." for k, v in LEFT_OUT.items()]
    md += ["", "## Per game", ""]
    for g in sorted(games, key=lambda g: g.label):
        hs = [h for h in hits if h["game"] == g.label]
        md += [f"### {g.label}: {g.outcome}", ""]
        md += [f"- {h['check']} t{h['tick']} r{h['round']} lives {h['lives']} cash {h['cash']}: {h['what']}"
               for h in hs] or ["no hits"]
        md.append("")
    (out / "SCAN.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return tot


def around(g: Game, tick: int, window: int) -> list[str]:
    """The records and the submitted actions of ``g`` within ``window`` ticks of ``tick`` (for reading a hit by
    hand)."""
    lo, hi = int(tick) - int(window), int(tick) + int(window)
    ev: list[tuple[int, int, str]] = []
    for r in g.recs:
        t = int(r.get("tick") or 0)
        if lo <= t <= hi:
            m = me(r)
            ev.append((t, 0, f"t{t} r{r.get('round')} ${float(m.get('cash') or 0):,.0f} lives {m.get('lives')}"
                       + "".join(f"\n  issued: {x}" for x in r.get("acts") or ())
                       + "".join(f"\n  queue: {x}" for x in (r.get("queue") or ())[:3])
                       + "".join(f"\n  weighing: {x}" for x in r.get("weighing") or ())))
    for a in g.actions:
        if lo <= int(a[0]) <= hi:
            ev.append((int(a[0]), 1, f"    action t{a[0]} {' '.join(str(x) for x in a[1:5])} "
                                     f"ok={a[5] if len(a) > 5 else '?'}"))
    return [s for _t, _k, s in sorted(ev)]


def compare(league: Path, v1: str, v2: str) -> tuple[list[str], set[str]]:
    """Check totals of two versions on the logged games both have."""
    def labels(v: str) -> set[str]:
        return {f + ("" if t == "fast" else ":" + t) for f, t in (fixture_of(p, v) for p in log_paths(league, v))}

    common = labels(v1) & labels(v2)
    t1, t2 = totals(scan_version(league, v1, only=common)[1]), totals(scan_version(league, v2, only=common)[1])
    lines = [f"Compare on {len(common)} logged games both versions have.", "",
             f"| check | {v1} games / hits | {v2} games / hits |", "|---|---|---|"]
    for k in ranked(t1):
        a, b = t1[k], t2[k]
        lines.append(f"| {k} | {a['games']} / {a['hits']} | {b['games']} / {b['hits']} |")
    return lines, common


__all__ = ["CHECKS", "Check", "Game", "LEFT_OUT", "compare", "load_game", "log_paths", "ranked_table", "scan_game",
           "scan_version", "totals", "write_out"]
