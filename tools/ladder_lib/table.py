"""The verdict of a round and ``TABLE_r<K>.md`` (``ROUND_LADDER.md`` §2.2, §2.7; briefs L1 item 4 and L2 item 4).

    tools/ladder.py table --version V --round K [--loadout own]

Judges the ``.ladder.json`` games on disk against the reference runs P (``ladder/_ref/<match>.json``); no game is
played. P is the pro in the seat (the bot's slot of the record) in run P; where run P differs from the record by more
than the fidelity tolerances at the boundary (``sim_off``), or there is no run P (``no_p``: a seat of the record
holds a non-native tower), the record is P and the seat-round is left out of the pass rate. That is the split tests'
rule; the whole verdict (the default ``VERDICT``) takes P from ``LadderParams.P_SOURCE`` ("record": the record
itself, ``precord``, each quantity it lacks from run P and marked; no seat left out for ``sim_off`` or ``no_p``).

**Round lengths** (the near horizon's payouts, the game end's rounds): per round, the median over the reference
files of the record's ``start(r+1) - start(r)`` (engine ticks; ``reference.json`` has no round-length line).
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.decision_core.plan import lives_worth

#: quantities of the per-round table, in order: (key, label, worse side, winners' line or None)
QUANTITIES = (("lives", "lives", "low", None), ("lives_lost", "lives lost in the round", "high", "lives_lost"),
              ("income", "income", "low", "income"), ("liquid", "liquid (cash + sell)", "low", None),
              ("farm_rate", "farm rate ($/round)", "low", None), ("cash", "cash", "none", "cash_unspent"),
              ("farms", "farms", "none", "farms"), ("def_value", "defence value", "none", "def_value"),
              ("hold1", "hold1 lives lost", "high", None), ("hold2", "hold2 lives lost", "high", None),
              ("T", "T(k+1), the round end tick", "none", None))


# ------------------------------------------------------------------------------------------------------------------
# context shared by every fixture of a table
# ------------------------------------------------------------------------------------------------------------------
class Context:
    """Round lengths, game data per rules, the winners' reference, payouts."""

    def __init__(self, refs: Mapping[str, Mapping[str, Any]]) -> None:
        from bloonsim.league.reference import load_reference

        self.winners = load_reference()
        lens: dict[int, list[int]] = {}
        for ref in refs.values():
            st = {int(k): int(v) for k, v in (ref.get("record_round_starts") or {}).items()}
            for r, t in st.items():
                if r + 1 in st:
                    lens.setdefault(r, []).append(st[r + 1] - t)
        self.round_len = {r: float(statistics.median(v)) for r, v in sorted(lens.items()) if v}
        self._gd: dict[tuple[str, str], Any] = {}
        self._recp: dict[tuple[str, int], Any] = {}
        self._rows: dict[tuple, dict[str, Any]] = {}

    def p_record(self, match_id: str, slot: int, j: int, gd: Any, params: Any) -> dict[str, Any]:
        """P's record row at the record's start of round j+1 (``precord.RecordP.row``); a record that cannot be
        read or is flagged ``modified_client``: ``{"excluded": why, "missing": every quantity}``."""
        from ladder_lib import precord as PR

        key = (str(match_id), id(gd))
        if key not in self._recp:
            rec, why = PR.load_record(str(match_id))
            self._recp[key] = PR.RecordP(rec, gd) if rec is not None else why
        rp = self._recp[key]
        if isinstance(rp, str) or rp is None:
            return {"excluded": rp, "why": rp, "missing": list(PR.P_FIELDS)}
        rk = (key, int(slot), int(j), float(params.FARM_COLLECT), float(getattr(params, "P_COLLECT_MIN_BANANAS", 10)))
        if rk not in self._rows:
            self._rows[rk] = rp.row(int(slot), int(j), rk[3], rk[4])
        return dict(self._rows[rk])

    def gd(self, mode: str, ruleset: str) -> Any:
        key = (str(mode), str(ruleset))
        if key not in self._gd:
            from bloonsim.data.gamedata import load_game_data

            self._gd[key] = load_game_data(None, key[0], key[1])
        return self._gd[key]

    def length(self, r: int) -> float:
        if r in self.round_len:
            return self.round_len[r]
        return self.round_len[max(self.round_len)] if self.round_len else 1500.0

    def near(self, k: int, n: int, gd: Any) -> tuple[float, float]:
        """(payouts, rounds) of the ``n`` rounds after round k."""
        from bloonsim.league.takeover import payout_ticks

        ticks = sum(self.length(r) for r in range(int(k) + 1, int(k) + 1 + int(n)))
        return ticks / payout_ticks(gd), float(n)

    def end(self, k: int, tick: int, gd: Any) -> tuple[float, float]:
        """(payouts, rounds) to the expected game end after ``tick`` (``takeover.remaining_payouts``; rounds by
        the median round lengths from round k+1 on)."""
        from bloonsim.league.takeover import payout_ticks, remaining_payouts

        pay = float(remaining_payouts(int(tick), gd))
        left = pay * payout_ticks(gd)
        rounds = 0.0
        r = int(k) + 1
        while left > 0 and r < 400:
            ln = self.length(r)
            rounds += min(1.0, left / ln) if ln > 0 else 1.0
            left -= ln
            r += 1
        return pay, rounds

    def winners_cell(self, line: str | None, map_name: str | None, rnd: int) -> tuple[dict | None, str | None]:
        if line is None:
            return None, None
        sp = self.winners.get("splits") or {}
        for split in (f"map:{map_name}", "all"):
            cell = (((sp.get(split) or {}).get("lines") or {}).get(line) or {}).get(str(int(rnd)))
            if cell:
                return cell, split
        return None, None


# ------------------------------------------------------------------------------------------------------------------
# one fixture
# ------------------------------------------------------------------------------------------------------------------
def _sim_off(sim: Mapping[str, Any] | None, rec: Mapping[str, Any] | None, params: Any) -> str | None:
    """Why run P's snapshot is off the record at the boundary (None: within the tolerances, or nothing to compare)."""
    if not sim or not rec or rec.get("lives") is None or rec.get("cash") is None:
        return None
    dl = abs(int(sim["lives"]) - int(rec["lives"]))
    lt = max(float(params.SIM_LIVES_TOL), params.SIM_LIVES_TOL_REL * float(rec["lives"]))
    dc = abs(float(sim["cash"]) - float(rec["cash"]))
    ct = max(float(params.SIM_CASH_TOL), params.SIM_CASH_TOL_REL * abs(float(rec["cash"])))
    why = []
    if dl > lt:
        why.append(f"lives {sim['lives']} vs record {rec['lives']}")
    if dc > ct:
        why.append(f"cash {sim['cash']:.0f} vs record {rec['cash']:.0f}")
    return "; ".join(why) or None


def _fw(liquid: float, income: float, farm_rate: float, payouts: float, rounds: float, collect: float) -> float:
    return float(liquid) + float(income) * float(payouts) + float(farm_rate) * float(rounds) * float(collect)


def _lives_before(game: Mapping[str, Any], k: int) -> int | None:
    if int(k) <= 1:
        st = (game.get("start") or {}).get("lives")
        return None if not st else int(st[int(game["bot_slot"])])
    sn = ((game.get("snaps") or {}).get(str(int(k) - 1)) or {}).get("bot")
    return None if sn is None else int(sn["lives"])


