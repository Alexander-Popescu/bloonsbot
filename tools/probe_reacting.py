"""The reacting pro seat against his own record, one record at a time (and, ``--sweep``, the validity band table of a
variant of him over the pool).

One seat of a recorded pro match plays as ``ReactingProPlayer`` and the other as recorded, exactly as the validity run
does (``league.validity.run_match(rec, "A" | "B")``: the same configuration, seeds, loop; the players come from
``game.make_opponent``, replaced in this process by a factory that builds the same players with a log on them). The
base game (both recorded, ``run_match(rec, "base")``) is played beside it, and the reacting seat's input stream is
compared with his stream in the base game, input by input (the inputs have the same index in both).

Run from any checkout (``<repo>`` = the checkout root), one process, one core::

    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/probe_reacting.py MATCH_ID --seat 0|1 [variant flags]
        [--full] [--after 900] [--max-lines 160] [--dataset DIR]
    python3 -I "<main>/tools/venv_run.py" "<repo>" tools/probe_reacting.py --sweep [--limit N] [--part i/n]
        [variant flags] [--seats]

Printed for one seat:

* both games' ends and digests (equal digests: the reacting seat played his record exactly);
* the first tick his lives differ from the base game's by more than :data:`LIVES_DIV`, and the round table (record /
  base / reacting: lives lost, cash, income, defence value);
* the counts of his inputs by what happened to them: ``same`` (submitted at the base game's tick), ``withheld>burst``
  (withheld, brought forward by a burst), ``withheld>timer`` (withheld, fired by the release rule), ``forward`` (not
  withheld, brought forward by a burst), ``farm-held`` (waited in the economy gate), ``parked``, ``re-timed`` (another
  tick for another reason: cash), ``DROPPED`` (submitted in the base game, dropped here), ``UNPLAYED`` (the game ended
  first, or still withheld), ``ADDED`` (a model-only action: a menu purchase, a sale, a new power use), ``base-drop``
  (dropped in the base game, submitted here);
* the chronological log (to ``--after`` ticks past the lives divergence; ``--full``: all): every threat opening, every
  burst (reading, cash, budget, what it listed, could afford and bought), every threat close, and every input of his
  that differs from the base game: the tick it was submitted here, his cash and lives then, the tick in the base game,
  the difference, the label, and for a withheld input the threat state at its recorded tick.

Variant flags (each changes one thing of the reacting seat in this process only; no league file is touched):

* ``--withhold off``: nothing withheld (the seat as the league's bot games build him);
* ``--dry none|read``: the seat's own check modes;
* ``--no-farm-gate``: his farm purchases never wait for a threat;
* ``--no-burst``: a due burst closes the threat without reading or buying;
* ``--release-cap N`` / ``--release-q Q``: ``reacting.WITHHOLD_RELEASE_CAP`` / ``WITHHOLD_RELEASE_Q`` for this run
  (``--release-cap 0``: a withheld input fires at its recorded tick unless a burst took it earlier);
* ``--horizon H``: a burst may bring forward only recorded purchases due within H ticks of now (and takes the menu
  only when the record has none left at all);
* ``--no-menu``: no menu purchases; ``--no-free``: no powers / abilities from a burst; ``--no-sell``: the type never
  sells (the budget still counts the sellable value, the spendable is his cash);
* ``--set NAME=VALUE`` (repeatable): a module constant of ``bloonsim.league.reacting`` for this run (a Python
  literal), e.g. the old rules: ``WITHHOLD_RELEASE_CAP=600 REACT_POWERS=True REACT_SELL_ONLY_ON_DEATH=False
  BRING_FORWARD_TICKS=None SKIP_SPOT_SOLD_LATER=False DEATH_ALL_IN=False SPEND_CLIP_Q=(0.0,1.0)
  FARM_GATE_LIMITED=False`` (each as its own ``--set``). The values in force are printed first.

``--start T``: the log from tick T (negative: its last -T lines); ``--brief``: a shorter round table.

``--sweep``: every pool record (``validity.pool_records``), modes A and B with the variant, one after the other in
this process; the base games and (``--ref``) the installed run come from ``game_data/league/validity.json``
(``--rerun-base``: the base games are played here too). Prints ``validity.band_table`` of the variant. ``--part i/n``
plays records ``i::n`` only.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001

#: the games part at the first tick the seat's lives differ by more than this
LIVES_DIV = 5
#: the input kinds listed one by one (the others are only counted)
KEY = ("PlaceTower", "UpgradeTower", "SellTower", "ActivatePower", "UseAbility", "WithdrawBank", "SendBloons")


class Opts:
    withhold = True
    dry: str | None = None
    no_farm_gate = False
    no_burst = False
    horizon: int | None = None
    no_menu = False
    no_free = False
    no_sell = False
    light = False


def _classes(o: Opts) -> tuple[Any, Any]:
    from bloonsim.league.reacting import _SYN_BASE, ReactingProPlayer
    from bloonsim.players.pro import ProReplayPlayer

    class _Log:
        def _init_state(self) -> None:
            super()._init_state()  # type: ignore[misc]
            self.p_submit: dict[int, int] = {}
            self.p_drop: dict[int, tuple[int, str]] = {}
            self.p_tl: dict[int, tuple[float, int, int]] = {}
            self.p_items: dict[int, tuple[int, Any, Any]] = {}
            self.p_wh: dict[int, int] = {}
            self.p_issue: dict[int, tuple[int, str, int]] = {}
            self.p_syn: set[int] = set()
            self.p_timer: dict[int, int] = {}
            self.p_park: dict[int, int] = {}
            self.p_farm: dict[int, list[int]] = {}
            self.p_now = -1
            self.p_rec_left = False

        def reset(self, info: Any) -> None:
            super().reset(info)  # type: ignore[misc]
            items = list(self._todo) + list(getattr(self, "_withheld", []))  # type: ignore[attr-defined]
            for b in self._bursts:  # type: ignore[attr-defined]
                items += list(b.items)
            for it in items:
                self.p_items[int(it.idx)] = (int(it.tick), it.action, it.ordinal)
            self.p_wh = dict(getattr(self, "_wh_at", {}))

        def _drop(self, it: Any, why: str) -> None:
            self.p_drop[int(it.idx)] = (self.p_now, why)
            super()._drop(it, why)  # type: ignore[misc]

        def act(self, obs: Any) -> Any:
            t = int(obs.tick)
            self.p_now = t
            if not o.light:
                self.p_tl[t] = (float(obs.me.cash or 0.0), int(obs.me.lives or 0), int(obs.round))
            out = super().act(obs)  # type: ignore[misc]
            for s in self._sent:  # type: ignore[attr-defined]
                it = s.item
                if it.idx not in self.p_submit and it.first_submit == t:
                    self.p_submit[int(it.idx)] = t
            return out

    class LoggedPro(_Log, ProReplayPlayer):
        pass

    class LoggedReact(_Log, ReactingProPlayer):
        def _issue(self, c: Any, t: int) -> None:
            idx = int(c.item.idx) if c.item is not None else _SYN_BASE + self._syn
            if idx not in self.p_issue:
                self.p_issue[idx] = (t, str(c.src), len(self.r_bursts))
            if c.item is None:
                self.p_items[idx] = (t, c.action, None)
                self.p_syn.add(idx)
            super()._issue(c, t)

        def _farm_gate(self, obs: Any, t: int) -> None:
            if o.no_farm_gate:
                return
            super()._farm_gate(obs, t)
            thr = self._threat is not None
            for it in self._farm_wait:
                w = self.p_farm.setdefault(int(it.idx), [0, 0])
                w[0 if thr else 1] += 1

        def _gates(self, t: int) -> None:
            wh = {int(it.idx) for it in self._withheld}
            super()._gates(t)
            for i in wh - {int(it.idx) for it in self._withheld}:
                self.p_timer[i] = t
            for it in self._parked:
                self.p_park.setdefault(int(it.idx), t)

        def _burst(self, obs: Any, t: int, *, first: bool) -> None:
            if o.no_burst:
                self._close(t, "probe:no-burst")
                return
            super()._burst(obs, t, first=first)

        def _recorded_list(self, obs: Any, ms: Any = None) -> list[Any]:
            out = super()._recorded_list(obs, ms)
            self.p_rec_left = bool(out) or bool(self._rec_left)
            if o.horizon is None:
                return out
            lim = int(obs.tick) + int(o.horizon)
            keep = []
            for c in out:
                if self.p_items[int(c.item.idx)][0] > lim:
                    break
                keep.append(c)
            return keep

        def _menu_list(self, ms: Any) -> list[Any]:
            if o.no_menu or (o.horizon is not None and self.p_rec_left):
                return []
            return super()._menu_list(ms)

        def reset(self, info: Any) -> None:
            super().reset(info)
            if o.no_sell and self._dtype is not None:
                import dataclasses

                self._dtype = dataclasses.replace(self._dtype, sells=False)

        def _free(self, obs: Any, ms: Any, th: Any) -> list[Any]:
            if o.no_free:
                return []
            return super()._free(obs, ms, th)

    return LoggedPro, LoggedReact


def install(o: Opts, keep: list[Any]) -> None:
    """Replace ``game.make_opponent`` in this process: the same players, with the log (and the variant) on them."""
    from bloonsim.league import game as G
    from bloonsim.league import paths

    LoggedPro, LoggedReact = _classes(o)

    def make(fixture: Any, gd: Any, slot: int, dataset: Any) -> Any:
        seat = fixture["seat_row"]
        # as game.make_opponent: the records dataset, the send clock, [retime]
        ds = paths.records_dataset(dataset, str(seat["match_id"]))
        common = dict(slot=int(slot), gd=gd, dataset=str(ds), match_id=str(seat["match_id"]),
                      side=str(seat["side"]), withdrawals=bool(paths.PRO_WITHDRAWALS),
                      send_lag=int(paths.PRO_SEND_LAG_TICKS), send_rtt=G._rtt(paths),
                      retime=bool(getattr(paths, "PRO_PHASE_RETIME", False)))
        if G.opp_kind_of(fixture) == "pro_recorded":
            p = LoggedPro(**common)
        else:
            p = LoggedReact(seed=int(fixture["seed"]), strongest=False, withhold=bool(o.withhold), dry=o.dry,
                            **common)
        keep.append(p)
        return p

    G.make_opponent = make  # type: ignore[assignment]


def _dataset(arg: str | None) -> str:
    if arg:
        return arg
    from bloonsim.league.pool import load_pool

    ds = str((load_pool().get("dataset") or {}).get("path") or "")
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    return ds


def _desc(a: Any, types: dict[int, str]) -> str:
    n = type(a).__name__
    tid = getattr(a, "tower_id", None)
    tt = ""
    if isinstance(tid, int) and tid < 0:
        k = -tid - 1
        tt = f"k{k}({types.get(k, '?')})"
    elif tid is not None:
        tt = f"#{tid}"
    if n == "PlaceTower":
        return f"Place {a.tower}"
    if n == "UpgradeTower":
        return f"Upgrade {tt} p{a.path}"
    if n == "SendBloons":
        return f"Send {a.bloonset}"
    if n == "ActivatePower":
        return f"Power {a.power}"
    if n == "UseAbility":
        return f"Ability {tt}"
    return f"{n} {tt}".strip()


def _at(tl: dict[int, tuple[float, int, int]], t: int) -> tuple[Any, Any, Any]:
    x = tl.get(t)
    if x is None and tl:
        x = tl.get(max(tl)) if t > max(tl) else None
    return x if x is not None else (None, None, None)


def one(mid: str, seat: int, ds: str, o: Opts, full: bool, after: int, max_lines: int, start: int = 0,
        brief: bool = False) -> None:
    from bloonsim.league import validity as V
    from bloonsim.players.pro import load_records

    rec = load_records(ds)[mid]
    keep: list[Any] = []
    install(o, keep)
    mode = "A" if seat == 0 else "B"
    gb = V.run_match(rec, "base", ds)
    base = keep[seat]
    del keep[:]
    gr = V.run_match(rec, mode, ds)
    rx = keep[seat]
    for g, nm in ((gb, "base"), (gr, mode)):
        if g.get("crash"):
            print(f"CRASH in {nm}: {g['crash']}")
            return
    st = rx.react_stats()
    ro = gr["record"][str(seat)]
    print(f"=== {mid}/{seat} run {mode}: type {st['type']} [{st['type_source']}] withhold {o.withhold} dry {o.dry}; "
          f"record died {ro['died']} r{ro['death_round']} (final r{ro['final_round']})")
    for g, nm in ((gb, "base"), (gr, "react")):
        e = g["end"]
        print(f"  {nm:5s}: {e['reason']} winner {e['winner']} r{e['round']} tick {e['tick']} lives {g['lives']} "
              f"digest {str(g['digest'])[:16]}")
    print(f"  digests equal: {gb['digest'] == gr['digest']}")
    print(f"  react: withheld {st['withheld']} left {st['withheld_left']} timer-released {st['withheld_released']} "
          f"parked {st['parked']} left {st['parked_left']}; triggers {len(st['triggers'])} threats "
          f"{len(st['threats'])} bursts {len(st['bursts'])}; held_eco {st['held_eco']} eco_waiting "
          f"{st['eco_waiting']} sold {st['sold']}; fallback {st['fallback']} clone_ok {st['clone_ok']}")
    print(f"  replay base : {V._pro_summary(base.stats())}")
    print(f"  replay react: {V._pro_summary(rx.stats())}")
    cells = V.seat_cells(gr, seat)
    bcells = V.seat_cells(gb, seat)
    print("  cells react: " + "; ".join(f"{c['band']} {c['kind']} "
                                        + (f"censored {c['censored']}" if "censored" in c else
                                           f"agree {c['agree']}" + (f" ({c['why']})" if c.get("why") else ""))
                                        for c in cells))
    print("  cells base : " + "; ".join(f"{c['band']} {c['kind']} "
                                        + (f"censored {c['censored']}" if "censored" in c else
                                           f"agree {c['agree']}" + (f" ({c['why']})" if c.get("why") else ""))
                                        for c in bcells))
    # lives divergence
    div = None
    for t in sorted(rx.p_tl):
        b = base.p_tl.get(t)
        if b is not None and abs(rx.p_tl[t][1] - b[1]) > LIVES_DIV:
            div = t
            break
    if div is None:
        print(f"  lives never differ from the base game's by more than {LIVES_DIV} while both run")
    else:
        a, b = rx.p_tl[div], base.p_tl[div]
        print(f"  LIVES DIVERGE at tick {div} (round {a[2]}): react {a[1]} base {b[1]}; cash react {a[0]:.0f} base "
              f"{b[0]:.0f}")
    # rounds
    rr = {int(x["r"]): x for x in ro["rounds"]}
    sb = {int(x[0]): x for x in gb["rounds"][seat]}
    sr = {int(x[0]): x for x in gr["rounds"][seat]}
    print("  round | rec lost / base / react | cash base / react | income base / react | def rec / base / react")
    for r in sorted(set(rr) | set(sb) | set(sr)):
        x, b, a = rr.get(r), sb.get(r), sr.get(r)
        if brief and a is None:
            continue

        def f(v: Any) -> str:
            return "-" if v is None else (f"{v:.0f}" if isinstance(v, float) else str(v))

        print(f"   {r:3d}  | {f(x['lost'] if x else None):>4} {f(b[2] if b else None):>4} {f(a[2] if a else None):>4}"
              f" | {f(b[4] if b else None):>7} {f(a[4] if a else None):>7} | {f(b[5] if b else None):>6} "
              f"{f(a[5] if a else None):>6} | {f(x['def_value_end'] if x else None):>7} {f(b[3] if b else None):>7} "
              f"{f(a[3] if a else None):>7}")
    # the input streams
    types = dict(rx._ord_type)
    threats = [list(x) for x in st["threats"]]

    def thr_at(t: int) -> str:
        for t0, t1, kind, cls, delay, n, why in threats:
            if t0 <= t and (t1 is None or t <= t1):
                return f"threat open since {t0} ({kind} {cls}, react +{delay}, {n} bursts so far/at end, ends {why})"
        prev = [x for x in threats if x[1] is not None and x[1] < t]
        if prev:
            x = prev[-1]
            return f"no threat (last {x[0]}..{x[1]} closed '{x[6]}' after {x[5]} bursts)"
        return "no threat yet"

    rows: list[tuple[int, int, str]] = []
    counts: Counter = Counter()
    delays: dict[str, list[int]] = {}
    for idx, (tick0, a, _k) in sorted(rx.p_items.items()):
        kind = type(a).__name__
        b_t, r_t = base.p_submit.get(idx), rx.p_submit.get(idx)
        b_d, r_d = base.p_drop.get(idx), rx.p_drop.get(idx)
        if idx in rx.p_syn:
            label = f"ADDED[{rx.p_issue[idx][1]}]"
        elif r_t is None and b_t is None:
            if (r_d is None) == (b_d is None):
                continue
            label = "DROPPED" if r_d is not None else "UNPLAYED"
            if b_d is not None and r_d is None:
                continue
        elif r_t is None:
            label = "DROPPED" if r_d is not None else ("UNPLAYED(withheld)" if idx in rx.p_wh and idx not in
                                                       rx.p_timer and idx not in rx.p_issue else "UNPLAYED")
        elif b_t is None:
            label = "base-drop" if b_d is not None else "base-unplayed"
        elif r_t == b_t and idx not in rx.p_wh and idx not in rx.p_issue:
            counts[("same", kind in KEY)] += 1
            continue
        elif idx in rx.p_issue and idx in rx.p_wh:
            label = "withheld>burst"
        elif idx in rx.p_timer:
            label = "withheld>timer"
        elif idx in rx.p_issue:
            label = "forward"
        elif idx in rx.p_farm and sum(rx.p_farm[idx]) > 0:
            label = "farm-held"
        elif idx in rx.p_park:
            label = "parked"
        else:
            label = "re-timed"
        counts[(label, kind in KEY)] += 1
        if r_t is not None and b_t is not None:
            delays.setdefault(label, []).append(r_t - b_t)
        if kind not in KEY or (label.startswith("UNPLAYED") and tick0 > int(gr["end"]["tick"])):
            continue
        t_show = r_t if r_t is not None else (r_d[0] if r_d is not None else tick0)
        cash, lives, rnd = _at(rx.p_tl, t_show)
        d = "" if (r_t is None or b_t is None) else f"{r_t - b_t:+d}"
        extra = ""
        if r_d is not None:
            extra += f" dropped[{r_d[1]}] at {r_d[0]}"
        if b_d is not None:
            extra += f" base dropped[{b_d[1]}] at {b_d[0]}"
        if idx in rx.p_wh:
            extra += f" | withheld (recorded {tick0}, timer {rx.p_wh[idx]}); at {tick0}: {thr_at(tick0)}"
        if idx in rx.p_farm and sum(rx.p_farm[idx]) > 0:
            extra += f" | farm gate: {rx.p_farm[idx][0]} ticks under a threat, {rx.p_farm[idx][1]} for cash"
        if idx in rx.p_issue:
            extra += f" | burst #{rx.p_issue[idx][2]} [{rx.p_issue[idx][1]}]"
        rows.append((t_show, 2, f"{label:16s} {_desc(a, types):34s} rec {tick0:6d} base "
                                f"{('-' if b_t is None else str(b_t)):>6} here {('-' if r_t is None else str(r_t)):>6} "
                                f"{d:>6} | r{rnd} cash {('-' if cash is None else format(cash, '.0f')):>6} lives "
                                f"{lives}{extra}"))
    print("  inputs by what happened (key kinds / other kinds): "
          + "; ".join(f"{lab}: {counts[(lab, True)]}/{counts[(lab, False)]}"
                      for lab in sorted({k[0] for k in counts})))
    for lab, ds_ in sorted(delays.items()):
        s = sorted(ds_)
        print(f"    {lab}: n {len(s)} shift min {s[0]} median {s[len(s) // 2]} max {s[-1]} (here - base, ticks)")
    for t0, t1, kind, cls, delay, n, why in threats:
        rows.append((int(t0), 0, f"THREAT opens: {kind} class {cls}, reaction due +{delay} = {int(t0) + int(delay)}"))
        if t1 is not None:
            rows.append((int(t1), 3, f"THREAT closes ({why}); opened {t0}, {n} bursts"))
    for i, b in enumerate(st["bursts"]):
        cash, lives, rnd = _at(rx.p_tl, int(b["tick"]))
        rows.append((int(b["tick"]), 1,
                     f"BURST #{i} (n {b.get('n')} of threat {b.get('trigger')}) r{b.get('round')} lives {lives}: reading "
                     f"{b.get('reading')} lost_full {b.get('lost_full')} lost_chosen {b.get('lost_chosen')}; cash "
                     f"{b.get('cash')} budget {b.get('budget')} frac {b.get('frac')}; listed {b.get('listed')} "
                     f"affordable {b.get('affordable')}{' MENU' if b.get('menu') else ''}; bought {b.get('bought')} "
                     f"free {b.get('free')} sold {b.get('sold')}"))
    rows.sort(key=lambda x: (x[0], x[1]))
    if start < 0:  # the last -start lines
        rows = rows[start:]
    lim = None if (full or div is None) else div + int(after)
    shown = 0
    print(f"  log (tick: event){'' if lim is None else f', to tick {lim}'}:")
    for t, _o, text in rows:
        if lim is not None and t > lim:
            break
        if t < start:
            continue
        if shown >= max_lines:
            print(f"    ... ({len(rows)} lines in all; --max-lines)")
            break
        print(f"    {t:6d}: {text}")
        shown += 1


def sweep(ds: str, o: Opts, limit: int | None, part: str | None, ref: bool, seats: bool,
          rerun_base: bool = False) -> None:
    from bloonsim.league import paths
    from bloonsim.league import validity as V
    from bloonsim.league.pool import load_pool
    from bloonsim.players.pro import load_records

    o.light = True
    keep: list[Any] = []
    install(o, keep)
    doc = json.loads(paths.path(paths.VALIDITY).read_text(encoding="utf-8"))
    recs = load_records(ds)
    mids = V.pool_records(load_pool())
    if limit is not None:
        mids = mids[: int(limit)]
    if part:
        i, n = (int(x) for x in part.split("/"))
        mids = mids[i::n]
    want = set(mids)
    old: list[dict[str, Any]] = []
    for g in doc.get("detail") or []:
        mid = str(g["match_id"])
        if mid not in want or mid not in recs:
            continue
        g = dict(g)
        g["react_slot"] = V.REACT_SLOT[str(g["mode"])]
        gd = V._gd_of(recs[mid])
        g["record"] = {}
        for s in (0, 1):
            rr = V.recorded_rounds(recs[mid], s, gd)
            g["record"][str(s)] = {"rounds": rr, **V.record_outcome(recs[mid], s, rr)}
        old.append(g)
    base = [g for g in old if g["mode"] == "base"]
    if ref:
        print("installed run (validity.json), the same records:")
        print("\n".join(V.band_table(V.measure(old))[:20]))
    t0 = time.monotonic()
    new: list[dict[str, Any]] = []
    devs: Counter = Counter()
    if rerun_base:
        base = []
    for j, mid in enumerate(mids):
        for mode in ("A", "B") + (("base",) if rerun_base else ()):
            del keep[:]
            g = V.run_match(recs[mid], mode, ds)
            (base if mode == "base" else new).append(g)
            if g.get("crash"):
                print(f"CRASH {mid} {mode}: {str(g['crash']).splitlines()[0][:200]}")
        if (j + 1) % 20 == 0:
            print(f"  [{j + 1}/{len(mids)} records, {time.monotonic() - t0:.0f} s]")
    m = V.measure(new + base)
    print(f"variant: withhold {o.withhold} dry {o.dry} no_farm_gate {o.no_farm_gate} no_burst {o.no_burst} "
          f"horizon {o.horizon} no_menu {o.no_menu} no_free {o.no_free} no_sell {o.no_sell}; {len(mids)} records, "
          f"{time.monotonic() - t0:.0f} s")
    lines = V.band_table(m)
    print("\n".join(lines))
    print("\n".join(V.type_lines(m)))
    if seats:
        for seat, e in m["seats"].items():
            for c in e["cells"]:
                if c.get("agree") is False:
                    print(f"  FAIL {seat} {c['band']} {c['kind']}: {c.get('why')} (sim r{c.get('sim_dr')}, record "
                          f"r{c.get('rec_dr')})")
    del devs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id", nargs="?", default=None)
    ap.add_argument("--seat", type=int, default=0, choices=(0, 1))
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--withhold", choices=("on", "off"), default="on")
    ap.add_argument("--dry", choices=("none", "read"), default=None)
    ap.add_argument("--no-farm-gate", action="store_true")
    ap.add_argument("--no-burst", action="store_true")
    ap.add_argument("--release-cap", type=int, default=None)
    ap.add_argument("--release-q", type=float, default=None)
    ap.add_argument("--horizon", type=int, default=None)
    ap.add_argument("--no-menu", action="store_true")
    ap.add_argument("--no-free", action="store_true")
    ap.add_argument("--no-sell", action="store_true")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE",
                    help="set a module constant of bloonsim.league.reacting for this run (a Python literal), e.g. "
                         "DEATH_ALL_IN=False, SPEND_CLIP_Q=(0.0,1.0), FARM_GATE_LIMITED=False, BRING_FORWARD_TICKS=None")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--after", type=int, default=900)
    ap.add_argument("--max-lines", type=int, default=160)
    ap.add_argument("--start", type=int, default=0, help="the log from this tick")
    ap.add_argument("--brief", action="store_true", help="the round table only while the reacting game runs")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--part", default=None)
    ap.add_argument("--ref", action="store_true", help="--sweep: also print the installed run's table")
    ap.add_argument("--seats", action="store_true", help="--sweep: list every failing seat-band")
    ap.add_argument("--rerun-base", action="store_true",
                    help="--sweep: play the base games (both seats recorded) here instead of reading validity.json's")
    a = ap.parse_args(argv)
    o = Opts()
    o.withhold = a.withhold == "on"
    o.dry = a.dry
    o.no_farm_gate = bool(a.no_farm_gate)
    o.no_burst = bool(a.no_burst)
    o.horizon = a.horizon
    o.no_menu = bool(a.no_menu)
    o.no_free = bool(a.no_free)
    o.no_sell = bool(a.no_sell)
    from bloonsim.league import reacting as RX

    if a.release_cap is not None:
        RX.WITHHOLD_RELEASE_CAP = int(a.release_cap)
    if a.release_q is not None:
        RX.WITHHOLD_RELEASE_Q = float(a.release_q)
    import ast

    for s in a.set:
        name, _eq, val = s.partition("=")
        name = name.strip()
        if not name.isupper() or not hasattr(RX, name):
            ap.error(f"--set: no constant {name!r} in bloonsim.league.reacting")
        setattr(RX, name, ast.literal_eval(val.strip()))
    print("reacting constants: " + ", ".join(
        f"{n}={getattr(RX, n)!r}" for n in ("WITHHOLD_RELEASE_CAP", "WITHHOLD_RELEASE_Q", "REACT_POWERS",
                                            "REACT_SELL_ONLY_ON_DEATH", "BRING_FORWARD_TICKS",
                                            "SKIP_SPOT_SOLD_LATER", "DEATH_ALL_IN",
                                            "SPEND_CLIP_Q", "FARM_GATE_LIMITED", "FARM_GATE_MAX_TICKS")))
    ds = _dataset(a.dataset)
    if a.sweep:
        sweep(ds, o, a.limit, a.part, a.ref, a.seats, bool(a.rerun_base))
        return 0
    if not a.match_id:
        ap.error("a match id, or --sweep")
    one(a.match_id, int(a.seat), ds, o, a.full, a.after, a.max_lines, int(a.start), bool(a.brief))
    return 0


if __name__ == "__main__":
    sys.exit(main())
