"""The league report, ``game_data/league/REPORT.md`` (``docs/league/DESIGN.md`` §9).

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py report [--rows FILE ...]

Inputs, all read from disk as plain JSON and all optional (a missing file or folder gives an empty section with one
line saying what is missing, never an error):

* ``games/<version id>/<tier>.jsonl``: the game rows (§3), read with ``row.read_rows``; ``--rows FILE`` (repeatable)
  reads extra row files as well, grouped by each row's own ``version`` and ``tier``;
* ``champion.json``, ``history.jsonl`` (one promotion per line, champion 0 first), ``versions/<id>.json``,
  ``queue/*.json`` (§5);
* ``throughput.json`` (§4; the newest entry is shown);
* ``pool/pool.json`` (pool size; a seat's room, which the row does not carry; ``death_round_q``; seats'
  ``win_bands``, re-applied from the current ``validity.json``);
* ``games/<version id>/<tier>.confirm.jsonl`` (and any ``--rows`` file named ``*.confirm.jsonl``): the confirm games;
* ``reference.json`` (the survival score's income medians) and ``validity.json`` (``docs/league/DESIGN_OPPONENT.md``
  §3).

Scores come from ``scoring.py`` only: a reacting row's ``final_score`` (with its confirm row), a survival row's
``survival_score``; an older ``league-game/1`` row is a ``pro_recorded`` game with its raw score (listed as
``legacy``).

M0 sections: header, 1 strength after each promotion (win / loss games: reacting and legacy rows), 2 results split
by opponent kind, then by map / bot side / room / ruleset, 5 forecast honesty, 6 action health, 10 crashes, 11 queue
and verdict log, 12 opponent validity (with no ``validity.json``: the newest ``validity_full_try*.json`` shown,
marked not installed), 13 kills (``DESIGN_OPPONENT.md`` §4 "§9 report"). The fast and full tiers are always reported
separately.

M1 sections (``docs/league/DESIGN.md`` §10 M1-C), over the champion, each queued version and the versions of
``--rows`` files (:meth:`Inputs.compared`):

* 3 how it loses: ``losses.label`` of every lost game, one table by ``label`` and one by ``cause`` (first rule with
  share and example fixtures, and every rule that holds); a loss with an unread rule and nothing read holding is
  "not read", never "other";
* 4 seat takeover: the result rows under ``positions/results/<version>/<tier>.jsonl`` (``takeover.results_of``) by
  round band, ``ok`` judged at read time (``takeover.judge``): ok share (winners' / losers' seats), survived, dead
  where the pro lived, timeouts, crashes, first-move agreement;
* 7 sim against live: the live ledger (``ledger.py``, ``docs/RESULTS.md``) totals and newest sessions beside the
  champion's league score, and the kept live positions (``live_positions.jsonl``, never counted);
* 8 scorecard: ``scorecard.card`` per version side by side (status, ``d``, games; ``gated`` shown), one detail table
  per version with the winners' p25-p75; the play line is the takeover ok share;
* 9 clearly-worse positions: takeover rows with run B, better / equal / worse, and the clearly-worse ones.

Choices where §9 is silent:

* "Elo against champion 0" is the paired comparison the verdict uses (``stats.pair_wdl`` over the fixtures both
  played in the same tier, then ``stats.elo``); the score itself is against the pro seats.
* Sections 2, 5 and 6 describe the champion; before any champion exists they describe every version with rows.
* A forecast "came true" when the game ended with the bot at 0 lives (for ``p_death_now``), or the opponent at 0
  lives (for ``p_kill``), at most 1,800 ticks after that decision; crash rows are left out of section 5 and 6.
* The header's date is the modification date (UTC) of the newest row file read: rows carry no date.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.league import scoring as SC
from bloonsim.league import stats as S
from bloonsim.league.row import FC_FIELDS, read_rows

TIERS_ORDER = ("fast", "full")
#: a forecast is checked against what happened within this many ticks of the decision
FORECAST_TICKS = 1800
#: forecast bins (probability, lower bound inclusive; the last bin includes 1.0)
BINS = ((0.0, 0.02, "0-2 %"), (0.02, 0.10, "2-10 %"), (0.10, 0.30, "10-30 %"), (0.30, 1.0000001, "30-100 %"))
THROUGHPUT = "throughput.json"
#: at most this many crash rows are listed one by one
MAX_CRASH_LINES = 40
#: a confirm games file
CONFIRM_SUFFIX = ".confirm.jsonl"
#: the row groups of section 2, in order (``legacy``: a ``league-game/1`` row, scored by its raw score)
KIND_ORDER = (SC.REACTING, SC.RECORDED, "legacy", SC.STRONGEST)
KIND_TITLE = {SC.REACTING: "reacting pro seat (win / loss, final score)",
              SC.RECORDED: "recorded pro seat (survival and economy, survival score)",
              "legacy": "league-game/1 rows (recorded seat, open loop, raw score)",
              SC.STRONGEST: "strongest reaction"}

_FC = {f: i for i, f in enumerate(FC_FIELDS)}

Key = tuple[str, str]  # (version id, tier)


# ------------------------------------------------------------------------------------------------------------------
# reading
# ------------------------------------------------------------------------------------------------------------------
def _json_file(p: Path) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _jsonl_file(p: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def _tier_rank(t: str) -> tuple[int, str]:
    return (TIERS_ORDER.index(t) if t in TIERS_ORDER else len(TIERS_ORDER), t)


class Inputs:
    """Everything the report reads, with a note per missing input."""

    def __init__(self, extra: Sequence[str | Path] = ()) -> None:
        self.dir = paths.league_dir()
        self.rows: dict[Key, list[dict[str, Any]]] = defaultdict(list)
        self.row_files: list[Path] = []
        self.missing: list[str] = []
        games = self.dir / paths.GAMES
        files: list[Path] = []
        if games.is_dir():
            for vdir in sorted(p for p in games.iterdir() if p.is_dir()):
                files += sorted(vdir.glob("*.jsonl"))
        else:
            self.missing.append(f"no games folder ({games})")
        for f in extra:
            fp = Path(f)
            if fp.is_file():
                files.append(fp)
            else:
                self.missing.append(f"extra row file not found ({fp})")
        self.confirm: dict[Key, list[dict[str, Any]]] = defaultdict(list)
        #: versions of the rows read from ``--rows`` files (shown beside the champion in sections 3 and 8)
        self.extra_vids: list[str] = []
        extra_set = {Path(f) for f in extra}
        for f in files:
            rows = read_rows(f)
            if rows:
                self.row_files.append(f)
            conf = f.name.endswith(CONFIRM_SUFFIX)
            for r in rows:
                vid = str(r.get("version") or (f.parent.name if f.parent.parent.name == paths.GAMES else "?"))
                tier = str(r.get("tier") or f.name.split(".", 1)[0])
                (self.confirm if conf else self.rows)[(vid, tier)].append(r)
                if f in extra_set and not conf and vid not in self.extra_vids:
                    self.extra_vids.append(vid)
        self.champion = _json_file(self.dir / paths.CHAMPION)
        if not isinstance(self.champion, dict):
            self.champion = None
        self.history = _jsonl_file(self.dir / paths.HISTORY)
        self.versions: dict[str, dict[str, Any]] = {}
        vd = self.dir / paths.VERSIONS
        if vd.is_dir():
            for f in sorted(vd.glob("*.json")):
                v = _json_file(f)
                if isinstance(v, dict):
                    self.versions[str(v.get("id") or f.stem)] = v
        #: rows of stale versions (not pinned, moved, or other league code) are not counted anywhere
        self.not_counted: dict[str, int] = {}
        for key in list(self.rows):
            if (self.versions.get(key[0]) or {}).get("status") == "stale":
                self.not_counted[key[0]] = self.not_counted.get(key[0], 0) + len(self.rows.pop(key))
        for key in list(self.confirm):
            if (self.versions.get(key[0]) or {}).get("status") == "stale":
                self.not_counted[key[0]] = self.not_counted.get(key[0], 0) + len(self.confirm.pop(key))
        self.queue: list[tuple[str, dict[str, Any]]] = []
        qd = self.dir / paths.QUEUE
        if qd.is_dir():
            for f in sorted(qd.glob("*.json")):
                q = _json_file(f)
                self.queue.append((f.stem, q if isinstance(q, dict) else {}))
        self.pool = _json_file(self.dir / paths.POOL / "pool.json")
        if not isinstance(self.pool, dict):
            self.pool = None
        self.validity_file = self.dir / paths.VALIDITY
        self.validity = SC.load_validity(self.validity_file)
        if self.pool is not None:
            from bloonsim.league.pool import apply_validity

            apply_validity(self.pool, self.validity)
        self.seat_room: dict[str, str] = {}
        self.seats: dict[str, dict[str, Any]] = {}
        for s in (self.pool or {}).get("seats") or []:
            if isinstance(s, dict) and s.get("seat"):
                self.seat_room[str(s["seat"])] = str(s.get("room") or "(none)")
                self.seats[str(s["seat"])] = s
        self.reference = _json_file(self.dir / paths.REFERENCE)
        if not isinstance(self.reference, dict):
            self.reference = None
        self.throughput = _newest_entry(self.dir / THROUGHPUT)

    # ---- scores (scoring.py only) ----
    def confirm_of(self, vid: str, tier: str, row: Mapping[str, Any]) -> Mapping[str, Any] | None:
        for c in self.confirm.get((vid, tier), []):
            if str(c.get("fid")) == str(row.get("fid")):
                return c
        return None

    def kind(self, row: Mapping[str, Any]) -> str:
        """The row's group: ``legacy`` for a ``league-game/1`` row, else its ``opp_kind``."""
        return "legacy" if SC.is_legacy(row) else SC.row_kind(row)

    def final(self, vid: str, tier: str, row: Mapping[str, Any]) -> dict[str, Any]:
        return SC.final_score(row, self.confirm_of(vid, tier, row), self.seats.get(SC.seat_of(row.get("fid"))))

    def survival(self, row: Mapping[str, Any]) -> dict[str, Any]:
        return SC.survival_score(row, self.reference)

    def score(self, vid: str, tier: str, row: Mapping[str, Any]) -> float:
        """A row's score: the survival score of a recorded-seat game, else the final score (legacy: raw)."""
        if self.kind(row) == SC.RECORDED:
            return float(self.survival(row)["score"])
        return float(self.final(vid, tier, row)["score"])

    def win_rows(self, vid: str, tier: str) -> list[dict[str, Any]]:
        """The win / loss games of a version and tier: reacting and legacy rows."""
        return [r for r in self.rows.get((vid, tier), []) if self.kind(r) in (SC.REACTING, "legacy")]

    # ---- derived ----
    def tiers_of(self, vid: str) -> list[str]:
        return sorted({t for v, t in self.rows if v == vid}, key=_tier_rank)

    def version_ids(self) -> list[str]:
        return sorted({v for v, _t in self.rows})

    def champions(self) -> list[dict[str, Any]]:
        """The promotions in order (champion 0 first): ``history.jsonl``, plus ``champion.json`` when it is not the
        last line."""
        out = [h for h in self.history if h.get("id")]
        c = self.champion
        if c and c.get("id") and (not out or out[-1].get("id") != c.get("id")):
            out.append(c)
        return out

    def compared(self) -> list[tuple[str, str]]:
        """(version, role) of the versions sections 3, 4 and 8 set side by side: the champion, then each queued
        version (queue order), then the versions of ``--rows`` files; with no champion, every version with rows."""
        out: list[tuple[str, str]] = []
        c = self.champion or (self.champions()[-1] if self.champions() else None)
        if c and c.get("id"):
            out.append((str(c["id"]), "champion"))
        else:
            out += [(v, "version with rows") for v in self.version_ids()]
        for _stem, q in self.queue:
            vid = str(q.get("id") or "")
            if vid and vid not in [v for v, _r in out]:
                out.append((vid, "queued"))
        for vid in self.extra_vids:
            if vid not in [v for v, _r in out]:
                out.append((vid, "--rows file"))
        return out

    def reported(self) -> tuple[list[str], str]:
        """(versions sections 2, 5 and 6 describe, one line saying which)."""
        c = self.champion or (self.champions()[-1] if self.champions() else None)
        if c and c.get("id"):
            return [str(c["id"])], f"Champion `{c['id']}`."
        vids = self.version_ids()
        if vids:
            return vids, "No champion yet: every version with rows is shown."
        return [], ""