def _p_lives_before(ref: Mapping[str, Any], q: int, k: int, src: str, start: int | None = None) -> int | None:
    """P's lives at the end of round k-1 (round 1: ``start``, the game's starting lives)."""
    if int(k) <= 1:
        return start
    if src == "sim":
        sn = ((((ref.get("sim") or {}).get("snaps") or {}).get(str(int(k) - 1))) or {}).get(str(q))
    else:
        sn = (((ref.get("record") or {}).get(str(q)) or {}).get(str(int(k) - 1)))
    return None if not sn or sn.get("lives") is None else int(sn["lives"])


def judge_fixture(game: Mapping[str, Any], ref: Mapping[str, Any] | None, ctx: Context, params: Any,
                  k: int) -> dict[str, Any]:
    """The verdict of one fixture at the end of round ``k`` (§2.2): H1, H2, H3, the reported gaps, and the
    quantities of both sides. ``counted`` False: ``sim_off`` / ``no_p`` / no reference / a crash."""
    k = int(k)
    fid = str(game.get("fid"))
    q = int(game.get("bot_slot") if game.get("bot_slot") is not None else -1)
    out: dict[str, Any] = {"fid": fid, "seat": game.get("seat"), "map": game.get("map"), "k": k,
                           "bot_towers": game.get("bot_towers"), "opp_towers": game.get("opp_towers"),
                           "pro_towers": (((ref or {}).get("towers") or {}).get(str(game.get("bot_slot")))),
                           "wall_s": game.get("wall_s"),
                           "start_cash": ((game.get("start") or {}).get("cash") or [None, None])[
                               int(game.get("bot_slot") or 0)],
                           "p_source": None, "sim_off": None, "no_p": None, "counted": True, "fail": False,
                           "failed": [], "gaps": [], "tests": {}, "B": None, "P": None, "P_record": None,
                           "P_sim": None, "short": {"H1": 0.0, "H2": 0.0, "H3": 0.0}}
    if game.get("crash"):
        out.update(counted=False, fail=True, failed=["crash"])
        out["gaps"].append("crash: " + str(game["crash"]).splitlines()[0][:200])
        return out
    snaps = game.get("snaps") or {}
    B = (snaps.get(str(k)) or {}).get("bot")
    end = game.get("end") or {}
    if ref is None:
        out.update(counted=False, no_p="no reference file")
    sim = (ref or {}).get("sim") or None
    P_sim = (((sim or {}).get("snaps") or {}).get(str(k)) or {}).get(str(q)) if sim else None
    P_rec = ((((ref or {}).get("record") or {}).get(str(q))) or {}).get(str(k))
    out["P_sim"], out["P_record"] = P_sim, P_rec
    from ladder_lib.ref import untrusted_slots

    bad = untrusted_slots(ref).get(q)
    if bad:
        # [pool-roles] a P-only seat (the pro played a manual-aim tower): run P replays his aims open loop, so the
        # split tests (run P's lives, hold and FW) are not judged; the whole verdict takes P from the record
        why = f"n/a: run P untrusted ({bad})"
        out.update(counted=False, no_p=why, P_sim=None)
        out["tests"] = {t: {"pass": None, "why": why} for t in ("H1", "H2", "H3")}
        B0 = (snaps.get(str(k)) or {}).get("bot")
        out["B"] = dict(B0) if B0 is not None else None
        return out
    if P_sim is not None:
        off = _sim_off(P_sim, P_rec, params)
        if off:
            out["sim_off"] = off
            out["counted"] = False
            P, src = P_rec, "record"
        else:
            P, src = P_sim, "sim"
    else:
        if ref is not None:
            out["no_p"] = (ref or {}).get("sim_reason") or ("run P did not reach the round" if sim else "no run P")
            out["counted"] = False
        P, src = P_rec, "record"
    out["p_source"] = src if P is not None else None
    out["P"] = P
    if B is None:
        dead = bool(end.get("bot_dead"))
        out["fail"] = True
        out["failed"].append("H1")
        out["tests"]["H1"] = {"pass": False, "why": "bot dead before T(k+1)" if dead else
                              f"no snapshot at the end of round {k} (game end {end.get('why')})"}
        out["short"]["H1"] = 1e6
        return out
    T_B = int((game.get("round_ticks") or {}).get(str(k + 1)) or B["tick"])
    if P is None:
        out["counted"] = False
        out["gaps"].append("no P: neither run P nor the record reached the end of the round")
        out["B"] = dict(B)
        return out
    T_P = int((sim.get("round_ticks") or {}).get(str(k + 1)) or P.get("tick")) if src == "sim" else \
        int(P.get("engine_tick") or P.get("tick"))
    gd = ctx.gd(*(_rules_of(game)))
    from bloonsim.league.takeover import payout_ticks

    per = float(payout_ticks(gd))
    # ---- H1 lives
    slack = params.lives_slack(k)
    bl, pl = int(B["lives"]), int(P["lives"]) if P.get("lives") is not None else None
    h1 = {"pass": True, "lives_B": bl, "lives_P": pl, "slack": slack}
    if bl <= 0:
        h1.update({"pass": False, "why": "bot dead"})
        out["short"]["H1"] = 1e6
    elif pl is not None and bl < pl - slack:
        h1.update({"pass": False, "why": f"lives {bl} < {pl} - {slack}"})
        out["short"]["H1"] = float(pl - slack - bl)
    out["tests"]["H1"] = h1
    # ---- H2 hold (L2)
    hb = (((game.get("hold") or {}).get(str(k))) or {}).get("h1")
    hp = None
    if src == "sim":
        hp = ((((sim.get("hold") or {}).get(str(k))) or {}).get(str(q)) or {}).get("h1")
    h2: dict[str, Any] = {"pass": True, "hold_B": hb, "hold_P": hp, "slack": params.HOLD_SLACK}
    if hb is None:
        h2.update({"pass": None, "why": "no hold of the bot (game did not reach T(k+2))"})
    elif hp is None:
        h2.update({"pass": None, "why": "no hold reference (P is the record): reported, not failed"})
        out["gaps"].append(f"H2 n/a: bot frozen hold lost {hb['lost']}{' (dead)' if hb.get('dead') else ''}, "
                           "no P hold")
    else:
        if hb.get("dead") and not hp.get("dead"):
            h2.update({"pass": False, "why": "bot dies in the frozen hold, P does not"})
            out["short"]["H2"] = 1e6
        elif int(hb["lost"]) > int(hp["lost"]) + params.HOLD_SLACK:
            h2.update({"pass": False, "why": f"hold lost {hb['lost']} > {hp['lost']} + {params.HOLD_SLACK}"})
            out["short"]["H2"] = float(int(hb["lost"]) - int(hp["lost"]) - params.HOLD_SLACK)
    if getattr(params, "H2_MODE", "frozen") == "live":
        # the hold judged live: lives the bot lost in its own round k+1 against P's (the frozen hold is reported)
        out["short"]["H2"] = 0.0
        nb = ((snaps.get(str(k + 1)) or {}).get("bot") or {}).get("lives")
        npl = None
        if src == "sim":
            npl = ((((sim or {}).get("snaps") or {}).get(str(k + 1)) or {}).get(str(q)) or {}).get("lives")
        else:
            npl = (((((ref or {}).get("record") or {}).get(str(q))) or {}).get(str(k + 1)) or {}).get("lives")
        live = {"pass": True, "mode": "live", "frozen_B": hb, "frozen_P": hp, "hold_B": hb, "hold_P": hp,
                "slack": params.HOLD_SLACK}
        if nb is None or npl is None or pl is None:
            live.update({"pass": None, "why": "no T(k+2) snapshot of the bot or P: live hold not judged"})
        else:
            lb_live, lp_live = max(0, bl - int(nb)), max(0, int(pl) - int(npl))
            live.update({"live_lost_B": lb_live, "live_lost_P": lp_live})
            if lb_live > lp_live + params.HOLD_SLACK:
                live.update({"pass": False, "why": f"live round {k + 1} lost {lb_live} > P {lp_live} + "
                                                   f"{params.HOLD_SLACK}"})
                out["short"]["H2"] = float(lb_live - lp_live - params.HOLD_SLACK)
        if hb is not None and hp is not None and int(hb["lost"]) > int(hp["lost"]) + params.HOLD_SLACK:
            out["gaps"].append(f"frozen hold {hb['lost']} (natural {hb.get('lost_natural')}, sent "
                               f"{hb.get('lost_sent')}) > P {hp['lost']} + {params.HOLD_SLACK} (reported)")
        h2 = live
    out["tests"]["H2"] = h2
    hb2 = (((game.get("hold") or {}).get(str(k))) or {}).get("h2")
    hp2 = ((((sim.get("hold") or {}).get(str(k))) or {}).get(str(q)) or {}).get("h2") if src == "sim" else None
    if hb2 is not None and hp2 is not None and int(hb2["lost"]) > int(hp2["lost"]) + params.HOLD_SLACK:
        out["gaps"].append(f"hold2 {hb2['lost']} > P {hp2['lost']} + {params.HOLD_SLACK}")
    # ---- H3 economy
    inc_B, inc_P = float(B["income"]), float(P.get("income") or 0.0)
    fr_B, fr_P = float(B.get("farm_rate") or 0.0), float(P.get("farm_rate") or 0.0)
    liq_P = float(P.get("liquid") or 0.0)
    liq_B = float(B["liquid"])
    adj = inc_B * (T_P - T_B) / per if params.CLOCK_ADJUST and per > 0 else 0.0
    liq_Bc = liq_B + adj
    h3: dict[str, Any] = {"pass": True, "income_B": inc_B, "income_P": inc_P, "farm_rate_B": fr_B,
                          "farm_rate_P": fr_P, "liquid_B": liq_B, "liquid_B_clock": round(liq_Bc, 1),
                          "liquid_P": liq_P, "T_B": T_B, "T_P": T_P}
    dom = inc_B >= inc_P - params.INCOME_EPS and fr_B >= fr_P and liq_Bc >= params.LIQUID_FRAC * liq_P
    pn, rn = ctx.near(k, params.NEAR_ROUNDS, gd)
    pe, re_ = ctx.end(k, T_P, gd)
    fwn_B = _fw(liq_Bc, inc_B, fr_B, pn, rn, params.FARM_COLLECT)
    fwn_P = _fw(liq_P, inc_P, fr_P, pn, rn, params.FARM_COLLECT)
    fwe_B = _fw(liq_Bc, inc_B, fr_B, pe, re_, params.FARM_COLLECT)
    fwe_P = _fw(liq_P, inc_P, fr_P, pe, re_, params.FARM_COLLECT)
    h3.update({"fw_near_B": round(fwn_B, 1), "fw_near_P": round(fwn_P, 1), "fw_end_B": round(fwe_B, 1),
               "fw_end_P": round(fwe_P, 1), "payouts_near": round(pn, 2), "payouts_end": round(pe, 2),
               "rounds_end": round(re_, 2)})
    if dom:
        h3["mode"] = "dominance"
    else:
        h3["mode"] = "priced"
        near_bad = fwn_B < params.FW_FRAC * fwn_P
        end_bad = fwe_B < params.FW_FRAC * fwe_P
        if near_bad and end_bad:
            h3.update({"pass": False, "why": f"FW near {fwn_B:.0f} < {params.FW_FRAC} x {fwn_P:.0f} and end "
                                             f"{fwe_B:.0f} < {params.FW_FRAC} x {fwe_P:.0f}"})
            out["short"]["H3"] = float(params.FW_FRAC * fwn_P - fwn_B)
        elif near_bad or end_bad:
            out["gaps"].append(f"H3 trade: FW near {fwn_B:.0f} vs {fwn_P:.0f}, end {fwe_B:.0f} vs {fwe_P:.0f}")
    out["tests"]["H3"] = h3
    # ---- winners' ranges (reported)
    lb = _lives_before(game, k)
    B2 = dict(B)
    B2["lives_lost"] = None if lb is None else max(0, lb - bl)
    B2["hold1"] = None if hb is None else int(hb["lost"])
    B2["hold2"] = None if hb2 is None else int(hb2["lost"])
    B2["T"] = T_B
    out["B"] = B2
    P2 = dict(P)
    st = ((game.get("start") or {}).get("lives") or [None, None])[q]
    plb = _p_lives_before(ref or {}, q, k, src, st)
    P2["lives_lost"] = None if plb is None or pl is None else max(0, plb - pl)
    P2["hold1"] = None if hp is None else int(hp["lost"])
    P2["T"] = T_P
    out["P"] = P2
    if P_sim is not None:
        ps = dict(P_sim)
        slb = _p_lives_before(ref or {}, q, k, "sim", st)
        ps["lives_lost"] = None if slb is None else max(0, slb - int(P_sim["lives"]))
        hs = ((((sim.get("hold") or {}).get(str(k))) or {}).get(str(q)) or {}).get("h1")
        ps["hold1"] = None if hs is None else int(hs["lost"])
        ps["T"] = (sim.get("round_ticks") or {}).get(str(k + 1))
        out["P_sim"] = ps
    if P_rec is not None and P_rec.get("lives") is not None:
        pr = dict(P_rec)
        rlb = _p_lives_before(ref or {}, q, k, "record", st)
        pr["lives_lost"] = None if rlb is None else max(0, rlb - int(P_rec["lives"]))
        pr["T"] = P_rec.get("engine_tick")
        out["P_record"] = pr
    for line, key, side in (("income", "income", "low"), ("lives_lost", "lives_lost", "high"),
                            ("cash_unspent", "cash", "high")):
        cell, split = ctx.winners_cell(line, game.get("map"), k)
        v = B2.get(key)
        if cell is None or v is None:
            continue
        if side == "low" and cell.get("p25") is not None and float(v) < float(cell["p25"]):
            out["gaps"].append(f"{key} {v:.0f} below the winners' p25 {cell['p25']:.0f} ({split})")
        if side == "high" and cell.get("p75") is not None and float(v) > float(cell["p75"]):
            out["gaps"].append(f"{key} {v:.0f} above the winners' p75 {cell['p75']:.0f} ({split})")
    if out["sim_off"]:
        out["gaps"].append(f"sim_off: {out['sim_off']}")
    out["failed"] = [t for t in ("H1", "H2", "H3") if (out["tests"].get(t) or {}).get("pass") is False]
    out["fail"] = bool(out["failed"])
    return out


