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

Rows pair by ``(fid, tier)``. Where a games file holds two rows of one fixture (a timeout row written by the runner
and a late row of the game itself), the first in file order counts.

**Scores** (``docs/league/DESIGN_OPPONENT.md`` §4 "§6 verdict"): every score here comes from ``scoring.py``
(:class:`Context`: ``final_score`` for a reacting fixture ``<seat>#<k>`` with its confirm row, ``survival_score``
for a survival fixture ``<seat>~s``; ``needs_confirm`` keeps a kill whose confirm game is not played yet out of the
pairs). The kind of the sequential tests' fixtures:

* wins trusted (``validity.json`` exists and bands 1-5, 6-10, 11-15 are trusted, ``scoring.wins_trusted``): the
  fast and full SPRT run on the final scores of reacting fixtures only;
* else (no verdict on wins): the same SPRT runs on the survival scores of survival fixtures (the verdict runs on
  survival games and positions only).

**Survival gate**, after a paired stage's SPRT passes: on the common survival fixtures (at least
:data:`SURVIVAL_MIN`) the challenger fails if its mean survival score is more than :data:`SURVIVAL_SLACK` below the
champion's, or it died in :data:`SURVIVAL_DEATHS` or more fixtures where the champion lived. With fewer common
survival fixtures the stage waits (``want: "pro_recorded"``: the runner then plays survival fixtures only).

**Champion 0** (:func:`baseline_choice`): wins trusted: the best mean final score on the first
:data:`BASELINE_REACTING` reacting fixtures, ties by the mean survival score on the first :data:`BASELINE_SURVIVAL`
survival fixtures; else the best mean survival score on those survival fixtures. Further ties: bot ``tables``, then
the oldest queue file.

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
from bloonsim.league import scoring as SC
from bloonsim.league import stats as S
from bloonsim.league import version as V

STAGES = ("position", "fast", "full", "scorecard")
#: survival gate (module docstring)
SURVIVAL_MIN = 16
SURVIVAL_SLACK = 0.03
SURVIVAL_DEATHS = 2
#: champion 0: the baselines play this many first fixtures of each kind (plan M0: 24 reacting, 16 survival)
BASELINE_REACTING = 24
BASELINE_SURVIVAL = 16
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


class Context:
    """What the scores need besides the rows: the pool's seat rows (``win_bands``), ``reference.json`` and
    ``validity.json``; each read from disk when not given (a missing file: empty)."""

    def __init__(self, pool: Mapping[str, Any] | None = None, reference: Mapping[str, Any] | None = None,
                 validity: Mapping[str, Any] | None = None, *, read: bool = True) -> None:
        if read and validity is None:
            validity = SC.load_validity()
        if read and pool is None:
            from bloonsim.league import pool as P

            try:
                pool = P.load_pool()
            except (OSError, ValueError):
                pool = None
        if read and reference is None:
            ref_mod = _lazy("reference")
            try:
                reference = ref_mod.load_reference() if ref_mod is not None else None
            except (OSError, ValueError):
                reference = None
        self.validity = validity
        self.stub = SC.is_stub(validity)
        if self.stub and read:
            print(SC.validity_text(validity), flush=True)  # starts with the stub banner
        self.reference = reference
        self.seats: dict[str, Mapping[str, Any]] = {str(s["seat"]): s for s in (pool or {}).get("seats") or []
                                                    if isinstance(s, Mapping) and s.get("seat")}
        self.wins_trusted = SC.wins_trusted(validity)

    @property
    def test_kind(self) -> str:
        """The fixtures of the sequential tests: reacting when wins are trusted, else survival."""
        return SC.REACTING if self.wins_trusted else SC.RECORDED

    def seat(self, row_or_fid: Mapping[str, Any] | str) -> Mapping[str, Any]:
        fid = row_or_fid if isinstance(row_or_fid, str) else str(row_or_fid.get("fid"))
        return self.seats.get(SC.seat_of(fid), {})

    def pending(self, row: Mapping[str, Any], confirm: Mapping[tuple[str, str], Mapping[str, Any]]) -> bool:
        """A kill whose confirm game is not played yet."""
        return SC.needs_confirm(row, self.seat(row)) and (str(row.get("fid")), str(row.get("tier"))) not in confirm

    def score(self, row: Mapping[str, Any], confirm: Mapping[tuple[str, str], Mapping[str, Any]]) -> float:
        """The fixture's score (``scoring.fixture_score``)."""
        c = confirm.get((str(row.get("fid")), str(row.get("tier"))))
        return SC.fixture_score(row, c, self.seat(row), self.reference)

    def survival(self, row: Mapping[str, Any]) -> dict[str, Any]:
        return SC.survival_score(row, self.reference)


