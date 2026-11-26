"""The human opponents (``docs/PLAN_2026-11-26_GENERATE.md`` stage 3): ``tools/league_lib/humans.json``.

    tools/humans.py gate --part K --of N     records K, K + N, ... of the pool: both seats as ``seat`` specs against
                                             each other (``league_lib.arena.seat_game``, seed 0), to the recording's
                                             last round (+ 2 when someone died in it); game_data/net/humans_gate/K.json
    tools/humans.py build                    the list: every pool seat (``pool.ladder_seats``: league and P seats)
                                             and the opponent of every real session of docs/RESULTS.md's ledger with
                                             a trace (his slot's derived inputs, ``trace.dataset.extract``, written
                                             once to game_data/net/humans/<session>.json, played open-loop); prints
                                             entries, held out, dropped by reason
    tools/humans.py check                    one game each: today's bot against three seats, a random net against one

The file is a league file (``{"players": [spec]}``: ``tools/league.py game --a bot --b
tools/league_lib/humans.json#NAME --seed S`` plays one). An entry is a ``seat`` spec (``league.game.make_player``) plus ``map, side, last_round, towers, powers, won``,
``held_out`` by recording, both seats of a recording on the same side (every real session the bot lost, and one fifth
of the other recordings but :data:`TRAIN_RECORDS`: ``random.Random(HOLD_SEED)`` over them in order) and ``dropped``
with ``why``: the gate (the seat-vs-seat game of his record does not end with the
recording's dead player within :data:`ROUNDS_TOL` rounds; a record without a death must end with no death), no plan
for the bot's side (``decision_core.plan.load`` empty), no gate game yet. A session skipped (no trace, the trace
does not open, no local slot) is printed with why.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = ROOT / "tools" / "league_lib" / "humans.json"
HOLD_SEED = 2026112603
ROUNDS_TOL = 2
#: the recordings behind the scripts pro_duekucb, pro_duefrcu, pro_duagfdm of league_lib/seed_league.json: always on
#: the training side
TRAIN_RECORDS = ("DUEKUCB", "DUEFRCU", "DUAGFDM")


def _net_dir() -> Path:
    from bloonsim.league.paths import main_checkout

    return main_checkout() / "game_data" / "net"


def _records() -> list[str]:
    from bloonsim.league import pool as PL

    return sorted({str(s["match_id"]) for s in PL.ladder_seats(PL.load_pool())})


def gate(part: int, of: int) -> None:
    from bloonsim.league.game import seat_facts

    from league_lib.arena import seat_game

    d = _net_dir() / "humans_gate"
    d.mkdir(parents=True, exist_ok=True)
    fp = d / f"{part}.json"
    out = json.loads(fp.read_text(encoding="utf-8")) if fp.is_file() else {}  # a stopped part goes on
    for mid in _records()[part::of]:
        if mid in out:
            continue
        f = seat_facts({"kind": "seat", "record": mid, "slot": 0})
        died = f["won"] is not None
        s0, s1 = ({"kind": "seat", "name": f"{mid}/{k}", "record": mid, "slot": k} for k in (0, 1))
        try:
            g = seat_game(s0, s1, 0, f["last_round"] + (ROUNDS_TOL if died else 0))
        except Exception as e:  # noqa: BLE001 - the record fails its gate
            g = {"why": "harness", "errors": [f"{type(e).__name__}: {e}"]}
        rec_dead = (0 if f["won"] is False else 1) if died else None
        sim_dead = (1 - g["winner"]) if g.get("why") == "death" else None
        ok = rec_dead == sim_dead and (not died or abs(int(g["round"]) - f["last_round"]) <= ROUNDS_TOL)
        out[mid] = {"ok": ok, "rec_dead": rec_dead, "rec_round": f["last_round"], "sim_dead": sim_dead,
                    "why": g.get("why"), "round": g.get("round"), "lives": g.get("lives"),
                    "seconds": g.get("seconds"), "errors": (g.get("errors") or [])[:2]}
        print(json.dumps({mid: out[mid]}), flush=True)
        fp.write_text(json.dumps(out, indent=1), encoding="utf-8")


def _sessions() -> list[tuple[str, str]]:
    """(session, result) of docs/RESULTS.md's ledger rows (the main checkout's)."""
    from bloonsim.league.paths import main_checkout

    txt = (main_checkout() / "docs" / "RESULTS.md").read_text(encoding="utf-8")
    body = txt.split("<!-- ledger:begin -->")[1].split("<!-- ledger:end -->")[0]
    return [(m.group(1), m.group(2).strip()) for m in
            re.finditer(r"^\| `([^`]+)` \|[^|]*\|[^|]*\|[^|]*\|([^|]*)\|", body, re.M)]


def _trace_of(s: Path) -> Path | None:
    try:
        p = Path(str(json.loads((s / "summary.json").read_text(encoding="utf-8")).get("trace") or ""))
        if p.is_file():
            return p
    except (OSError, ValueError):
        pass
    hits = sorted((s / "traces" / "validation").glob("*.btrace"))
    return hits[-1] if hits else None


def _session_entry(name: str, result: str) -> dict:
    """The opponent of one real session as a ``seat`` spec (raises with why it cannot be one)."""
    from bloonsim.league.paths import main_checkout
    from bloonsim.trace import dataset as DS

    s = main_checkout() / "game_data" / "live_sessions" / name
    tr = _trace_of(s)
    if tr is None:
        raise ValueError("no trace")
    ctx = DS.open_context(tr)
    if ctx.local_slot is None:
        raise ValueError("no local slot in the trace")
    he = 1 - int(ctx.local_slot)
    rel = Path("game_data") / "net" / "humans" / f"{name}.json"
    facts = _net_dir() / "humans" / f"{name}.facts.json"
    if not facts.is_file():
        rec, inputs = DS.extract(tr, ctx, entries={})
        res = rec.get("result") or {}
        (main_checkout() / rel).parent.mkdir(parents=True, exist_ok=True)
        (main_checkout() / rel).write_text(json.dumps(inputs), encoding="utf-8")
        facts.write_text(json.dumps({"last_round": int(res.get("final_round") or 0), "winner": res.get("winner")}),
                         encoding="utf-8")
    fx = json.loads(facts.read_text(encoding="utf-8"))
    won = {"loss": True, "win": False}.get(result)
    return {"kind": "seat", "name": f"live:{name}", "trace": str(tr.relative_to(main_checkout())), "inputs": str(rel),
            "slot": he, "map": ctx.map_name, "side": ctx.sides[he], "mode": ctx.mode, "ruleset": ctx.ruleset,
            "towers": list(ctx.towers[he]), "powers": list(ctx.powers[he]), "last_round": fx["last_round"],
            "won": won, "session_result": result}


def build() -> None:
    from bloonsim.decision_core import plan as P
    from bloonsim.league import pool as PL
    from bloonsim.league.game import seat_facts

    entries, skipped = [], []
    for s in PL.ladder_seats(PL.load_pool()):
        spec = {"kind": "seat", "name": str(s["seat"]), "record": str(s["match_id"]), "slot": int(s["slot"])}
        f = seat_facts(spec)
        entries.append({**spec, **{k: f[k] for k in ("map", "side", "last_round", "towers", "powers", "won")}})
    for name, result in _sessions():
        try:
            entries.append(_session_entry(name, result))
        except Exception as e:  # noqa: BLE001 - the session is skipped, with why
            skipped.append(f"{name}: {type(e).__name__}: {e}")
    gates: dict = {}
    for f in sorted((_net_dir() / "humans_gate").glob("*.json")):
        gates.update(json.loads(f.read_text(encoding="utf-8")))
    entries.sort(key=lambda e: e["name"])
    rec = lambda e: e.get("record") or e["name"]  # noqa: E731 - a recording: a pool record, or a real session
    lost = sorted({rec(e) for e in entries if e.get("session_result") == "loss"})
    rest = sorted({rec(e) for e in entries} - set(lost) - set(TRAIN_RECORDS))
    held = set(lost) | set(random.Random(HOLD_SEED).sample(rest, len(rest) // 5))
    for e in entries:
        e["held_out"] = rec(e) in held
        bot_side = "right" if e["side"] == "left" else "left"
        why = None
        pl = P.load(e["map"], bot_side)
        if not (pl.economy or pl.defence):
            why = "no plan for the bot's side"
        elif e.get("record"):
            g = gates.get(e["record"])
            why = ("no gate game" if g is None else None if g["ok"] else
                   f"gate: recorded dead {g['rec_dead']} round {g['rec_round']}, sim {g['why']} dead {g['sim_dead']} "
                   f"round {g['round']}")
        e["dropped"] = why is not None
        if why:
            e["why"] = why
    OUT.write_text(json.dumps({"players": entries, "skipped": skipped}, indent=1) + "\n", encoding="utf-8")
    by: dict[str, int] = {}
    for e in entries:
        if e["dropped"]:
            k = e["why"].split(":")[0]
            by[k] = by.get(k, 0) + 1
    print(f"{len(entries)} entries ({sum(1 for e in entries if e.get('record'))} pool seats, "
          f"{sum(1 for e in entries if e.get('inputs'))} real-session opponents); held out "
          f"{sum(e['held_out'] for e in entries)} ({len(lost)} lost sessions); dropped "
          f"{sum(e['dropped'] for e in entries)} {by}; usable for training "
          f"{sum(not e['dropped'] and not e['held_out'] for e in entries)}")
    split = {}
    for e in entries:
        split.setdefault(rec(e), set()).add(e["held_out"])
    print(f"recordings {len(split)}: held out {sum(True in v for v in split.values())}, split across both sides "
          f"{sum(len(v) > 1 for v in split.values())}; " + ", ".join(
              f"{r} held out {sorted(split.get(r, {None}))}" for r in TRAIN_RECORDS))
    for x in skipped:
        print(f"  skipped {x}")
    print(f"records gated {len(gates)}, passed {sum(g['ok'] for g in gates.values())}")


def check() -> None:
    from league_lib.arena import BOT, seat_game

    es = [e for e in json.loads(OUT.read_text(encoding="utf-8"))["players"] if not e["dropped"]]
    pick, maps = [], set()
    for e in es:  # three seats on three maps, then one more for the net
        if e["map"] not in maps and len(pick) < 4:
            pick.append(e)
            maps.add(e["map"])
    for i, e in enumerate(pick):
        x = dict(BOT) if i < 3 else {"kind": "net", "name": "random", "weights": None}
        t = time.perf_counter()
        g = seat_game(x, e, 0)
        dead = {0: x["name"], 1: e["name"]}.get(1 - g["winner"]) if g["why"] == "death" else None
        print(f"{x['name']} vs {e['name']} ({e['map']}): {g['why']} dead {dead} round {g.get('round')} lives "
              f"{g.get('lives')} (seat's last round {e['last_round']}) {time.perf_counter() - t:.1f} s "
              f"errors {g['errors'][:1]}", flush=True)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tools/humans.py")
    ap.add_argument("cmd", choices=("gate", "build", "check"))
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build()
        return 0
    from bloonsim.league import game as G
    from bloonsim.league import version as V

    if G.hash_seed_problem() is not None:  # the arena needs fixed string hashes: run again as a game process
        return subprocess.run(V.game_cmd(ROOT, "tools/humans.py", *argv), env=V.game_env(), check=False).returncode
    gate(a.part, a.of) if a.cmd == "gate" else check()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