def p_wealth(row: Mapping[str, Any], T: int, collect: float, j: int, ctx: Context, gd: Any,
             params: Any) -> dict[str, Any]:
    """``{fw_near, fw_end, W_near, W_end}`` of a P row at tick ``T`` (judged after round ``j``; life price of round
    j-1): :func:`judge_whole`'s P side, the farm share ``collect``. {} when the row lacks lives or liquid."""
    if row.get("lives") is None or row.get("liquid") is None:
        return {}
    inc, fr, liq = float(row.get("income") or 0.0), float(row.get("farm_rate") or 0.0), float(row["liquid"])
    pn, rn = ctx.near(int(j), params.NEAR_ROUNDS, gd)
    pe, re_ = ctx.end(int(j), int(T), gd)
    fn, fe = _fw(liq, inc, fr, pn, rn, collect), _fw(liq, inc, fr, pe, re_, collect)
    lw = lives_worth(int(row["lives"]))
    return {"fw_near": round(fn, 1), "fw_end": round(fe, 1), "W_near": round(fn + lw, 1), "W_end": round(fe + lw, 1)}


#: the quantities of ``P_diff`` (record - run P)
P_DIFF_KEYS = ("lives", "cash", "income", "liquid", "sell_total", "farm_rate", "fw_near", "fw_end", "W_near", "W_end",
               "T")