def _order(keys: Iterable[tuple[str, str]], order: Sequence[str] | None) -> list[tuple[str, str]]:
    ks = list(keys)
    if order is not None:
        pos = {fid: i for i, fid in enumerate(order)}
        ks.sort(key=lambda k: (pos.get(k[0], len(pos)), k[0]))
    else:
        ks.sort()
    return ks


def survival_gate(a: Mapping[tuple[str, str], Mapping[str, Any]], b: Mapping[tuple[str, str], Mapping[str, Any]],
                  keys: Sequence[tuple[str, str]], ctx: Context, final: bool = False) -> dict[str, Any]:
    """The survival gate (module docstring) on the common survival fixtures ``keys``: ``{n, champion, challenger,
    deaths, decision, note}``. ``final``: no more survival fixtures can be played (decide on fewer than
    :data:`SURVIVAL_MIN`)."""
    sa = [ctx.survival(a[k]) for k in keys]
    sb = [ctx.survival(b[k]) for k in keys]
    n = len(keys)
    ma = SC.mean([float(s["score"]) for s in sa])
    mb = SC.mean([float(s["score"]) for s in sb])
    deaths = sum(1 for x, y in zip(sa, sb) if x["alive"] and not y["alive"])
    out = {"n": n, "champion": ma, "challenger": mb, "deaths": deaths, "decision": None, "note": None}
    if n < SURVIVAL_MIN and not final:
        out["note"] = f"{n} of {SURVIVAL_MIN} common survival fixtures"
        return out
    if n == 0:
        out.update(decision="pass", note="no survival fixture to compare")
        return out
    why = []
    if mb is not None and ma is not None and mb < ma - SURVIVAL_SLACK:
        why.append(f"mean survival {mb:.3f} more than {SURVIVAL_SLACK} below the champion's {ma:.3f}")
    if deaths >= SURVIVAL_DEATHS:
        why.append(f"died in {deaths} survival fixtures where the champion lived")
    out["decision"] = "fail" if why else "pass"
    out["note"] = "; ".join(why) or f"survival {mb} vs {ma}, {deaths} death(s) where the champion lived ({n} fixtures)"
    return out


