"""The league's scores (``docs/league/DESIGN_OPPONENT.md`` §2.3-§2.5, §4): the only place a game row becomes a score.

Three functions, and nothing else in the league computes a score (``verdict.py``, ``runner.py`` and ``report.py``
call them):

* :func:`survival_score` (§2.3): a game against a recorded seat (``pro_recorded``, fixture ``"<match>/<slot>~s"``).
  0 if the bot died; else ``0.5 + 0.25 x (1 - lives lost / starting lives) + 0.25 x E``, E = the share of the rounds
  from round :data:`ECON_FROM_ROUND` in which ``b_income`` is at least the winners' median income of that round
  (``reference.json`` ``splits.all.lines.income[<round>].p50``).
* :func:`final_score` (§2.4): a game against a reacting seat (``pro_reacting``, fixture ``"<match>/<slot>#<k>"``).

  | outcome | score | ``kind`` |
  |---|---|---|
  | crash | 0 | ``crash`` |
  | bot died | 0 | ``bot_died`` |
  | time ran out (``reason == "limit"``) | the raw score (by lives: 1 / 0.5 / 0) | ``time`` |
  | he died in a band where the seat is not trusted | 0.5 | ``kill_untrusted`` |
  | he died in a trusted band, the confirm game is a bot win | 1 | ``kill`` |
  | he died in a trusted band, confirm game not won (or not played yet) | 0.5 | ``kill_unconfirmed`` |

* :func:`needs_confirm` (§2.5): the reacting game ended in his death in one of the seat's ``win_bands``; the runner
  then plays the confirm game (``--opp-kind pro_strongest``, same fixture and seed).

**Rows.** ``league-game/2`` rows carry ``raw_score`` (the old ``score``: by lives, 1 / 0.5 / 0); a row without it
uses ``score``. Older ``league-game/1`` rows (no ``opp_kind`` semantics: always ``pro_recorded`` open loop) count as
``pro_recorded`` games with the raw score: :func:`final_score` and :func:`survival_score` give their raw score as
``score`` (kind ``legacy``). A crash row scores 0 whatever its schema. ``lives`` is ``[bot, opponent]``.

**Validity** (``validity.json``, §3; written by ``validity.py``). Read tolerantly, since its writer is a separate
brief: per band ``bands[<band>].trusted`` (or a ``trusted_bands`` list), per seat ``seats[<seat>].win_bands`` (or
``seats[<seat>]`` as a list, or ``win_bands[<seat>]``). Bands are ``dataset_tables.round_bucket`` labels
(``"1-5"``, ``"6-10"``, ...). Wins are trusted at all (:func:`wins_trusted`) only when the file exists and the bands
of :data:`WIN_TRUST_BANDS` are trusted; until then the verdict runs on survival games only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths

REACTING = "pro_reacting"
RECORDED = "pro_recorded"
STRONGEST = "pro_strongest"
#: the fixture id's suffix of a survival fixture (one per seat)
SURVIVAL_SUFFIX = "~s"
#: the schema of rows that predate the reacting seat
LEGACY_SCHEMAS = (None, "league-game/1")
#: E counts the rounds from this one on (§2.3)
ECON_FROM_ROUND = 3
#: starting lives when the row has no per-round rows to read them from
DEFAULT_START_LIVES = 150
#: wins are trusted only when these round bands are (§3)
WIN_TRUST_BANDS = ("1-5", "6-10", "11-15")


# ------------------------------------------------------------------------------------------------------------------
# fixtures and rows
# ------------------------------------------------------------------------------------------------------------------
def fixture_kind(fid: Any) -> str | None:
    """``pro_recorded`` for ``"<match>/<slot>~s"``, ``pro_reacting`` for ``"<match>/<slot>#<k>"``, else None."""
    s = str(fid or "")
    if s.endswith(SURVIVAL_SUFFIX):
        return RECORDED
    seat, sep, k = s.rpartition("#")
    if sep and seat and k.isdigit():
        return REACTING
    return None


def seat_of(fid: Any) -> str:
    """The seat ``"<match>/<slot>"`` of either fixture form."""
    s = str(fid or "")
    if s.endswith(SURVIVAL_SUFFIX):
        return s[: -len(SURVIVAL_SUFFIX)]
    seat, sep, _k = s.rpartition("#")
    return seat if sep else s


def is_legacy(row: Mapping[str, Any]) -> bool:
    """A row that predates ``league-game/2``."""
    return row.get("schema") in LEGACY_SCHEMAS


def row_kind(row: Mapping[str, Any]) -> str:
    """The row's opponent kind; a legacy row is ``pro_recorded``."""
    if is_legacy(row):
        return RECORDED
    return str(row.get("opp_kind") or RECORDED)