def _newest_entry(p: Path) -> dict[str, Any] | None:
    """The newest entry of ``throughput.json``: a list (its last item), a JSON-lines file (its last line), a dict
    holding a list of entries (its last), or a single dict."""
    if not p.is_file():
        return None
    x = _json_file(p)
    if x is None:
        lines = _jsonl_file(p)
        return lines[-1] if lines else None
    if isinstance(x, list):
        items = [i for i in x if isinstance(i, dict)]
        return items[-1] if items else None
    if isinstance(x, dict):
        for k in ("runs", "entries", "history"):
            v = x.get(k)
            if isinstance(v, list) and v and isinstance(v[-1], dict):
                return v[-1]
        return x
    return None


# ------------------------------------------------------------------------------------------------------------------
# formatting
# ------------------------------------------------------------------------------------------------------------------
def _cell(x: Any) -> str:
    return str(x).replace("|", "/").replace("\n", " ")


def _table(head: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in rows]
    return out


def _pct(x: float | None, nd: int = 0) -> str:
    return "-" if x is None else f"{100 * x:.{nd}f} %"


def _per(x: float, n: int) -> str:
    return "-" if not n else f"{x / n:.2f}"


def _strength_cells(scores: Sequence[float]) -> list[str]:
    x = S.WDL.of(list(scores))
    r = S.rate(x)
    if not x.n:
        return ["0", "-", "-", "-"]
    return [str(x.n), f"{x.w}-{x.d}-{x.l}", _pct(r["score"]), f"{_pct(r['lo'])} to {_pct(r['hi'])}"]