def paired(champ_rows: Sequence[Mapping[str, Any]], chal_rows: Sequence[Mapping[str, Any]], tier: str,
           order: Sequence[str] | None = None, *, ctx: Context | None = None,
           champ_confirm: Sequence[Mapping[str, Any]] = (), chal_confirm: Sequence[Mapping[str, Any]] = (),
           survival_left: bool = True, min_pairs: int | None = None) -> dict[str, Any]:
    """The paired verdict of one tier: ``{stage, tier, test_kind, pairs, wdl (stats.rate), elo (stats.elo), sprt,
    survival_gate, decision, note, want, scores}``; ``decision`` is ``"pass"`` (H1 and the survival gate), ``"fail"``
    (H0, ``cap`` pairs without a decision, or the gate) or None (play on; ``want: "pro_recorded"`` when only survival
    fixtures are missing). ``order``: fixture ids in schedule order (default: by fid). ``*_confirm``: the confirm
    rows of each side; ``survival_left``: more survival fixtures can still be played. ``min_pairs``: a check only
    (``tools/league.py verdict --min-pairs``), never the runner: test from that many pairs on."""
    ctx = ctx if ctx is not None else Context()
    cfg = dict(PAIRED[tier])
    if min_pairs is not None:
        cfg["min_pairs"] = int(min_pairs)
    a, b = by_key(champ_rows, tier), by_key(chal_rows, tier)
    ca, cb = by_key(champ_confirm, tier), by_key(chal_confirm, tier)
    common = _order([k for k in a if k in b], order)
    pend = [k for k in common if ctx.pending(a[k], ca) or ctx.pending(b[k], cb)]
    pend_set = set(pend)
    common = [k for k in common if k not in pend_set]
    kind = ctx.test_kind
    test = [k for k in common if SC.fixture_kind(k[0]) == kind][: cfg["cap"]]
    surv = [k for k in common if SC.fixture_kind(k[0]) == SC.RECORDED]
    xa = [ctx.score(a[k], ca) for k in test]
    xb = [ctx.score(b[k], cb) for k in test]
    x = S.pair_wdl(xa, xb)
    sprt: S.SPRT = cfg["sprt"]
    n = len(test)
    decision: str | None = None
    want: str | None = None
    note = None
    gate = None
    sd = sprt.as_dict(x)
    if n >= cfg["min_pairs"]:
        d = sprt.decide(x)
        if d == "H1":
            gate = survival_gate(a, b, surv, ctx, final=not survival_left)
            if gate["decision"] == "pass":
                decision, note = "pass", f"SPRT H1; survival gate: {gate['note']}"
            elif gate["decision"] == "fail":
                decision, note = "fail", f"SPRT H1 but the survival gate failed: {gate['note']}"
            else:
                want, note = SC.RECORDED, f"SPRT H1; survival gate waits: {gate['note']}"
        elif d == "H0":
            decision, note = "fail", "SPRT H0"
        elif n >= cfg["cap"]:
            decision, note = "fail", f"{cfg['cap']} pairs without a decision"
        else:
            note = f"SPRT: no decision at {n} {kind} pairs (cap {cfg['cap']})"
    else:
        sd["decision"] = None
        note = f"{n} of {cfg['min_pairs']} {kind} pairs before the first test"
    if pend:
        note = f"{note}; {len(pend)} pair(s) wait for a confirm game"
    return {"stage": tier, "tier": tier, "test_kind": kind, "wins_trusted": ctx.wins_trusted, "pairs": n,
            "wdl": S.rate(x), "elo": S.elo(x), "sprt": sd, "survival_gate": gate, "decision": decision, "note": note,
            "want": want, "scores": {"champion": SC.mean(xa), "challenger": SC.mean(xb)}}


