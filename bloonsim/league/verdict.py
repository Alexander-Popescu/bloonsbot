"""The league's verdict (``docs/league/DESIGN.md`` §6): the stages a challenger passes to become champion, and the
promotion.

Stages, in order (:data:`STAGES`); a challenger leaves at the first failure:

1. ``position``: ``takeover.position_stage(champion, challenger)`` (M1); passes while ``takeover.py`` is not built.
2. ``fast``: paired games on common fixtures at the fast tier. A pair is the two rows of one ``(fid, tier)``; the
   challenger wins the pair when it scored more (``stats.pair_wdl``). ``SPRT(elo0=0, elo1=100, alpha=0.10,
   beta=0.10).decide`` from 16 pairs on (the runner calls it after every batch of 8 fixtures): ``H1`` passes, ``H0``
   fails, 120 pairs without a decision fail.
3. ``full``: the same at the full tier with ``SPRT(0, 100, 0.05, 0.05)``, from 12 pairs, cap 60.
4. ``scorecard``: ``scorecard.card`` per line (M1); passes while ``scorecard.py`` is not built.

Fixtures are opaque dicts keyed by ``fid``: rows pair by ``(fid, tier)`` whatever their opponent kind. Where a games
file holds two rows of one fixture (a timeout row written by the runner and a late row of the game itself), the first
in file order counts.

**Promotion** (:func:`promote`): ``champion.json = {id, commit, worktree, bot, params, params_sha256, promoted_at,
previous, verdict}`` and one line in ``history.jsonl``; the version's status becomes ``champion``, the previous
champion's ``retired``. The league never merges; the coordinator does.
"""

from __future__ import annotations

import datetime
import importlib
import json
from typing import Any, Iterable, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.league import stats as S
from bloonsim.league import version as V

STAGES = ("position", "fast", "full", "scorecard")
#: per paired stage: the SPRT, the pairs before the first test, the pairs without a decision that fail
PAIRED = {
    "fast": {"sprt": S.SPRT(elo0=0.0, elo1=100.0, alpha=0.10, beta=0.10), "min_pairs": 16, "cap": 120},
    "full": {"sprt": S.SPRT(elo0=0.0, elo1=100.0, alpha=0.05, beta=0.05), "min_pairs": 12, "cap": 60},
}
#: the runner plays a stage this many fixtures at a time and tests after each batch
BATCH = 8
#: scorecard stage: lines need this many games on both sides; fail when ``d_challenger > d_champion + SCORE_SLACK``
SCORE_MIN_GAMES = 20
SCORE_SLACK = 0.25


def _lazy(name: str) -> Any | None:
    """``bloonsim.league.<name>`` or None when it is not built yet."""
    full = f"bloonsim.league.{name}"
    try:
        return importlib.import_module(full)
    except ModuleNotFoundError as e:
        if e.name == full:
            return None
        raise


def by_key(rows: Iterable[Mapping[str, Any]], tier: str | None = None) -> dict[tuple[str, str], Mapping[str, Any]]:
    """``(fid, tier) -> row`` (the first row of a key in file order; ``tier`` filters)."""
    out: dict[tuple[str, str], Mapping[str, Any]] = {}
    for r in rows:
        k = (str(r.get("fid")), str(r.get("tier")))
        if tier is not None and k[1] != tier:
            continue
        out.setdefault(k, r)
    return out


def paired(champ_rows: Sequence[Mapping[str, Any]], chal_rows: Sequence[Mapping[str, Any]], tier: str,
           order: Sequence[str] | None = None) -> dict[str, Any]:
    """The paired verdict of one tier: ``{stage, tier, pairs, wdl (stats.rate), elo (stats.elo), sprt, decision,
    note}``; ``decision`` is ``"pass"`` (H1), ``"fail"`` (H0, or ``cap`` pairs without a decision) or None (play
    on). ``order``: fixture ids in schedule order (the pairs are listed in it; default: by fid)."""
    cfg = PAIRED[tier]
    a, b = by_key(champ_rows, tier), by_key(chal_rows, tier)
    common = [k for k in a if k in b]
    if order is not None:
        pos = {fid: i for i, fid in enumerate(order)}
        common.sort(key=lambda k: (pos.get(k[0], len(pos)), k[0]))
    else:
        common.sort()
    common = common[: cfg["cap"]]
    x = S.pair_wdl([a[k] for k in common], [b[k] for k in common])
    sprt: S.SPRT = cfg["sprt"]
    n = len(common)
    decision: str | None = None
    note = None
    sd = sprt.as_dict(x)
    if n >= cfg["min_pairs"]:
        d = sprt.decide(x)
        if d == "H1":
            decision, note = "pass", "SPRT H1"
        elif d == "H0":
            decision, note = "fail", "SPRT H0"
        elif n >= cfg["cap"]:
            decision, note = "fail", f"{cfg['cap']} pairs without a decision"
    else:
        sd["decision"] = None
        note = f"{n} of {cfg['min_pairs']} pairs before the first test"
    return {"stage": tier, "tier": tier, "pairs": n, "wdl": S.rate(x), "elo": S.elo(x), "sprt": sd,
            "decision": decision, "note": note,
            "scores": {"champion": _mean(a[k] for k in common), "challenger": _mean(b[k] for k in common)}}