def _first_by_fid(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for r in rows:
        fid = r.get("fid")
        if fid is not None and fid not in out:
            out[str(fid)] = r
    return out


# ------------------------------------------------------------------------------------------------------------------
# sections
# ------------------------------------------------------------------------------------------------------------------
def _header(inp: Inputs) -> list[str]:
    out = ["# League report", ""]
    if SC.is_stub(inp.validity):
        out += [f"**{SC.STUB_BANNER}**: {inp.validity_file} was written by `tools/league.py validity-stub` for a check "
                "(every band and seat trusted), not by the validity run; no win in this report is trusted.", ""]
    champs = inp.champions()
    c = inp.champion or (champs[-1] if champs else None)
    if c and c.get("id"):
        out.append(f"- Champion: `{c['id']}`" + (f" (**MANUAL CROWN**, named by hand: {c.get('reason')})"
                                                  if c.get("manual") else ""))
    else:
        out.append("- Champion: none yet (no champion.json)")
    by_tier: Counter = Counter()
    for (_v, t), rows in inp.rows.items():
        by_tier[t] += len(rows)
    total = sum(by_tier.values())
    if total:
        parts = ", ".join(f"{t} {by_tier[t]}" for t in sorted(by_tier, key=_tier_rank))
        out.append(f"- Games counted: {total} ({parts}) over {len(inp.version_ids())} version(s)")
    else:
        out.append("- Games counted: 0 (no game rows found)")
    if inp.not_counted:
        out.append("- Not counted: " + ", ".join(f"{n} row(s) of the stale version `{v}`"
                                                 for v, n in sorted(inp.not_counted.items())))
    if inp.pool:
        seats = inp.pool.get("seats") or []
        fixtures = inp.pool.get("fixtures")
        fk = inp.pool.get("fixtures_by_kind") or {}
        kinds = (f" ({fk.get(SC.REACTING, 0)} reacting, {fk.get(SC.RECORDED, 0)} survival)" if fk
                 else " (pool built before the two fixture kinds: rebuild with tools/league.py pool)")
        out.append(f"- Pool: {len(inp.pool.get('records') or [])} pro records, {len(seats)} seats, "
                   f"{fixtures if fixtures is not None else '?'} fixtures{kinds}")
    else:
        out.append("- Pool: no pool/pool.json")
    tp = inp.throughput
    if tp:
        facts = ", ".join(f"{k} {v}" for k, v in tp.items() if isinstance(v, (int, float, str, bool)) or v is None)
        out.append(f"- Throughput (newest measurement): {facts or '(no plain fields)'}")
    else:
        out.append("- Throughput: not measured yet (no throughput.json)")
    if inp.row_files:
        newest = max(f.stat().st_mtime for f in inp.row_files)
        day = _dt.datetime.fromtimestamp(newest, tz=_dt.timezone.utc).date().isoformat()
        out.append(f"- Newest row: {day} (date the newest row file was written, UTC)")
    else:
        out.append("- Newest row: none")
    if inp.missing:
        out.append("- Not found: " + "; ".join(inp.missing))
    return out + [""]


def _how_named(c: Mapping[str, Any]) -> str:
    """`` (MANUAL CROWN)`` / `` (re-pinned from X)`` for a champion named by hand or re-pinned."""
    if c.get("manual"):
        return f" (MANUAL CROWN: {c.get('reason') or 'by hand'})"
    if c.get("repin") or c.get("repinned_from"):
        return f" (re-pinned from `{c.get('repinned_from')}`)"
    return ""


def _s1_strength(inp: Inputs) -> list[str]:
    out = ["## 1. Strength after each promotion", "",
           "Each champion's win / loss games against the pro seats (reacting seats by their final score, kills "
           "confirmed; league-game/1 rows by their raw score; survival games are in section 2): games, "
           "wins-draws-losses, score (a draw counts half) with its 95 % range, and its Elo against champion 0 from the "
           "fixtures both played in the same tier (a pair is won by the one that scored more on that fixture; `*` = "
           "all pairs went one way, the open end is shown as inf).", ""]
    champs = inp.champions()
    head = ["#", "version", "promoted", "tier", "games", "W-D-L", "score", "95 % range", "Elo vs champion 0 (pairs)"]

    def scores(vid: str, t: str) -> list[float]:
        return [inp.score(vid, t, r) for r in inp.win_rows(vid, t)]

    if champs:
        c0 = str(champs[0]["id"])
        lines = []
        for k, c in enumerate(champs):
            vid = str(c["id"])
            tiers = inp.tiers_of(vid)
            if not tiers:
                lines.append([k, f"`{vid}`" + _how_named(c), c.get("promoted_at") or "-", "-", "0", "-", "-", "-",
                              "-"])
                continue
            for t in tiers:
                if k == 0:
                    elo = "0 (reference)"
                else:
                    a, b = _first_by_fid(inp.win_rows(c0, t)), _first_by_fid(inp.win_rows(vid, t))
                    common = sorted(set(a) & set(b))
                    x = S.pair_wdl([inp.score(c0, t, a[f]) for f in common],
                                   [inp.score(vid, t, b[f]) for f in common])
                    elo = f"{S.fmt_elo(S.elo(x))} ({x.n})" if x.n else "no common fixtures"
                lines.append([k, f"`{vid}`" + _how_named(c), c.get("promoted_at") or "-", t,
                              *_strength_cells(scores(vid, t)), elo])
        return out + _table(head, lines) + [""]
    vids = inp.version_ids()
    if not vids:
        return out + ["No promotion yet (no history.jsonl or champion.json) and no game rows.", ""]
    out.append("No promotion yet (no history.jsonl or champion.json): every version with rows is listed; there is no "
               "champion 0 to give an Elo against.")
    out.append("")
    lines = []
    for vid in vids:
        for t in inp.tiers_of(vid):
            lines.append(["-", f"`{vid}`", "-", t, *_strength_cells(scores(vid, t)), "-"])
    return out + _table(head, lines) + [""]


def _groups(inp: Inputs) -> list[tuple[str, str, Callable[[Mapping[str, Any]], str]]]:
    return [("map", "Map", lambda r: str(r.get("map") or "(unknown)")),
            ("bot side", "Bot's map side", lambda r: str(r.get("bot_side") or "(unknown)")),
            ("room", "Room of the pro's recorded match (from the pool)",
             lambda r: inp.seat_room.get(str(r.get("seat")), "(not in pool)")),
            ("ruleset", "Ruleset", lambda r: str(r.get("ruleset") or "(unknown)"))]


def _survival_cells(inp: Inputs, rows: Sequence[Mapping[str, Any]]) -> list[str]:
    ss = [inp.survival(r) for r in rows]
    if not ss:
        return ["0", "-", "-", "-", "-"]
    econ = [float(s["econ_share"]) for s in ss if s["econ_share"] is not None]
    return [str(len(ss)), f"{sum(1 for s in ss if s['alive'])} ({_pct(sum(1 for s in ss if s['alive']) / len(ss))})",
            f"{sum(s['lives_lost'] for s in ss) / len(ss):.1f}", _pct(sum(econ) / len(econ)) if econ else "-",
            f"{sum(float(s['score']) for s in ss) / len(ss):.3f}"]


def _s2_results(inp: Inputs) -> list[str]:
    out = ["## 2. Results by opponent kind, then by map, side, room and ruleset", "",
           "The reported version's games split first by the opponent kind (`opp_kind`; `legacy` = a league-game/1 "
           "row, an open-loop recorded seat scored by its raw score), then by one property at a time. Win / loss "
           "kinds: games, wins-draws-losses on the final score (a kill counts 1 only when trusted and confirmed, else "
           "a half), score with its 95 % range, crashes. Recorded seats (survival): games, games survived, mean lives "
           "lost, mean share of rounds from round 3 at or above the winners' median income, mean survival score, "
           "crashes. Most games first.", ""]
    vids, note = inp.reported()
    if not vids:
        return out + ["No game rows.", ""]
    out += [note, ""]
    groups = _groups(inp)
    for vid in vids:
        for t in inp.tiers_of(vid):
            rows = inp.rows[(vid, t)]
            by_kind: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
            for r in rows:
                by_kind[inp.kind(r)].append(r)
            out.append(f"### `{vid}`, {t} tier, {len(rows)} game(s)")
            out.append("")
            out.append("By opponent kind: " + ", ".join(
                f"{k} {len(by_kind[k])}" for k in sorted(by_kind, key=lambda k: (
                    KIND_ORDER.index(k) if k in KIND_ORDER else len(KIND_ORDER), k))) + ".")
            out.append("")
            for k in [*[k for k in KIND_ORDER if k in by_kind], *sorted(set(by_kind) - set(KIND_ORDER))]:
                krows = by_kind[k]
                out.append(f"#### `{k}`: {KIND_TITLE.get(k, k)}, {len(krows)} game(s)")
                out.append("")
                for _key, title, fn in groups:
                    by: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
                    for r in krows:
                        by[fn(r)].append(r)
                    ordered = sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0]))
                    out.append(f"By {title.lower()}:")
                    out.append("")
                    if k == SC.RECORDED:
                        lines = [[g, *_survival_cells(inp, rs), sum(1 for r in rs if r.get("crash"))]
                                 for g, rs in ordered]
                        out += _table([title, "games", "survived", "lives lost", "income at winners' median",
                                       "survival score", "crashes"], lines)
                    else:
                        lines = [[g, *_strength_cells([inp.score(vid, t, r) for r in rs]),
                                  sum(1 for r in rs if r.get("crash"))] for g, rs in ordered]
                        out += _table([title, "games", "W-D-L", "score", "95 % range", "crashes"], lines)
                    out.append("")
    return out


def _bin_of(p: float) -> int | None:
    for i, (lo, hi, _name) in enumerate(BINS):
        if lo <= p < hi:
            return i
    return None


def _forecast_table(rows: Sequence[Mapping[str, Any]], field: str, seat: int) -> tuple[list[list[Any]], int]:
    """(table lines, forecasts read) of one forecast field against "seat ``seat`` at 0 lives within
    :data:`FORECAST_TICKS` of the decision"."""
    n = [0] * len(BINS)
    psum = [0.0] * len(BINS)
    hit = [0] * len(BINS)
    games: list[set[str]] = [set() for _ in BINS]
    total = 0
    for r in rows:
        if r.get("crash"):
            continue
        lives = r.get("lives") or []
        end = r.get("end_tick")
        dead = len(lives) > seat and lives[seat] is not None and int(lives[seat]) <= 0 and end is not None
        if seat == 1 and r.get("opp_dead_tick") is not None:
            # his death tick (a survival game goes on after it: his lives carry an offset)
            dead, end = True, r.get("opp_dead_tick")
        for fc in r.get("fc") or []:
            try:
                p = fc[_FC[field]]
                tick = fc[_FC["tick"]]
            except (IndexError, TypeError):
                continue
            if p is None or tick is None:
                continue
            i = _bin_of(float(p))
            if i is None:
                continue
            total += 1
            n[i] += 1
            psum[i] += float(p)
            games[i].add(str(r.get("fid")))
            if dead and 0 <= int(end) - int(tick) <= FORECAST_TICKS:
                hit[i] += 1
    lines = []
    for i, (_lo, _hi, name) in enumerate(BINS):
        lines.append([name, n[i], len(games[i]), _pct(psum[i] / n[i], 1) if n[i] else "-", hit[i],
                      _pct(hit[i] / n[i], 1) if n[i] else "-"])
    return lines, total