def baseline_choice(bases: Sequence[Mapping[str, Any]], rows: Mapping[str, Sequence[Mapping[str, Any]]],
                    confirm: Mapping[str, Sequence[Mapping[str, Any]]], reacting: Sequence[str],
                    survival: Sequence[str], queue_order: Mapping[str, int], ctx: Context | None = None
                    ) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the winning baseline, the verdict) of champion 0 (module docstring). ``rows`` / ``confirm``: per version id
    its fast rows / fast confirm rows; ``reacting`` / ``survival``: the baseline fixture ids of each kind (a missing
    row scores 0)."""
    ctx = ctx if ctx is not None else Context()
    fin: dict[str, float] = {}
    sur: dict[str, float] = {}
    for v in bases:
        vid = str(v["id"])
        r = by_key(rows.get(vid, ()), "fast")
        c = by_key(confirm.get(vid, ()), "fast")
        xs = [ctx.score(r[(f, "fast")], c) if (f, "fast") in r else 0.0 for f in reacting]
        ys = [ctx.score(r[(f, "fast")], c) if (f, "fast") in r else 0.0 for f in survival]
        fin[vid] = SC.mean(xs) or 0.0
        sur[vid] = SC.mean(ys) or 0.0

    def key(v: Mapping[str, Any]) -> tuple:
        vid = str(v["id"])
        first = (-fin[vid], -sur[vid]) if ctx.wins_trusted else (-sur[vid],)
        return (*first, 0 if v.get("bot") == "tables" else 1, queue_order.get(vid, 1 << 30), vid)

    best = sorted(bases, key=key)[0]
    how = ("the best mean final score on the first {r} reacting fixtures (ties: the mean survival score on the first "
           "{s} survival fixtures, then tables)" if ctx.wins_trusted else
           "wins not trusted (no validity.json, or bands 1-15 not trusted): the best mean survival score on the first "
           "{s} survival fixtures (ties: tables)").format(r=len(reacting), s=len(survival))
    verdict = {"stage": "baseline", "fixtures": len(reacting) + len(survival), "reacting": len(reacting),
               "survival": len(survival), "wins_trusted": ctx.wins_trusted, "final_scores": fin,
               "survival_scores": sur, "scores": fin if ctx.wins_trusted else sur, "decision": "pass",
               "note": f"champion 0: {how}"}
    return dict(best), verdict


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
    give ``card(rows, reference)`` as a list of ``{line, n, d, gated}`` (``d``: that distance; None when not
    computable). Only lines with ``gated`` true (a "high" / "low" better side) count; a line without the key counts."""
    SC = _lazy("scorecard")
    if SC is None or not hasattr(SC, "card"):
        return True, ["scorecard.py not built: the stage passes"]
    ref_mod = _lazy("reference")
    reference = ref_mod.load_reference() if ref_mod is not None else {}
    ca = {str(e.get("line")): e for e in SC.card(list(champ_rows), reference) if e.get("gated", True)}
    cb = {str(e.get("line")): e for e in SC.card(list(chal_rows), reference) if e.get("gated", True)}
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


def promote(v: Mapping[str, Any], verdict: Mapping[str, Any], *, manual: bool = False,
            reason: str | None = None) -> dict[str, Any]:
    """Make ``v`` the champion (module docstring). Returns the champion record. ``manual``: a crown by hand
    (``tools/league.py crown``), marked ``"manual": true`` in ``champion.json`` and its ``history.jsonl`` line."""
    cf = paths.path(paths.CHAMPION)
    previous = None
    if cf.is_file():
        try:
            previous = json.loads(cf.read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError):
            previous = None
    champ = {"id": v["id"], "commit": v.get("commit"), "worktree": v.get("worktree"), "bot": v.get("bot"),
             "params": v.get("params") or {}, "params_sha256": v.get("params_sha256"), "promoted_at": _now(),
             "previous": previous, "verdict": dict(verdict), "manual": bool(manual)}
    if reason is not None:
        champ["reason"] = str(reason)
    if v.get("league_sha256"):
        champ["league_sha256"] = v["league_sha256"]
    V.write_json(cf, champ)
    hf = paths.path(paths.HISTORY)
    hf.parent.mkdir(parents=True, exist_ok=True)
    with open(hf, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(champ, sort_keys=True, separators=(",", ":")) + "\n")
    nv = dict(v)
    nv["status"] = "champion"
    V.save_version(nv)
    sha = V.version_league_hash(nv)
    if sha and v.get("worktree"):
        # league_code.json is the champion's from now on
        V.save_league_code(sha, str(v["worktree"]), "champion")
    if previous and previous != v["id"] and V.exists(previous):
        pv = V.load_version(previous)
        pv["status"] = "retired"
        V.save_version(pv)
    return champ


def verdict_text(res: Mapping[str, Any]) -> str:
    """One line of a paired verdict."""
    s = res.get("sprt") or {}
    w = res.get("wdl") or {}
    g = res.get("survival_gate") or {}
    sc = res.get("scores") or {}
    return (f"{res.get('pairs')} {res.get('test_kind')} pairs, W-D-L {w.get('w')}-{w.get('d')}-{w.get('l')}, mean score "
            f"champion {sc.get('champion')} / challenger {sc.get('challenger')}, LLR {float(s.get('llr') or 0):+.2f} "
            f"[{float(s.get('lower') or 0):+.2f}, {float(s.get('upper') or 0):+.2f}], SPRT {s.get('decision') or '-'}"
            + (f"; survival gate {g.get('decision') or 'waits'} ({g.get('note')})" if g else "; survival gate not "
               "reached (it runs after an SPRT pass)")
            + f" -> {res.get('decision') or 'play on'} ({res.get('note')})")


