"""The per-fixture file of a failing fixture (``ROUND_LADDER.md`` §2.7, brief L2 item 5): ``fail/<fid>_r<K>.md``.

Three columns by tick within round K: the bot's decisions (read from the game's decision log with
``bloonsim.live.declog.iter_log``, fields as ``tools/tables_log.py`` prints them; the top three ANSWER rows), the
search's best line (empty until L4/L5), and the pro in the seat's recorded actions of round K (the reference file's
``recorded``); under them the end snapshots (bot, P from run P, P from the record) and the frozen holds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence


def _f(x: Any, nd: int = 3) -> str:
    if x is None:
        return "-"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f"{v:.{nd}f}" if nd else f"{v:.0f}"


def bot_decisions(log: str | Path, lo: int, hi: int) -> list[tuple[int, str]]:
    """(tick, text) of the decision records with ``lo <= tick < hi`` (``tables`` records)."""
    from bloonsim.live.declog import iter_log

    out: list[tuple[int, str]] = []
    p = Path(str(log))
    if not p.is_file():
        return [(lo, f"(no decision log at {p})")]
    try:
        for r in iter_log(p, live=True):
            if r.get("type") != "tables":
                continue
            t = r.get("tick")
            if t is None or not (int(lo) <= int(t) < int(hi)):
                continue
            d = r.get("decision") or {}
            hold = r.get("hold") or {}
            by = hold.get("p_death_by_horizon") or {}
            if not d:
                txt = f"HELD: {r.get('held_back')}"
            else:
                txt = (f"{d.get('kind')} {d.get('id')} ({d.get('how')}) cost {_f(d.get('cost'), 0)} sells "
                       f"{d.get('sells')}")
            lv = r.get("lives") or [None]
            txt += (f"; cash {_f(r.get('cash'), 0)}; lives {lv[0]}; hold leak expected {_f(hold.get('e_lives_lost'), 1)}"
                    f" natural {_f(hold.get('natural_lives_lost'), 1)} (worst horizon {hold.get('worst_horizon')})"
                    f"; P(death) now {_f(by.get('now'))} +1 {_f(by.get('+1'))}")
            if d:
                fl = d.get("flags") or []
                why = str(d.get("reason") or "").split(";")[0].split(". ")[0][:120]
                txt += (f"; flags {','.join(str(x) for x in fl) if fl else '-'}; why: {why or '-'}")
            rows = ((r.get("tables") or {}).get("answer") or [])[:3]
            if rows:
                txt += "; top: " + ", ".join(f"{x.get('key')} pd {_f(x.get('p_death_expected'))} $"
                                              f"{_f(x.get('cost'), 0)}" for x in rows)
            out.append((int(t), txt.replace("|", "/")))
    except (OSError, ValueError, EOFError) as e:
        out.append((int(lo), f"(log unreadable: {type(e).__name__}: {e})"))
    return out


def _snap_line(name: str, s: Mapping[str, Any] | None) -> str:
    if not s:
        return f"| {name} | - | - | - | - | - | - | - | - |"
    towers = " ".join(f"{t[0]}{t[1]}{t[2]}" for t in s.get("towers") or [])
    return (f"| {name} | {s.get('T', s.get('tick'))} | {s.get('lives')} | {_f(s.get('cash'), 0)} | "
            f"{_f(s.get('income'), 0)} | {_f(s.get('liquid'), 0)} | {_f(s.get('farm_rate'), 0)} | "
            f"{_f(s.get('def_value'), 0)} | {towers} |")


def fixture_md(game: Mapping[str, Any], ref: Mapping[str, Any] | None, v: Mapping[str, Any], k: int) -> str:
    k = int(k)
    q = int(game.get("bot_slot"))
    rt = game.get("round_ticks") or {}
    whole = v.get("whole") or {}
    lo, hi = int(rt.get(str(k), 0) if k > 1 else 0), int(rt.get(str(k + 1), 1 << 30))
    if whole:  # the whole verdict is read at T(k+2): round k+1's decisions too
        hi = int(rt.get(str(k + 2), hi))
    decs = bot_decisions(str(game.get("log")), lo, hi)
    acts = [(int(a[0]), f"{a[2]} {a[3]} {a[4]} {a[5]}" + ("" if a[6] is not False else " REFUSED"))
            for a in game.get("bot_actions") or [] if lo <= int(a[0]) < hi]
    off = int((ref or {}).get("tick_offset") or 0)
    rec = (((ref or {}).get("recorded") or {}).get(str(q)) or {})
    rst = {int(r): int(t) for r, t in ((ref or {}).get("record_round_starts") or {}).items()}
    pro = []
    rounds = [str(k)] + (["0"] if k == 1 else [])  # round 1: his pre-round inputs too (negative offsets)
    for rr in rounds:
        for a in (rec.get("actions") or {}).get(rr) or []:
            t = int(a[0]) - off
            pro.append((t - rst.get(k, t), f"{a[1]} {a[2] or ''} tower {a[3]} path {a[4]}"))
        for s in (rec.get("sends") or {}).get(rr) or []:
            t = int(s[0]) - off
            pro.append((t - rst.get(k, t), f"send {s[1]}{' camo' if s[2] else ''}{' regrow' if s[3] else ''} "
                                           f"${_f(s[4], 0)} eco {_f(s[5], 0)}"))
    pro.sort()
    anchor = int(rt.get(str(k), lo))  # the bot run's T(k): the pro's offsets are placed from it
    wf = whole.get("failed") or []
    lines = [f"# {game.get('fid')}, round {k} ({game.get('map')}): whole verdict "
             f"{'FAIL ' + ','.join(wf) if wf else ('pass' if whole else 'n/a')}; split tests failed "
             f"{', '.join(v.get('split_failed', v.get('failed')) or []) or 'none'}", "",
             f"version {game.get('version')}; bot {'+'.join(game.get('bot_towers') or [])} (slot {q}); pro in the "
             f"seat {'+'.join(((ref or {}).get('towers') or {}).get(str(q)) or [])}; opponent (the seat) "
             f"{'+'.join(game.get('opp_towers') or [])}; P from {v.get('p_source')}"
             + (f"; sim_off: {v['sim_off']}" if v.get("sim_off") else "")
             + (f"; no P: {v['no_p']}" if v.get("no_p") else ""), "",
             "## Tests", ""]
    if whole:
        B, P, g = whole.get("B") or {}, whole.get("P") or {}, whole.get("gap") or {}
        lines += [f"- whole verdict at {whole.get('at')} (life price ${_f(whole.get('price'), 0)}): "
                  f"{'FAIL ' + ','.join(wf) + ' (' + str(whole.get('why')) + ')' if wf else 'pass'}; class "
                  f"{whole.get('cls')}; lives {B.get('lives')} / {P.get('lives')}; live round {k + 1} lost "
                  f"{B.get('live_lost')} / {P.get('live_lost')}; FW near {B.get('fw_near')} / {P.get('fw_near')}; W near "
                  f"{B.get('W_near')} / {P.get('W_near')}, end {B.get('W_end')} / {P.get('W_end')}; break-even "
                  f"$/life {g.get('breakeven_price')}",
                  f"- at {whole.get('at')}: bot T {B.get('T')} cash {_f(B.get('cash'), 0)} income {_f(B.get('income'), 0)} "
                  f"liquid {_f(B.get('liquid'), 0)} (clock {_f(B.get('liquid_clock'), 0)}) farm rate "
                  f"{_f(B.get('farm_rate'), 0)} towers {' '.join(f'{t[0]}{t[1]}{t[2]}' for t in B.get('towers') or [])}; "
                  f"P T {P.get('T')} cash {_f(P.get('cash'), 0)} income {_f(P.get('income'), 0)} liquid "
                  f"{_f(P.get('liquid'), 0)} farm rate {_f(P.get('farm_rate'), 0)} towers "
                  f"{' '.join(f'{t[0]}{t[1]}{t[2]}' for t in P.get('towers') or [])}"]
    for t in ("H1", "H2", "H3"):
        x = v.get("tests", {}).get(t) or {}
        lines.append(f"- {t}: {'pass' if x.get('pass') else ('n/a' if x.get('pass') is None else 'FAIL')}"
                     + (f" ({x.get('why')})" if x.get("why") else ""))
    if v.get("gaps"):
        lines.append("- gaps: " + "; ".join(v["gaps"]))
    lines += ["", f"## Round {k} by tick (bot: ticks {lo}-{hi}; pro: his recorded offset into round {k} placed from "
              f"this run's T({k}))", "",
              "| tick | bot decision | bot action | search best | pro in the seat (offset into the round) |",
              "|---|---|---|---|---|"]
    rows: dict[int, list[str]] = {}
    for t, s in decs:
        rows.setdefault(t, ["", "", "", ""])[0] += s
    for t, s in acts:
        rows.setdefault(t, ["", "", "", ""])[1] += (" / " if rows.get(t, [""])[1] else "") + s
    for off_t, s in pro:
        tt = anchor + int(off_t)
        rows.setdefault(tt, ["", "", "", ""])[3] += (" / " if rows.get(tt, ["", "", "", ""])[3] else "") + s
    for t in sorted(rows):
        r = rows[t]
        lines.append(f"| {t} | {r[0]} | {r[1]} | {r[2]} | {r[3]} |")
    lines += ["", "## End of the round", "",
              "| side | T | lives | cash | income | liquid | farm rate | def value | towers |", "|---|---|---|---|---|---|---|---|---|",
              _snap_line("bot", v.get("B")), _snap_line("P (sim)", v.get("P_sim")),
              _snap_line("P (record)", v.get("P_record")), ""]
    h2 = (v.get("tests") or {}).get("H2") or {}
    lines += ["## Frozen holds of round " + str(k + 1), "", f"- bot: {json.dumps(h2.get('hold_B'), sort_keys=True)}",
              f"- P: {json.dumps(h2.get('hold_P'), sort_keys=True)}", ""]
    return "\n".join(lines)


def main_fail(vid: str, loadout: str, k: int, verdicts: Sequence[Mapping[str, Any]], out_vid: str | None = None) -> int:
    """Write ``fail/<fid>_r<K>.md`` for every failing fixture of ``verdicts``; returns how many were written. The games
    are read from ``vid``'s folder, the files written under ``out_vid``'s (default the same)."""
    from ladder_lib.game import safe
    from ladder_lib.params import out_dir
    from ladder_lib.ref import load_ref

    od = out_dir(vid, loadout, k)
    wd = out_dir(out_vid or vid, loadout, k)
    n = 0
    for v in verdicts:
        if not v.get("fail"):
            continue
        f = od / f"{safe(v['fid'])}.ladder.json"
        try:
            game = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if game.get("crash"):
            continue
        ref = load_ref(str(v.get("seat") or "").split("/")[0])
        text = fixture_md(game, ref, v, k)
        p = wd / "fail" / f"{safe(v['fid'])}_r{int(k)}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        n += 1
    return n


__all__ = ["bot_decisions", "fixture_md", "main_fail"]
