"""Per-bloon trace of the control replay (``tools/probe_ceiling.py --resync``: the record's round starts, seeds, cash
and lives imposed; the Python reference engine), for one seat's field over a tick window: why a bloon leaked.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_pops.py MATCH_ID --seat 0 --from T0 --to T1
        [--lottery] [--only leaked|all] [--timeline EVERY] [--ids 12,13] [--set NAME=VALUE ...]

Printed: the seat's towers in the window (id, type, upgrades, position, target mode, weapon ranges and intervals);
per bloon seen in the window (by id): its first type and tick, sent or natural, the tick and track distance where each
status first appears (``inh`` = it was born with it, a copy from its parent), every change of type, the ticks it was
within each tower's range, its last tick, distance and fate (leaked / gone); totals of leaks by type; ``--timeline N``:
the field every N ticks.

``--set`` (probe-only overrides, the engine files are not changed; each is one counterfactual):

* ``glue_rate=S``      every glue-class status is applied with DamageRate S (seconds between its pops)
* ``glue_initial=S``   ... and with its DoT timer starting at S
* ``child_timer=keep`` a glued bloon's child keeps its parent's DoT timer (the engine restarts it at 0)
* ``child_timer=S``    a glued bloon's child starts its DoT timer at S
* ``aoe_range=R``      a Glue Gunner's AreaOfEffect (the splatter) uses Range R (world units; the data's 70 loads as 43.75)
* ``proj_radius=R``    a Glue Gunner's projectile collides with radius R (the data's 12.5 is read unscaled)
* ``unk:NAME=VALUE``   one field of ``UnknownsConfig`` (e.g. ``unk:aoe_center_on_hit=bloon``)
* ``send_delay=N``     every recorded SendBloons is played N ticks later (default: ``league.paths.PRO_SEND_LAG_TICKS``,
  ``replay_record``'s own; ``send_delay=0`` plays them at their recorded ticks)
* ``send_rtt=N|off``   an input with ``tick_recv`` (replay records v7) is played at ``tick_recv + N`` (default:
  ``league.paths.PRO_SEND_RTT_TICKS``); ``off`` ignores ``tick_recv`` (``send_delay`` for every send)

``--summary``: only the header, the per-round leak totals against the record and the leak list (no per-bloon table).
"""

from __future__ import annotations

import argparse
import functools
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001


def _dataset(ds: str | None) -> str:
    if ds:
        return ds
    try:
        from bloonsim.league.pool import load_pool

        ds = str((load_pool().get("dataset") or {}).get("path") or "")
    except Exception:  # noqa: BLE001
        ds = ""
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    return ds


def install(sets: list[str]) -> list[str]:
    """Apply the ``--set`` overrides by wrapping engine functions in this process only."""
    from bloonsim.engine import status as S
    from bloonsim.f32 import f32

    done = []
    kv = dict(x.split("=", 1) for x in sets)
    if "glue_rate" in kv or "glue_initial" in kv:
        orig_add = S._add_instance
        rate = kv.get("glue_rate")
        init = kv.get("glue_initial")

        def add(side: Any, bid: int, inst: Any, *, allow_override: bool) -> bool:
            if inst.bit & S._GLUE_CLASS_MASK and inst.damage_rate > 0 and not inst.params.get("_probe"):
                inst.params["_probe"] = True
                if rate is not None:
                    inst.damage_rate = f32(float(rate))
                if init is not None:
                    inst.dot_timer = f32(float(init))
            return orig_add(side, bid, inst, allow_override=allow_override)

        S._add_instance = add
        done.append(f"glue_rate={rate} glue_initial={init}")
    if "child_timer" in kv:
        orig_copy = S._copy_for_child
        mode = kv["child_timer"]

        def copy(st: Any, ctx: Any) -> Any:
            new = orig_copy(st, ctx)
            if st.bit & S._GLUE_CLASS_MASK:
                new.dot_timer = st.dot_timer if mode == "keep" else f32(float(mode))
            return new

        S._copy_for_child = copy
        done.append(f"child_timer={mode}")
    if "aoe_range" in kv:
        import dataclasses

        from bloonsim.engine.tasks import core as TC

        orig_rows = TC._aoe_rows
        rng = float(kv["aoe_range"])

        def rows(task: Any, tctx: Any, center: Any) -> Any:
            if tctx.tower is not None and tctx.tower.type_name == "GlueGunner":
                task = dataclasses.replace(task, params={**task.params, "Range": rng})
            return orig_rows(task, tctx, center)

        TC._aoe_rows = rows
        done.append(f"GlueGunner AoE Range={rng}")
    if "proj_radius" in kv:
        from bloonsim.engine import tasks as TK

        orig_alt = TK.add_live_task
        rad = f32(float(kv["proj_radius"]))

        def alt(side: Any, ctx: Any, p: Any) -> Any:
            pr = getattr(p, "private", None)
            if isinstance(pr, dict) and "radius" in pr:
                tw = side.towers.get(getattr(p, "owner_tower", None))
                if tw is not None and tw.type_name == "GlueGunner":
                    pr["radius"] = rad
            return orig_alt(side, ctx, p)

        TK.add_live_task = alt
        done.append(f"GlueGunner projectile radius={float(rad)}")
    return done