def main(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py verdict [--version ID] [--tier fast|full] [--min-pairs N]``: the verdict on the rows on disk,
    printed, never stored, no game played. No champion: the champion-0 progress of every queued baseline (and a
    provisional choice on the rows so far). Else the paired verdict of ``--version`` (default: the oldest queued
    challenger) against the champion; ``--min-pairs`` tests from that many pairs on (a check of the later steps,
    printed as such)."""
    import argparse

    from bloonsim.league import queue as Q
    from bloonsim.league import runner as RN

    ap = argparse.ArgumentParser(prog="tools/league.py verdict", description="The verdict on the rows on disk.")
    ap.add_argument("--version", default=None)
    ap.add_argument("--tier", default="fast", choices=sorted(PAIRED))
    ap.add_argument("--min-pairs", type=int, default=None, help="check only: test from this many pairs on")
    a = ap.parse_args(list(argv) if argv is not None else None)
    ctx = Context()
    print(f"validity: {SC.validity_text(ctx.validity, read=False)}")
    sched = RN.schedule_fids()
    champ = V.load_champion()
    queued = []
    for q in Q.pending():
        try:
            queued.append(V.load_version(q["id"]))
        except (OSError, ValueError):
            continue
    if champ is None:
        bases = [v for v in queued if v.get("baseline")]
        for line in RN.baseline_progress(bases, sched, ctx):
            print(line)
        for v in queued:
            if not v.get("baseline"):
                print(f"{v['id']}: waits: no champion yet, so there is nothing to pair it with (champion 0 is named "
                      "from the baselines first)")
        return 0
    if champ.get("manual"):
        print(f"champion {champ['id']}: MANUAL CROWN ({champ.get('reason')})")
    vid = a.version or next((v["id"] for v in queued if not v.get("baseline") and v["id"] != champ["id"]), None)
    if vid is None:
        print(f"champion {champ['id']}; no challenger queued")
        return 0
    v = V.load_version(vid)
    cv = RN.champion_version(champ)
    fx = RN._stage_fixtures(sched, int(PAIRED[a.tier]["cap"]), ctx.test_kind)
    has_a, has_b = RN.have(cv["id"], a.tier), RN.have(v["id"], a.tier)
    left = any(f not in has_a or f not in has_b for f in RN._of_kind(fx, SC.RECORDED))
    res = paired(RN.rows_of(cv["id"], a.tier), RN.rows_of(v["id"], a.tier), a.tier, order=fx, ctx=ctx,
                 champ_confirm=RN.confirm_rows_of(cv["id"], a.tier), chal_confirm=RN.confirm_rows_of(v["id"], a.tier),
                 survival_left=left, min_pairs=a.min_pairs)
    tag = f" [CHECK ONLY: --min-pairs {a.min_pairs}, the league tests from {PAIRED[a.tier]['min_pairs']}]" \
        if a.min_pairs is not None else ""
    print(f"{v['id']} against {cv['id']}, {a.tier} ({'wins trusted' if ctx.wins_trusted else 'wins not trusted'}: "
          f"{ctx.test_kind} fixtures){tag}: {verdict_text(res)}")
    stored = (v.get("verdict") or {}).get(a.tier)
    if stored:
        print(f"stored in the version file: {verdict_text(stored)}")
    return 0


__all__ = ["BASELINE_REACTING", "BASELINE_SURVIVAL", "BATCH", "Context", "PAIRED", "STAGES", "SURVIVAL_DEATHS",
           "SURVIVAL_MIN", "SURVIVAL_SLACK", "baseline_choice", "by_key", "main", "paired", "position", "promote",
           "scorecard", "scorecard_ok", "survival_gate", "verdict_text"]