def raw_score(row: Mapping[str, Any] | None) -> float:
    """The score by lives (1 / 0.5 / 0): ``raw_score``, else ``score``; a crash is 0."""
    if not row or row.get("crash"):
        return 0.0
    v = row.get("raw_score", row.get("score"))
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _lives(row: Mapping[str, Any]) -> tuple[int | None, int | None]:
    lv = list(row.get("lives") or []) + [None, None]
    b, o = lv[0], lv[1]
    return (None if b is None else int(b)), (None if o is None else int(o))


def band_of(rnd: Any) -> str:
    """The round band (``dataset_tables.round_bucket``) of a round."""
    from bloonsim.trace.dataset_tables import round_bucket

    return round_bucket(int(rnd or 0))


# ------------------------------------------------------------------------------------------------------------------
# validity.json
# ------------------------------------------------------------------------------------------------------------------
def validity_path() -> Path:
    return paths.path(paths.VALIDITY)


def load_validity(path: str | Path | None = None) -> dict[str, Any] | None:
    """``validity.json`` (None when missing or unreadable)."""
    p = Path(path) if path is not None else validity_path()
    if not p.is_file():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


#: printed by every reader of a stub validity file (``validity-stub``)
STUB_BANNER = "VALIDITY IS A STUB"


def is_stub(validity: Mapping[str, Any] | None) -> bool:
    """A validity file written by ``tools/league.py validity-stub`` (``"stub": true``), not by the validity run."""
    return bool(validity) and bool(validity.get("stub"))  # type: ignore[union-attr]


def validity_text(validity: Mapping[str, Any] | None = None, *, read: bool = True) -> str:
    """One line on ``validity.json``: none / a stub (:data:`STUB_BANNER`) / the trusted bands."""
    v = load_validity() if (validity is None and read) else validity
    if v is None:
        return f"none (no {validity_path().name}): wins not trusted, the verdict runs on survival games"
    tb = ", ".join(sorted(trusted_bands(v), key=lambda b: int(b.split("-")[0].rstrip("+") or 0))) or "none"
    head = f"{STUB_BANNER} ({v.get('note') or 'written by validity-stub'}): " if is_stub(v) else ""
    return f"{head}{validity_path()}: wins trusted {wins_trusted(v)}; trusted bands {tb}"


