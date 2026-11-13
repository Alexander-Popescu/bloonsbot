"""The live ledger, ``docs/RESULTS.md`` (``docs/league/DESIGN.md`` §10 M1-C, ``docs/PLAN_2026-11-12_LEAGUE.md`` §4.1
item 7), and the kept live positions, ``game_data/league/live_positions.jsonl``.

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py ledger [--no-positions]

**Ledger.** One line per live session folder ``<main checkout>/game_data/live_sessions/*/`` that holds a
``reading.md`` (the match reading ``tools/match_reading.py`` wrote at the end of the session, or an operator's reading
built on it), newest first, with the totals by core at the top. Every field is read from the reading's text and from
nothing else; a field the reading does not carry is "not read":

* session: the folder name; the session id: the reading's ``session `<id>``` (or the header comment's);
* date: the session id's date (``YYYYMMDDTHHMMSSZ``), else the header comment's date, else a ``(YYYY-MM-DD)`` in the
  title;
* core: ``tables`` when the reading says the decision log holds ``tables/1`` rows (``match_reading.tables_note``);
  ``search`` when it shows a decision row of the moments (``N decision rows from ...``, N > 0: the reading reads
  ``search/1`` rows only); else not read;
* map: ``* Map **<name>**``; when the reading failed, the trace name it names (``btdb_<date>_<time>_<map>_<mode>_m1``),
  marked ``(trace name)``;
* result and round: ``Result for us: **<result>** ...; rounds reached <N>``;
* loss label: the classification's ``Class: **<class>**`` (with ``(from logs only)`` when the reading says so), for a
  loss only.

The file is rewritten whole; the ledger lines are the machine part (between the ``ledger:begin`` / ``ledger:end``
markers).

**Live positions** (``--no-positions`` skips them). The three newest live losses of the ledger with a trace or a
session log: ``{session, session_id, date, map, trace, fatal_tick, fatal_round, fatal_id, lives_lost, died,
from}`` with the fatal moment of ``tools/match_reading.read_match(session=<folder>, sim=False)`` (``fatal``:
``fatal_moment`` of its moments, trace ticks; ``trace`` None when it read the logs alone). They are kept for
reproducing a loss and never counted anywhere (``report.py`` lists them in section 7).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from bloonsim.league import paths

NOT_READ = "not read"
#: the reading's file name in a session folder
READING = "reading.md"
#: the ledger file, relative to the repository the code runs from
RESULTS_MD = Path("docs") / "RESULTS.md"
#: the kept live positions, in the league dir
LIVE_POSITIONS = "live_positions.jsonl"
#: how many of the newest live losses are kept
KEEP_LOSSES = 3
BEGIN, END = "<!-- ledger:begin -->", "<!-- ledger:end -->"

_SESSION_ID = re.compile(r"(\d{8}T\d{6}Z-[0-9a-f]{4,})")
_COMMENT = re.compile(r"<!-- written by .*? at the end of session (\S+?), (\d{4}-\d{2}-\d{2})T")
_TITLE_DATE = re.compile(r"^# .*\((\d{4}-\d{2}-\d{2})\)", re.M)
_MAP = re.compile(r"^\* Map \*\*([^*]+)\*\*", re.M)
_RESULT = re.compile(r"Result for us: \*\*(\w+)\*\*[^\n]*?rounds reached (\w+)")
_RESULT_ONLY = re.compile(r"Result for us: \*\*(\w+)\*\*")
_CLASS = re.compile(r"Class: \*\*(\w+)\*\*( \(from logs only\))?")
_TABLES = re.compile(r"The decision log holds (\d+) `tables/1` rows")
_DEC_ROWS = re.compile(r"\): (\d+) decision rows? from ")
_FAILED = re.compile(r"^> The reading failed: (.*)$", re.M)
_TRACE = re.compile(r"with the trace `(btdb_\d{8}_\d{6}_(.+?)_(Arena|Battle|[A-Z][A-Za-z]*)_m\d+\.btrace)`")


def repo_root() -> Path:
    """The repository this code runs from (a worktree or the main checkout)."""
    return Path(__file__).resolve().parents[2]


def sessions_dir() -> Path:
    return paths.main_checkout() / "game_data" / "live_sessions"


def results_md() -> Path:
    return repo_root() / RESULTS_MD


def live_positions_path() -> Path:
    return paths.path(LIVE_POSITIONS)


# ------------------------------------------------------------------------------------------------------------------
# reading one reading.md
# ------------------------------------------------------------------------------------------------------------------
def read_reading(sdir: Path) -> dict[str, Any] | None:
    """The ledger entry of one session folder (module docstring), None without a ``reading.md``."""
    p = Path(sdir) / READING
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    e: dict[str, Any] = {"session": Path(sdir).name, "session_id": None, "date": NOT_READ, "core": NOT_READ,
                         "map": NOT_READ, "result": NOT_READ, "round": NOT_READ, "label": NOT_READ, "failed": None,
                         "sort": ""}
    cm = _COMMENT.search(text)
    sid = None
    m = re.search(r"[Ss]ession `(\d{8}T\d{6}Z-[0-9a-f]{4,})`", text)
    if m:
        sid = m.group(1)
    elif cm and _SESSION_ID.fullmatch(cm.group(1)):
        sid = cm.group(1)
    e["session_id"] = sid
    if sid:
        d = sid[:8]
        e["date"] = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
        e["sort"] = sid
    elif cm:
        e["date"] = cm.group(2)
        e["sort"] = cm.group(2).replace("-", "")
    else:
        tm = _TITLE_DATE.search(text)
        if tm:
            e["date"] = tm.group(1)
            e["sort"] = tm.group(1).replace("-", "")
    fm = _FAILED.search(text)
    if fm:
        e["failed"] = fm.group(1).strip()[:200]
    tb = _TABLES.search(text)
    if tb:
        e["core"] = "tables"
    elif any(int(x) > 0 for x in _DEC_ROWS.findall(text)):
        e["core"] = "search"
    mm = _MAP.search(text)
    if mm:
        e["map"] = mm.group(1).strip()
    else:
        tr = _TRACE.search(text)
        if tr:
            e["map"] = f"{tr.group(2)} (trace name)"
    rm = _RESULT.search(text)
    if rm:
        e["result"], e["round"] = rm.group(1), rm.group(2)
    else:
        r1 = _RESULT_ONLY.search(text)
        if r1:
            e["result"] = r1.group(1)
    if e["result"] == "loss":
        c = _CLASS.search(text)
        if c:
            e["label"] = c.group(1) + (" (from logs only)" if c.group(2) else "")
    elif e["result"] != NOT_READ:
        e["label"] = "-"
    return e


def read_all(root: Path | None = None) -> list[dict[str, Any]]:
    """Every session folder's entry, newest first (session id, else date; the folder name breaks ties)."""
    root = Path(root) if root is not None else sessions_dir()
    out = []
    if not root.is_dir():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        e = read_reading(d)
        if e is not None:
            out.append(e)
    out.sort(key=lambda e: (e["sort"], e["session"]), reverse=True)
    return out