def _s5_forecast(inp: Inputs) -> list[str]:
    out = ["## 5. Forecast honesty", "",
           "The bot's forecasts at each decision (`fc` of the row), grouped by the forecast probability, against what "
           f"happened within {FORECAST_TICKS:,} ticks of that decision (the game ended with that seat at 0 lives). An "
           "honest forecast has the 'came true' share close to the mean forecast. Crashed games are left out.", ""]
    vids, note = inp.reported()
    if not vids:
        return out + ["No game rows.", ""]
    out += [note, ""]
    for vid in vids:
        for t in inp.tiers_of(vid):
            rows = inp.rows[(vid, t)]
            out.append(f"### `{vid}`, {t} tier")
            out.append("")
            for field, seat, what in (("p_death_now", 0, "Chance the bot dies now (`p_death_now`) against the bot "
                                                         "dying"),
                                      ("p_kill", 1, "Chance our attack kills (`p_kill`) against the opponent dying")):
                lines, total = _forecast_table(rows, field, seat)
                out.append(f"{what}:")
                out.append("")
                if not total:
                    search = rows and all(r.get("bot") == "search" for r in rows)
                    out.append(f"No `{field}` forecasts in these rows"
                               + (" (the search bot writes none at M0)." if search else "."))
                    out.append("")
                    continue
                out += _table(["forecast", "decisions", "games", "mean forecast", "came true", "share came true"],
                              lines)
                out.append("")
    return out


def _s6_health(inp: Inputs) -> list[str]:
    out = ["## 6. Action health", "",
           "Per game of the reported version: decisions taken, the share the bot held back, actions the game refused "
           "(commonest reasons in brackets), towers sold, towers re-bought at a sold spot (within 30 px, same type), "
           "and bananas collected / missed (with the cash missed). Crashed games are left out.", ""]
    vids, note = inp.reported()
    if not vids:
        return out + ["No game rows.", ""]
    out += [note, ""]
    lines = []
    for vid in vids:
        for t in inp.tiers_of(vid):
            rows = [r for r in inp.rows[(vid, t)] if not r.get("crash")]
            g = len(rows)
            tot: Counter = Counter()
            why: Counter = Counter()
            for r in rows:
                c = r.get("counts") or {}
                for k in ("decisions", "held_back", "refused", "sells", "rebuys", "bananas_collected",
                          "bananas_missed", "banana_value_missed"):
                    tot[k] += float(c.get(k) or 0)
                for k, v in (c.get("refused_by") or {}).items():
                    why[k] += int(v or 0)
            # a held-back decision is not counted in ``decisions``: the share is of all decision points
            points = tot["decisions"] + tot["held_back"]
            held = _pct(tot["held_back"] / points, 1) if points else "-"
            reasons = ", ".join(f"{k} {v}" for k, v in why.most_common(3))
            lines.append([f"`{vid}`", t, g, f"{tot['decisions'] / g:.1f}" if g else "-", held,
                          _per(tot["refused"], g) + (f" ({reasons})" if reasons else ""), _per(tot["sells"], g),
                          _per(tot["rebuys"], g), _per(tot["bananas_collected"], g), _per(tot["bananas_missed"], g),
                          _per(tot["banana_value_missed"], g)])
    head = ["version", "tier", "games", "decisions", "held back", "refused", "sells", "re-buys", "bananas collected",
            "bananas missed", "banana cash missed"]
    return out + _table(head, lines) + [""]


def _role(role: str) -> str:
    return {"champion": "champion", "queued": "queued", "--rows file": "from a --rows file"}.get(role, role)


# ---- 3. how it loses -------------------------------------------------------------------------------------------
#: the rules of ``losses.label`` whose missing field leaves "how it died" unread (``fatal`` has a fallback)
LABEL_RULES = ("rushed / eco_leak / natural_round", "drained", "failed_attack", "starved")
#: the rules whose missing field leaves "cause" unread
CAUSE_RULES = ("nonpopping_defence", "forecast_wrong", "eco_ahead")
NOT_READ = "not read"
#: example fixtures per label
EXAMPLES = 3


def _unread(res: Mapping[str, Any], rules: Sequence[str]) -> list[str]:
    """The rules of ``rules`` that ``losses.label`` could not evaluate on this row (field missing)."""
    out = []
    for m in res.get("missing") or []:
        name, _, rest = str(m).partition(":")
        if "field missing" in rest and name.strip() in rules:
            out.append(name.strip())
    return out


def shown_label(res: Mapping[str, Any]) -> str:
    """The label as the report counts it: ``other`` with a rule left unread is "not read"."""
    lab = str(res.get("label"))
    return NOT_READ if lab == "other" and _unread(res, LABEL_RULES) else lab


def shown_cause(res: Mapping[str, Any]) -> str:
    """The cause as the report counts it: none found with a rule left unread is "not read", else "none"."""
    if res.get("cause"):
        return str(res["cause"])
    return NOT_READ if _unread(res, CAUSE_RULES) else "none"


def _loss_table(results: Sequence[Mapping[str, Any]], names: Sequence[str], first: Callable[[Mapping[str, Any]], str],
                every: str, title: str) -> list[str]:
    n = len(results)
    first_c = Counter(first(r) for r in results)
    # "other" in ``labels`` is "no rule holds", not a rule: it is not counted as one
    any_c = Counter(x for r in results for x in (r.get(every) or []) if x != "other")
    order = [k for k in names if first_c.get(k) or any_c.get(k)]
    order += sorted(k for k in first_c if k not in order)
    lines = []
    for k in order:
        fids = [str(r.get("fid")) for r in results if first(r) == k][:EXAMPLES]
        lines.append([k, first_c.get(k, 0), _pct(first_c.get(k, 0) / n) if n else "-", ", ".join(fids) or "-",
                      any_c.get(k, 0) if k not in (NOT_READ, "none", "other") else "-"])
    return _table([title, "losses (first rule)", "share", "example fixtures", "every rule that holds (losses)"], lines)