def main_validity_stub(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py validity-stub --trust-all`` / ``--remove``: a hand-written ``validity.json`` for a check of the
    trusted-win path only (every band trusted, every pool seat trusted in every band, ``"stub": true``; every reader
    prints :data:`STUB_BANNER`), and its removal. Never overwrites or removes a real validity file."""
    import argparse
    import datetime

    from bloonsim.trace.dataset_tables import ROUND_BUCKETS, round_bucket

    ap = argparse.ArgumentParser(prog="tools/league.py validity-stub", description="A stub validity.json (check only).")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--trust-all", action="store_true")
    g.add_argument("--remove", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    p = validity_path()
    cur = load_validity(p)
    if p.is_file() and not is_stub(cur):
        print(f"validity-stub refused: {p} is not a stub (a real validity run, or unreadable); left as it is")
        return 2
    if a.remove:
        if not p.is_file():
            print(f"validity-stub --remove: no {p}")
            return 0
        p.unlink()
        print(f"removed the stub {p}; validity: {validity_text()}")
        return 0
    bands = [round_bucket(int(lo)) for lo, _hi in ROUND_BUCKETS]
    from bloonsim.league import pool as P

    try:
        seats = [str(s["seat"]) for s in P.load_pool().get("seats") or []]
    except (OSError, ValueError):
        seats = []
    stub = {"stub": True, "note": "hand-written stub for a check of the trusted-win path: every band and seat trusted; "
                                  "NOT a validity run",
            "at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bands": {b: {"trusted": True, "stub": True} for b in bands},
            "seats": {s: {"win_bands": list(bands)} for s in seats}}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(stub, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(p)
    print(f"{STUB_BANNER}: wrote {p} (bands {', '.join(bands)}; {len(seats)} seats trusted in every band)")
    return 0


def band_table(validity: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """``{band: its row of the §3 table}`` (``bands`` as a dict, or a list of rows with ``band``)."""
    if not validity:
        return {}
    b = validity.get("bands")
    if isinstance(b, dict):
        return {str(k): dict(v) for k, v in b.items() if isinstance(v, dict)}
    if isinstance(b, list):
        return {str(v["band"]): dict(v) for v in b if isinstance(v, dict) and v.get("band") is not None}
    return {}


def trusted_bands(validity: Mapping[str, Any] | None) -> set[str]:
    """The trusted round bands."""
    if not validity:
        return set()
    out = {k for k, v in band_table(validity).items() if v.get("trusted")}
    tb = validity.get("trusted_bands")
    if isinstance(tb, (list, tuple)):
        out |= {str(x) for x in tb}
    return out


def wins_trusted(validity: Mapping[str, Any] | None) -> bool:
    """Wins count at all: ``validity.json`` exists and :data:`WIN_TRUST_BANDS` are trusted (§3)."""
    if not validity:
        return False
    if isinstance(validity.get("wins_trusted"), bool) and not band_table(validity):
        return bool(validity["wins_trusted"])
    tb = trusted_bands(validity)
    return all(b in tb for b in WIN_TRUST_BANDS)


def seat_win_bands(validity: Mapping[str, Any] | None, seat: str) -> list[str] | None:
    """The seat's ``win_bands`` (None when the file has no entry for it)."""
    if not validity:
        return None
    seats = validity.get("seats")
    e = seats.get(seat) if isinstance(seats, dict) else None
    if isinstance(e, dict) and isinstance(e.get("win_bands"), (list, tuple)):
        return [str(x) for x in e["win_bands"]]
    if isinstance(e, (list, tuple)):
        return [str(x) for x in e]
    wb = validity.get("win_bands")
    if isinstance(wb, dict) and isinstance(wb.get(seat), (list, tuple)):
        return [str(x) for x in wb[seat]]
    return None


# ------------------------------------------------------------------------------------------------------------------
# the three scores
# ------------------------------------------------------------------------------------------------------------------
def _income_medians(reference: Mapping[str, Any] | None) -> dict[int, float]:
    try:
        cells = reference["splits"]["all"]["lines"]["income"]  # type: ignore[index]
    except (KeyError, TypeError):
        return {}
    out = {}
    for k, c in (cells or {}).items():
        try:
            if c.get("p50") is not None:
                out[int(k)] = float(c["p50"])
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def survival_score(row: Mapping[str, Any], reference: Mapping[str, Any] | None) -> dict[str, Any]:
    """``{alive, lives_lost, start_lives, econ_share, econ_rounds, score, kind}`` of a game (§2.3; module docstring).
    ``econ_share`` is None when no round from :data:`ECON_FROM_ROUND` has a reference cell (E then adds 0)."""
    rounds = [r for r in (row.get("rounds") or []) if isinstance(r, Mapping)]
    b_end, _o = _lives(row)
    start = DEFAULT_START_LIVES
    if rounds and rounds[0].get("b_lives") is not None:
        start = int(rounds[0]["b_lives"]) + int(rounds[0].get("b_lost") or 0)
    start = max(1, start)
    crash = bool(row.get("crash"))
    alive = (not crash) and b_end is not None and b_end > 0
    lost = max(0, start - int(b_end)) if b_end is not None else start
    med = _income_medians(reference)
    n = hit = 0
    for r in rounds:
        rnd = r.get("r")
        if rnd is None or int(rnd) < ECON_FROM_ROUND or int(rnd) not in med or r.get("b_income") is None:
            continue
        n += 1
        if float(r["b_income"]) >= med[int(rnd)]:
            hit += 1
    econ = (hit / n) if n else None
    if crash:
        score, kind = 0.0, "crash"
    elif is_legacy(row):
        score, kind = raw_score(row), "legacy"
    elif not alive:
        score, kind = 0.0, "bot_died"
    else:
        score = 0.5 + 0.25 * (1.0 - min(lost, start) / start) + 0.25 * (econ or 0.0)
        kind = "survival"
    return {"alive": alive, "lives_lost": int(lost), "start_lives": int(start),
            "econ_share": None if econ is None else round(econ, 4), "econ_rounds": n, "score": round(score, 4),
            "kind": kind}


def _he_died(row: Mapping[str, Any]) -> bool:
    b, o = _lives(row)
    return (not row.get("crash")) and o is not None and o <= 0 and b is not None and b > 0 \
        and row.get("reason") != "limit"


def _kill_band(row: Mapping[str, Any]) -> str:
    return band_of(row.get("end_round"))


def _seat_bands(pool_seat: Mapping[str, Any] | None) -> list[str]:
    wb = (pool_seat or {}).get("win_bands")
    return [str(x) for x in wb] if isinstance(wb, (list, tuple)) else []


def needs_confirm(row: Mapping[str, Any], pool_seat: Mapping[str, Any] | None) -> bool:
    """A ``league-game/2`` reacting game that ended in his death in one of the seat's ``win_bands`` (§2.5)."""
    if is_legacy(row) or fixture_kind(row.get("fid")) != REACTING or row_kind(row) != REACTING:
        return False
    return _he_died(row) and _kill_band(row) in _seat_bands(pool_seat)


def confirm_won(confirm: Mapping[str, Any] | None) -> bool:
    """The confirm game is a bot win (by lives: its raw score is 1)."""
    return bool(confirm) and not confirm.get("crash") and raw_score(confirm) >= 1.0  # type: ignore[union-attr]


def final_score(row: Mapping[str, Any], confirm: Mapping[str, Any] | None,
                pool_seat: Mapping[str, Any] | None) -> dict[str, Any]:
    """``{score, kind, kill}`` of a reacting game (§2.4; module docstring). ``confirm``: the confirm game's row (None
    when not played); ``pool_seat``: the seat's pool row (its ``win_bands``). ``kill`` is ``{round, tick, band,
    trusted, confirmed}`` when he died, else None."""
    b, _o = _lives(row)
    if row.get("crash"):
        return {"score": 0.0, "kind": "crash", "kill": None}
    if is_legacy(row):
        return {"score": raw_score(row), "kind": "legacy", "kill": None}
    if b is not None and b <= 0:
        return {"score": 0.0, "kind": "bot_died", "kill": None}
    if row.get("reason") == "limit":
        return {"score": raw_score(row), "kind": "time", "kill": None}
    if _he_died(row):
        band = _kill_band(row)
        trusted = band in _seat_bands(pool_seat)
        confirmed = confirm_won(confirm) if (trusted and confirm is not None) else (False if trusted else None)
        kill = {"round": row.get("end_round"), "tick": row.get("opp_dead_tick") or row.get("end_tick"),
                "band": band, "trusted": trusted, "confirmed": confirmed}
        if not trusted:
            return {"score": 0.5, "kind": "kill_untrusted", "kill": kill}
        if confirmed:
            return {"score": 1.0, "kind": "kill", "kill": kill}
        return {"score": 0.5, "kind": "kill_unconfirmed", "kill": kill}
    return {"score": raw_score(row), "kind": "other", "kill": None}


# ------------------------------------------------------------------------------------------------------------------
def fixture_score(row: Mapping[str, Any], confirm: Mapping[str, Any] | None, pool_seat: Mapping[str, Any] | None,
                  reference: Mapping[str, Any] | None) -> float:
    """The verdict's score of one fixture's row: :func:`survival_score` for a survival fixture, else
    :func:`final_score`."""
    if fixture_kind(row.get("fid")) == RECORDED:
        return float(survival_score(row, reference)["score"])
    return float(final_score(row, confirm, pool_seat)["score"])


def mean(xs: Sequence[float]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


__all__ = ["DEFAULT_START_LIVES", "ECON_FROM_ROUND", "REACTING", "RECORDED", "STRONGEST", "STUB_BANNER",
           "SURVIVAL_SUFFIX", "WIN_TRUST_BANDS", "band_of", "band_table", "confirm_won", "final_score", "fixture_kind",
           "fixture_score", "is_legacy", "is_stub", "load_validity", "main_validity_stub", "mean", "needs_confirm",
           "raw_score", "row_kind", "seat_of", "seat_win_bands", "survival_score", "trusted_bands", "validity_path",
           "validity_text", "wins_trusted"]