def _mean(rows: Iterable[Mapping[str, Any]]) -> float | None:
    xs = [float(r.get("score") or 0.0) for r in rows]
    return round(sum(xs) / len(xs), 4) if xs else None


def position(champion: Mapping[str, Any], challenger: Mapping[str, Any]) -> dict[str, Any]:
    """Stage 1: ``takeover.position_stage(champion, challenger)`` (expected to return a dict with ``pass``: bool);
    passes while ``takeover.py`` is not built."""
    T = _lazy("takeover")
    if T is None or not hasattr(T, "position_stage"):
        return {"stage": "position", "decision": "pass", "note": "takeover.py not built: the stage passes"}
    res = dict(T.position_stage(dict(champion), dict(challenger)) or {})
    ok = bool(res.get("pass", res.get("decision") == "pass"))
    return {**res, "stage": "position", "decision": "pass" if ok else "fail"}


def scorecard_ok(champ_rows: Sequence[Mapping[str, Any]],
                 chal_rows: Sequence[Mapping[str, Any]]) -> tuple[bool, list[str]]:
    """Stage 4 (design §6): for each line with :data:`SCORE_MIN_GAMES` or more games on both sides, fail when the
    challenger's distance outside the winners' p25-p75 (in band widths, the worse side) exceeds the champion's by
    more than :data:`SCORE_SLACK`. Passes while ``scorecard.py`` is not built. The scorecard module is expected to
    give ``card(rows, reference)`` as a list of ``{line, n, d}`` (``d``: that distance; None when not computable)."""
    SC = _lazy("scorecard")
    if SC is None or not hasattr(SC, "card"):
        return True, ["scorecard.py not built: the stage passes"]
    ref_mod = _lazy("reference")
    reference = ref_mod.load_reference() if ref_mod is not None else {}
    ca = {str(e.get("line")): e for e in SC.card(list(champ_rows), reference)}
    cb = {str(e.get("line")): e for e in SC.card(list(chal_rows), reference)}
    ok = True
    notes: list[str] = []
    for line in sorted(set(ca) & set(cb)):
        ea, eb = ca[line], cb[line]
        if int(ea.get("n") or 0) < SCORE_MIN_GAMES or int(eb.get("n") or 0) < SCORE_MIN_GAMES:
            continue
        da, db = ea.get("d"), eb.get("d")
        if da is None or db is None:
            continue
        if float(db) > float(da) + SCORE_SLACK:
            ok = False
            notes.append(f"{line}: challenger {float(db):.2f} band widths outside, champion {float(da):.2f}")
    return ok, notes


def scorecard(champ_rows: Sequence[Mapping[str, Any]], chal_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    ok, notes = scorecard_ok(champ_rows, chal_rows)
    return {"stage": "scorecard", "decision": "pass" if ok else "fail", "note": "; ".join(notes) or None}


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def promote(v: Mapping[str, Any], verdict: Mapping[str, Any]) -> dict[str, Any]:
    """Make ``v`` the champion (module docstring). Returns the champion record."""
    cf = paths.path(paths.CHAMPION)
    previous = None
    if cf.is_file():
        try:
            previous = json.loads(cf.read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError):
            previous = None
    champ = {"id": v["id"], "commit": v.get("commit"), "worktree": v.get("worktree"), "bot": v.get("bot"),
             "params": v.get("params") or {}, "params_sha256": v.get("params_sha256"), "promoted_at": _now(),
             "previous": previous, "verdict": dict(verdict)}
    V.write_json(cf, champ)
    hf = paths.path(paths.HISTORY)
    hf.parent.mkdir(parents=True, exist_ok=True)
    with open(hf, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(champ, sort_keys=True, separators=(",", ":")) + "\n")
    nv = dict(v)
    nv["status"] = "champion"
    V.save_version(nv)
    if previous and previous != v["id"] and V.exists(previous):
        pv = V.load_version(previous)
        pv["status"] = "retired"
        V.save_version(pv)
    return champ


__all__ = ["BATCH", "PAIRED", "STAGES", "by_key", "paired", "position", "promote", "scorecard", "scorecard_ok"]