def _both_sources(out: dict[str, Any], pr: Mapping[str, Any], ps: Mapping[str, Any] | None, sim_T: Any, j: int,
                  ctx: Context, gd: Any, params: Any) -> None:
    """``out["P_record"]`` / ``["P_sim"]`` (each with its own W at its own T, both with ``FARM_COLLECT``: the
    coordinator 2026-11-13, B and P share one forward collection share; the record's pickup share ``collect`` is a
    reported column only) and ``["P_diff"]`` = record - run P, whatever ``P_SOURCE`` is."""
    rec = None
    if pr and not pr.get("excluded") and pr.get("T") is not None:
        rec = dict(pr)
        rec.update(p_wealth(rec, int(rec["T"]), float(params.FARM_COLLECT), j, ctx, gd, params))
    sm = None
    if ps is not None:
        sm = dict(ps)
        sT = int(sim_T) if sim_T is not None else int(ps.get("tick") or 0)
        sm["T"] = sT
        sm.update(p_wealth(sm, sT, float(params.FARM_COLLECT), j, ctx, gd, params))
    out["P_record"], out["P_sim"] = rec, sm
    if rec is not None and sm is not None:
        out["P_diff"] = {x: (None if rec.get(x) is None or sm.get(x) is None else round(float(rec[x]) - float(sm[x]), 2))
                         for x in P_DIFF_KEYS}