def run(a: argparse.Namespace) -> int:
    from bloonsim.engine import status as S
    from bloonsim.engine import towers as T
    from bloonsim.players.pro import load_records
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P

    ds = _dataset(a.dataset)
    done = install(a.set or [])
    rec = load_records(ds)[a.match_id]
    off = int(rec.get("tick_offset") or 0)
    acts = DS.load_inputs(Path(ds), a.match_id)[0]
    gd = P.game_data(rec)
    cfg = None
    send_lag: int | None = None  # None: replay_record's default, league.paths.PRO_SEND_LAG_TICKS
    send_rtt: Any = "paths"  # replay_record's default, league.paths.PRO_SEND_RTT_TICKS
    if a.lottery:
        import dataclasses

        from bloonsim.match.config import Loadout

        cfg0 = P.record_config(rec, gd)
        full = [tuple(next(pl for pl in rec["players"] if pl.get("slot") == s).get("towers") or ()) for s in (0, 1)]
        los = tuple(Loadout(full[s], cfg0.loadouts[s].powers) for s in (0, 1))
        cfg = dataclasses.replace(cfg0, loadouts=(los[0], los[1]), lottery_tower=True)
    for x in a.set or []:
        if x.startswith("speed="):
            from bloonsim.engine import bloons as B

            k = float(x.split("=", 1)[1])
            orig_speed = B.speed_table if hasattr(B, "speed_table") else None
            if orig_speed is None:
                print("speed override: engine.bloons.speed_table not found, NOT applied")
            else:
                def speed_table(*args: Any, **kw: Any) -> Any:
                    return orig_speed(*args, **kw) * k

                B.speed_table = speed_table
                done.append(f"speed x{k}")
    for x in a.set or []:
        if x.startswith("unk:"):
            import dataclasses

            name, val = x[4:].split("=", 1)
            if cfg is None:
                cfg = P.record_config(rec, gd)
            cur = getattr(cfg.unknowns, name)
            v: Any = val
            if isinstance(cur, bool):
                v = val.lower() in ("1", "true", "yes")
            elif isinstance(cur, (int, float)) and cur is not None:
                v = type(cur)(val)
            cfg = dataclasses.replace(cfg, unknowns=dataclasses.replace(cfg.unknowns, **{name: v}))
            done.append(f"unknowns.{name}={v!r} (was {cur!r})")
        if x.startswith("send_delay="):
            send_lag = int(x.split("=", 1)[1])  # replay_record's own send lag (instead of PRO_SEND_LAG_TICKS)
            done.append(f"every SendBloons {send_lag:+d} ticks")
        if x.startswith("send_rtt="):
            v = x.split("=", 1)[1]
            send_rtt = None if v == "off" else int(v)  # instead of PRO_SEND_RTT_TICKS
            done.append("tick_recv ignored" if send_rtt is None else f"tick_recv inputs at tick_recv {send_rtt:+d}")
    seat = int(a.seat)
    t0, t1 = int(a.t0), int(a.t1)
    names = {v: k for k, v in S.STATUS_FLAGS.items()}
    life: dict[int, dict[str, Any]] = {}
    tl: dict[int, list[str]] = {}
    towers_seen: dict[int, dict[str, Any]] = {}
    keep: dict[str, Any] = {}
    ids = {int(x) for x in a.ids.split(",") if x.strip()} if a.ids else set()
    trace: dict[int, list[str]] = defaultdict(list)

    def on_state(t: int, ms: Any) -> None:
        keep["ms"] = ms
        side = ms.sides[seat]
        b = side.bloons
        for tid, tw in side.towers.items():
            d = towers_seen.setdefault(int(tid), {"first": t})
            key = (tw.type_name, tw.p1, tw.p2, tw.targeting)
            if d.get("key") != key:
                d["key"] = key
                rng: list[str] = []
                try:
                    rt = T.spec(gd, tw)
                    for i, w in enumerate(getattr(rt, "weapons", ()) or ()):
                        if w is None:
                            continue
                        p = w.params
                        rng.append(f"slot {i} {w.file} range {p.get('TargetRange')} cd {p.get('CooldownTime')}"
                                   f"+{p.get('FireDelayTime')}")
                except Exception as e:  # noqa: BLE001
                    rng.append(f"(spec failed: {type(e).__name__}: {e})")
                d.setdefault("hist", []).append((t, key, float(tw.x), float(tw.y), rng))
                d["x"], d["y"] = float(tw.x), float(tw.y)
                d["ranges"] = []
                try:
                    rt = T.spec(gd, tw)
                    d["ranges"] = [float(w.params.get("TargetRange") or 0.0) for w in (rt.weapons or ()) if w is not None]
                except Exception:  # noqa: BLE001
                    pass
        line = []
        for r in range(b.n):
            if not b.alive[r]:
                continue
            bid = int(b.id[r])
            typ = gd.bloon_order[int(b.type_idx[r])]
            dist = float(b.distance[r])
            sts = b.statuses.get(bid) or {}
            L = life.get(bid)
            if L is None:
                L = life[bid] = {"t0": t, "type0": typ, "sent": bool(b.sent[r]), "d0": dist, "types": [(t, typ)],
                                 "st": {}, "inr": {}, "born": t > t0}
                for bit in sts:
                    L["st"][bit] = (t, dist, "inh" if t > t0 else "?")
            if L["types"][-1][1] != typ:
                L["types"].append((t, typ))
            for bit, st in sts.items():
                if bit not in L["st"]:
                    L["st"][bit] = (t, dist, "new")
            L["t1"], L["d1"], L["type1"] = t, dist, typ
            L["popped"] = bool(b.popped[r])
            for tid, d in towers_seen.items():
                if tid not in side.towers or not d.get("ranges"):
                    continue
                rr = max(d["ranges"])
                dx, dy = float(b.x[r]) - d["x"], float(b.y[r]) - d["y"]
                if dx * dx + dy * dy <= rr * rr:
                    w = L["inr"].setdefault(tid, [t, t])
                    w[1] = t
            if bid in ids:
                trace[bid].append(f"{t} {typ} d {dist:.1f} hp {float(b.health[r]):.0f} " + " ".join(
                    f"{names.get(bit, bit)}[rem {float(st.remaining):.2f} dot {float(st.dot_timer):.3f}/"
                    f"{float(st.damage_rate):.2f} L{st.layers_left}]" for bit, st in sorted(sts.items())))
            if a.timeline and (t - t0) % int(a.timeline) == 0:
                g = "".join("g" if bit & S._GLUE_CLASS_MASK else "" for bit in sts)
                line.append(f"{bid}:{typ[:2]}{g}@{dist:.0f}r{int(b.route[r])}({float(b.x[r]):.0f},{float(b.y[r]):.0f})")
        if a.timeline and (t - t0) % int(a.timeline) == 0:
            ws = []
            for tid, tw in side.towers.items():
                for w in tw.weapons:
                    if w is not None and w.enabled and tw.type_name not in ("BananaFarm", "MonkeyFarmer"):
                        ws.append(f"#{tid}s{w.slot}:{getattr(w.phase, 'name', w.phase)}:{float(w.timer):.2f}:t{w.target}")
            tl[t] = [" ".join(line), " ".join(ws)]

    recon = P.replay_record(rec, acts, gd, range(t0, t1 + 1), until=t1, withdrawals=True, dataset=ds,
                            on_state=on_state, config=cfg, send_lag=send_lag, send_rtt=send_rtt)
    ms = keep.get("ms")
    print(f"probe_pops {a.match_id} seat {seat} ticks {t0}..{t1}: resync {recon.resync}, ended {recon.end_tick}, "
          f"wall {recon.wall_s:.0f} s; overrides {done or 'none'}; lottery {bool(a.lottery)}")
    core = [x for x in recon.rejected if x["type"] in P.CORE_TYPES]
    print(f"  rejected {len(recon.rejected)} core {core[:6]}")
    rst = {int(r["round"]): int(r["start"][0]) - off for r in rec.get("rounds") or []
           if (r.get("start") or [None])[0] is not None}
    print("  record round starts: " + "; ".join(f"r{k} {v}" for k, v in sorted(rst.items()) if t0 - 2000 <= v <= t1))
    if a.t1 < len(recon.leaked):
        print(f"  field leaks (lives) over the window: {recon.leaked[t1][seat] - recon.leaked[t0][seat]}")
    lives = sorted((int(t) - off, int(n)) for t, n in (rec.get("lives") or {}).get(str(seat)) or [])
    lw = [(t, n) for t, n in lives if t0 - 1 <= t <= t1]
    before = [n for t, n in lives if t < t0]
    if not a.brief:
        print(f"  record lives before the window {before[-1] if before else None}; changes in it: {lw[:60]}")
    if a.brief:
        print("  towers (type tiers@last change, target modes seen): " + "; ".join(
            f"{d['hist'][-1][1][0]} {d['hist'][-1][1][1]}/{d['hist'][-1][1][2]}@{d['hist'][-1][0]} "
            f"{'>'.join(dict.fromkeys(str(h[1][3]) for h in d['hist']))}"
            for tid, d in sorted(towers_seen.items()) if d["hist"][-1][1][0] not in ("BananaFarm", "MonkeyFarmer")))
    else:
        print("  towers:")
    for tid, d in sorted(towers_seen.items()):
        for t, key, x, y, rng in d["hist"]:
            if a.brief:
                continue
            print(f"    #{tid} from {t}: {key[0]} {key[1]}/{key[2]} target {key[3]} at ({x:.0f},{y:.0f}); " + "; ".join(rng))
    leaks: dict[int, tuple[int, str, int]] = {}
    if ms is not None:
        for e in ms.events.events:
            k = str(getattr(e.kind, "value", e.kind))
            if k == "bloon_leaked" and int(e.player) == seat and t0 <= int(e.tick) <= t1:
                d = e.data or {}
                leaks[int(d.get("id"))] = (int(e.tick), str(d.get("type")), int(d.get("rbe") or 0))
        sends = [(int(e.tick), (e.data or {}).get("bloonset"), int(e.player)) for e in ms.events.events
                 if str(getattr(e.kind, "value", e.kind)) in ("send_purchased", "send_started")
                 and t0 - 600 <= int(e.tick) <= t1]
        if not a.brief:
            print(f"  sends (tick, set, sender): {sends}")
    c = Counter()
    for bid, (t, typ, rbe) in leaks.items():
        c[typ] += rbe
    print(f"  leaks in the window: {len(leaks)} bloons, {sum(c.values())} lives: {dict(c)}")
    gl = S._GLUE_CLASS_MASK

    def rec_lives(t: int) -> int | None:
        v = None
        for tt, nn in lives:
            if tt <= t:
                v = nn
            else:
                break
        return v

    cells = []
    for rn in sorted(rst):
        a0, a1 = rst[rn], rst.get(rn + 1)
        if a1 is None or a0 < t0 or a1 > t1:
            continue
        b0, b1 = rec_lives(a0), rec_lives(a1)
        cells.append(f"r{rn} {None if b0 is None or b1 is None else b0 - b1}/"
                     f"{recon.leaked[a1][seat] - recon.leaked[a0][seat]}")
    print("  per round inside the window, record lost / sim leaks: " + "; ".join(cells))
    if a.brief:
        byr: dict[int, Counter] = defaultdict(Counter)
        for bid, (t, typ, rbe) in leaks.items():
            rn = max((k for k, v in rst.items() if v <= t), default=0)
            L = life.get(bid, {})
            origin = ("sent" if L.get("sent") else "nat") + ("" if L.get("type0") == typ else f"<{L.get('type0')}")
            byr[rn][f"{typ} {origin}"] += rbe
        for rn in sorted(byr):
            print(f"    r{rn} sim leaks by type and origin (lives): " + ", ".join(f"{k} {v}" for k, v in byr[rn].most_common(12)))
        fights: dict[int, Counter] = defaultdict(Counter)
        for x in recon.rejected:
            if x["player"] == seat:
                fights[0][f"{x['type']}:{x['reason']}"] += 1
        print(f"    seat's rejected inputs: {dict(fights[0])}")
        return 0
    print("  sim leaks (tick type id sent glue): " + ", ".join(
        f"{t} {typ} #{bid} {'s' if life.get(bid, {}).get('sent') else 'n'}"
        + ("g" if any(bit & gl for bit in life.get(bid, {}).get("st", {})) else "")
        for bid, (t, typ, _r) in sorted(leaks.items(), key=lambda kv: kv[1][0])))
    if a.summary:
        return 0
    print("  bloons (id | first tick type dist sent | statuses first seen (tick, dist, new/inh) | type changes | "
          "in range of #tower [from..to] | last tick type dist | fate):")
    n = 0
    for bid in sorted(life):
        L = life[bid]
        fate = "LEAKED" if bid in leaks else ("alive at end" if L["t1"] >= t1 else "gone")
        if a.only == "leaked" and bid not in leaks:
            continue
        st = ", ".join(f"{names.get(bit, bit)} {v[0]} d{v[1]:.0f} {v[2]}" for bit, v in sorted(L["st"].items()))
        ty = " > ".join(f"{t}:{x}" for t, x in L["types"][1:])
        inr = ", ".join(f"#{tid} [{w[0]}..{w[1]}]" for tid, w in sorted(L["inr"].items()))
        print(f"    {bid:5d} | {L['t0']} {L['type0']} d{L['d0']:.0f} {'sent' if L['sent'] else 'nat'} | {st or '-'} | "
              f"{ty or '-'} | {inr or '-'} | {L['t1']} {L['type1']} d{L['d1']:.0f} | {fate}"
              + (f" at {leaks[bid][0]}" if bid in leaks else ""))
        n += 1
    # summary: of the leaked, how many never glued, glued new, glue inherited
    cls = Counter()
    for bid in leaks:
        L = life.get(bid)
        if L is None:
            cls["not seen"] += 1
            continue
        g = [v for bit, v in L["st"].items() if bit & gl]
        cls["never glued" if not g else f"glue {g[0][2]}"] += 1
    print(f"  leaked bloons by glue: {dict(cls)}")
    for bid in sorted(trace):
        print(f"  trace of bloon {bid}:")
        prev = None
        for ln in trace[bid]:
            body = ln.split(" ", 1)[1]
            # print on change of type / status set / every 30 ticks
            key = (body.split(" d ")[0], body.count("["))
            tk = int(ln.split(" ", 1)[0])
            if key != prev or tk % 30 == 0:
                print(f"    {ln}")
            prev = key
    for t in sorted(tl):
        print(f"  @{t}: {tl[t][0]}\n      weapons {tl[t][1]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--seat", type=int, default=0, choices=(0, 1))
    ap.add_argument("--from", dest="t0", type=int, required=True)
    ap.add_argument("--to", dest="t1", type=int, required=True)
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--lottery", action="store_true")
    ap.add_argument("--only", choices=("leaked", "all"), default="all")
    ap.add_argument("--timeline", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--brief", action="store_true",
                    help="header, towers (one line each), per-round record / sim, per round the leaks by type and "
                         "origin (sent / nat, <TYPE: first seen as that type), the seat's rejected inputs")
    ap.add_argument("--set", action="append", default=[])
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
