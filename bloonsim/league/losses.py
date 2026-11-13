"""The loss reader: a label per lost game, read from the facts in its row (``docs/league/DESIGN.md`` §9 table,
``docs/PLAN_2026-11-12_LEAGUE.md`` §4.1 "how it loses", the causes of ``docs/league/LOSS_READING_2026-11-12_TABLES_V2.md``).

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py losses --version ID [--tier fast] [--facts]
    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/league.py losses --file ROWS.jsonl [--facts]

:func:`label` returns two readings of one loss, each "every rule that holds, in order; the first is the label":

* **how it died** (``label`` / ``labels``, design §9 in its order, plus ``eco_leak``): ``crash``; the lives rule: in
  the fatal round or the one before, ``b_lost`` >= half the lives at that round's start; then ``rushed`` (sent bloons
  took at least half of that round's lives, ``b_lost_sent``, and a send cluster of his covering the round, ``rushes``
  by "o", has a non-eco part, cost - eco, >= :data:`RUSH_MIN`), ``eco_leak`` (sent bloons took at least half, but only
  clusters of eco sends covered the round: he killed it with eco sends), else ``natural_round``. A row without
  ``b_lost_sent`` / ``rushes`` / ``b_rush_part`` (before M1) says "field missing" for these three; no dollar fallback;
  ``drained``
  (:data:`DRAIN_ROUNDS` or more rounds with ``b_lost`` >= :data:`DRAIN_LIVES` whose largest ``p_death_now`` in ``fc``
  was below :data:`SAFE_P`); ``failed_attack`` (the non-eco sends of the bot's send clusters cost >= :data:`ATTACK_SHARE` of its cash earned and
  the opponent lost fewer than :data:`ATTACK_LIVES` lives in all); ``idle`` (final ``b_cash`` >= max(:data:`IDLE_CASH`,
  2 x ``b_income``)); ``starved`` (``b_income`` below the winners' p50 in each of the last :data:`STARVED_ROUNDS`
  rounds); ``other``.
* **cause** (``cause`` / ``causes``, the loss reading's causes in its order C, A, B, D, E): ``nothing_early`` (no
  defence value at the end of round 2, or at the end of a round <= 3 in which lives were lost); ``nonpopping_defence``
  (at death, :data:`NONPOP_SHARE` or more of the defence value stands in towers that popped nothing over the game:
  the reading's "glue-only defence"; ``--facts`` prints each tower's pops per $100, no label is read from it);
  ``forecast_wrong`` (the bot died, and every hold forecast in ``fc`` of the fall round (the first that cost
  :data:`FALL_LIVES` or more, else the fatal one) and the one before, taken while it had lost fewer than
  :data:`FALL_LIVES` of the lives it held at the start of those two rounds, read ``p_death_now`` below
  :data:`SAFE_P`: the hold said safe, then the lives fell); ``eco_ahead`` (a round up to the
  fatal one with ``b_eco_part`` above :data:`ECO_AHEAD_MULT` x the winners' p75 eco spend, followed by
  :data:`ECO_AHEAD_LIVES` or more lives lost in that round or the next; a pre-M1 row has no ``b_eco_part`` and is
  read from ``b_eco_sent``, every send with an income change, as an upper bound and said so); ``free_targeting`` (:data:`TARGETING_MIN` or more targeting changes in the fatal round
  and the one before, with median cash at them >= :data:`TARGETING_CASH`).

The thresholds are named parameters of the reader, not of the bot. A rule whose field the row lacks is not evaluated
and is listed in ``missing`` as "<rule>: field missing (<field>)": rows written before M1 have no ``rushes``,
``fatal``, ``board``, ``b_eco_part`` / ``b_rush_part``, ``b_lost_sent``, ``b_earned``.

``facts`` carries what the rules read: death tick and round, the lives rule per round, the leaks of the fatal round by
bloon type (sent / natural), the opponent's eco and rush spend by then, the rush on the field at death, defence value
and cash at death, the board's popping share, the hold forecasts, the targeting changes, the last defence decisions
(rule tag and reason).
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

#: how it died (design §9 order)
LABELS = ("crash", "rushed", "eco_leak", "natural_round", "drained", "failed_attack", "idle", "starved", "other")
#: the loss reading's causes, in its order of section 2 (C, A, B, D, E)
CAUSES = ("nothing_early", "nonpopping_defence", "forecast_wrong", "eco_ahead", "free_targeting")
RUSH_MIN = 250.0
DRAIN_ROUNDS = 3
DRAIN_LIVES = 5
SAFE_P = 0.10
ATTACK_SHARE = 0.20
ATTACK_LIVES = 5
IDLE_CASH = 2000.0
STARVED_ROUNDS = 5
NONPOP_SHARE = 0.6
#: the reading's "eco spend 2 to 4 times the winners' p75"
ECO_AHEAD_MULT = 2.0
ECO_AHEAD_LIVES = 10
TARGETING_MIN = 3
TARGETING_CASH = 750.0
#: forecast_wrong reads the hold forecasts taken before the bot lost this many lives of the fatal span
FALL_LIVES = 10
#: ``fc`` columns (``row.FC_FIELDS``)
FC_TICK, FC_ROUND, FC_CASH, FC_P = 0, 1, 4, (5, 6, 7)
ECO_TOWERS = ("BananaFarm", "MonkeyBank")


def _f(x: Any) -> float | None:
    if x is None or isinstance(x, bool):
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _cells(reference: Mapping[str, Any] | None, line: str) -> dict[int, Mapping[str, Any]]:
    try:
        cells = reference["splits"]["all"]["lines"][line]  # type: ignore[index]
    except (KeyError, TypeError):
        return {}
    out = {}
    for k, c in (cells or {}).items():
        try:
            out[int(k)] = c
        except (TypeError, ValueError):
            continue
    return out


def _round_of_tick(rounds: Sequence[Mapping[str, Any]], tick: int) -> int | None:
    """The round of a tick from the per-round rows (each row's ``tick`` is the round's last sample)."""
    for r in rounds:
        if int(r.get("tick") or 0) >= tick:
            return int(r["r"])
    return int(rounds[-1]["r"]) if rounds else None


def label(row: Mapping[str, Any], reference: Mapping[str, Any] | None) -> dict[str, Any]:
    """The loss labels of a row (module docstring): ``{fid, result, label, labels, cause, causes, facts, missing}``;
    ``label`` None for a row that is not a loss."""
    out: dict[str, Any] = {"fid": row.get("fid"), "result": row.get("result"), "label": None, "labels": [],
                           "cause": None, "causes": [], "facts": {}, "missing": []}
    if row.get("result") != "loss":
        return out
    labels: list[str] = []
    causes: list[str] = []
    missing: list[str] = out["missing"]
    facts: dict[str, Any] = out["facts"]
    if row.get("crash"):
        out.update(label="crash", labels=["crash"])
        facts["crash"] = str(row["crash"]).splitlines()[0][:200]
        return out
    rounds = sorted((r for r in row.get("rounds") or [] if isinstance(r, Mapping) and r.get("r") is not None),
                    key=lambda r: int(r["r"]))
    by_r = {int(r["r"]): r for r in rounds}
    fatal = row.get("fatal") if isinstance(row.get("fatal"), Mapping) else None
    if fatal is not None and fatal.get("error"):
        missing.append(f"fatal: not built ({fatal['error']})")
        fatal = None
    fc = [x for x in row.get("fc") or [] if isinstance(x, (list, tuple)) and len(x) > 7]
    m1 = bool(fatal is not None and rounds and "b_rush_part" in rounds[0] and "b_lost_sent" in rounds[0]
              and row.get("rushes") is not None)
    # the fatal tick and round
    if fatal is not None:
        died, t_end, r_end = bool(fatal.get("died")), int(fatal.get("tick") or 0), int(fatal.get("round") or 0)
    else:
        lv = list(row.get("lives") or []) + [None]
        died = lv[0] is not None and int(lv[0]) <= 0
        t_end = int(row.get("end_tick") or (rounds[-1]["tick"] if rounds else 0))
        r_end = int(row.get("end_round") or (rounds[-1]["r"] if rounds else 0))
        missing.append("fatal: field missing (fatal; death tick and round from end_tick / end_round)")
    facts.update(died=died, tick=t_end, round=r_end, reason=row.get("reason"), adjudicated=row.get("adjudicated"))
    last = by_r.get(r_end) or (rounds[-1] if rounds else {})
    facts.update(def_value=last.get("b_def_value"), cash=last.get("b_cash"), income=last.get("b_income"))

    # ---- how it died: the lives rule in the fatal round and the one before ----
    lives_rounds = []
    how: set[str] = set()
    his_rushes = [e for e in row.get("rushes") or [] if isinstance(e, Mapping) and e.get("by") == "o"]
    for r in (r_end - 1, r_end):
        x = by_r.get(r)
        if x is None or x.get("b_lost") is None or x.get("b_lives") is None:
            continue
        lost = int(x["b_lost"])
        start = int(x["b_lives"]) + lost
        half = start > 0 and lost >= start / 2
        ent: dict[str, Any] = {"r": r, "start": start, "lost": lost, "o_sent": _f(x.get("o_sent")) or 0.0,
                               "o_income": _f(x.get("o_income")) or 0.0, "half": half}
        if m1:
            # the clusters of his covering the round, and the sent bloons' share of its lives
            t1 = int(x.get("tick") or 0)
            t0 = int((by_r.get(r - 1) or {}).get("tick") or 0)
            on = [e for e in his_rushes if int(e.get("tick") or 0) <= t1 and int(e.get("window_end") or 0) >= t0]
            sent = int(x.get("b_lost_sent") or 0)
            to_sent = lost > 0 and 2 * sent >= lost
            rush_on = [e for e in on if (_f(e.get("cost")) or 0.0) - (_f(e.get("eco")) or 0.0) >= RUSH_MIN]
            kind = ("rushed" if to_sent and rush_on else "eco_leak" if to_sent and on else "natural_round")
            ent.update(lost_sent=sent, o_eco_part=x.get("o_eco_part"), o_rush_part=x.get("o_rush_part"),
                       clusters=[[e.get("tick"), e.get("cost"), e.get("eco"), e.get("top")] for e in on],
                       kind=kind if half else None)
            if half:
                how.add(kind)
        lives_rounds.append(ent)
    facts["lives_rule"] = lives_rounds
    if not m1:
        missing.append("rushed / eco_leak / natural_round: field missing (b_lost_sent, rushes, b_rush_part)")
    for k in ("rushed", "eco_leak", "natural_round"):
        if k in how:
            labels.append(k)

    # drained: rounds with lives lost while the forecast said safe
    if not fc:
        missing.append("drained: field missing (fc: no forecast rows)")
    else:
        pmax: dict[int, float] = {}
        for x in fc:
            p = _f(x[FC_P[0]])
            if p is not None and x[FC_ROUND] is not None:
                pmax[int(x[FC_ROUND])] = max(pmax.get(int(x[FC_ROUND]), 0.0), p)
        drained = [int(x["r"]) for x in rounds if int(x.get("b_lost") or 0) >= DRAIN_LIVES
                   and int(x["r"]) in pmax and pmax[int(x["r"])] < SAFE_P]
        facts["drained_rounds"] = drained
        if len(drained) >= DRAIN_ROUNDS:
            labels.append("drained")

    # failed attack
    rushes = row.get("rushes")
    if rushes is None or not m1:
        missing.append("failed_attack: field missing (rushes, b_earned)")
    else:
        mine = [e for e in rushes if isinstance(e, Mapping) and e.get("by") == "b"]
        # the attack part of a cluster: its sends that are not eco sends (a cluster of eco sends is no attack)
        cost = sum((_f(e.get("cost")) or 0.0) - (_f(e.get("eco")) or 0.0) for e in mine)
        earned = _f(last.get("b_earned"))
        o_lost = sum(int(x.get("o_lost") or 0) for x in rounds)
        facts["attack"] = {"rushes": len(mine), "cost": cost, "earned": earned, "o_lost": o_lost}
        if earned and cost >= ATTACK_SHARE * earned and o_lost < ATTACK_LIVES:
            labels.append("failed_attack")

    # idle
    cash, inc = _f(last.get("b_cash")), _f(last.get("b_income"))
    if cash is not None and inc is not None and cash >= max(IDLE_CASH, 2 * inc):
        labels.append("idle")

    # starved
    med = {r: _f(c.get("p50")) for r, c in _cells(reference, "income").items()}
    tail = [x for x in rounds if int(x["r"]) <= r_end and med.get(int(x["r"])) is not None
            and x.get("b_income") is not None][-STARVED_ROUNDS:]
    if not med:
        missing.append("starved: field missing (reference income p50)")
    elif len(tail) >= STARVED_ROUNDS and all(float(x["b_income"]) < float(med[int(x["r"])]) for x in tail):
        labels.append("starved")
    labels = labels or ["other"]

    # ---- causes ----
    early = [{"r": int(x["r"]), "def_value": x.get("b_def_value"), "lost": x.get("b_lost")} for x in rounds
             if 1 <= int(x["r"]) <= 3]
    facts["early"] = early
    if any((_f(e["def_value"]) == 0.0 and (e["r"] == 2 or int(e["lost"] or 0) > 0)) for e in early):
        causes.append("nothing_early")

    board = row.get("board")
    if not isinstance(board, list) or not board:
        missing.append("nonpopping_defence: field missing (board)")
    elif any(len(t) < 4 or t[3] is None for t in board):
        missing.append("nonpopping_defence: field missing (board pops: the engine reported no pops_by_tower)")
    else:
        share, detail = _nonpop(board, row)
        facts["board"] = detail
        if share is not None and share >= NONPOP_SHARE:
            causes.append("nonpopping_defence")

    if not fc:
        missing.append("forecast_wrong: field missing (fc)")
    else:
        # the forecast before the fall: the fall is the first round that cost FALL_LIVES or more (else the fatal
        # round); the decisions of that round and the one before, taken while the bot had lost fewer than
        # FALL_LIVES of the lives it held at the start of those two rounds
        fall = next((int(x["r"]) for x in rounds if int(x.get("b_lost") or 0) >= FALL_LIVES and int(x["r"]) <= r_end),
                    r_end)
        x0 = by_r.get(fall - 1) or by_r.get(fall) or {}
        l0 = None
        if x0.get("b_lives") is not None:
            l0 = int(x0["b_lives"]) + int(x0.get("b_lost") or 0)
        win = [x for x in fc if x[FC_ROUND] is not None and fall - 1 <= int(x[FC_ROUND]) <= fall
               and x[FC_TICK] is not None and int(x[FC_TICK]) <= t_end]
        before = [x for x in win if l0 is not None and x[2] is not None and int(x[2]) > l0 - FALL_LIVES]
        ps = [_f(x[FC_P[0]]) for x in before if _f(x[FC_P[0]]) is not None]
        pa = [_f(x[FC_P[0]]) for x in fc if x[FC_ROUND] is not None and r_end - 1 <= int(x[FC_ROUND]) <= r_end
              and _f(x[FC_P[0]]) is not None]
        facts["hold"] = {"decisions": len(win), "fall_round": fall, "before_fall": len(ps), "lives_at_start": l0,
                         "max_p_before_fall": round(max(ps), 4) if ps else None,
                         "max_p_death": round(max(pa), 4) if pa else None}
        if died and ps and max(ps) < SAFE_P:
            causes.append("forecast_wrong")

    eco_cells = _cells(reference, "eco_spend")
    if not m1:
        missing.append("eco_ahead (approximate): no b_eco_part; b_eco_sent (every send with an income change) read "
                       "as an upper bound of the eco spend")
    if not eco_cells:
        missing.append("eco_ahead: field missing (reference eco_spend)")
    else:
        ahead = []
        for x in rounds:
            r = int(x["r"])
            c = eco_cells.get(r)
            eco = _f(x.get("b_eco_part" if m1 else "b_eco_sent")) or 0.0
            if r > r_end or c is None or _f(c.get("p75")) is None:
                continue
            if eco > ECO_AHEAD_MULT * float(c["p75"]) and eco > 0:
                lost = int(x.get("b_lost") or 0) + int((by_r.get(r + 1) or {}).get("b_lost") or 0)
                ahead.append({"r": r, "eco": eco, "p75": c["p75"], "lost_r_r1": lost})
        facts["eco_ahead"] = ahead
        if any(a["lost_r_r1"] >= ECO_AHEAD_LIVES for a in ahead):
            causes.append("eco_ahead")

    tg = _targeting(row, rounds, fc, r_end, t_end)
    facts["targeting"] = tg
    if tg["n"] >= TARGETING_MIN and tg["median_cash"] is not None and tg["median_cash"] >= TARGETING_CASH:
        causes.append("free_targeting")

    if fatal is not None:
        facts["leaks"] = fatal.get("leaks")
        facts["opp_spend"] = fatal.get("opp_spend")
        facts["rush_on_field"] = fatal.get("rush_on_field")
        facts["decisions"] = fatal.get("decisions")
    out.update(label=labels[0], labels=labels, cause=causes[0] if causes else None, causes=causes)
    return out


def _nonpop(board: Sequence[Sequence[Any]], row: Mapping[str, Any]) -> tuple[float | None, dict[str, Any]]:
    """(share of the defence value in towers that popped nothing over the game, per-tower detail: [type, p1, p2,
    pops, value $, pops per $100] (the last is shown only, no rule reads it))."""
    from bloonsim.league.reference import tower_value

    gd = _gd(row)
    total = weak = 0.0
    towers = []
    for t in board:
        typ = str(t[0])
        if typ in ECO_TOWERS:
            continue
        v = tower_value(gd, typ, int(t[1]), int(t[2])) if gd is not None else 0.0
        pops = int(t[3] or 0)
        total += v
        weak += v if pops == 0 else 0.0
        towers.append([typ, int(t[1]), int(t[2]), pops, round(v), round(100.0 * pops / v, 1) if v > 0 else None])
    share = weak / total if total > 0 else None
    return share, {"towers": towers, "nonpop_share": None if share is None else round(share, 3)}


_GD: dict[tuple[str, str], Any] = {}


def _gd(row: Mapping[str, Any]) -> Any:
    key = (str(row.get("mode") or "Arena"), str(row.get("ruleset") or "Default"))
    if key not in _GD:
        try:
            from bloonsim.data.gamedata import load_game_data

            _GD[key] = load_game_data(None, key[0], key[1])
        except Exception:  # noqa: BLE001 - no game data: values 0
            _GD[key] = None
    return _GD[key]


def _targeting(row: Mapping[str, Any], rounds: Sequence[Mapping[str, Any]], fc: Sequence[Sequence[Any]], r_end: int,
               t_end: int) -> dict[str, Any]:
    """The bot's accepted targeting changes in the fatal round and the one before, with the cash at each (the last
    ``fc`` row at or before it; without ``fc``, that round's ``b_cash``)."""
    by_r = {int(r["r"]): r for r in rounds}
    ticks = []
    for a in row.get("actions") or []:
        if not (isinstance(a, (list, tuple)) and len(a) >= 2 and a[1] == "SetTargeting"):
            continue
        if len(a) >= 6 and a[5] is False:
            continue
        t = int(a[0])
        r = _round_of_tick(rounds, t)
        if r is not None and r_end - 1 <= r <= r_end and t <= t_end:
            ticks.append((t, r))
    cash = []
    src = "fc" if fc else "rounds"
    for t, r in ticks:
        c = None
        if fc:
            prior = [x for x in fc if x[FC_TICK] is not None and int(x[FC_TICK]) <= t]
            c = _f(prior[-1][FC_CASH]) if prior else None
        else:
            c = _f((by_r.get(r) or {}).get("b_cash"))
        if c is not None:
            cash.append(c)
    cash.sort()
    return {"n": len(ticks), "ticks": [t for t, _ in ticks], "median_cash": cash[len(cash) // 2] if cash else None,
            "cash_from": src}


# ------------------------------------------------------------------------------------------------------------------
def _short(x: Any, n: int = 60) -> str:
    s = str(x)
    return s if len(s) <= n else s[: n - 3] + "..."


def lines(res: Mapping[str, Any], row: Mapping[str, Any], facts: bool = False) -> list[str]:
    f = res["facts"]
    head = (f"{row.get('fid')} {row.get('map')} {row.get('opp_kind')} r{f.get('round')} t{f.get('tick')}"
            f"{' died' if f.get('died') else ' (' + str(f.get('reason')) + ')'}: {res['label']} "
            f"[{', '.join(res['labels'])}]; cause {res['cause']} [{', '.join(res['causes'])}]")
    out = [head]
    lr = "; ".join(f"r{x['r']} lost {x['lost']}/{x['start']}"
                   + (f" (to sent bloons {x['lost_sent']})" if x.get("lost_sent") is not None else "")
                   + f", opp sent ${x['o_sent']:,.0f}"
                   + (f" (eco ${_f(x.get('o_eco_part')) or 0:,.0f}, other ${_f(x.get('o_rush_part')) or 0:,.0f})"
                      if "o_rush_part" in x else "")
                   + f" inc {x['o_income']:,.0f}"
                   + (f", clusters on field {x['clusters']}" if x.get("clusters") else "")
                   for x in f.get("lives_rule") or [])
    out.append(f"    lives: {lr or '-'}; def ${_f(f.get('def_value')) or 0:,.0f} cash ${_f(f.get('cash')) or 0:,.0f} "
               f"income {_f(f.get('income')) or 0:,.0f}")
    hold = f.get("hold") or {}
    tg = f.get("targeting") or {}
    fcs = (f"forecast: P(death) now max {hold.get('max_p_death')} in the last 2 rounds; before the fall in "
           f"r{hold.get('fall_round')} ({hold.get('before_fall')} of {hold.get('decisions', '-')} decisions, "
           f"lives at start {hold.get('lives_at_start')}) max {hold.get('max_p_before_fall')}") if hold else "no fc rows"
    out.append(f"    {fcs}; targeting changes {tg.get('n')} (median cash {tg.get('median_cash')}); "
               f"early def/lost {[(e['r'], e['def_value'], e['lost']) for e in f.get('early') or []]}")
    if f.get("leaks") is not None:
        lk = "; ".join(f"r{x['r']} {x['lives']} (sent {x['sent']}, natural {x['natural']}) "
                       + ", ".join(f"{k} {v}" for k, v in list((x.get('by_type') or {}).items())[:5])
                       for x in f["leaks"])
        os_ = f.get("opp_spend") or {}
        rf = f.get("rush_on_field")
        out.append(f"    leaks: {lk}; opp spend by then eco ${os_.get('eco') or 0:,.0f} rush ${os_.get('rush') or 0:,.0f}; "
                   f"rush on field: " + (f"t{rf['tick']} ${rf['cost']:,.0f} {rf['top']} x{rf['sends']}" if rf else "none"))
    if f.get("board"):
        tw = f["board"]["towers"] if facts else [t[:5] for t in f["board"]["towers"]]
        out.append(f"    board at death (type, p1, p2, pops, ${', pops per $100' if facts else ''}): {tw}; share of "
                   f"defence value with 0 pops {f['board']['nonpop_share']}")
    if f.get("eco_ahead"):
        out.append(f"    eco ahead: {f['eco_ahead']}")
    for d in f.get("decisions") or []:
        out.append(f"    t{d.get('tick')} r{d.get('round')} {d.get('how')} {_short(d.get('id'), 50)} ${d.get('cost')} "
                   f"cash {d.get('cash')} pd {d.get('p_death_now')}/{d.get('p_death_expected')}"
                   f"{' held ' + str(d.get('held')) if d.get('held') else ''}: {_short(d.get('reason'), 140)}")
    for m in res["missing"]:
        out.append(f"    {m}")
    if facts:
        out.append(f"    facts: {f}")
    return out


def table(results: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """Share per label and per cause, the three commonest with three fids each."""
    n = len(results)
    out = [f"{n} loss(es)"]
    for key, names in (("label", LABELS), ("cause", CAUSES)):
        c = Counter(str(r[key]) for r in results)
        out.append(f"by {key} (the first rule that holds):")
        for k, v in c.most_common():
            fids = [str(r["fid"]) for r in results if str(r[key]) == k][:3]
            out.append(f"  {k:20s} {v:3d}  {100.0 * v / n if n else 0:5.1f} %  e.g. {', '.join(fids)}")
        allc = Counter(x for r in results for x in r[key + "s"])
        out.append(f"  every rule that holds: " + ", ".join(f"{k} {allc.get(k, 0)}" for k in names if allc.get(k)))
    miss = Counter(m.split(":")[0] for r in results for m in r["missing"] if "field missing" in m)
    if miss:
        out.append("not evaluated (field missing): " + ", ".join(f"{k} in {v}" for k, v in sorted(miss.items())))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py losses", description="The loss table of a version's games.")
    ap.add_argument("--version", default=None, help="a version id (its games/<id>/<tier>.jsonl)")
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--file", default=None, help="a games file instead of --version")
    ap.add_argument("--facts", action="store_true", help="print every fact the rules read")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if not a.version and not a.file:
        ap.error("--version or --file")
    from bloonsim.league import paths
    from bloonsim.league import row as R
    from bloonsim.league.reference import load_reference

    p = Path(a.file) if a.file else paths.path(paths.GAMES, str(a.version), f"{a.tier}.jsonl")
    rows = R.read_rows(p)
    try:
        ref = load_reference()
    except (OSError, ValueError) as e:
        print(f"losses: no reference ({e}): starved and eco_ahead not evaluated")
        ref = {}
    lost = [r for r in rows if r.get("result") == "loss"]
    print(f"{p}: {len(rows)} row(s), {len(lost)} loss(es)")
    results = []
    for r in lost:
        res = label(r, ref)
        results.append(res)
        for ln in lines(res, r, a.facts):
            print(ln)
    for ln in table(results, lost):
        print(ln)
    return 0


__all__ = ["CAUSES", "LABELS", "label", "main", "table"]
