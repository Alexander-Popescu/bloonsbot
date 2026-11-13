"""The pro scorecard: the bot's league games beside the winners' per-round ranges (``docs/league/DESIGN.md`` §7 right
column, ``docs/PLAN_2026-11-12_LEAGUE.md`` §4.2).

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py scorecard --version ID [--tier fast] [--split all]
    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py scorecard --file ROWS.jsonl

* :func:`lines_of` reads one game row into the scorecard's lines: per round (``{line: {round: value}}``), scalars and
  the main-tower mode, plus the lines the row cannot give (``missing``: the field it lacks; rows written before M1
  have no ``b_earned`` / ``b_rush_part`` / ... and say so per line, they never fail).
* :func:`card` sets the bot beside one split of ``reference.json`` (``reference.build_reference``): per line and round
  the bot's median over the games that reached the round against the winners' p25-p75, the distance outside that
  band on the worse side in band widths (``better`` "high": only below counts, "low": only above, "none": both
  sides, shown only), and ``d`` = the mean of those distances over the rounds that have a reference cell. A scalar's
  distance is its median's. Each entry carries ``gated``: true only for a "high" / "low" line;
  ``verdict.scorecard_ok`` gates on ``{line, n, d}`` of the gated lines only (stage 4, design §6).

Areas and lines (the reference's names; ``better`` from ``reference.json``, its builder's ``reference.BETTER``):

| area | lines |
|---|---|
| economy | income, cash_earned, eco_spend, income_bought, cash_unspent, eco_stop_round |
| farms | first_farm_tick, farms, farm_tiers, payback, banks, farm_sales, farm_rebuys, bananas_share |
| defence | def_value, towers, upgrades_per_tower, main_tower (mode, no distance), lives_lost, rush_spend_before, rush_spend_after |
| attack | rushes, rush_size_income, boost_share, lives_per_dollar, kill_share |
| play | the takeover's agreement (``takeover.py``, M1-A): not in the game row |

No withdrawals line (open issue 10: the dataset records no bank withdrawal). ``farm_rebuys`` has no better side.

Row fields read (``row.py``): ``b_income``, ``b_earned``, ``b_cash``, ``b_farms``, ``b_farm_tiers``, ``b_banks``,
``b_def_value``, ``b_towers``, ``b_upgrades``, ``b_eco_part`` (the dataset's eco-send test), ``b_eco_gain``,
``b_farm_sales``, ``b_farm_rebuys``, ``b_bananas_collected`` / ``b_bananas_missed``, ``b_lost``, ``b_payback``,
``b_main``, the row's ``rushes`` and ``actions``. ``b_eco_sent`` (every send with an income change) is not read: a
pre-M1 row's eco lines are missing.
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from bloonsim.league.stats import quantiles

#: (area, line, kind): kind "round" (per round), "scalar" or "mode"
LINES: tuple[tuple[str, str, str], ...] = (
    ("economy", "income", "round"), ("economy", "cash_earned", "round"), ("economy", "eco_spend", "round"),
    ("economy", "income_bought", "round"), ("economy", "cash_unspent", "round"),
    ("economy", "eco_stop_round", "scalar"),
    ("farms", "first_farm_tick", "scalar"), ("farms", "farms", "round"), ("farms", "farm_tiers", "round"),
    ("farms", "payback", "round"), ("farms", "banks", "round"), ("farms", "farm_sales", "round"),
    ("farms", "farm_rebuys", "round"), ("farms", "bananas_share", "round"),
    ("defence", "def_value", "round"), ("defence", "towers", "round"), ("defence", "upgrades_per_tower", "round"),
    ("defence", "main_tower", "mode"), ("defence", "lives_lost", "round"),
    ("defence", "rush_spend_before", "round"), ("defence", "rush_spend_after", "round"),
    ("attack", "rushes", "round"), ("attack", "rush_size_income", "round"), ("attack", "boost_share", "scalar"),
    ("attack", "lives_per_dollar", "scalar"), ("attack", "kill_share", "scalar"),
)
#: the row field each M1 line needs (a row without it: "field missing")
M1_FIELD = {"cash_earned": "b_earned", "eco_spend": "b_eco_part", "income_bought": "b_eco_gain",
            "farm_sales": "b_farm_sales", "farm_rebuys": "b_farm_rebuys", "bananas_share": "b_bananas_collected",
            "payback": "b_payback", "main_tower": "b_main", "rush_spend_before": "rushes",
            "rush_spend_after": "rushes", "rushes": "rushes", "rush_size_income": "rushes",
            "eco_stop_round": "b_eco_part", "boost_share": "rushes", "lives_per_dollar": "rushes",
            "kill_share": "rushes"}
#: a band of zero width (p25 == p75) is taken this wide: max(|p50| x ZERO_BAND_SHARE, the line's unit)
ZERO_BAND_SHARE = 0.1
ZERO_BAND_UNIT = {"bananas_share": 0.05, "boost_share": 0.05, "kill_share": 0.05, "lives_per_dollar": 0.005,
                  "upgrades_per_tower": 0.1, "rush_size_income": 0.1}
#: rounds printed per line
PRINT_ROUNDS = (2, 4, 6, 8, 10, 15)


# ------------------------------------------------------------------------------------------------------------------
def _f(x: Any) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _median(xs: Sequence[float]) -> float | None:
    q = quantiles(list(xs), (0.5,))
    return None if q is None else float(q[0])


def is_m1(row: Mapping[str, Any]) -> bool:
    """The row carries the M1 fields (``row.py`` module docstring)."""
    rs = [r for r in row.get("rounds") or [] if isinstance(r, Mapping)]
    return bool(rs) and "b_rush_part" in rs[0] and row.get("rushes") is not None


def _rounds(row: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [r for r in row.get("rounds") or [] if isinstance(r, Mapping) and int(r.get("r") or 0) >= 1]


def lines_of(row: Mapping[str, Any]) -> dict[str, Any]:
    """One game's lines (module docstring): ``{rounds: {line: {round: value}}, scalars: {line: value}, modes:
    {"main_tower": {round: [type, p1, p2]}}, missing: {line: field}}``."""
    rounds = _rounds(row)
    m1 = is_m1(row)
    per: dict[str, dict[int, float]] = {}
    scal: dict[str, float | None] = {}
    modes: dict[str, dict[int, list[Any]]] = {}
    missing: dict[str, str] = {}
    if not m1:
        for _a, line, _k in LINES:
            if line in M1_FIELD:
                missing[line] = M1_FIELD[line]

    def put(line: str, r: int, v: Any) -> None:
        fv = _f(v)
        if fv is not None:
            per.setdefault(line, {})[r] = fv

    for x in rounds:
        r = int(x["r"])
        put("income", r, x.get("b_income"))
        put("cash_unspent", r, x.get("b_cash"))
        put("farms", r, x.get("b_farms"))
        put("farm_tiers", r, x.get("b_farm_tiers"))
        put("banks", r, x.get("b_banks"))
        put("def_value", r, x.get("b_def_value"))
        put("towers", r, x.get("b_towers"))
        tw, up = _f(x.get("b_towers")), _f(x.get("b_upgrades"))
        if tw and up is not None:
            put("upgrades_per_tower", r, up / tw)
        put("lives_lost", r, x.get("b_lost"))
        if not m1:
            continue
        put("cash_earned", r, x.get("b_earned"))
        put("eco_spend", r, x.get("b_eco_part"))
        put("income_bought", r, x.get("b_eco_gain"))
        put("farm_sales", r, x.get("b_farm_sales"))
        put("farm_rebuys", r, x.get("b_farm_rebuys"))
        put("payback", r, x.get("b_payback"))
        c, m = _f(x.get("b_bananas_collected")), _f(x.get("b_bananas_missed"))
        if c is not None and m is not None and c + m > 0:
            put("bananas_share", r, c / (c + m))
        if isinstance(x.get("b_main"), (list, tuple)) and len(x["b_main"]) >= 3:
            modes.setdefault("main_tower", {})[r] = list(x["b_main"])[:3]
    # first farm: the bot's first accepted BananaFarm placement (actions: [tick, type, what, a, b, ok])
    farm_ticks = [int(a[0]) for a in row.get("actions") or [] if isinstance(a, (list, tuple)) and len(a) >= 3
                  and a[1] == "PlaceTower" and a[2] == "BananaFarm" and (len(a) < 6 or a[5] is not False)]
    scal["first_farm_tick"] = float(min(farm_ticks)) if farm_ticks else None
    if m1:
        eco_r = [int(x["r"]) for x in rounds if (_f(x.get("b_eco_part")) or 0.0) > 0]
        scal["eco_stop_round"] = float(max(eco_r)) if eco_r else None
        rushes = [e for e in row.get("rushes") or [] if isinstance(e, Mapping)]
        mine = [e for e in rushes if e.get("by") == "b"]
        his = [e for e in rushes if e.get("by") == "o"]
        played = [int(x["r"]) for x in rounds]
        for r in played:
            per.setdefault("rushes", {})[r] = float(sum(1 for e in mine if int(e.get("round") or 0) == r))
        by_r: dict[str, dict[int, list[float]]] = {"rush_size_income": {}, "rush_spend_before": {},
                                                    "rush_spend_after": {}}
        for e in mine:
            ib, cost = _f(e.get("income_before")), _f(e.get("cost"))
            if ib and cost is not None:
                by_r["rush_size_income"].setdefault(int(e.get("round") or 0), []).append(cost / ib)
        for e in his:
            for k, f in (("rush_spend_before", "spend_before"), ("rush_spend_after", "spend_after")):
                v = _f(e.get(f))
                if v is not None:
                    by_r[k].setdefault(int(e.get("round") or 0), []).append(v)
        for k, d in by_r.items():
            for r, vs in d.items():
                per.setdefault(k, {})[r] = sum(vs) / len(vs)
        if mine:
            cost = sum(_f(e.get("cost")) or 0.0 for e in mine)
            lost = sum(int(e.get("lost") or 0) for e in mine)
            scal["lives_per_dollar"] = lost / cost if cost > 0 else None
            scal["kill_share"] = sum(1 for e in mine if e.get("died")) / len(mine)
            scal["boost_share"] = sum(1 for e in mine if e.get("boosted")) / len(mine)
        else:
            scal.update(lives_per_dollar=None, kill_share=None, boost_share=None)
    return {"rounds": per, "scalars": scal, "modes": modes, "missing": missing}


# ------------------------------------------------------------------------------------------------------------------
def _width(line: str, cell: Mapping[str, Any]) -> float:
    w = float(cell["p75"]) - float(cell["p25"])
    if w > 0:
        return w
    return max(abs(float(cell["p50"])) * ZERO_BAND_SHARE, ZERO_BAND_UNIT.get(line, 1.0))


def place(line: str, v: float, cell: Mapping[str, Any], better: str) -> tuple[str, float, float]:
    """(side "below" / "inside" / "above", distance outside the band in band widths, the part of it on the worse
    side) of value ``v`` against a reference cell."""
    p25, p75 = float(cell["p25"]), float(cell["p75"])
    w = _width(line, cell)
    if v < p25:
        side, dist = "below", (p25 - v) / w
    elif v > p75:
        side, dist = "above", (v - p75) / w
    else:
        return "inside", 0.0, 0.0
    worse = dist if (better == "none" or (better == "high" and side == "below")
                     or (better == "low" and side == "above")) else 0.0
    return side, dist, worse


def _ok_cell(c: Any) -> bool:
    return isinstance(c, Mapping) and all(_f(c.get(k)) is not None for k in ("p25", "p50", "p75"))


def card(rows: Iterable[Mapping[str, Any]], reference: Mapping[str, Any] | None, split: str = "all"
         ) -> list[dict[str, Any]]:
    """The scorecard of ``rows`` (crash rows left out) against ``reference`` split ``split`` (falls back to
    ``all``): one entry per line of :data:`LINES`, ``{line, area, kind, better, n, missing_rows, missing, d, status,
    rounds | value, cell}`` (module docstring). ``n``: games with a value for the line; ``missing_rows``: games whose
    row lacks the field (``missing``: its name); ``d``: the worse-side distance (None: nothing to compare);
    ``status``: inside / below / above / mixed / no reference / no games."""
    ref = dict(reference or {})
    from bloonsim.league.reference import BETTER

    better_of = dict(BETTER)
    better_of.update(ref.get("better") or {})
    splits = ref.get("splits") or {}
    sp = splits.get(split) or splits.get("all") or {}
    ref_lines = sp.get("lines") or {}
    ref_scal = sp.get("scalars") or {}
    ref_modes = (sp.get("modes") or {}).get("main_tower") or {}
    games = [lines_of(r) for r in rows if not r.get("crash")]
    out: list[dict[str, Any]] = []
    for area, line, kind in LINES:
        better = "none" if kind == "mode" else str(better_of.get(line, "none"))
        miss = [g for g in games if line in g["missing"]]
        e: dict[str, Any] = {"line": line, "area": area, "kind": kind, "better": better,
                             "gated": better in ("high", "low"),
                             "missing_rows": len(miss), "missing": miss[0]["missing"][line] if miss else None,
                             "n": 0, "d": None, "status": "no games"}
        if kind == "round":
            vals: dict[int, list[float]] = {}
            n = 0
            for g in games:
                by = g["rounds"].get(line) or {}
                if by:
                    n += 1
                for r, v in by.items():
                    vals.setdefault(int(r), []).append(float(v))
            cells = ref_lines.get(line) or {}
            rounds: dict[int, dict[str, Any]] = {}
            worse: list[float] = []
            below = above = 0.0
            for r in sorted(vals):
                bot = _median(vals[r])
                c = cells.get(str(r))
                ent: dict[str, Any] = {"n": len(vals[r]), "bot": bot}
                if _ok_cell(c) and bot is not None:
                    side, dist, wd = place(line, bot, c, better)
                    ent.update(p25=c["p25"], p50=c["p50"], p75=c["p75"], side=side, dist=round(dist, 3))
                    worse.append(wd)
                    below += dist if side == "below" else 0.0
                    above += dist if side == "above" else 0.0
                rounds[r] = ent
            e.update(n=n, rounds=rounds)
            if worse:
                e["d"] = round(sum(worse) / len(worse), 3)
                wr = [(float(c.get("dist") or 0.0), r) for r, c in rounds.items()
                      if c.get("side") not in (None, "inside") and (better == "none" or
                                                                   (better == "high") == (c.get("side") == "below"))]
                e["worst_round"] = max(wr)[1] if wr else None
                e["status"] = ("inside" if below == 0 and above == 0 else "below" if above == 0 else
                               "above" if below == 0 else "mixed")
            elif n:
                e["status"] = "no reference"
        elif kind == "scalar":
            xs = [float(g["scalars"][line]) for g in games if g["scalars"].get(line) is not None]
            bot = _median(xs)
            c = ref_scal.get(line)
            e.update(n=len(xs), value=bot)
            if _ok_cell(c) and bot is not None:
                side, dist, wd = place(line, bot, c, better)
                e.update(cell={k: c[k] for k in ("n", "p25", "p50", "p75") if k in c}, side=side,
                         d=round(wd, 3), status=side)
            elif xs:
                e["status"] = "no reference"
        else:  # mode: the bot's main tower type against the winners' mode type, per round
            same = tot = 0
            n = 0
            rounds = {}
            by_r: dict[int, Counter] = {}
            for g in games:
                by = (g["modes"].get(line) or {})
                if by:
                    n += 1
                for r, m in by.items():
                    by_r.setdefault(int(r), Counter())[tuple(m)] += 1
            for r in sorted(by_r):
                c = ref_modes.get(str(r))
                top = sorted(by_r[r].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                ent = {"n": sum(by_r[r].values()), "bot": list(top)}
                if isinstance(c, Mapping) and c.get("type"):
                    agree = sum(v for k, v in by_r[r].items() if k[0] == c["type"])
                    same += agree
                    tot += ent["n"]
                    ent.update(winners=[c["type"], *list(c.get("tiers") or [])], same_type=agree)
                rounds[r] = ent
            e.update(n=n, rounds=rounds, same_type_share=round(same / tot, 3) if tot else None)
            e["status"] = "no reference" if n and not tot else ("compared" if tot else "no games")
        if not e["n"] and miss:
            e["status"] = "field missing"
        out.append(e)
    return out


# ------------------------------------------------------------------------------------------------------------------
def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, (list, tuple)):
        return "/".join(str(x) for x in v)
    v = float(v)
    if abs(v) >= 100:
        return f"{v:,.0f}"
    if abs(v) >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v)}"


def text(entries: Sequence[Mapping[str, Any]], *, games: int, split: str, rounds: Sequence[int] = PRINT_ROUNDS) -> str:
    """The scorecard as text: one line per scorecard line, the bot's median beside the winners' p25-p75."""
    out = [f"scorecard: {games} game(s), reference split {split!r}; per round: bot median [winners p25-p75] "
           f"(<: below, >: above); d = mean worse-side distance in band widths; gate: the line counts in the "
           f"verdict's scorecard stage (high / low lines only)",
           f"{'area':8s} {'line':19s} {'better':6s} {'gate':4s} {'n':>4s} {'d':>6s} {'status':12s} "
           + " ".join(f"{'r' + str(r):>22s}" for r in rounds)]
    for e in entries:
        head = f"{e['area']:8s} {e['line']:19s} {e['better']:6s} {'yes' if e.get('gated') else 'no':4s} " \
               f"{e['n']:>4d} {_fmt(e.get('d')):>6s} {str(e.get('status')):12s} "
        if e["kind"] == "round":
            cells = []
            for r in rounds:
                c = (e.get("rounds") or {}).get(r)
                if not c:
                    cells.append(f"{'-':>22s}")
                    continue
                mark = {"below": "<", "above": ">"}.get(str(c.get("side")), " ")
                band = f"[{_fmt(c.get('p25'))}-{_fmt(c.get('p75'))}]" if c.get("p25") is not None else "[no ref]"
                cells.append(f"{mark + _fmt(c.get('bot')) + ' ' + band:>22s}")
            body = " ".join(cells)
            wr = e.get("worst_round")
            if wr is not None and wr not in rounds:
                c = e["rounds"][wr]
                body += (f"  worst r{wr}: {_fmt(c.get('bot'))} [{_fmt(c.get('p25'))}-{_fmt(c.get('p75'))}] "
                         f"({c.get('n')} games)")
        elif e["kind"] == "scalar":
            c = e.get("cell") or {}
            band = f"[{_fmt(c.get('p25'))}-{_fmt(c.get('p75'))}] (winners n {c.get('n')})" if c else "[no ref]"
            body = f"bot {_fmt(e.get('value'))} {band}"
        else:
            parts = []
            for r in rounds:
                c = (e.get("rounds") or {}).get(r)
                if c:
                    parts.append(f"r{r} {_fmt(c.get('bot'))} vs {_fmt(c.get('winners'))}")
            body = (f"same type as the winners' mode in {_fmt(e.get('same_type_share'))} of game-rounds; "
                    + "; ".join(parts))
        if e.get("missing_rows"):
            body += f"  [field missing in {e['missing_rows']} row(s): {e['missing']}]"
        out.append(head + body)
    out.append(f"{'play':8s} {'takeover agreement':19s} -      no   not in the game row (takeover.py, design §8)")
    return "\n".join(out)


def _rows_for(version: str | None, tier: str, file: str | None) -> tuple[list[dict[str, Any]], str]:
    from bloonsim.league import paths
    from bloonsim.league import row as R

    if file:
        p = Path(file)
    else:
        p = paths.path(paths.GAMES, str(version), f"{tier}.jsonl")
    return R.read_rows(p), str(p)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py scorecard",
                                 description="The pro scorecard of a version's games beside the winners.")
    ap.add_argument("--version", default=None, help="a version id (its games/<id>/<tier>.jsonl)")
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--file", default=None, help="a games file instead of --version")
    ap.add_argument("--split", default="all", help="the reference split (default all)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if not a.version and not a.file:
        ap.error("--version or --file")
    from bloonsim.league.reference import load_reference

    rows, src = _rows_for(a.version, a.tier, a.file)
    try:
        ref = load_reference()
    except (OSError, ValueError) as e:
        print(f"scorecard: no reference ({e}); bot values only")
        ref = {}
    if a.split not in (ref.get("splits") or {}) and ref:
        print(f"scorecard: split {a.split!r} not in the reference; using 'all'")
    n_crash = sum(1 for r in rows if r.get("crash"))
    print(f"{src}: {len(rows)} row(s), {n_crash} crash row(s) left out, "
          f"{sum(1 for r in rows if is_m1(r))} with the M1 fields")
    print(text(card(rows, ref, a.split), games=len(rows) - n_crash, split=a.split))
    return 0


__all__ = ["LINES", "M1_FIELD", "card", "is_m1", "lines_of", "main", "place", "text"]