def seat_whole_rows(games: Sequence[Mapping[str, Any]], ws: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rows for ``precord.diff_lines``: one per game, its whole verdict's two P sources and their difference."""
    rows = []
    for g, w in zip(games, ws):
        pr = w.get("P_record") or {}
        rows.append({"fid": g.get("fid"), "rec": pr, "sim": w.get("P_sim"), "diff": w.get("P_diff"),
                     "simulated": w.get("p_simulated") or (pr.get("missing") if pr else None),
                     "why": None if w.get("counted") else
                     (f"not counted: sim_off {w['sim_off']}" if w.get("sim_off") else
                      f"not counted: {w.get('why')}")})
    return rows


def judge_whole(game: Mapping[str, Any], ref: Mapping[str, Any] | None, ctx: Context, params: Any,
                k: int) -> dict[str, Any]:
    """The whole-position verdict of round ``k`` (ROUND1_READING.md §4a, the owner's rule): judged at T(k+2), after
    the bot played round k+1 itself, against P at its own T(k+2) (run P, else the record; ``sim_off`` by the same
    tolerances there). ``W = FW + plan.lives_worth(lives)`` at the near and end horizons (FW as H3, from round k+1,
    the bot's liquid moved to P's clock). V1: ``W_B < FW_FRAC x W_P - W_EPS`` at both horizons; V2: ``lives_B <
    lives_P`` and ``FW_B < FW_P`` at both horizons. ``cls``: behind on both / lives only / economy only / none (FW at
    the near horizon). The frozen hold of round k+1 is reported with its natural / sent split, never a fail.

    ``params.P_SOURCE`` "record" (default): P's lives, cash, income, board and T(k+2) from the record itself
    (``precord``), each quantity the record lacks from run P (listed in ``p_simulated``); no seat is left out for
    ``sim_off`` or for a tower run P cannot play. FW uses ``FARM_COLLECT`` for B and P alike. "sim": run P
    (else the reference file's record part, not counted), the behaviour before. Both sources' P and their difference
    (record - run P) are always carried: ``P_record``, ``P_sim``, ``P_diff``."""
    from bloonsim.league.takeover import payout_ticks

    k = int(k)
    j = k + 1
    q = int(game.get("bot_slot") if game.get("bot_slot") is not None else -1)
    mode = str(getattr(params, "P_SOURCE", "record"))
    out: dict[str, Any] = {"k": k, "at": f"T({k + 2})", "fail": False, "failed": [], "counted": True, "cls": None,
                           "B": None, "P": None, "p_source": None, "p_mode": mode, "p_simulated": [],
                           "sim_off": None, "sim_vs_record": None, "why": None, "P_record": None, "P_sim": None,
                           "P_diff": None}
    if game.get("crash"):
        out.update(fail=True, failed=["crash"], counted=False, why="crash")
        return out
    B = ((game.get("snaps") or {}).get(str(j)) or {}).get("bot")
    sim = (ref or {}).get("sim") or None
    P_sim = (((sim or {}).get("snaps") or {}).get(str(j)) or {}).get(str(q)) if sim else None
    P_rec = ((((ref or {}).get("record") or {}).get(str(q))) or {}).get(str(j))
    sim_T = ((sim or {}).get("round_ticks") or {}).get(str(j + 1)) if sim else None
    gd = ctx.gd(*(_rules_of(game)))
    mid = str(game.get("seat") or game.get("fid") or "").split("/")[0]
    pr = ctx.p_record(mid, q, j, gd, params) if q in (0, 1) else {"excluded": "no bot slot", "missing": []}
    # the flag (the owner, 2026-11-14): the powers P used by this verdict's tick that the bot cannot have
    from bloonsim.league.game import BOT_POWERS

    t_p = pr.get("T")
    out["p_powers"] = sorted({str(a.get("power")) for a in getattr(ctx._recp.get((mid, id(gd))), "acts", ())
                              if a.get("type") == "ActivatePower" and int(a.get("p", -1)) == q
                              and str(a.get("power")) not in BOT_POWERS
                              and (t_p is None or int(a.get("tick") or 0) <= int(t_p))})
    collect_P = float(params.FARM_COLLECT)
    if mode == "record":
        from ladder_lib.precord import merge

        out["sim_vs_record"] = _sim_off(P_sim, P_rec, params) if P_sim is not None else None
        from ladder_lib.ref import untrusted_slots

        bad = untrusted_slots(ref).get(q)
        if bad:  # [pool-roles] run P replays this pro's own aims open loop: it never fills a quantity
            out["run_p_untrusted"] = bad
        if pr.get("excluded"):
            P, src, simulated = None, None, []
            out.update(counted=False, why=f"record not used: {pr['excluded']}")
        else:
            P, simulated = merge(pr, None if bad else P_sim, None if bad else sim_T)
            if bad and pr.get("missing"):
                out["why"] = (f"run P untrusted ({bad}): the record lacks {', '.join(pr['missing'])}")
            src = "record" if not simulated else ("sim" if set(simulated) >= {"lives", "cash", "T"} else
                                                    "record+sim")
        out["p_simulated"] = simulated
    else:
        if P_sim is not None:
            off = _sim_off(P_sim, P_rec, params)
            if off:
                out.update(sim_off=off, counted=False)
                P, src = P_rec, "record"
            else:
                P, src = P_sim, "sim"
        else:
            P, src = P_rec, "record"
            out["counted"] = False
        if ref is None:
            out["counted"] = False
    out["p_source"] = src if P else None
    _both_sources(out, pr, P_sim, sim_T, j, ctx, gd, params)
    end = game.get("end") or {}
    if B is None:
        dead = bool(end.get("bot_dead"))
        out.update(fail=True, failed=["V1"], why="bot dead in round k+1" if dead else
                   f"no snapshot at T({k + 2}) (game end {end.get('why')}; run --round {k} again)")
        if not dead:
            out["counted"] = False
            out["fail"] = False
            out["failed"] = []
        return out
    if not P or P.get("lives") is None or P.get("liquid") is None:
        out.update(counted=False, why=out.get("why") or (f"no P at T(k+2) (record: {pr['why']})" if pr.get("why")
                                                         else "no P at T(k+2)"), B=dict(B))
        return out
    per = float(payout_ticks(gd))
    T_B = int((game.get("round_ticks") or {}).get(str(j + 1)) or B["tick"])
    if mode == "record":
        T_P = int(P["T"]) if P.get("T") is not None else int(B["tick"])
    else:
        T_P = int(((sim or {}).get("round_ticks") or {}).get(str(j + 1)) or P.get("tick")) if src == "sim" else \
            int(P.get("engine_tick") or P.get("tick"))
    inc_B, inc_P = float(B["income"]), float(P.get("income") or 0.0)
    fr_B, fr_P = float(B.get("farm_rate") or 0.0), float(P.get("farm_rate") or 0.0)
    adj = inc_B * (T_P - T_B) / per if params.CLOCK_ADJUST and per > 0 else 0.0
    liq_B, liq_P = float(B["liquid"]) + adj, float(P["liquid"])
    pn, rn = ctx.near(j, params.NEAR_ROUNDS, gd)
    pe, re_ = ctx.end(j, T_P, gd)
    fw = {"near_B": _fw(liq_B, inc_B, fr_B, pn, rn, params.FARM_COLLECT),
          "near_P": _fw(liq_P, inc_P, fr_P, pn, rn, collect_P),
          "end_B": _fw(liq_B, inc_B, fr_B, pe, re_, params.FARM_COLLECT),
          "end_P": _fw(liq_P, inc_P, fr_P, pe, re_, collect_P)}
    lb, lp = int(B["lives"]), int(P["lives"])
    W = {h: fw[h] + lives_worth(lb if h.endswith("_B") else lp) for h in fw}
    behind_w = [W[f"{h}_B"] < W[f"{h}_P"] - (1.0 - float(params.FW_FRAC)) * abs(W[f"{h}_P"]) - float(params.W_EPS)
                for h in ("near", "end")]  # W can be negative below half lives
    behind_fw = [fw[f"{h}_B"] < fw[f"{h}_P"] for h in ("near", "end")]
    v1 = all(behind_w)
    v2 = lb < lp and all(behind_fw)
    failed = (["V1"] if v1 else []) + (["V2"] if v2 else [])
    lives_short, eco_short = lb < lp, fw["near_B"] < fw["near_P"]
    cls = ("both" if lives_short and eco_short else "lives" if lives_short else "economy" if eco_short else "none")
    hb = (((game.get("hold") or {}).get(str(k))) or {}).get("h1")
    hp = ((((sim or {}).get("hold") or {}).get(str(k))) or {}).get(str(q), {}).get("h1") if sim else None
    lb0 = int(((game.get("snaps") or {}).get(str(k)) or {}).get("bot", {}).get("lives", lb))
    lp0 = None
    if mode == "record":
        lp0 = ctx.p_record(mid, q, k, gd, params).get("lives")
        if lp0 is None:
            lp0 = ((((sim or {}).get("snaps") or {}).get(str(k)) or {}).get(str(q)) or {}).get("lives")
    elif src == "sim":
        lp0 = ((((sim or {}).get("snaps") or {}).get(str(k)) or {}).get(str(q)) or {}).get("lives")
    else:
        lp0 = (((((ref or {}).get("record") or {}).get(str(q))) or {}).get(str(k)) or {}).get("lives")
    out.update({
        "fail": bool(failed), "failed": failed, "cls": cls, "collect_P": round(collect_P, 4),
        "B": {**B, "T": T_B, "liquid_clock": round(liq_B, 1), "fw_near": round(fw["near_B"], 1),
              "fw_end": round(fw["end_B"], 1), "W_near": round(W["near_B"], 1), "W_end": round(W["end_B"], 1),
              "live_lost": max(0, lb0 - lb)},
        "P": {**P, "T": T_P, "fw_near": round(fw["near_P"], 1), "fw_end": round(fw["end_P"], 1),
              "W_near": round(W["near_P"], 1), "W_end": round(W["end_P"], 1),
              "live_lost": None if lp0 is None else max(0, int(lp0) - lp)},
        "gap": {"lives": lb - lp, "fw_near": round(fw["near_B"] - fw["near_P"], 1),
                "W_near": round(W["near_B"] - W["near_P"], 1), "W_end": round(W["end_B"] - W["end_P"], 1),
                "breakeven_price": (round((fw["near_B"] - fw["near_P"]) / (lp - lb), 1)
                                    if lb < lp and fw["near_B"] > fw["near_P"] else None)},
        "frozen_hold": {"B": None if hb is None else {x: hb.get(x) for x in ("lost", "lost_natural", "lost_sent",
                                                                            "dead")},
                        "P": None if hp is None else {x: hp.get(x) for x in ("lost", "lost_natural", "lost_sent",
                                                                            "dead")}},
        "why": "; ".join(([f"W behind at both horizons: near {W['near_B']:.0f} vs {W['near_P']:.0f}, end "
                           f"{W['end_B']:.0f} vs {W['end_P']:.0f}"] if v1 else []) +
                         ([f"behind on lives ({lb} < {lp}) and on FW at both horizons"] if v2 else [])) or None})
    return out


def _rules_of(game: Mapping[str, Any]) -> tuple[str, str]:
    """(mode, ruleset) of a game's seat (the pool's seat row)."""
    from bloonsim.league import pool as P

    seat = str(game.get("seat") or "")
    row = _SEATS.get(seat)
    if row is None:
        if not _SEATS:
            for s in P.ladder_seats(P.load_pool()):  # [pool-roles] the P seats only too
                _SEATS[str(s["seat"])] = s
        row = _SEATS.get(seat) or {}
    return str(row.get("mode") or "Arena"), str(row.get("ruleset") or "Default")


_SEATS: dict[str, dict[str, Any]] = {}


def seat_row(seat: str) -> dict[str, Any]:
    """The pool's seat row of ``seat`` (``<match>/<slot>``; {} when not in the pool)."""
    from bloonsim.league import pool as P

    if not _SEATS:
        for s in P.ladder_seats(P.load_pool()):  # [pool-roles] the P seats only too
            _SEATS[str(s["seat"])] = s
    return _SEATS.get(str(seat)) or {}


def room_of_game(game: Mapping[str, Any]) -> str:
    """The room of a game's match (its pool seat row's ``room``; both seats of a match share it)."""
    return str(seat_row(str(game.get("seat") or "")).get("room") or "(none)")


def whole_summary(vs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts and medians of a set of whole verdicts (for the rooms comparison)."""
    ws = [v.get("whole") or {} for v in vs]
    c = [w for w in ws if w.get("counted")]
    out = {"seats": len(vs), "counted": len(c), "pass": sum(1 for w in c if not w.get("fail")),
           "fail": sum(1 for w in c if w.get("fail"))}
    for cls in ("both", "lives", "economy", "none"):
        out[cls] = sum(1 for w in c if w.get("cls") == cls)
    for key in ("lives", "liquid", "fw_near", "W_near"):
        b = [(w.get("B") or {}).get(key) for w in c]
        p = [(w.get("P") or {}).get(key) for w in c]
        out[f"{key}_B"], out[f"{key}_P"] = _med(b), _med(p)
    sp = [v for v in vs if v.get("counted")]
    out["split_counted"], out["split_pass"] = len(sp), sum(1 for v in sp if not v.get("split_fail", v["fail"]))
    return out


def rooms_lines(sel: Mapping[str, Any], allr: Mapping[str, Any], rooms: Sequence[str], k: int) -> list[str]:
    keys = [("seats", "seats"), ("counted", "counted (whole)"), ("pass", "pass (whole)"), ("fail", "fail (whole)"),
            ("both", "behind on lives and economy"), ("lives", "behind on lives only"),
            ("economy", "behind on economy only"), ("none", "behind on neither"),
            ("lives_B", f"bot lives median at T({k + 2})"), ("lives_P", f"P lives median at T({k + 2})"),
            ("liquid_B", "bot liquid median"), ("liquid_P", "P liquid median"), ("fw_near_B", "bot FW near median"),
            ("fw_near_P", "P FW near median"), ("W_near_B", "bot W near median"), ("W_near_P", "P W near median"),
            ("split_counted", f"counted (split, T({k + 1}))"), ("split_pass", "pass (split)")]
    lines = [f"## Rooms: {', '.join(rooms) or 'all'} against all rooms", "",
             f"| line | {', '.join(rooms) or 'all'} | all rooms |", "|---|---|---|"]
    for key, label in keys:
        lines.append(f"| {label} | {sel.get(key)} | {allr.get(key)} |")
    lines.append("")
    return lines


# ------------------------------------------------------------------------------------------------------------------
# the table
# ------------------------------------------------------------------------------------------------------------------
def load_games(vid: str, loadout: str, k: int) -> list[dict[str, Any]]:
    from ladder_lib.params import out_dir

    d = out_dir(vid, loadout, k)
    out = []
    for f in sorted(d.glob("*.ladder.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def load_refs(games: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    from ladder_lib.ref import load_ref

    out: dict[str, dict[str, Any]] = {}
    for g in games:
        mid = str(g.get("seat") or g.get("fid") or "").split("/")[0]
        if mid and mid not in out:
            r = load_ref(mid)
            if r is not None:
                out[mid] = r
    return out


def judge_all(games: Sequence[Mapping[str, Any]], refs: Mapping[str, Mapping[str, Any]], ctx: Context, params: Any,
              k: int) -> list[dict[str, Any]]:
    out = []
    for g in games:
        mid = str(g.get("seat") or "").split("/")[0]
        out.append(judge_fixture(g, refs.get(mid), ctx, params, k))
    return out


def _med(xs: Sequence[float]) -> str:
    xs = [float(x) for x in xs if x is not None]
    return "-" if not xs else f"{statistics.median(xs):.0f}"


def _worst(xs: Sequence[float], side: str) -> str:
    xs = [float(x) for x in xs if x is not None]
    if not xs or side == "none":
        return "-"
    return f"{(min(xs) if side == 'low' else max(xs)):.0f}"


def round_lines(vs: Sequence[Mapping[str, Any]], ctx: Context, j: int) -> list[str]:
    """§2.7 item 1 for round ``j``: one line per quantity."""
    maps = sorted({str(v.get("map")) for v in vs})
    lines = [f"### Round {j}", "",
             "| quantity | bot median | bot worst | P median (used) | P sim median | P record median | winners p25 / "
             "p50 / p75 (all) | search best | failing | with a gap |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    n_fail = sum(1 for v in vs if v["fail"])
    n_gap = sum(1 for v in vs if v["gaps"])
    for key, label, side, wline in QUANTITIES:
        b = [(v.get("B") or {}).get(key) for v in vs]
        p = [(v.get("P") or {}).get(key) for v in vs]
        ps = [(v.get("P_sim") or {}).get(key) for v in vs]
        pr = [(v.get("P_record") or {}).get(key) for v in vs]
        cell, _split = ctx.winners_cell(wline, None, j) if wline else (None, None)
        w = f"{cell['p25']:.0f} / {cell['p50']:.0f} / {cell['p75']:.0f}" if cell else "-"
        lines.append(f"| {label} | {_med(b)} | {_worst(b, side)} | {_med(p)} | {_med(ps)} | {_med(pr)} | {w} | - | "
                     f"{n_fail} | {n_gap} |")
    lines.append("")
    lines.append(f"maps: {', '.join(maps)}")
    lines.append("")
    return lines


def failing_lines(vs: Sequence[Mapping[str, Any]], k: int) -> list[str]:
    """§2.7 item 2: the failing fixtures of round K ranked by gap (H1 lives short, then H2, then H3 near dollars)."""
    bad = [v for v in vs if v["fail"]]
    bad.sort(key=lambda v: (-v["short"]["H1"], -v["short"]["H2"], -v["short"]["H3"], v["fid"]))
    lines = [f"## Failing fixtures of round {k} ({len(bad)})", "",
             "| # | fixture | map | failed | H1 lives B / P | H2 hold B / P | H3 FW near B / P | counted | bot loadout | "
             "pro-in-seat loadout |", "|---|---|---|---|---|---|---|---|---|---|"]
    for i, v in enumerate(bad, 1):
        t = v["tests"]
        h1 = t.get("H1") or {}
        h2 = t.get("H2") or {}
        h3 = t.get("H3") or {}
        hb, hp = h2.get("hold_B") or {}, h2.get("hold_P") or {}
        lines.append(f"| {i} | {v['fid']} | {v.get('map')} | {','.join(v['failed'])} | {h1.get('lives_B', '-')} / "
                     f"{h1.get('lives_P', '-')} | {hb.get('lost', '-')} / {hp.get('lost', '-')} | "
                     f"{h3.get('fw_near_B', '-')} / {h3.get('fw_near_P', '-')} | {v['counted']} | "
                     f"{'+'.join(v.get('bot_towers') or [])} | {'+'.join(v.get('pro_towers') or [])} |")
    lines.append("")
    return lines


def summary_lines(vs: Sequence[Mapping[str, Any]], k: int) -> list[str]:
    """§2.7 item 3: the pass rate and the seats left out."""
    counted = [v for v in vs if v["counted"]]
    passed = [v for v in counted if not v["fail"]]
    by = {t: sum(1 for v in counted if t in v["failed"]) for t in ("H1", "H2", "H3")}
    by_all = {t: sum(1 for v in vs if t in v["failed"]) for t in ("H1", "H2", "H3")}
    h2_na = sum(1 for v in vs if (v["tests"].get("H2") or {}).get("pass") is None)
    lines = [f"## Pass rate, round {k}", "",
             f"- fixtures judged: {len(vs)}; counted: {len(counted)}; passed: {len(passed)} "
             f"({(100.0 * len(passed) / len(counted)) if counted else 0:.1f} %)",
             f"- failing among counted: H1 {by['H1']}, H2 {by['H2']}, H3 {by['H3']} (a fixture can fail several)",
             f"- failing among all: H1 {by_all['H1']}, H2 {by_all['H2']}, H3 {by_all['H3']}; H2 not judged "
             f"(no P hold or no bot hold): {h2_na}",
             f"- left out: sim_off {sum(1 for v in vs if v['sim_off'])}, no P "
             f"{sum(1 for v in vs if v['no_p'])} (of them n/a, run P untrusted: "
             f"{sum(1 for v in vs if str(v['no_p'] or '').startswith('n/a: run P untrusted'))}), crash "
             f"{sum(1 for v in vs if 'crash' in v['failed'])}",
             f"- with a reported gap: {sum(1 for v in vs if v['gaps'])}"]
    walls = [float(v["wall_s"]) for v in vs if v.get("wall_s") is not None]
    cash0 = sorted({float(v["start_cash"]) for v in vs if v.get("start_cash") is not None})
    if walls:
        lines.append(f"- wall per game: median {statistics.median(walls):.1f} s, max {max(walls):.1f} s; starting "
                     f"cash {', '.join(f'{c:.0f}' for c in cash0)}")
    lines.append("")
    return lines


def whole_lines(vs: Sequence[Mapping[str, Any]], k: int, params: Any) -> list[str]:
    """The whole verdict of round ``k`` at T(k+2): pass rate, classes, medians, the failing fixtures."""
    ws = [(v, v.get("whole") or {}) for v in vs]
    counted = [(v, w) for v, w in ws if w.get("counted")]
    fails = [(v, w) for v, w in counted if w.get("fail")]
    pw = [w for _v, w in counted if w.get("p_powers")]
    lines = [f"## Whole verdict of round {k} at T({k + 2}) (the bot played round {k + 1}; lives priced by "
             f"plan.lives_worth)", "",
             f"- fixtures: {len(vs)}; counted: {len(counted)}; passed: {len(counted) - len(fails)} "
             f"({(100.0 * (len(counted) - len(fails)) / len(counted)) if counted else 0:.1f} %); failed V1 "
             f"{sum(1 for _v, w in fails if 'V1' in w['failed'])}, V2 {sum(1 for _v, w in fails if 'V2' in w['failed'])}",
             f"- pro used a power the bot cannot have by T({k + 2}): {len(pw)} seats; without them: counted "
             f"{len(counted) - len(pw)}; passed {len(counted) - len(pw) - sum(1 for _v, w in fails if not w.get('p_powers'))}"
             f" (flagged * below)",
             f"- left out: sim_off {sum(1 for _v, w in ws if w.get('sim_off'))}, no P or no T({k + 2}) snapshot "
             f"{sum(1 for _v, w in ws if not w.get('counted') and not w.get('sim_off'))}",
             f"- P source {getattr(params, 'P_SOURCE', 'record')}: from the record "
             f"{sum(1 for _v, w in counted if w.get('p_source') == 'record')}, record with simulated quantities "
             f"{sum(1 for _v, w in counted if w.get('p_source') == 'record+sim')} "
             f"({', '.join(sorted({x for _v, w in counted for x in (w.get('p_simulated') or [])})) or '-'}), "
             f"run P {sum(1 for _v, w in counted if w.get('p_source') == 'sim')}; run P off the record by the "
             f"fidelity tolerances (reported) {sum(1 for _v, w in ws if w.get('sim_vs_record'))}"]
    for cls, label in (("both", "behind on lives and economy (FW near)"), ("lives", "behind on lives only"),
                       ("economy", "behind on economy only"), ("none", "behind on neither")):
        sel = [(v, w) for v, w in counted if w.get("cls") == cls]
        nf = sum(1 for _v, w in sel if w.get("fail"))
        lines.append(f"- {label}: {len(sel)} ({nf} fail)")
    lines += ["", f"| quantity at T({k + 2}) | bot median | P median | gap median |", "|---|---|---|---|"]
    for key in ("lives", "live_lost", "cash", "income", "farm_rate", "liquid", "fw_near", "fw_end", "W_near",
                "W_end", "def_value", "T"):
        b = [(w.get("B") or {}).get(key) for _v, w in counted]
        p = [(w.get("P") or {}).get(key) for _v, w in counted]
        gaps = [float(x) - float(y) for x, y in zip(b, p) if x is not None and y is not None]
        lines.append(f"| {key} | {_med(b)} | {_med(p)} | {_med(gaps)} |")
    fb = [((w.get("frozen_hold") or {}).get("B") or {}).get("lost") for _v, w in counted]
    fp = [((w.get("frozen_hold") or {}).get("P") or {}).get("lost") for _v, w in counted]
    lines.append(f"| frozen hold lost (reported) | {_med(fb)} | {_med(fp)} | - |")
    lines += ["", f"### Failing fixtures under the whole verdict ({len(fails)})", "",
              "| # | fixture | map | failed | class | lives B / P | FW near B / P | W near B / P | W end B / P | "
              "break-even $/life | frozen hold B (nat / sent) / P |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    fails.sort(key=lambda x: (float((x[1].get("gap") or {}).get("W_near") or 0.0), x[0]["fid"]))
    for i, (v, w) in enumerate(fails, 1):
        B, P, g = w.get("B") or {}, w.get("P") or {}, w.get("gap") or {}
        hb = (w.get("frozen_hold") or {}).get("B") or {}
        hp = (w.get("frozen_hold") or {}).get("P") or {}
        star = " * " + "+".join(x.split("_", 1)[-1] for x in w["p_powers"]) if w.get("p_powers") else ""
        lines.append(f"| {i} | {v['fid']}{star} | {v.get('map')} | {','.join(w['failed'])} | {w.get('cls')} | "
                     f"{B.get('lives')} / {P.get('lives')} | {B.get('fw_near')} / {P.get('fw_near')} | "
                     f"{B.get('W_near')} / {P.get('W_near')} | {B.get('W_end')} / {P.get('W_end')} | "
                     f"{g.get('breakeven_price') if g.get('breakeven_price') is not None else '-'} | "
                     f"{hb.get('lost', '-')} ({hb.get('lost_natural', '-')} / {hb.get('lost_sent', '-')}) / "
                     f"{hp.get('lost', '-')} |")
    lines.append("")
    from ladder_lib.precord import diff_lines

    lines += diff_lines(seat_whole_rows([v for v, _w in ws], [w for _v, w in ws]),
                        f"P at T({k + 2}): the record against run P (record - run P), every seat")
    return lines


def write_table(vid: str, loadout: str, k: int, params: Any = None,
                out_vid: str | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Judge the games stored under ``vid`` and write TABLE / OPENINGS / verdict under ``out_vid`` (default ``vid``;
    another id leaves the stored version's files as they are)."""
    from ladder_lib.params import LadderParams, out_dir

    params = params or LadderParams()
    games_all = load_games(vid, loadout, k)
    refs = load_refs(games_all)
    ctx = Context(refs)
    keep = [params.room_ok(room_of_game(g)) for g in games_all]
    games = [g for g, ok in zip(games_all, keep) if ok]
    src = str(getattr(params, "P_SOURCE", "record"))
    p_text = ("the whole verdict's P from the record (each quantity the record lacks from run P, marked; never from "
              "an untrusted run P)" if src == "record" else "the whole verdict's P from run P, else the record")
    lines = [f"# Ladder round {k}: {vid} ({loadout} loadout)", "",
             f"Rooms: {', '.join(params.ROOMS) or 'all'}: {len(games)} of {len(games_all)} seats "
             f"({len({str(g.get('seat')).split('/')[0] for g in games})} matches); {len(refs)} reference files. P = the "
             f"pro in the seat: {p_text}; the split tests and the round lines below: run P, else the record (n/a "
             f"where run P is untrusted). Verdict: {params.VERDICT} (the round-{k} boundary lines below "
             f"are at T({int(k) + 1})). The winners' p25 / p50 / p75 come from `reference.json`, built over all rooms. "
             "Search column empty (L5 not built).", ""]
    verdicts: dict[int, list[dict[str, Any]]] = {}
    for j in range(1, int(k) + 1):
        verdicts[j] = judge_all(games, refs, ctx, params, j)
        lines += round_lines(verdicts[j], ctx, j)
    vk = verdicts[int(k)]
    for v, g in zip(vk, games):
        v["whole"] = judge_whole(g, refs.get(str(g.get("seat") or "").split("/")[0]), ctx, params, k)
    if params.ROOMS:
        va = judge_all(games_all, refs, ctx, params, k)
        for v, g in zip(va, games_all):
            v["whole"] = judge_whole(g, refs.get(str(g.get("seat") or "").split("/")[0]), ctx, params, k)
        lines += rooms_lines(whole_summary(vk), whole_summary(va), params.ROOMS, k)
    if params.VERDICT == "whole":
        lines += whole_lines(vk, k, params)
        lines += [f"## The split tests at T({k + 1}) (H1 / H2 {params.H2_MODE} / H3; reported, not the verdict)",
                  ""]
    lines += failing_lines(vk, k)
    lines += summary_lines(vk, k)
    if params.VERDICT == "whole":
        for v in vk:
            v["split_fail"], v["split_failed"] = v["fail"], v["failed"]
            v["fail"] = bool((v.get("whole") or {}).get("fail"))
    worst = sorted([v for v in vk if v.get("split_fail", v["fail"])],
                   key=lambda v: (-v["short"]["H1"], -v["short"]["H2"], -v["short"]["H3"], v["fid"]))[:5]
    if worst:
        lines += ["## Five worst by the split tests", ""]
        for v in worst:
            lines.append(f"- {v['fid']} ({v.get('map')}): {'; '.join(str((v['tests'].get(t) or {}).get('why')) for t in v['failed'])}"
                         + (f"; gaps: {'; '.join(v['gaps'])}" if v["gaps"] else ""))
        lines.append("")
    text = "\n".join(lines)
    od = out_dir(out_vid or vid, loadout, k)
    od.mkdir(parents=True, exist_ok=True)
    (od / f"TABLE_r{int(k)}.md").write_text(text, encoding="utf-8")
    try:
        from ladder_lib.openings import openings, openings_md

        orows = openings(games, refs, k)
        (od / f"OPENINGS_r{int(k)}.md").write_text(openings_md(orows, k, f"{vid} ({loadout} loadout)"),
                                                  encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - the table stands without it
        text += f"\nopenings table not written: {type(e).__name__}: {e}\n"
    (od / f"verdict_r{int(k)}.json").write_text(json.dumps({"params": params.to_dict(), "verdicts": vk},
                                                           sort_keys=True, default=str) + "\n", encoding="utf-8")
    return text, vk


def main_table(argv: Sequence[str] | None = None) -> int:
    """``ladder.py table``: judge the games on disk, write and print ``TABLE_r<K>.md``; the per-fixture files of
    the failing fixtures (``fail.py``)."""
    ap = argparse.ArgumentParser(prog="tools/ladder.py table", description="Judge a ladder round (no game).")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--no-fail-files", action="store_true", help="skip fail/<fid>_r<K>.md")
    ap.add_argument("--brief", action="store_true", help="print only the count lines and the failing seats")
    ap.add_argument("--rooms", default=None, help="room words, comma separated ('all' = every room; default ROOMS)")
    ap.add_argument("--p-source", default=None, choices=("record", "sim"),
                    help="P of the whole verdict (default LadderParams.P_SOURCE)")
    ap.add_argument("--out-version", default=None,
                    help="write TABLE / OPENINGS / verdict / fail files under ladder/<this id>/ instead of --version's "
                         "folder (the stored games are read from --version)")
    ap.add_argument("--core", default=None, help="with --version worktree: RuleCoreV2 fields (JSON object or file)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    vid = _vid(a.version, a.core)
    import dataclasses

    from ladder_lib.params import LadderParams

    params = LadderParams()
    if a.p_source is not None:
        params = dataclasses.replace(params, P_SOURCE=a.p_source)
    if a.rooms is not None:
        rooms = () if a.rooms.strip().lower() == "all" else tuple(w.strip() for w in a.rooms.split(",") if w.strip())
        params = dataclasses.replace(params, ROOMS=rooms)
    out_vid = str(a.out_version) if a.out_version else None
    text, vk = write_table(vid, a.loadout, a.k, params, out_vid=out_vid)
    if not a.no_fail_files:
        from ladder_lib.fail import main_fail

        n = main_fail(vid, a.loadout, a.k, vk, out_vid=out_vid)
        text += f"\nper-fixture files: {n} written under fail/\n"
    if out_vid:
        from ladder_lib.params import out_dir

        text += f"\nwritten to {out_dir(out_vid, a.loadout, a.k)}\n"
    if a.brief:  # the count lines and the failing seats of the whole verdict
        import re

        text = "\n".join(ln for ln in text.splitlines() if ln.startswith(("- fixtures:", "- pro used"))
                         or re.match(r"\| \d+ \| \S+~s[^|]*\| \S+ \| V", ln))
    print(text)
    return 0


def _vid(v: str, core: str | None = None) -> str:
    """A version id as given ('worktree' resolved to this tree's id; ``core``: the ``--core`` value,
    ``params.core_arg``, for the worktree version only)."""
    from ladder_lib.params import core_arg

    obj, _ = core_arg(core)
    if v != "worktree" and not obj:
        return str(v)
    from bloonsim.league.game import resolve_version

    return str(resolve_version(v, None, obj).get("id"))


__all__ = ["Context", "judge_fixture", "main_table", "write_table"]