def _s3_losses(inp: Inputs) -> list[str]:
    out = ["## 3. How it loses", "",
           "Every lost game read by the loss reader (`bloonsim/league/losses.py`, from the row's facts) in two "
           "dimensions: how it died (`label`: crash, rushed, eco_leak, natural_round, drained, failed_attack, idle, "
           "starved, other) and the cause (`cause`: nothing_early, nonpopping_defence, forecast_wrong, eco_ahead, "
           "free_targeting). Each table: the first rule that holds per loss with its share and up to "
           f"{EXAMPLES} example fixtures, and how many losses each rule holds in at any place. A loss whose rules "
           "could not all be read (a field the row lacks, e.g. a row written before M1) and where none of the read "
           "ones holds is counted as \"not read\", never as \"other\" or \"none\"; a label after an unread rule may "
           "hide that earlier rule.", ""]
    vs = inp.compared()
    if not vs:
        return out + ["No game rows.", ""]
    try:
        from bloonsim.league import losses as LS
    except Exception as e:  # noqa: BLE001 - the section says why
        return out + [f"Missing: the loss reader does not import ({type(e).__name__}: {e}).", ""]
    for vid, role in vs:
        tiers = inp.tiers_of(vid)
        if not tiers:
            out += [f"### `{vid}` ({_role(role)})", "", "No game rows of this version.", ""]
            continue
        for t in tiers:
            rows = inp.rows[(vid, t)]
            lost = [r for r in rows if r.get("result") == "loss"]
            kinds = Counter(inp.kind(r) for r in lost)
            out.append(f"### `{vid}` ({_role(role)}), {t} tier: {len(lost)} loss(es) in {len(rows)} game(s)")
            out.append("")
            if not lost:
                out += ["No lost game.", ""]
                continue
            out += ["Losses by opponent kind: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common()) + ".", ""]
            results = []
            for r in lost:
                try:
                    results.append(LS.label(r, inp.reference))
                except Exception as e:  # noqa: BLE001 - a row the reader cannot read is "not read"
                    results.append({"fid": r.get("fid"), "label": "other", "labels": [], "cause": None,
                                    "causes": [], "missing": [f"rushed / eco_leak / natural_round: field missing "
                                                              f"(reader error {type(e).__name__}: {e})",
                                                              "forecast_wrong: field missing (reader error)"]})
            out += ["How it died (`label`):", ""]
            out += _loss_table(results, [*LS.LABELS, NOT_READ], shown_label, "labels", "label")
            out += ["", "Cause (`cause`):", ""]
            out += _loss_table(results, [*LS.CAUSES, NOT_READ, "none"], shown_cause, "causes", "cause")
            miss = Counter(str(m).split(":")[0] for r in results for m in r.get("missing") or []
                           if "field missing" in str(m))
            if miss:
                out += ["", "Rules not evaluated (field missing), losses: "
                        + ", ".join(f"{k} {v}" for k, v in sorted(miss.items())) + "."]
            out.append("")
    return out


# ---- 4 and 9. seat takeover ------------------------------------------------------------------------------------
class Takeover:
    """The takeover result rows on disk (``positions/results/<version>/<tier>.jsonl``) with ``ok`` judged now
    (``takeover.judge``), and the position index."""

    def __init__(self) -> None:
        self.error: str | None = None
        self.index: list[dict[str, Any]] = []
        self.fixed: list[str] = []
        self.rows: dict[Key, list[dict[str, Any]]] = {}
        self.ok: dict[tuple[str, str, str], bool] = {}
        try:
            from bloonsim.league import takeover as TK
        except Exception as e:  # noqa: BLE001
            self.error = f"takeover.py does not import ({type(e).__name__}: {e})"
            return
        self.TK = TK
        try:
            self.index = TK.load_index()
        except Exception as e:  # noqa: BLE001
            self.error = f"the position index is unreadable ({type(e).__name__}: {e})"
            return
        self.by_pid = TK.by_pid(self.index)
        try:
            self.fixed = TK.fixed_set(self.index) if self.index else []
        except Exception as e:  # noqa: BLE001
            self.fixed = []
            self.error = f"fixed set not computed ({type(e).__name__}: {e})"
        res = TK.positions_dir() / TK.RESULTS
        if res.is_dir():
            for vdir in sorted(p for p in res.iterdir() if p.is_dir()):
                for f in sorted(vdir.glob("*.jsonl")):
                    rows = list(TK.results_of(vdir.name, f.stem).values())
                    if rows:
                        self.rows[(vdir.name, f.stem)] = rows
        self.judge_errors: list[str] = []
        for (vid, t), rows in self.rows.items():
            for r in rows:
                pid = str(r.get("pid"))
                try:
                    self.ok[(vid, t, pid)] = bool(TK.judge(r, self.by_pid.get(pid)))
                except Exception as e:  # noqa: BLE001 - judged not ok, said once
                    self.ok[(vid, t, pid)] = False
                    if len(self.judge_errors) < 3:
                        self.judge_errors.append(f"{pid}: {type(e).__name__}: {e}")

    def tiers_of(self, vid: str) -> list[str]:
        return sorted({t for v, t in self.rows if v == vid}, key=_tier_rank)

    def versions(self) -> list[str]:
        return sorted({v for v, _t in self.rows})

    def timeout(self, r: Mapping[str, Any]) -> bool:
        return bool(r.get("timeout"))

    def dead(self, r: Mapping[str, Any]) -> bool:
        """The bot dead at E where the pro was alive (crashes and timeouts left out)."""
        if r.get("crash") or self.timeout(r):
            return False
        return not bool((r.get("bot_end") or {}).get("alive")) and bool((r.get("pro") or {}).get("alive"))

    def ok_share(self, vid: str) -> tuple[int, int] | None:
        """(ok, judged) over every tier of ``vid`` (timeouts left out), None without rows."""
        n = k = 0
        for t in self.tiers_of(vid):
            for r in self.rows[(vid, t)]:
                if self.timeout(r):
                    continue
                n += 1
                k += 1 if self.ok.get((vid, t, str(r.get("pid")))) else 0
        return (k, n) if n else None


def _band_key(b: str) -> tuple[int, str]:
    return _band_rank(b)


def _takeover_table(tk: Takeover, vid: str, t: str) -> list[str]:
    rows = tk.rows[(vid, t)]
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by[str(r.get("band") or "?")].append(r)

    def line(name: str, rs: Sequence[Mapping[str, Any]]) -> list[Any]:
        judged = [r for r in rs if not tk.timeout(r)]
        ok = [r for r in judged if tk.ok.get((vid, t, str(r.get("pid"))))]
        win = [r for r in judged if r.get("won")]
        lose = [r for r in judged if not r.get("won")]
        okw = sum(1 for r in win if tk.ok.get((vid, t, str(r.get("pid")))))
        okl = sum(1 for r in lose if tk.ok.get((vid, t, str(r.get("pid")))))
        surv = [r for r in lose if r.get("survived") is not None]
        agree = [r for r in judged if (r.get("first_move") or {}).get("agree") is not None]
        return [name, len(rs), f"{len(ok)} ({_pct(len(ok) / len(judged)) if judged else '-'})",
                f"{okw}/{len(win)}" if win else "-", f"{okl}/{len(lose)}" if lose else "-",
                f"{sum(1 for r in surv if r.get('survived'))}/{len(surv)}" if surv else "-",
                sum(1 for r in judged if tk.dead(r)), sum(1 for r in rs if tk.timeout(r)),
                sum(1 for r in rs if r.get("crash")),
                (f"{sum(1 for r in agree if r['first_move']['agree'])}/{len(agree)}" if agree else "-")]

    lines = [line(b, by[b]) for b in sorted(by, key=_band_key)]
    lines.append(line("all", rows))
    return _table(["round band", "positions", "ok (judged now)", "ok, winners' seats", "ok, losers' seats",
                   "survived (losers' seats where he lost 20+ or died)", "dead where the pro lived", "timeouts",
                   "crashes", "first move agrees"], lines)


def _s4_takeover(inp: Inputs, tk: Takeover) -> list[str]:
    out = ["## 4. Seat takeover by round band", "",
           "The bot takes a pro's seat at a round start of his recorded match and plays two rounds against the other "
           "seat's recorded inputs (`bloonsim/league/takeover.py`, design §8). `ok`: alive if he was, lives at least "
           "his - 3, wealth (cash + sell values + income x expected remaining payouts) at least 0.9 x his; judged now "
           "from each row's end state (`takeover.judge`), so rows written under an older measure are judged by the "
           "current one. Timeouts (over the position cap) are left out of `ok` and counted apart; a crash is not ok. "
           "Rows: `positions/results/<version>/<tier>.jsonl`.", ""]
    if tk.error and not tk.index:
        return out + [f"Missing: {tk.error}.", ""]
    usable = 0
    if tk.index:
        try:
            usable = sum(1 for x in tk.index if tk.TK.usable(x))
        except Exception:  # noqa: BLE001
            usable = 0
    out.append(f"Positions built: {len(tk.index)} ({usable} usable); fixed filter set of the verdict: "
               f"{len(tk.fixed)} positions." if tk.index else
               "Missing: no takeover positions built (`tools/league.py takeover build`).")
    if tk.error:
        out.append(f"Note: {tk.error}.")
    if getattr(tk, "judge_errors", None):
        out.append("Rows that could not be judged (counted not ok): " + "; ".join(tk.judge_errors) + ".")
    out.append("")
    shown = [(v, r) for v, r in inp.compared()]
    shown += [(v, "takeover rows only") for v in tk.versions() if v not in [x for x, _ in shown]]
    fixed = set(tk.fixed)
    for vid, role in shown:
        tiers = tk.tiers_of(vid)
        if not tiers:
            out += [f"### `{vid}` ({_role(role)})", "", f"No takeover rows (positions/results/{vid}/ is missing or "
                    "empty).", ""]
            continue
        for t in tiers:
            rows = tk.rows[(vid, t)]
            stored = sum(1 for r in rows if r.get("ok"))
            now = sum(1 for r in rows if tk.ok.get((vid, t, str(r.get("pid")))))
            in_fixed = sum(1 for r in rows if str(r.get("pid")) in fixed)
            out += [f"### `{vid}` ({_role(role)}), {t} tier: {len(rows)} position(s)", "",
                    f"In the current fixed set: {in_fixed} of {len(tk.fixed)}. ok as stored in the rows: {stored}; "
                    f"judged now: {now}.", ""]
            out += _takeover_table(tk, vid, t)
            out.append("")
    return out


def _s9_worse(tk: Takeover) -> list[str]:
    out = ["## 9. Clearly-worse positions", "",
           "Positions where the bot's first move differed in kind from the winner's and run B (the seat's own inputs "
           "up to his first move, then the bot) was played (`takeover run`, never the stage): run A against run B, "
           "and the ones where A was clearly worse (A dead where B lived, or 10 or more lives below B). These are "
           "the agents' work list beside the loss labels.", ""]
    if tk.error and not tk.index:
        return out + [f"Missing: {tk.error}.", ""]
    if not tk.rows:
        return out + ["Missing: no takeover rows (positions/results/ is empty).", ""]
    lines = []
    worse = []
    for (vid, t), rows in sorted(tk.rows.items()):
        withb = [r for r in rows if r.get("b")]
        plays = Counter(str(r.get("play")) for r in withb)
        cw = [r for r in withb if r.get("clearly_worse")]
        differ = sum(1 for r in rows if (r.get("first_move") or {}).get("agree") is False)
        lines.append([f"`{vid}`", t, len(rows), differ, len(withb), plays.get("better", 0), plays.get("equal", 0),
                      plays.get("worse", 0), len(cw)])
        worse += [(vid, t, r) for r in cw]
    out += _table(["version", "tier", "positions", "first move differs", "run B played", "A better", "A equal",
                   "A worse", "clearly worse"], lines)
    out.append("")
    if not worse:
        n_b = sum(int(x[4]) for x in lines)
        out += [("No clearly-worse position." if n_b else
                 "No run B on file (the stage plays run A only; `tools/league.py takeover run` plays B), so nothing "
                 "is judged clearly worse yet."), ""]
        return out
    wl = []
    for vid, t, r in worse:
        fm = r.get("first_move") or {}
        a, b = r.get("bot_end") or {}, (r.get("b") or {}).get("bot_end") or {}
        wl.append([f"`{vid}`", t, r.get("pid"), r.get("map"), r.get("round"), "winner" if r.get("won") else "loser",
                   f"{(fm.get('bot') or {}).get('class')} ({(fm.get('bot') or {}).get('type')})",
                   f"{(fm.get('pro') or {}).get('class')} ({(fm.get('pro') or {}).get('type')})",
                   f"{a.get('lives')}{'' if a.get('alive') else ' dead'}",
                   f"{b.get('lives')}{'' if b.get('alive') else ' dead'}"])
    out += _table(["version", "tier", "position", "map", "round", "seat", "bot's first move", "pro's first move",
                   "A lives at E", "B lives at E"], wl)
    return out + [""]


# ---- 7. sim against live ---------------------------------------------------------------------------------------
#: the live ledger's newest sessions shown
LEDGER_LAST = 5


def _s7_live(inp: Inputs) -> list[str]:
    out = ["## 7. Simulation against live", "",
           "The live ledger (`docs/RESULTS.md`, rewritten by `tools/league.py ledger` from each session's "
           "`reading.md`): totals by core and the newest sessions, beside the champion's league score. The ledger "
           "names the decision core, not a league version, so the plan's check (league says better, live says worse "
           "twice running) cannot be made per version yet.", ""]
    try:
        from bloonsim.league import ledger as LG

        entries = LG.read_all()
        kept = LG.read_live_positions()
    except Exception as e:  # noqa: BLE001
        return out + [f"Missing: the ledger is unreadable ({type(e).__name__}: {e}).", ""]
    champs = inp.champions()
    c = inp.champion or (champs[-1] if champs else None)
    if c and c.get("id"):
        vid = str(c["id"])
        parts = []
        for t in inp.tiers_of(vid):
            ws = [inp.score(vid, t, r) for r in inp.win_rows(vid, t)]
            rec = [r for r in inp.rows[(vid, t)] if inp.kind(r) == SC.RECORDED]
            cells = _strength_cells(ws)
            surv = (f"; survival games {len(rec)}, mean survival score "
                    f"{sum(float(inp.survival(r)['score']) for r in rec) / len(rec):.3f}") if rec else ""
            parts.append(f"{t} tier: win / loss games {cells[0]}, W-D-L {cells[1]}, score {cells[2]} "
                         f"({cells[3]}){surv}")
        out += [f"Champion `{vid}`: " + ("; ".join(parts) if parts else "no game rows") + ".", ""]
    else:
        out += ["No champion yet: no league score to set beside the ledger.", ""]
    if not entries:
        out += ["Missing: no live session with a reading.md.", ""]
    else:
        out += [f"Live ledger: {len(entries)} session(s) with a reading. Totals by core:", ""]
        out += LG.totals_table(entries)
        out += ["", f"The newest {min(LEDGER_LAST, len(entries))}:", ""]
        out += LG.ledger_table(entries[:LEDGER_LAST])
        out.append("")
    out += ["Live positions kept for reproducing a loss, never counted (`game_data/league/live_positions.jsonl`, the "
            "fatal moment of `tools/match_reading.read_match`):", ""]
    if kept is None:
        out += ["Missing: no live_positions.jsonl (`tools/league.py ledger` writes it).", ""]
    elif not kept:
        out += ["The file is empty: no live loss.", ""]
    else:
        out += _table(["session", "date", "map", "trace", "fatal tick", "round", "moment", "lives lost", "died"],
                      [[f"`{x.get('session')}`", x.get("date"), x.get("map"), x.get("trace") or
                        f"none ({x.get('from') or x.get('error') or '-'})", x.get("fatal_tick"), x.get("fatal_round"),
                        x.get("fatal_id") or (x.get("error") or "-"), x.get("lives_lost"), x.get("died")]
                       for x in kept])
        out.append("")
    return out


# ---- 8. scorecard ------------------------------------------------------------------------------------------------
def _sc_fmt(v: Any) -> str:
    from bloonsim.league.scorecard import _fmt as f

    return f(v)


def _sc_cell(e: Mapping[str, Any]) -> str:
    """One version's cell of the side-by-side table: status, d, games."""
    d = e.get("d")
    return f"{e.get('status')}" + (f", d {d:.2f}" if isinstance(d, (int, float)) else "") + f" (n {e.get('n')})"


def _s8_scorecard(inp: Inputs, tk: Takeover) -> list[str]:
    try:
        from bloonsim.league import scorecard as SCC
    except Exception as e:  # noqa: BLE001
        return ["## 8. Scorecard against the winners' range", "",
                f"Missing: scorecard.py does not import ({type(e).__name__}: {e}).", ""]
    rounds = SCC.PRINT_ROUNDS
    out = ["## 8. Scorecard against the winners' range", "",
           "The pro scorecard (`bloonsim/league/scorecard.py`, `card`): each line of the bot's league games (crash "
           "rows left out) beside the winners' range (p25-p75 of the winning seats of the pool's records, "
           "`reference.json`, split `all`). Per round line: the bot's median over the games that reached the round; "
           "`d` = mean distance outside the band on the worse side in band widths; status inside / below / above / "
           "mixed. `gated` = the line counts in the verdict's scorecard stage (lines with a known better direction "
           "only). The play line is the seat-takeover ok share (section 4).", ""]
    if inp.reference is None:
        out += ["Missing: no reference.json (`tools/league.py reference`): bot values only, no winners' range.", ""]
    vs = [(v, r) for v, r in inp.compared() if inp.tiers_of(v)]
    if not vs:
        return out + ["No game rows.", ""]
    tiers = sorted({t for v, _r in vs for t in inp.tiers_of(v)}, key=_tier_rank)
    for t in tiers:
        cards = [(v, r, SCC.card([x for x in inp.rows[(v, t)]], inp.reference)) for v, r in vs if (v, t) in inp.rows]
        if not cards:
            continue
        out += [f"### {t} tier, side by side", ""]
        head = ["area", "line", "better", "gated"] + [f"`{v}` ({_role(r)}), {len(inp.rows[(v, t)])} games"
                                                      for v, r, _c in cards]
        lines = []
        for i, (area, line, _kind) in enumerate(SCC.LINES):
            e0 = cards[0][2][i]
            lines.append([area, line, e0["better"], "yes" if e0.get("gated") else "no",
                          *[_sc_cell(c[i]) for _v, _r, c in cards]])
        play = []
        for v, _r, _c in cards:
            s = tk.ok_share(v)
            play.append(f"ok {s[0]}/{s[1]} ({_pct(s[0] / s[1])})" if s else "no takeover rows")
        lines.append(["play", "takeover ok share", "high", "no", *play])
        out += _table(head, lines)
        out.append("")
        for v, r, c in cards:
            out += [f"#### `{v}` ({_role(r)}), {t} tier: bot median [winners p25-p75] per round (`<` below, `>` "
                    "above)", ""]
            dl = []
            for e in c:
                if e["kind"] == "round":
                    cells = []
                    for rr in rounds:
                        x = (e.get("rounds") or {}).get(rr)
                        if not x:
                            cells.append("-")
                            continue
                        mark = {"below": "< ", "above": "> "}.get(str(x.get("side")), "")
                        band = (f"[{_sc_fmt(x.get('p25'))}-{_sc_fmt(x.get('p75'))}]" if x.get("p25") is not None
                                else "[no ref]")
                        cells.append(f"{mark}{_sc_fmt(x.get('bot'))} {band}")
                elif e["kind"] == "scalar":
                    cl = e.get("cell") or {}
                    band = f"[{_sc_fmt(cl.get('p25'))}-{_sc_fmt(cl.get('p75'))}]" if cl else "[no ref]"
                    cells = [f"per game: {_sc_fmt(e.get('value'))} {band}" if e.get("value") is not None else "-"]
                    cells += ["" for _ in rounds[1:]]
                else:
                    cells = []
                    for rr in rounds:
                        x = (e.get("rounds") or {}).get(rr)
                        cells.append(f"{_sc_fmt(x.get('bot'))} vs {_sc_fmt(x.get('winners'))}" if x else "-")
                d = e.get("d")
                miss = f"{e['missing_rows']} ({e['missing']})" if e.get("missing_rows") else "-"
                dl.append([e["line"], "yes" if e.get("gated") else "no", e["n"],
                           f"{d:.2f}" if isinstance(d, (int, float)) else "-", e["status"], *cells, miss])
            out += _table(["line", "gated", "games", "d", "status", *[f"r{x}" for x in rounds],
                           "rows lacking the field"], dl)
            out.append("")
    return out


def _s10_crashes(inp: Inputs) -> list[str]:
    out = ["## 10. Crashes", "",
           "Games of any version that ended in an exception (counted as a loss): the version, tier, fixture, map and "
           "the error's first line.", ""]
    crashes = [(v, t, r) for (v, t), rows in sorted(inp.rows.items()) for r in rows if r.get("crash")]
    if not inp.rows:
        return out + ["No game rows.", ""]
    total = sum(len(rs) for rs in inp.rows.values())
    if not crashes:
        return out + [f"No crash in {total} games.", ""]
    out.append(f"{len(crashes)} crash(es) in {total} games.")
    out.append("")
    lines = [[f"`{v}`", t, r.get("fid") or "-", r.get("map") or "-", str(r["crash"]).splitlines()[0][:200]]
             for v, t, r in crashes[:MAX_CRASH_LINES]]
    out += _table(["version", "tier", "fixture", "map", "error"], lines)
    if len(crashes) > MAX_CRASH_LINES:
        out.append(f"... and {len(crashes) - MAX_CRASH_LINES} more.")
    return out + [""]


def _short(x: Any, n: int = 160) -> str:
    if x is None:
        return "-"
    s = x if isinstance(x, str) else json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)
    return s if len(s) <= n else s[: n - 3] + "..."


