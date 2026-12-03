"""The cheapest board of the bot's defence towers that loses no life to one threat, by simulation.

    PYTHONHASHSEED=0 python3 tools/venv_run.py <root> tools/hold_sets.py --map shallow_river [--side left] [--threats a,b,...]

Per threat: a state at the start of the threat's round (the match played from its start with no tower, both
players' lives raised, our cash 1e9), the board placed on it at once (towers at the bot's spots, ``AtomSource``'s
order, then their tiers), the threat's sends submitted by him (funded) as the queue takes them, the game run to the
round's end and his sent bloons gone. Lives lost: to his sent bloons (``Rollout.sent_leaked``) for a send threat,
all lives for a natural round. Each of :data:`BOARDS` alone and on top of :data:`STANDIN`; a ``+boost`` board casts
Tower Boost when the first sent MOAB-class bloon is on the track. Per run: lives lost, the price of the board's own
towers, the seconds from the first sent MOAB-class on the track to the last one gone. ``--trace``: the sent bloons
alive, their health and ``sent_leaked`` every 30 ticks, vs 1 BFB. One line per result.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

ME, HIM = 0, 1
DEF = ("MonkeyApprentice", "Bloonchipper")
#: threat: (round, sends (bloonset, camo, regrow, count)); no sends: the natural round
THREATS = {
    "bfb1": (22, [("BFBSpaced1", False, False, 1)]),
    "bfb3": (22, [("BFBSpaced1", False, False, 3)]),
    "zomg1": (22, [("ZOMGSpaced1", False, False, 1)]),
    "r20": (20, []), "r25": (25, []), "r28": (28, []),
    "cer30": (20, [("CeramicSpaced1", True, True, 30)]),
    "lead20": (20, [("LeadGroup1", True, False, 20)]),
    "rb12": (13, [("RainbowGroup1", False, True, 12)]),
    "rb20": (13, [("RainbowGroup1", False, True, 20)]),
    "rbzc": (13, [("RainbowGroup1", True, True, 8), ("ZebraGroup1", True, False, 5)]),
    "wh24": (13, [("WhiteGroup1", False, True, 24)]),
    "cer30r18": (18, [("CeramicSpaced1", True, True, 30)]),
}
MOABS = ("MOAB", "BFB", "ZOMG")
#: the stand-in of the bot's round-20 board: 6 Apprentices and 3 Chippers at 2/1
STANDIN = [("MonkeyApprentice", i, (0, 0, 1)) for i in range(6)] + [("Bloonchipper", i, (0, 0, 1)) for i in range(3)]
A, C = "MonkeyApprentice", "Bloonchipper"
#: tier sequences (path per upgrade)
T03, T23, T24, T42 = (1, 1, 1), (0, 0, 1, 1, 1), (0, 0, 1, 1, 1, 1), (1, 1, 0, 0, 0, 0)
BOARDS = {
    "A 2 App 0/3": [(A, 0, T03)] * 2, "B 4 App 0/3": [(A, 0, T03)] * 4, "C 2 App 2/3": [(A, 0, T23)] * 2,
    "D 1 App 2/4": [(A, 0, T24)], "E 1 App 4/2": [(A, 0, T42)], "F 1 Chip 4/2": [(C, 0, T42)],
    "G 2 Chip 4/2": [(C, 0, T42)] * 2, "H 3 Chip 2/3": [(C, 0, T23)] * 3, "I 1 Chip 2/4": [(C, 0, T24)],
}
BOARDS["J F+B"] = BOARDS["F 1 Chip 4/2"] + BOARDS["B 4 App 0/3"]
BOARDS["K G+B+D"] = BOARDS["G 2 Chip 4/2"] + BOARDS["B 4 App 0/3"] + BOARDS["D 1 App 2/4"]
#: the stand-in of the bot's round-13 board: 3 Apprentices 1/1 and 1 Chipper 1/0, and the additions tried on it
S13 = [(A, 0, (0, 1))] * 3 + [(C, 0, (0,))]
T21, T22 = (0, 0, 1), (0, 0, 1, 1)
BOARDS13 = {
    "1 1 Chip 2/1": [(C, 0, T21)], "2 2 Chip 2/1": [(C, 0, T21)] * 2, "3 1 Chip 2/3": [(C, 0, T23)],
    "4 1 App 2/3": [(A, 0, T23)], "5 2 App 0/3": [(A, 0, T03)] * 2,
    "6 1 App 2/2 + 2 Chip 2/1": [(A, 0, T22)] + [(C, 0, T21)] * 2,
    "7 3 Chip 2/1 + 1 App 2/2": [(C, 0, T21)] * 3 + [(A, 0, T22)],
}


class World:
    def __init__(self, map_name: str, side: str) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.league import game as G
        from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
        from bloonsim.match.match import new_state

        from ladder_lib.atoms import AtomSource
        from ladder_lib.params import LadderParams
        from ladder_lib.search import arena

        self.gd, mode, ruleset = arena()
        lo = Loadout(tuple(G.BOT_TOWERS), G.bot_powers_for(self.gd))
        other = "right" if side == "left" else "left"
        cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=1, mode=mode, ruleset=ruleset,
                          map_sides=(side, other), visibility=visibility_preset("memory"), core="cpp_full",
                          round_complete_transit_ticks=G.rc_transit())
        ms = new_state(cfg, self.gd)
        G.raise_lives(ms, ME)
        G.raise_lives(ms, HIM)
        ms.players[ME].cash = 1e9
        ms.players[HIM].cash = 1e12
        self.r = Rollout(ms, self.gd, copy=False, require_native=False)
        lp = dataclasses.replace(LadderParams(), N_COVER=12, TARGETING_ATOMS=False)
        src = AtomSource.build(self.r.state, ME, self.gd, tuple(G.BOT_TOWERS), 1, lp)
        self.spots = {t: [tuple(s[:2]) for s in src.spots.get(t) or []] for t in DEF}
        self.bases: dict[int, object] = {}

    def base(self, rnd: int):
        if rnd not in self.bases:
            while int(self.r.round) < rnd and not self.r.over:
                self.r.step(30)
            self.bases[rnd] = self.r.clone()
        return self.bases[rnd].clone()

    def build(self, rnd: int, board):
        """(rollout with ``board`` standing, its price; inf: refused)."""
        from bloonsim.decision_core import plan as P
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        r, price, at = self.base(rnd), 0.0, {}
        nxt = {t: 0 for t in DEF}
        for j, (typ, _i, _seq) in enumerate(board):  # each tower at its type's first spot that takes it
            while nxt[typ] < len(self.spots[typ]):
                sp = self.spots[typ][nxt[typ]]
                nxt[typ] += 1
                a = PlaceTower(typ, *sp)
                c = P.cost([a], r.state, ME, self.gd)
                if c == math.inf:
                    continue
                r.submit(ME, a, at_tick=int(r.tick))
                r.step(1)
                if P.tower_at(r.state, ME, typ, sp) is not None:
                    price += c
                    at[j] = sp
                    break
            if j not in at:
                return None, math.inf
        for k in range(max([len(s) for _t, _i, s in board] or [0])):
            for j, (typ, _i, seq) in enumerate(board):
                if k < len(seq):
                    t = P.tower_at(r.state, ME, typ, at[j])
                    a = UpgradeTower(int(t.id), int(seq[k]))
                    c = P.cost([a], r.state, ME, self.gd)
                    if c == math.inf:
                        return None, math.inf
                    price += c
                    r.submit(ME, a, at_tick=int(r.tick))
            r.step(1)
        for j, (typ, _i, seq) in enumerate(board):
            t = P.tower_at(r.state, ME, typ, at[j])
            if t is None or len(t.upgrade_seq) != len(seq):
                return None, math.inf
        return r, price

    def sent_now(self, r) -> tuple[dict, float, int]:
        """({bloon name: count}, health summed, MOAB-class count) of the sent bloons alive on our side."""
        b = r.state.sides[ME].bloons
        n = int(b.n)
        m = b.alive[:n] & b.sent[:n]
        names = [str(self.gd.bloon_order[int(i)]) for i in b.type_idx[:n][m]]
        cnt = {}
        for x in names:
            cnt[x] = cnt.get(x, 0) + 1
        return cnt, float(b.health[:n][m].sum()), sum(x.upper() in MOABS for x in names)

    def cast(self, r, power: str) -> None:
        """Our ``power`` ("boost": Tower Boost; "rhs": Red Hot Spikes at the map's track point for it) now."""
        from bloonsim.match.actions import ActivatePower
        from bloonsim.opponent.instant import track_point

        if power == "boost":
            a = ActivatePower("TowerPower_Boost")
        else:
            sd = r.state.sides[ME]
            xy = track_point(self.gd, sd.map_name, sd.map_side, "TrackPower_RedHotSpikes")
            a = ActivatePower("TrackPower_RedHotSpikes", float(xy[0]), float(xy[1]))
        r.submit(ME, a, at_tick=int(r.tick))

    def lost(self, threat: str, board, power: str | None = None,
             trace: bool = False) -> tuple[float, float, object]:
        """(lives lost, board price, seconds from the first sent MOAB-class on the track to the last one gone;
        None: none seen). ``power`` ("boost" / "rhs") cast at the first sample with a sent MOAB-class bloon on the
        track (a threat without one: any sent bloon). His sends go out as the queue takes them, past the round's
        end too, until all are out."""
        from bloonsim.match.actions import SendBloons

        rnd, sends = THREATS[threat]
        r, price = self.build(rnd, board)
        if r is None:
            return math.inf, math.inf, None
        l0, s0 = int(r.lives(ME)), int(r.sent_leaked(ME))
        todo = [SendBloons(b, camo=c, regrow=g) for b, c, g, n in sends for _ in range(n)]
        moab = any(b.upper().startswith(MOABS) for b, *_x in sends)
        cap, first, last, t0, cast = int(r.tick) + 9000, None, None, int(r.tick), power is None
        while todo and int(r.tick) < cap:
            seq = r.submit(HIM, todo[0], at_tick=int(r.tick)).seq
            r.step(1)
            if any(s == seq and ok for s, ok, _w in r.poll_results()):
                todo.pop(0)
            if not cast and not moab and r.sent_alive(ME):
                self.cast(r, power)
                cast = True
        cap = int(r.tick) + 9000
        while not r.over and int(r.tick) < cap:
            r.step(30)
            if not cast and not moab and r.sent_alive(ME):
                self.cast(r, power)
                cast = True
            if moab:
                cnt, hp, nm = self.sent_now(r)
                if nm and first is None:
                    first = int(r.tick)
                    if not cast:
                        self.cast(r, power)
                        cast = True
                if nm:
                    last = int(r.tick)
                if trace:
                    print(f"  t+{(int(r.tick) - t0) / 60:5.1f}s alive {cnt} hp {hp:.0f} "
                          f"sent_leaked {int(r.sent_leaked(ME)) - s0}", flush=True)
            if int(r.round) > rnd and not r.sent_alive(ME) and r.inflight_sends(HIM) == 0 \
                    and r.queued_against(HIM) == 0:
                break
        if todo:
            return math.inf, price, None
        secs = None if first is None else round((last - first) / 60.0, 1)
        return float(int(r.sent_leaked(ME)) - s0 if sends else l0 - int(r.lives(ME))), price, secs

    def cross(self, bloonset: str) -> float | None:
        """Seconds from a lone send of ``bloonset`` (no tower) appearing on our track to its leak."""
        from bloonsim.match.actions import SendBloons

        r = self.base(22)
        s0, seen = int(r.sent_leaked(ME)), None
        r.submit(HIM, SendBloons(bloonset), at_tick=int(r.tick))
        for _ in range(12000):
            r.step(1)
            if seen is None and r.sent_alive(ME):
                seen = int(r.tick)
            if seen is not None and int(r.sent_leaked(ME)) > s0:
                return (int(r.tick) - seen) / 60.0
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", default="left")
    ap.add_argument("--threats", default=",".join(THREATS))
    ap.add_argument("--cross", action="store_true")
    ap.add_argument("--trace", action="store_true", help="vs 1 BFB: the empty board and 4 Apprentices 0/3")
    ap.add_argument("--boards", default=None, help="board names (prefix letters, comma-separated); default all")
    ap.add_argument("--on", default="alone,standin")
    ap.add_argument("--r13", action="store_true", help="the round-13 stand-in (S13) and its additions (BOARDS13)")
    ap.add_argument("--powers", default="", help="also each chosen board with these powers (boost,rhs)")
    a = ap.parse_args(argv)
    global STANDIN, BOARDS
    if a.r13:
        STANDIN, BOARDS = S13, dict(BOARDS13, **{"0 S13 only": []})
    w = World(a.map, a.side)
    if a.trace:
        for name, b in (("empty", []), ("4 App 0/3", BOARDS["B 4 App 0/3"])):
            print(name, flush=True)
            print(name, "->", w.lost("bfb1", b, trace=True), flush=True)
        return 0
    if a.cross:
        print(json.dumps(dict(map=a.map, bfb_s=w.cross("BFBSpaced1"), zomg_s=w.cross("ZOMGSpaced1"))), flush=True)
    want = None if a.boards is None else set(a.boards.split(","))
    runs = [(k, b, None) for k, b in BOARDS.items()] + [(f"{k} +{pw}", b, pw) for pw in a.powers.split(",") if pw
                                                        for k, b in BOARDS.items()]
    base = {th: w.lost(th, STANDIN)[1] for th in a.threats.split(",")}
    for k, b, pw in runs:
        if want is not None and k.split()[0] not in want or (pw and want is None):
            continue
        for on in a.on.split(","):
            row = dict(board=k, on=on)
            for th in a.threats.split(","):
                l, p, s = w.lost(th, (STANDIN if on == "standin" else []) + b, power=pw)
                row[th] = l if s is None else f"{l:g} ({s}s)"
                row["price"] = round(p - (base[th] if on == "standin" else 0)) if p < math.inf else None
            print(json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
