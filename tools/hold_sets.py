"""The cheapest board of the bot's defence towers that loses no life to one threat, by simulation.

    python3 -I tools/venv_run.py <root> tools/hold_sets.py --map shallow_river [--side left] [--threats a,b,...]

Per threat: a state at the start of the threat's round (the match played from its start with no tower, both
players' lives raised, our cash 1e9), the board placed on it at once (towers at the bot's spots, ``AtomSource``'s
order, then their tiers), the threat's sends submitted by him (funded) as the queue takes them, the game run to the
round's end and his sent bloons gone. Lives lost: to his sent bloons (``Rollout.sent_leaked``) for a send threat,
all lives for a natural round. Greedy from the empty board: the purchase (a new Apprentice / Chipper at the type's
next free spot, the next tier on either path of the type's least-upgraded tower) with the most lives saved per
dollar (none saves: the fewest lives, then the cheapest), until none lost; then each tower's last tier (or the
tower) removed once, kept removed while none is lost. No powers. One line per result.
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
}
#: the stand-in of the bot's round-20 board: 6 Apprentices and 3 Chippers at 2/1
STANDIN = [("MonkeyApprentice", i, (0, 0, 1)) for i in range(6)] + [("Bloonchipper", i, (0, 0, 1)) for i in range(3)]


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

    def lost(self, threat: str, board) -> tuple[float, float]:
        """(lives lost, board price)."""
        from bloonsim.match.actions import SendBloons

        rnd, sends = THREATS[threat]
        r, price = self.build(rnd, board)
        if r is None:
            return math.inf, math.inf
        l0, s0 = int(r.lives(ME)), int(r.sent_leaked(ME))
        todo = [SendBloons(b, camo=c, regrow=g) for b, c, g, n in sends for _ in range(n)]
        while todo and int(r.round) == rnd:
            seq = r.submit(HIM, todo[0], at_tick=int(r.tick)).seq
            r.step(1)
            if any(s == seq and ok for s, ok, _w in r.poll_results()):
                todo.pop(0)
        cap = int(r.tick) + 9000
        while not r.over and int(r.tick) < cap:
            r.step(30)
            if int(r.round) > rnd and not r.sent_alive(ME) and r.inflight_sends(HIM) == 0 \
                    and r.queued_against(HIM) == 0:
                break
        if todo:
            return math.inf, price
        return float(int(r.sent_leaked(ME)) - s0 if sends else l0 - int(r.lives(ME))), price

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


def candidates(w: World, board):
    used = {(t, i) for t, i, _s in board}
    out = []
    for typ in DEF:
        nxt = next((i for i in range(len(w.spots[typ])) if (typ, i) not in used), None)
        if nxt is not None:
            out.append(board + [(typ, nxt, ())])
        mine = [j for j, (t, _i, _s) in enumerate(board) if t == typ]
        for path in (0, 1):
            ok = [j for j in mine if _tier_ok(board[j][2] + (path,))]
            if ok:
                j = min(ok, key=lambda j: (board[j][2].count(path), len(board[j][2])))
                b = list(board)
                b[j] = (b[j][0], b[j][1], b[j][2] + (path,))
                out.append(b)
    return out


def _tier_ok(seq) -> bool:
    a, b = seq.count(0), seq.count(1)
    return max(a, b) <= 4 and min(a, b) <= 2


def words(board) -> str:
    n = {}
    for t, _i, s in board:
        k = f"{'App' if t == 'MonkeyApprentice' else 'Chip'} {s.count(0)}/{s.count(1)}"
        n[k] = n.get(k, 0) + 1
    return ", ".join(f"{v}x {k}" for k, v in sorted(n.items())) or "nothing"


def greedy(w: World, threat: str, steps: int = 18):
    board = []
    lost, price = w.lost(threat, board)
    while lost > 0 and steps > 0:
        steps -= 1
        res = [(c, *w.lost(threat, c)) for c in candidates(w, board)]
        res = [x for x in res if x[1] < math.inf]
        if not res:
            break
        good = [x for x in res if x[1] < lost]
        c, l, p = (max(good, key=lambda x: ((lost - x[1]) / max(1.0, x[2] - price), -x[2])) if good
                   else min(res, key=lambda x: (x[1], x[2])))
        board, lost, price = c, l, p
    if lost == 0:
        for j in range(len(board) - 1, -1, -1):
            if j >= len(board):
                continue
            t, i, s = board[j]
            b = list(board)
            if s:
                b[j] = (t, i, s[:-1])
            else:
                del b[j]
            l, p = w.lost(threat, b)
            if l == 0:
                board, price = b, p
    return board, lost, price


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", required=True)
    ap.add_argument("--side", default="left")
    ap.add_argument("--threats", default=",".join(THREATS))
    ap.add_argument("--cross", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--standin", action="store_true", help="the stand-in board's lives only, no search")
    a = ap.parse_args(argv)
    w = World(a.map, a.side)
    if a.debug:
        print({t: len(v) for t, v in w.spots.items()}, w.spots, flush=True)
        r = w.base(22)
        print("round", r.round, "tick", r.tick, "lives", r.lives(ME), flush=True)
        from bloonsim.match.actions import SendBloons
        r.submit(HIM, SendBloons("BFBSpaced1"), at_tick=int(r.tick))
        for k in range(40):
            r.step(30)
            print(k, r.round, r.lives(ME), r.sent_leaked(ME), r.sent_alive(ME), r.inflight_sends(HIM),
                  r.queued_against(HIM), r.poll_results()[:2], flush=True)
        return 0
    if a.cross:
        print(json.dumps(dict(map=a.map, bfb_s=w.cross("BFBSpaced1"), zomg_s=w.cross("ZOMGSpaced1"))), flush=True)
    for th in a.threats.split(","):
        sl, sp = w.lost(th, STANDIN)
        if a.standin:
            print(json.dumps(dict(map=a.map, threat=th, standin_lost=sl, standin_price=sp)), flush=True)
            continue
        board, lost, price = greedy(w, th)
        print(json.dumps(dict(map=a.map, threat=th, set=words(board), price=round(price), lost=lost,
                              standin_lost=sl, standin_price=round(sp) if sp < math.inf else None)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