def _s11_queue(inp: Inputs) -> list[str]:
    out = ["## 11. Queue and verdict log", ""]
    out += ["Challengers waiting to be played (oldest first; the file name starts with the time it was submitted):", ""]
    if inp.queue:
        out += _table(["queue file", "version"], [[stem, f"`{q.get('id', '?')}`"] for stem, q in inp.queue])
    else:
        out.append("The queue is empty (no files in queue/).")
    out += ["", "Every submitted version with its status, the stage it reached and its verdict as the league wrote it:",
            ""]
    if inp.versions:
        lines = []
        for vid, v in sorted(inp.versions.items()):
            games: Any = sum(len(inp.rows.get((vid, t), [])) for t in inp.tiers_of(vid))
            if inp.not_counted.get(vid):
                games = f"{inp.not_counted[vid]} (not counted: stale)"
            lines.append([f"`{vid}`", v.get("bot") or "-", "yes" if v.get("baseline") else "no", v.get("status") or "-",
                          v.get("stage") or "-", games, _short(v.get("verdict"))])
        out += _table(["version", "bot", "baseline", "status", "stage", "games", "verdict"], lines)
    else:
        out.append("No version files (versions/ is missing or empty).")
    out += ["", "Promotions, in order (history.jsonl):", ""]
    if inp.history:
        lines = [[k, f"`{h.get('id', '?')}`" + _how_named(h), h.get("promoted_at") or "-",
                  f"`{h['previous']}`" if h.get("previous")
                  else "-", _short(h.get("verdict"))] for k, h in enumerate(inp.history)]
        out += _table(["#", "version", "promoted", "replaced", "verdict"], lines)
    else:
        out.append("No promotion yet (no history.jsonl).")
    return out + [""]