def without_reading(root: Path | None = None) -> list[str]:
    """Session folders with no ``reading.md`` (not in the ledger: nothing to read a field from)."""
    root = Path(root) if root is not None else sessions_dir()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and not (p / READING).is_file())


def totals(entries: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per core (most sessions first): sessions, wins, losses, other results, mean round reached."""
    by: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        by.setdefault(e["core"], []).append(e)
    out = []
    for core, es in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        rounds = [int(e["round"]) for e in es if str(e["round"]).isdigit()]
        res = Counter(e["result"] for e in es)
        out.append({"core": core, "sessions": len(es), "wins": res.get("win", 0), "losses": res.get("loss", 0),
                    "other": len(es) - res.get("win", 0) - res.get("loss", 0),
                    "mean_round": round(sum(rounds) / len(rounds), 1) if rounds else None,
                    "labels": Counter(e["label"] for e in es if e["result"] == "loss")})
    return out


# ------------------------------------------------------------------------------------------------------------------
# docs/RESULTS.md
# ------------------------------------------------------------------------------------------------------------------
def _cell(x: Any) -> str:
    return str(x).replace("|", "/").replace("\n", " ")


def totals_table(entries: Sequence[dict[str, Any]]) -> list[str]:
    head = ["core", "sessions", "wins", "losses", "other result", "mean round reached", "loss labels"]
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    for t in totals(entries):
        labels = ", ".join(f"{k} {v}" for k, v in t["labels"].most_common()) or "-"
        lines.append("| " + " | ".join(_cell(c) for c in (t["core"], t["sessions"], t["wins"], t["losses"], t["other"],
                                                          "-" if t["mean_round"] is None else t["mean_round"],
                                                          labels)) + " |")
    return lines


def ledger_table(entries: Sequence[dict[str, Any]]) -> list[str]:
    head = ["session", "date", "core", "map", "result", "round", "loss label"]
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    for e in entries:
        res = e["result"] + (" (reading failed)" if e["failed"] and e["result"] == NOT_READ else "")
        lines.append("| " + " | ".join(_cell(c) for c in (f"`{e['session']}`", e["date"], e["core"], e["map"], res,
                                                          e["round"], e["label"])) + " |")
    return lines


def results_text(entries: Sequence[dict[str, Any]], no_reading: Sequence[str] = ()) -> str:
    L = ["# Live results", "",
         "Every live match, one line per session folder under `game_data/live_sessions/` that holds a `reading.md`, "
         "newest first. Written by `tools/league.py ledger` (`bloonsim/league/ledger.py`) from the readings alone: "
         "a field a reading does not carry is \"not read\". Core: `tables` when the reading says the decision log "
         "holds `tables/1` rows, `search` when it shows `search/1` decision rows at a moment, else not read. Loss "
         "label: the reading's classification (`tools/match_reading.py` section 6), for a loss only. The positions of "
         "the newest losses are kept in `game_data/league/live_positions.jsonl` for reproducing a loss; they are "
         "never counted.", "",
         f"{len(entries)} session(s) with a reading.", "", "## Totals by core", ""]
    L += totals_table(entries)
    L += ["", "## Sessions", "", BEGIN]
    L += ledger_table(entries)
    L += [END, ""]
    failed = [e for e in entries if e["failed"]]
    if failed:
        L += ["Readings that failed (their fields are not read):", ""]
        L += [f"- `{e['session']}`: {e['failed']}" for e in failed]
        L.append("")
    if no_reading:
        L += ["Session folders without a `reading.md` (not in the ledger; some are not matches): "
              + ", ".join(f"`{s}`" for s in no_reading) + ".", ""]
    return "\n".join(L)


def write_results(entries: Sequence[dict[str, Any]], out: Path | None = None,
                  no_reading: Sequence[str] = ()) -> Path:
    out = Path(out) if out is not None else results_md()
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(results_text(entries, no_reading), encoding="utf-8")
    tmp.replace(out)
    return out


# ------------------------------------------------------------------------------------------------------------------
# live positions
# ------------------------------------------------------------------------------------------------------------------
def _match_reading() -> Any:
    """``tools/match_reading.py`` of this repository."""
    p = repo_root() / "tools" / "match_reading.py"
    spec = importlib.util.spec_from_file_location("_ledger_match_reading", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _rel(p: Any) -> str | None:
    if not p:
        return None
    q = Path(str(p))
    try:
        return str(q.resolve().relative_to(paths.main_checkout().resolve()))
    except ValueError:
        return str(q)


def live_position(e: dict[str, Any], mr: Any = None) -> dict[str, Any]:
    """One kept live position (module docstring); a reading failure is the line's ``error``."""
    mr = mr if mr is not None else _match_reading()
    sdir = sessions_dir() / e["session"]
    out: dict[str, Any] = {"session": e["session"], "session_id": e["session_id"], "date": e["date"], "map": e["map"],
                           "trace": None, "fatal_tick": None, "fatal_round": None, "fatal_id": None,
                           "lives_lost": None, "died": None, "from": None, "counted": False}
    try:
        R = mr.read_match(session=sdir, sim=False)
    except Exception as x:  # noqa: BLE001 - the line says why
        out["error"] = f"{type(x).__name__}: {x}"[:300]
        return out
    out["trace"] = _rel(R.get("trace"))
    out["from"] = "session logs" if R.get("logs_only") else "trace"
    f = R.get("fatal")
    if f is None:
        out["error"] = "no fatal moment (no rush or leak against the bot)"
        return out
    out.update(fatal_tick=f.get("tick"), fatal_round=f.get("round"), fatal_id=f.get("id"),
               lives_lost=f.get("lives_lost"), died=bool(f.get("died")))
    return out


def write_live_positions(entries: Sequence[dict[str, Any]], k: int = KEEP_LOSSES) -> tuple[Path, list[dict]]:
    """The ``k`` newest losses of the ledger (``entries`` newest first) read with ``read_match``; written whole."""
    mr = _match_reading()
    lines = [live_position(e, mr) for e in [e for e in entries if e["result"] == "loss"][:k]]
    p = live_positions_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in lines), encoding="utf-8")
    tmp.replace(p)
    return p, lines