#: the §3 measures of a band, in the order shown (others found in the file follow, sorted)
VALIDITY_COLS = ("n", "seat_bands", "survive_agreement", "death_agreement", "lives_error", "spend_ratio",
                 "base_survive_agreement", "base_death_agreement", "not_worse_than_base", "trusted")


def _fmt(x: Any) -> str:
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, float):
        return f"{x:.3f}" if abs(x) < 100 else f"{x:.0f}"
    if isinstance(x, (list, tuple)):
        return ", ".join(str(i) for i in x) or "-"
    return "-" if x is None else _short(x, 60)


def _band_rank(b: str) -> tuple[int, str]:
    head = b.split("-")[0].rstrip("+")
    return (int(head), b) if head.isdigit() else (1 << 20, b)


def _s12_validity(inp: Inputs) -> list[str]:
    out = ["## 12. Opponent validity", "",
           "The reacting seat checked on real data (`tools/league.py validity`, pro against pro, "
           "`docs/league/DESIGN_OPPONENT.md` §3): per round band the agreement with what the real player did, whether "
           "the band is trusted, and how many seats are trusted in it. Wins count only when bands 1-5, 6-10 and 11-15 "
           "are trusted; a kill counts only in a band where its seat is trusted.", ""]
    v = inp.validity
    vfile = inp.validity_file
    try_file = False
    if v is None:
        out += [f"Missing: no validity.json ({inp.validity_file}); no validity run is installed, so no band is "
                "trusted, wins are not trusted, and the verdict runs on survival games and positions only.", ""]
        tries = sorted(inp.dir.glob("validity_full_try*.json"), key=lambda p: (p.stat().st_mtime, p.name))
        v = SC.load_validity(tries[-1]) if tries else None
        if v is None:
            return out
        vfile, try_file = tries[-1], True
        out += [f"**NOT INSTALLED**: the newest try run `{vfile.name}` is shown below for reading only; nothing in "
                "this report or the verdict reads it.", ""]
    if SC.is_stub(v):
        out += [f"**{SC.STUB_BANNER}**: written by `tools/league.py validity-stub` ({v.get('note')}); the table below "
                "is not a validity run.", ""]
    at = v.get("at") or v.get("date") or v.get("created") or v.get("written_at")
    if at is None:
        try:
            at = _dt.datetime.fromtimestamp(vfile.stat().st_mtime, tz=_dt.timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC (file date)")
        except OSError:
            at = "-"
    tb = SC.trusted_bands(v)
    out.append(f"Run: {at}. " + ("Would trust wins if installed: " if try_file else "Wins trusted: ")
               + f"{'yes' if SC.wins_trusted(v) else 'no'}; trusted bands: "
               f"{', '.join(sorted(tb, key=_band_rank)) or 'none'}.")
    out.append("")
    bands = SC.band_table(v)
    if try_file:
        # the try file's own seats (the pool's win_bands come from the installed file only)
        seats_in = Counter(b for s in inp.seats for b in (SC.seat_win_bands(v, s) or []))
    else:
        seats_in = Counter(b for s in inp.seats.values() for b in (s.get("win_bands") or []))
    if not bands:
        out += ["Missing: validity.json has no per-band table (`bands`).", ""]
    else:
        keys = [k for k in VALIDITY_COLS if any(k in row for row in bands.values())]
        keys += sorted({k for row in bands.values() for k, x in row.items()
                        if k not in keys and k != "band" and not isinstance(x, (dict, list))})
        lines = [[b, *[_fmt(bands[b].get(k)) for k in keys], seats_in.get(b, 0)]
                 for b in sorted(bands, key=_band_rank)]
        out += _table(["band", *keys, "seats trusted"], lines)
        out.append("")
        fails = [(b, bands[b].get("fix") or bands[b].get("names") or bands[b].get("failing"))
                 for b in sorted(bands, key=_band_rank) if not bands[b].get("trusted")]
        fails = [(b, f) for b, f in fails if f]
        if fails:
            out += ["What the failing bands name to fix:", ""] + [f"- {b}: {_short(f, 200)}" for b, f in fails] + [""]
    if not inp.pool:
        out += ["Missing: no pool/pool.json, so the trusted seats per band cannot be counted.", ""]
    elif try_file:
        n = len(inp.seats)
        no_band = sum(1 for s in inp.seats if not SC.seat_win_bands(v, s))
        out += [f"Seats with no trusted band in this try run: {no_band} of {n}.", ""]
    else:
        n = len(inp.seats)
        no_band = sum(1 for s in inp.seats.values() if not s.get("win_bands"))
        out += [f"Seats with no trusted band (survival games only): {no_band} of {n}.", ""]
    return out


def _s13_kills(inp: Inputs) -> list[str]:
    out = ["## 13. Kills", "",
           "Games against a reacting seat that ended in his death, by round: confirmed (the bot also beat the strongest "
           "reaction, score 1), unconfirmed (trusted band, confirm game not won or not played: a half) and untrusted "
           "(a band where the seat is not trusted: a half), beside the round the pool's losers really died "
           "(`death_round_q`: p10 / p50 of the final round of the seats that lost by lives). A median confirmed-kill "
           "round below that p10 is flagged `OPPONENT SUSPECT` (`docs/league/DESIGN_OPPONENT.md` §2.5).", ""]
    dq = (inp.pool or {}).get("death_round_q") if inp.pool else None
    if not inp.pool:
        out += ["Missing: no pool/pool.json, so there is no `death_round_q` to compare with.", ""]
    elif not dq:
        out += ["Missing: pool.json has no `death_round_q` (built before it existed: rebuild with "
                "`tools/league.py pool`).", ""]
    else:
        out += [f"Recorded death rounds of the pool's losers: p10 {dq.get('p10')}, p50 {dq.get('p50')} "
                f"({dq.get('n')} seats).", ""]
    vids, note = inp.reported()
    if not vids:
        return out + ["Missing: no game rows.", ""]
    out += [note, ""]
    for vid in vids:
        for t in inp.tiers_of(vid):
            react = [r for r in inp.rows[(vid, t)] if inp.kind(r) == SC.REACTING]
            out.append(f"### `{vid}`, {t} tier")
            out.append("")
            if not react:
                out += ["Missing: no `pro_reacting` rows of this version (it played recorded seats only, or its "
                        "games are league-game/1 rows from before the reacting seat).", ""]
                continue
            by_round: dict[Any, Counter] = defaultdict(Counter)
            confirmed_rounds: list[int] = []
            for r in react:
                fs = inp.final(vid, t, r)
                k = fs.get("kill")
                if not k:
                    continue
                kind = {"kill": "confirmed", "kill_unconfirmed": "unconfirmed",
                        "kill_untrusted": "untrusted"}.get(fs["kind"], fs["kind"])
                by_round[(int(k.get("round") or 0), k.get("band"))][kind] += 1
                if kind == "confirmed":
                    confirmed_rounds.append(int(k.get("round") or 0))
            total = sum(sum(c.values()) for c in by_round.values())
            kinds = Counter()
            for c in by_round.values():
                kinds.update(c)
            out.append(f"{total} kill(s) in {len(react)} reacting game(s) (confirmed {kinds.get('confirmed', 0)}, "
                       f"unconfirmed {kinds.get('unconfirmed', 0)}, untrusted {kinds.get('untrusted', 0)}); "
                       f"{len(inp.confirm.get((vid, t), []))} confirm game(s) on file.")
            out.append("")
            if by_round:
                lines = [[rnd, band, c.get("confirmed", 0), c.get("unconfirmed", 0), c.get("untrusted", 0)]
                         for (rnd, band), c in sorted(by_round.items())]
                out += _table(["round", "band", "confirmed", "unconfirmed", "untrusted"], lines)
                out.append("")
            if not confirmed_rounds:
                out += ["No confirmed kill: the suspect check needs one.", ""]
                continue
            med = S.quantiles(confirmed_rounds, (0.5,))[0]  # type: ignore[index]
            p10 = (dq or {}).get("p10")
            if p10 is None:
                out += [f"Median confirmed-kill round {med}; no `death_round_q` to compare with.", ""]
            elif med < float(p10):
                out += [f"**OPPONENT SUSPECT**: median confirmed-kill round {med} is below the recorded p10 {p10} of "
                        "the pool's losers.", ""]
            else:
                out += [f"Median confirmed-kill round {med}, not below the recorded p10 {p10}.", ""]
    return out


# ------------------------------------------------------------------------------------------------------------------
def build_report(extra: Sequence[str | Path] = ()) -> str:
    """The report's text (module docstring)."""
    inp = Inputs(extra)
    tk = Takeover()
    parts = [_header(inp), _s1_strength(inp), _s2_results(inp), _s3_losses(inp), _s4_takeover(inp, tk),
             _s5_forecast(inp), _s6_health(inp), _s7_live(inp), _s8_scorecard(inp, tk), _s9_worse(tk),
             _s10_crashes(inp), _s11_queue(inp), _s12_validity(inp), _s13_kills(inp)]
    return "\n".join(line for part in parts for line in part).rstrip() + "\n"


def write_report(extra: Sequence[str | Path] = ()) -> Path:
    """Write ``game_data/league/REPORT.md`` and return its path. ``extra``: row files read besides ``games/``."""
    out = paths.path(paths.REPORT)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = build_report(extra)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out)
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py report", description="Write game_data/league/REPORT.md.")
    ap.add_argument("--rows", action="append", default=[], metavar="PATH",
                    help="an extra game-row file to read besides games/ (repeatable)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if SC.is_stub(SC.load_validity()):
        print(SC.validity_text())  # starts with the stub banner
    out = write_report(a.rows)
    print(f"wrote {out}")
    return 0


def _first_farm_tick(r: Mapping[str, Any]) -> int | None:
    ts = [int(a[0]) for a in r.get("actions") or [] if len(a) > 2 and a[1] == "PlaceTower" and a[2] == "BananaFarm"
          and a[5] is not False]
    return min(ts) if ts else None


def _spikes(r: Mapping[str, Any], before_tick: int) -> str:
    acts = [a for a in r.get("actions") or [] if len(a) > 2 and a[1] == "ActivatePower"
            and str(a[2] or "") == "TrackPower_RedHotSpikes"]
    early = [a for a in acts if int(a[0]) <= before_tick]
    if not acts:
        return "no spikes"
    return (f"spikes at {', '.join(str(a[0]) + ('' if a[5] is not False else ' refused') for a in early)}"
            if early else f"no opening spikes (first at {acts[0][0]})")


def main_rows(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py rows --version ID [--tier fast] [--confirm] [--facts]``: one line per played row: fixture,
    opponent kind, result, raw score, final score and its kind (``scoring.py``), the kill block and the survival
    block. ``--confirm``: the confirm games file. ``--facts``: also round, lives, the first farm tick (when the loadout
    has a farm), the opening spikes (a Red Hot Spikes use in rounds 1-2, :func:`_opening_end`), the actions refused for
    cash, the held-back share, and the crash text."""
    ap = argparse.ArgumentParser(prog="tools/league.py rows", description="A version's rows with their scores.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--confirm", action="store_true", help="the confirm games file")
    ap.add_argument("--facts", action="store_true", help="what the bot did, per game")
    a = ap.parse_args(list(argv) if argv is not None else None)
    from bloonsim.league import verdict as VD

    ctx = VD.Context()
    f = paths.path(paths.GAMES, a.version, f"{a.tier}{CONFIRM_SUFFIX if a.confirm else '.jsonl'}")
    rows = read_rows(f)
    conf = {} if a.confirm else VD.by_key(read_rows(paths.path(paths.GAMES, a.version, f"{a.tier}{CONFIRM_SUFFIX}")),
                                          a.tier)
    print(f"{f}: {len(rows)} row(s); validity: {SC.validity_text(ctx.validity, read=False)}")
    for r in rows:
        fid = str(r.get("fid"))
        c = conf.get((fid, str(r.get("tier"))))
        fs = SC.final_score(r, c, ctx.seat(r))
        ss = SC.survival_score(r, ctx.reference)
        score = SC.fixture_score(r, c, ctx.seat(r), ctx.reference)
        kind = ss["kind"] if SC.fixture_kind(fid) == SC.RECORDED else fs["kind"]
        line = (f"{fid} [{r.get('opp_kind')}] {r.get('result')} raw {SC.raw_score(r)} final {score} ({kind})"
                + (f"; kill {json.dumps(fs['kill'], sort_keys=True)}" if fs.get("kill") else "; kill -")
                + (f"; confirm {c.get('result')} ({c.get('reason')}, round {c.get('end_round')})" if c else "")
                + f"; survival {json.dumps({k: ss[k] for k in ('alive', 'lives_lost', 'start_lives', 'econ_share', 'econ_rounds', 'score', 'kind')}, sort_keys=True)}")
        print(line)
        if a.facts:
            c_ = r.get("counts") or {}
            dec, held = int(c_.get("decisions") or 0), int(c_.get("held_back") or 0)
            cash = sum(int(v) for k, v in (c_.get("refused_by") or {}).items() if "cash" in str(k).lower())
            farm = ("BananaFarm" in (r.get("bot_towers") or []))
            fft = _first_farm_tick(r) if farm else None
            lv = r.get("lives") or [None, None]
            share = f"{100.0 * held / (dec + held):.1f} %" if dec + held else "-"
            print(f"    {r.get('map')} {r.get('bot_towers')} round {r.get('end_round')} tick {r.get('end_tick')} lives "
                  f"{lv[0]}-{lv[1]} ({r.get('reason')}); "
                  + (f"first farm tick {fft}; " if farm else "no farm in the loadout; ")
                  + f"{_spikes(r, _opening_end(r))}; refused for cash {cash} (all refused {c_.get('refused')}: "
                  f"{c_.get('refused_by')}); held back {held} of {dec + held} decision points ({share}); digest "
                  f"{str(r.get('digest'))[:16]}")
            if r.get("crash"):
                print(f"    crash: {str(r['crash'])[:600]}")
    return 0


#: the opening when the row has no per-round rows: this many ticks
OPENING_TICKS = 1800


def _opening_end(r: Mapping[str, Any]) -> int:
    """The last sampled tick of round 2 (the opening is rounds 1-2), else :data:`OPENING_TICKS`."""
    ts = [int(x["tick"]) for x in r.get("rounds") or [] if isinstance(x, Mapping) and int(x.get("r") or 0) <= 2
          and x.get("tick") is not None]
    return max(ts) if ts else OPENING_TICKS


__all__ = ["build_report", "main", "main_rows", "write_report"]