def read_live_positions() -> list[dict[str, Any]] | None:
    """The kept live positions (None when the file is missing)."""
    p = live_positions_path()
    if not p.is_file():
        return None
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


# ------------------------------------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py ledger",
                                 description="Rewrite docs/RESULTS.md from the live sessions' readings.")
    ap.add_argument("--no-positions", action="store_true",
                    help="do not rewrite game_data/league/live_positions.jsonl (it reads the traces)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    entries = read_all()
    out = write_results(entries, no_reading=without_reading())
    print(f"wrote {out}: {len(entries)} session(s) with a reading ({sessions_dir()})")
    for line in totals_table(entries):
        print(line)
    if not a.no_positions:
        p, kept = write_live_positions(entries)
        print(f"wrote {p}: {len(kept)} live loss position(s), kept for reproducing a loss, never counted")
        for x in kept:
            print(f"  {x['session']} {x['date']} {x['map']}: trace {x['trace']} fatal tick {x['fatal_tick']} "
                  f"round {x['fatal_round']} ({x['fatal_id']}, lost {x['lives_lost']}, died {x['died']}, from "
                  f"{x['from']})" + (f"; error {x['error']}" if x.get("error") else ""))
    return 0


__all__ = ["live_position", "main", "read_all", "read_live_positions", "read_reading", "results_text", "totals",
           "write_live_positions", "write_results"]
