"""The network player's checks (``docs/PLAN_2026-11-26_GENERATE.md`` stages 0 and 1; code in ``tools/net_lib/``).

    tools/net.py layout [--weights W]                    the env's signature (W: loaded or refused), the observation's
                                                         index ranges and the move list
    tools/net.py layout --maps                           every plan map side: the steps where a tower has no spot or
                                                         one under the HUD (``Env.spot``, a script's ``place_action``),
                                                         by type; the Red Hot Spikes drop point (None / under the HUD)
    tools/net.py speed [--games N] [--rounds R] [--map M]  random NetPlayer against random NetPlayer (net_lib.play),
                                                         one core: games a second, rounds reached, the time split;
                                                         --check: main's env beside today's on the same states
    tools/net.py tracecheck [TRACE]                      a recorded live trace through the live importer: the
                                                         observation's cash, lives, round and tower counts against
                                                         the trace's own at 20 sampled ticks (default: the newest
                                                         session trace, smoke's)
    tools/net.py mapcheck --part K --of N [--games G]    games K, K + N, ... of G (default 40): today's bot (the
                                                         arena's ``bot`` spec) against the scripts of
                                                         league_lib/seed_league.json; each of its actions mapped onto
                                                         a move (``Env.move_of``); written to game_data/net/mapcheck_K.json
    tools/net.py mapcheck --sum                          the parts' share mapped and the unmapped kinds
    tools/net.py collect [--games G] [--dir D] [--weights W]  net_lib.data's games on --workers processes for
                                                         --minutes (resumable): today's bot, or with W the network
                                                         playing while the bot shadows it
    tools/net.py toy                                     the trainer's known-answer check
    tools/net.py train [--dirs D1,D2] [--epochs E] [--out F]  supervised training (net_lib.train), a tenth held out
    tools/net.py gate --weights W                        today's bot and the network each against the nine scripts
                                                         on 10 maps x 4 cells (resumable): deaths, kills, lives
    tools/net.py ppotoy                                  the PPO trainer's known-answer check (net_lib.ppo.toy)
    tools/net.py selfplay --run NAME [--weights W] [--minutes M]  stage 4 (net_lib.ppo.run): the run NAME
                                                         (game_data/net/runs/NAME) from its state, a new one from the
                                                         start weights W; a state of another signature is refused;
                                                         checks on 5 of the gate maps; --bot: only the 40 games
                                                         against today's bot (the 10 gate maps x 4 cells)
    tools/net.py botdeaths --run NAME [--games N]        the run's newest snapshot against today's bot on N (4) gate
                                                         maps, 2 processes: per round start both sides' lives, cash,
                                                         income, the network's towers; the bot's sends and powers, the
                                                         network's moves and its available moves in the last 3 rounds;
                                                         the leak events on the network's side
    tools/net.py botlive --run NAME | --weights W [--games N] [--workers K]  the run's newest snapshot (or W) as
                                                         decision_core.net_player's NetLivePlayer (stage 5 kill and
                                                         defence checks on) against today's bot on N (8) gate maps,
                                                         K (4) processes; a line as each game ends
    tools/net.py rounds --name N --from W --stores S1,S2 --rounds K [--games 400] [--start 1200] [--epochs 60]
                                                         correction rounds back to back, resumable (:func:`rounds`)
    tools/net.py freeze [--allow-open "N,M"]          the freeze (net_lib.freeze): refused with uncommitted changes
                                                         in the files training depends on, or precheck rows open that
                                                         --allow-open does not name exactly
collect, train, gate and selfplay refuse to start unless the freeze holds; --no-freeze: a check run (at most 20
games, 2 minutes), its output signed unusable for training.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

OUT = ROOT / "game_data" / "net"
MAPS = ("snowy_castle", "battle_sands")


def layout(weights: str | None) -> None:
    from bloonsim.league.game import BOT_POWERS

    from ladder_lib.search import arena

    from net_lib.env import Env
    from net_lib.mlp import MLP

    env = Env(arena()[0])
    print(f"signature: {env.sig}")
    if weights:
        try:
            MLP.load(weights, env.sig)
            print(f"weights {weights}: loaded")
        except ValueError as e:
            print(f"weights refused: {e}")
    print(f"observation: {env.n_obs} numbers")
    for a, b, name in env.layout:
        print(f"  [{a}:{b}) {name}")
    print(f"moves: {len(env.moves)}")
    print("  " + ", ".join("_".join(str(v) for v in m) for m in env.moves))
    from power_use import support

    for p in BOT_POWERS:
        pd = env.gd.powers.get(p)
        py, cpp = support(p)
        print(f"power {p}: category {getattr(pd, 'category', None)}, placement {getattr(pd, 'placement_mode', None)}, "
              f"python {py}, cpp {cpp}")


#: ``layout --maps``: the placements made on each side, one of each type per step
MAP_STEPS = 4
RHS = "TrackPower_RedHotSpikes"
BANANA_DECISIONS = 300


def maps_table() -> None:
    """For every plan map and side, on a board with cash to spare: :data:`MAP_STEPS` times, for each ``BOT_TOWERS``
    type ``Env.spot`` (placed) and a script's ``place_action`` without a spot (not placed); the steps where either
    is None or under the HUD (``placement.under_hud``), by type; and the Red Hot Spikes drop point
    (``opponent.instant.track_point``): sides without one, sides where it is under the HUD. On the first map, then
    :data:`BANANA_DECISIONS` decisions of ``env.banana`` on each side: pickups, clicks, pickups lost."""
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.league.script import place_action
    from bloonsim.maps_ai.placement import under_hud
    from bloonsim.match.config import MatchConfig, visibility_preset
    from bloonsim.match.match import new_state
    from bloonsim.opponent.instant import track_point

    from ladder_lib.search import arena
    from league_lib.arena import _loadout

    import random

    from bloonsim.engine.collectables import collectables_of

    from net_lib.data import plan_maps
    from net_lib.env import DECIDE_TICKS, Env, banana

    gd, mode, ruleset = arena()
    env, lo = Env(gd), _loadout({"kind": "bot"}, gd)
    bananas_left, seen, clicks, lost, rng = BANANA_DECISIONS, set(), 0, (set(), set()), random.Random(0)
    cnt = {k: {t: 0 for t in BOT_TOWERS} for k in ("spot None", "spot HUD", "script None", "script HUD")}
    rhs, sides, placed, where = {"None": 0, "HUD": 0}, 0, 0, []
    for m in plan_maps(gd):
        cfg = MatchConfig(map_name=m, loadouts=(lo, lo), seed=0, map_sides=("left", "right"), mode=mode,
                          ruleset=ruleset, visibility=visibility_preset("memory"), core="cpp_full",
                          round_complete_transit_ticks=G.rc_transit())
        ms = new_state(cfg, gd)
        for p in (0, 1):
            ms.players[p].cash = 1e7
        r = Rollout(ms, gd, copy=False, require_native=False)
        env.reset()
        for _k in range(MAP_STEPS):
            st = r.state
            for me in (0, 1):
                sd = str(st.sides[me].map_side)
                for t in BOT_TOWERS:
                    for k, a in (("spot", env.spot(st, me, t)), ("script", place_action(st, gd, me, t, None))):
                        if a is None or under_hud(sd, float(a.x), float(a.y)):
                            cnt[f"{k} {'None' if a is None else 'HUD'}"][t] += 1
                            where.append(f"{m}:{sd} step {_k} {k} {t} "
                                         f"{'None' if a is None else (round(a.x), round(a.y))}")
                        if k == "spot" and a is not None:
                            r.submit(me, a, at_tick=int(r.tick) + 1)
            r.step(2)
        while bananas_left > 0:  # the first map: the banana clicks of BANANA_DECISIONS decisions on each side
            bananas_left -= 1
            for me in (0, 1):
                seen |= {(me, int(c.id)) for c in collectables_of(r.state.sides[me], me)}
                for a in banana(r.state, me, lost[me], rng):
                    clicks += 1
                    r.submit(me, a, at_tick=int(r.tick) + 1)
            r.step(DECIDE_TICKS)
        st = r.state
        for me in (0, 1):
            sides += 1
            placed += len(st.sides[me].towers)
            sd = str(st.sides[me].map_side)
            xy = track_point(gd, m, sd, RHS)
            if xy is None or under_hud(sd, float(xy[0]), float(xy[1])):
                rhs["None" if xy is None else "HUD"] += 1
                where.append(f"{m}:{sd} {RHS} {xy}")
    print(f"{sides} plan map sides, {MAP_STEPS} steps of {len(BOT_TOWERS)} placements each; towers standing at the "
          f"end {placed} of {sides * MAP_STEPS * len(BOT_TOWERS)}")
    for k, v in cnt.items():
        print(f"  {k}: " + ", ".join(f"{t} {n}" for t, n in v.items()))
    print(f"  {RHS} drop point: None on {rhs['None']} sides, under the HUD on {rhs['HUD']}")
    print(f"  bananas ({plan_maps(gd)[0]}, {BANANA_DECISIONS} decisions a side): pickups {len(seen)}, clicks {clicks}, "
          f"lost {len(lost[0]) + len(lost[1])}")
    for w in where[:40]:
        print(f"    {w}")


def _pair_env(ref: str) -> dict[str, int]:
    """``speed --check``: ``net_lib.env.Env`` becomes a pair of today's env and git ``ref``'s
    (``tools/net_lib/env.py`` there), both fed every call on the same states; today's answers are played. Returns
    the counts it fills: calls, and the obs (bytes), masks and actions that differ."""
    import types

    from bloonsim.league import version as V

    import net_lib.env as E

    rc, src = V._git(ROOT, "show", f"{ref}:tools/net_lib/env.py")
    if rc != 0:
        raise SystemExit(f"git show {ref}:tools/net_lib/env.py failed: {src}")
    old = types.ModuleType("net_lib.env_ref")
    exec(compile(src, f"{ref}:tools/net_lib/env.py", "exec"), old.__dict__)  # noqa: S102 - the repo's own file
    new, n = E.Env, {"calls": 0, "obs": 0, "mask": 0, "act": 0}

    class Pair:
        def __init__(self, gd: object) -> None:
            self.a, self.b = new(gd), old.Env(gd)

        def __getattr__(self, k: str) -> object:
            return getattr(self.a, k)

        def __setattr__(self, k: str, v: object) -> None:  # Env.bloons: today's env only
            object.__setattr__(self if k in ("a", "b") else self.a, k, v)

        def reset(self) -> None:
            self.a.reset()
            self.b.reset()

        def note(self, *args: object) -> None:
            self.a.note(*args)
            self.b.note(*args)

        def _two(self, k: str, *args: object) -> object:
            x, y = getattr(self.a, k)(*args), getattr(self.b, k)(*args)
            n["calls"] += 1
            n[k] += (x.tobytes() != y.tobytes()) if k != "act" else (x != y)
            return x

        def obs(self, *args: object) -> object:
            return self._two("obs", *args)

        def mask(self, *args: object) -> object:
            return self._two("mask", *args)

        def act(self, *args: object) -> object:
            return self._two("act", *args)

    E.Env = Pair
    return n


def speed(games: int, rounds: int, map_name: str, check: bool = False) -> None:
    import numpy as np

    from ladder_lib.search import arena

    from net_lib.play import play

    diffs = _pair_env("main") if check else None
    ar = arena()
    spec = {"kind": "net", "name": "random", "weights": None}
    tot: dict[str, float] = {}
    wall, rnds, dec, ticks = 0.0, [], 0, 0
    first, gaps, clicks, lost, places = [], [], 0, 0, {}
    for g in range(games):
        out = play(spec, spec, map_name, g, rounds, ar, full=check)
        for s in out["stats"]:
            od = s["orders"]
            first += [land - t for k, (t, land) in enumerate(od) if k == 0 or od[k - 1][0] != t]
            gaps += [b[1] - a[1] for a, b in zip(od, od[1:])]
            clicks, lost = clicks + s["clicks"], lost + s["lost"]
            for k, v in s["chosen"].items():
                if k.startswith("place"):
                    places[k] = places.get(k, 0) + v
        wall += out["seconds"]
        rnds.append(out["round"])
        ticks += out["tick"]
        dec += out["decisions"]
        for k, v in out["time"].items():
            tot[k] = tot.get(k, 0.0) + v
        print(f"game {g}: round {out['round']} tick {out['tick']} lives {out['lives']} winner {out['winner']} "
              f"{out['seconds']:.2f} s python ticks {out['python_ticks']}", flush=True)
    rest = wall - sum(tot.values())
    print(f"{games} games in {wall:.1f} s: {games / wall:.2f} games/s on one core; rounds reached {rnds} "
          f"(mean {sum(rnds) / len(rnds):.1f}); {ticks / wall:.0f} ticks/s; {dec} decisions "
          f"({1e3 * wall / max(1, dec):.2f} ms each, both players)")
    print("time: " + ", ".join(f"{k} {v:.1f} s ({100 * v / wall:.0f}%)" for k, v in tot.items())
          + f", other {rest:.1f} s ({100 * rest / wall:.0f}%)")
    q = lambda v: [int(x) for x in np.percentile(v, (10, 50, 90, 99, 100))] if v else []  # noqa: E731
    print(f"orders: decision to first order (ticks) p10/50/90/99/max {q(first)} of {len(first)}; between orders "
          f"{q(gaps)} of {len(gaps)}; placements {places}, banana clicks {clicks}, pickups lost {lost}")
    if diffs is not None:
        print(f"check against main's env on the same states: {diffs}")


def tracecheck(path: str | None) -> None:
    from bloonsim.live.feed import local_slot
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.trace import dataset as DS

    import numpy as np

    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.league.game import BOT_POWERS

    from net_lib.env import DECIDE_TICKS, HIS_CASH_LAG, ROUND_CAP, Env

    if path is None:
        from smoke import _newest_session_trace

        path = str(_newest_session_trace()[1])
    tc = DS.open_context(path)
    ctx = LiveContext.from_trace_context(tc)
    imp = Importer(ctx)
    me = local_slot(ctx)
    he = 1 - me
    env = Env(ctx.gd)
    rows, cash_at, nxt = [], {}, 0
    for s in snapshots_of(tc.trace.frames()):
        st = imp.update(s)
        fr = s.frames
        if he in fr and fr[he].player:
            cash_at[int(s.tick)] = float(fr[he].player["cash"])
        if int(s.tick) < nxt or me not in fr or he not in fr or not fr[me].player or not fr[he].player:
            continue
        nxt = int(s.tick) + DECIDE_TICKS
        x = env.obs(st, me)
        rec = {"tick": int(s.tick)}
        for p, o, who in ((me, 2, "our"), (he, 5, "his")):
            pl = fr[p].player
            rec[f"{who} lives"] = (int(pl["lives"]), round(float(x[o + 2]) * 150))
            rec[f"{who} income"] = (float(pl["income"]), math.expm1(float(x[o + 1]) * 10))
            v = np.zeros((len(env.types), 4))
            for t in fr[p].towers:
                j = env.tidx.get(ctx.names.tower(int(t["type"])))
                if j is not None and not t["removed"]:
                    v[j] += (1, int(t["ul0"]), int(t["ul1"]), float(t["spent"]))
            b = 8 + (0 if p == me else 4 * len(env.types))
            ob = x[b:b + 4 * len(env.types)].reshape(-1, 4).astype(np.float64)
            for j, tn in enumerate(env.types):
                if not v[j, 0] and not ob[j, 0]:
                    continue
                rec[f"{who} {tn} count"] = (int(v[j, 0]), round(10 * ob[j, 0]))
                if p == me:
                    rec[f"{who} {tn} tiers"] = ((int(v[j, 1]), int(v[j, 2])), (round(20 * ob[j, 1]), round(20 * ob[j, 2])))
                    rec[f"{who} {tn} cost"] = (float(v[j, 3]), math.expm1(ob[j, 3] * 12))
        rec["our cash"] = (float(fr[me].player["cash"]), math.expm1(float(x[2]) * 10))
        late = max((t for t in cash_at if t <= int(s.tick) - HIS_CASH_LAG), default=min(cash_at))
        rec["his cash late"] = (cash_at[late], math.expm1(float(x[5]) * 10))
        rec["round"] = (int((fr[me].round or {}).get("round", -1)), round(float(x[0]) * ROUND_CAP))
        rec["queue room"] = (SEND_QUEUE_SIZE - sum(int(w["queue"]) == 0 for w in fr[he].waves),
                             round(float(x[env.i_room]) * SEND_QUEUE_SIZE))
        ready = []
        for pw in BOT_POWERS:  # the trace's own: in his loadout, uses left, no global lock, the cooldown run
            pd, r = ctx.gd.powers.get(pw), next((r for r in fr[me].powers if ctx.names.power(int(r["key"])) == pw), None)
            ready.append(bool(pd is not None and r is not None and int(r["uses"]) < int(pd.count)
                              and not float(fr[me].player.get("global_cd") or 0.0) > 0.0
                              and float(r["elapsed"]) >= max(float(pd.max_cooldown), float(getattr(pd, "min_cooldown", 0.0)))))
        rec["powers ready"] = (ready, [bool(v) for v in x[env.i_room + 1:env.i_room + 1 + len(BOT_POWERS)]])
        rows.append(rec)
    pick = [rows[round(i * (len(rows) - 1) / 19)] for i in range(20)] if len(rows) >= 20 else rows
    bad = 0
    print(f"{Path(path).name}: slot {me}, {len(rows)} observations, 20 sampled; (trace, obs) where they differ")
    money = ("cash", "late", "income", "cost")
    for rec in pick:
        miss = {k: v for k, v in rec.items() if k != "tick" and (abs(v[0] - v[1]) > max(1.0, 1e-3 * abs(v[0]))
                                                                  if k.endswith(money) else v[0] != v[1])}
        bad += bool(miss)
        print(f"  t{rec['tick']} ({len(rec) - 1} numbers): " + (
            "ok " + str({k: v[0] for k, v in rec.items() if k in ("round", "our cash", "our income", "queue room",
                                                                  "powers ready")})
            if not miss else "MISMATCH " + str({k: (v[0], round(v[1], 1) if isinstance(v[1], float) else v[1])
                                                for k, v in miss.items()})))
    print(f"{len(pick) - bad} of {len(pick)} sampled ticks match")


def mapcheck(part: int, of: int, games: int) -> None:
    from league_lib import arena as A

    from net_lib.env import Env

    from ladder_lib.search import arena

    env = Env(arena()[0])
    counts: dict[str, int] = {}
    seat = A._Seat.act

    def act(self, obs):  # noqa: ANN001 - the bot's actions, mapped on the state it decided on
        out = seat(self, obs)
        if self.who == "a" and out:
            st = self.player.view.state
            for x in out:
                k = env.move_of(st, self.i, x)
                k = env.name(k) if isinstance(k, int) else k
                if k is not None:
                    counts[k] = counts.get(k, 0) + 1
        return out

    A._Seat.act = act
    from net_lib.data import scripts

    sc = scripts()
    res = []
    for g in range(part, games, of):
        b, m, seed = sc[g % len(sc)], MAPS[g % len(MAPS)], g // len(sc)
        out = A.play(dict(A.BOT), b, m, seed, int(b.get("max_round") or 30))
        res.append({"game": g, "opp": b["name"], "map": m, "seed": seed, "winner": out["winner"], "why": out["why"],
                    "round": out.get("round"), "errors": out["errors"][:2]})
        print(json.dumps(res[-1]), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"mapcheck_{part}.json").write_text(json.dumps({"games": res, "counts": counts}, indent=1))


def shadowcheck(g: int, weights: str | None, every: bool = False) -> None:
    """The shadow (``data.Shadow``) checked. With ``weights``: correction game ``g`` (``data.record``), per point the
    shadow's thinks, forks run and actions. Without: game ``g`` of today's bot with a shadow bound to the same view,
    called at each decision point before the bot, its pending actions the bot's: the shadow's first label at the
    point against the bot's first label in the point's window (a wait when none)."""
    from bloonsim.decision_core import react as R
    from league_lib import arena as A

    from ladder_lib.search import arena

    from net_lib import data as D
    from net_lib.env import DECIDE_TICKS, Env

    kinds = lambda out: [type(x).__name__ for x in out if type(x).__name__ != "CollectAt"]  # noqa: E731
    if weights:
        orig = D.Shadow.act

        def sact(self, obs, net, st, me):  # noqa: ANN001
            f0, n0 = R.FORKS[0], self.bot.n_thinks
            out = orig(self, obs, net, st, me)
            print(f"t{int(obs.tick)} thinks {self.bot.n_thinks} (+{self.bot.n_thinks - n0}) forks +{R.FORKS[0] - f0} "
                  f"pending {len(self.bot._pending)} acts {kinds(out)}", flush=True)
            return out

        D.Shadow.act = sact
        meta = D.record(g, OUT / "shadowcheck", weights)
        print({k: meta[k] for k in ("opp", "map", "round", "points", "picks", "wait", "masked", "seconds")})
        return
    gd = arena()[0]
    env = Env(gd)
    b, m, seed = D.schedule(g, D.plan_maps(gd), D.scripts(), D.scripts("real_league.json"))
    sh = D.Shadow(gd, seed)
    pts: list[dict] = []
    seat_act, seat_bind = A._Seat.act, A._Seat.bind_match

    def bind(self, view, index):  # noqa: ANN001
        if self.who == "a":
            sh.bind(view, index, None)
        return seat_bind(self, view, index)

    def act(self, obs):  # noqa: ANN001
        if self.who != "a":
            return seat_act(self, obs)
        st, me, t = self.player.view.state, self.i, int(obs.tick)
        point = not pts or t >= pts[-1]["next"]
        if point or every:
            sh.bot._pending = [(a, t0, None, sh.bot._mark(st, me, a)) for a, t0, _s, _m in self.player._pending]
            f0 = R.FORKS[0]
            so = list(sh.bot.act(obs) or ())
            lab = [k for k in (env.move_of(st, me, x) for x in so) if isinstance(k, int)]
        if point:
            pts.append({"t": t, "next": t - t % DECIDE_TICKS + DECIDE_TICKS, "shadow": lab[:1] or [0],
                        "forks": R.FORKS[0] - f0, "bot": []})
        out = seat_act(self, obs)
        lab = [k for k in (env.move_of(st, me, x) for x in out or ()) if isinstance(k, int)]
        pts[-1]["bot"] += lab
        if t == pts[-1]["t"]:
            pts[-1]["at"] = lab[:1] or [0]
        return out

    A._Seat.act, A._Seat.bind_match = act, bind
    try:
        res = A.play(dict(A.BOT), b, m, seed, int(b.get("max_round") or 30))
    finally:
        A._Seat.act, A._Seat.bind_match = seat_act, seat_bind
    for p in pts:
        p["bot"] = p["bot"][:1] or [0]
    acted = [p for p in pts if p["bot"] != [0] or p["shadow"] != [0]]
    same = lambda ps: sum(p["bot"] == p["shadow"] for p in ps)  # noqa: E731
    print(f"game {g}: {b['name']} on {m} seed {seed}, round {res.get('round')}, winner {res.get('winner')}; "
          f"{len(pts)} points, shadow thinks {sh.bot.n_thinks}, forks {sum(p['forks'] for p in pts)}")
    print(f"first label equal (the bot's in the point's window): {same(pts)} of {len(pts)} points; of the "
          f"{len(acted)} where either acts {same(acted)}; of the first 30 of those {same(acted[:30])} of {len(acted[:30])}")
    at = [p for p in pts if p["at"] != [0] or p["shadow"] != [0]]
    eq = sum(p["at"] == p["shadow"] for p in at)
    print(f"the bot's label at the point's own call: equal on {eq} of the {len(at)} points where either acts; "
          f"of the first 30 {sum(p['at'] == p['shadow'] for p in at[:30])} of {len(at[:30])}")
    for p in acted[:30]:
        print(f"  t{p['t']}: bot {env.name(p['bot'][0])} (at the point {env.name(p['at'][0])}) "
              f"shadow {env.name(p['shadow'][0])} forks {p['forks']}")


def _collect_worker(inbox, done) -> None:  # noqa: ANN001
    """A collect process: ``data.run_one`` for each game put in ``inbox`` (None: stop), (pid, game) to ``done``."""
    import os

    from net_lib.data import run_one

    while (job := inbox.get()) is not None:
        run_one(job)
        done.put((os.getpid(), job[0]))


def _sched(g: int, weights: str | None) -> tuple:
    """``data.schedule`` of game ``g`` as ``data.record`` makes it."""
    from ladder_lib.search import arena

    from net_lib.data import plan_maps, schedule, scripts

    return schedule(g, plan_maps(arena()[0]), scripts(), scripts("real_league.json"), weights is not None)


def collect(games: range, workers: int, minutes: float, out: Path, weights: str | None, passive: bool,
            cut_s: float = 600.0, game_s: float | None = 300.0) -> None:
    """``net_lib.data.run_one`` for the games not stored yet (``passive``: only the passive ones) on ``workers``
    processes, one shared queue, the longest kinds first (``data.MIX``); no game started after ``minutes`` or with
    less than 1.1 times its kind's seconds left of ``minutes`` + 170 s (11 minutes: the 830 s of a 14-minute ``bg.py``
    run); past ``game_s`` seconds a game stops at its next decision and is stored with its rows (``data.record``); a
    game still running ``cut_s`` seconds after it started is cut (its process terminated, nothing stored, not played
    again in this run); the planned games by kind and
    their estimate (``data.SECONDS``); then the store's totals."""
    import multiprocessing as mp

    from ladder_lib.search import arena

    from net_lib.data import MIX, NET_MIX, SECONDS, kind_of, load
    from net_lib.env import Env

    t0 = time.time()
    net = weights is not None
    MIX = NET_MIX if net else MIX  # noqa: N806 - the schedule's kinds of this collect
    rank = {k: i for i, (k, _n) in enumerate(MIX)}
    todo = sorted((g for g in games if not (out / f"g{g:05d}.npz").exists()
                   and (kind_of(g, net)[0] == "passive" or not passive)), key=lambda g: (rank[kind_of(g, net)[0]], g))
    n = _count(kind_of(g, net)[0] for g in todo)
    est = sum(SECONDS[k] * v for k, v in n.items())
    print(f"to play: {len(todo)} games: " + ", ".join(f"{k} {n.get(k, 0)}" for k, _s in MIX)
          + f"; estimate {est / 3600:.1f} process-hours, {est / 3600 / workers:.1f} h on {workers} processes", flush=True)
    shown, k, ctx = time.time(), 0, mp.get_context("spawn")
    done_q, left = ctx.Queue(), list(todo)
    busy: dict = {}  # process -> (its inbox, game, start) of each worker; game None: idle

    def worker():  # noqa: ANN202
        inbox = ctx.Queue()
        p = ctx.Process(target=_collect_worker, args=(inbox, done_q), daemon=True)
        p.start()
        busy[p] = (inbox, None, 0.0)

    for _ in range(min(workers, len(left))):
        worker()
    while busy:
        for p, (inbox, g, _t) in list(busy.items()):
            if g is None:
                if left:
                    nxt = left.pop(0)
                    inbox.put((nxt, str(out), weights, t0 + 60 * minutes, t0 + 60 * minutes + 170, game_s))
                    busy[p] = (inbox, nxt, time.time())
                else:
                    inbox.put(None)
                    p.join(5)
                    del busy[p]
        try:
            pid, g = done_q.get(timeout=1.0)
            p = next(q for q in busy if q.pid == pid)
            busy[p] = (busy[p][0], None, 0.0)
            k += 1
        except Exception:  # noqa: BLE001 - nothing finished this second
            pass
        for p, (inbox, g, t) in list(busy.items()):
            if g is not None and (time.time() - t > cut_s or not p.is_alive()):
                p.terminate()
                p.join(5)
                del busy[p]
                b, m, seed = _sched(g, weights)
                print(f"cut: g {g} {b['name']} {m} seed {seed} after {time.time() - t:.0f} s"
                      + ("" if p.exitcode is None or p.exitcode < 0 else f" (worker exit {p.exitcode})"), flush=True)
                k += 1
                worker()
        if time.time() - shown >= 150:
            shown = time.time()
            print(f"collect: {k} of {len(todo)} done ({sum(1 for _ in out.glob('g*[0-9].npz'))} stored), "
                  f"{(shown - t0) / 60:.1f} min", flush=True)
    from net_lib.env import ROUND_CAP

    x, _m, y, _g, metas = load([out], Env(arena()[0]).sig)
    by: dict[str, int] = {}
    for m in metas:
        for k, v in m.get("masked_by", {}).items():
            by[k] = by.get(k, 0) + v
    late = float((x[:, 0] * ROUND_CAP >= 15 - 1e-3).mean()) if len(y) else 0.0
    print(f"{out}: {len(metas)} games stored, {len(y)} rows ({100 * late:.1f}% in rounds 15+); unmapped actions "
          f"{sum(sum(m['unmapped'].values()) for m in metas)}, label masked {sum(m['masked'] for m in metas)} of "
          f"{sum(m['picks'] for m in metas)} picks, points {sum(m['points'] for m in metas)}, "
          f"wait {sum(m['wait'] for m in metas)}; opponents " + ", ".join(
              f"{k} {v}" for k, v in sorted(_count(m["opp"] for m in metas).items())))
    for k, v in sorted(by.items(), key=lambda kv: -kv[1]):
        print(f"  masked {v:5d} {k}")


def _count(xs) -> dict:  # noqa: ANN001
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def train(dirs: list[str], epochs: int, out: str, wait: float) -> dict:
    """The supervised network on the stores ``dirs`` (under game_data/net/), every tenth game held out, "wait"
    rows weighted ``wait`` times (``train.weights_of``); saved to game_data/net/``out``. Held-out accuracy on the
    bot's own games and on the correction games (the network playing, the bot's labels)."""
    import numpy as np

    from ladder_lib.search import arena

    from net_lib.data import held_out, load
    from net_lib.env import ROUND_CAP, Env
    from net_lib.train import fit, missed, report, weights_of

    env = Env(arena()[0])
    x, m, y, gi, metas = load([OUT / d for d in dirs], env.sig)
    test = np.array([held_out(int(meta["g"])) for meta in metas], dtype=bool)[gi]  # by schedule number (stable)
    shadow = np.array([metas[g].get("weights") is not None for g in gi], dtype=bool)
    passive = np.array([meta["opp"] == "passive30" for meta in metas], dtype=bool)[gi]
    print(f"{len(metas)} games, {len(y)} rows ({int(test.sum())} held out), wait weight {wait}")
    if epochs and test.all():
        raise SystemExit("train: no rows to train on: every game is held out (data.held_out)")
    yi = y.astype(np.int64)
    if epochs == 0:  # only the numbers of the network in ``out``
        from net_lib.mlp import MLP

        net = MLP.load(OUT / out, env.sig)
    else:
        net = fit(x[~test], m[~test], yi[~test], epochs=epochs, rw=weights_of(yi[~test], len(env.moves), wait),
                  log=lambda s: None)
    names = [env.name(j) for j in range(len(env.moves))]
    report(net, x[~test], m[~test], yi[~test], names, "train")
    late = x[:, 0] * ROUND_CAP >= 15 - 1e-3
    for sel, what in ((test, "held out, all"), (test & late, "held out, rounds 15+"),
                      (test & ~shadow, "held out, the bot's games"), (test & shadow, "held out, correction games"),
                      (test & passive & (x[:, 0] <= 4 / ROUND_CAP + 1e-6), "held out, passive games, rounds 0-4")):
        report(net, x[sel], m[sel], yi[sel], names, what)
        if sel.any():
            missed(net, x[sel], m[sel], yi[sel], names)
    if epochs:
        net.save(OUT / out, env.sig)
    print(f"weights: {OUT / out}")
    from net_lib.train import predict

    act = test & (y != 0)
    pr = predict(net, x[act], m[act]) if act.any() else yi[act]
    return {"rows": len(y), "acc_act": float((pr == yi[act]).mean()) if act.any() else 0.0,
            "masked": sum(mt["masked"] for mt in metas) / max(1, sum(mt["picks"] for mt in metas))}


def rounds(name: str, frm: str, stores: list[str], n: int, games: int, workers: int, minutes: float, start: int,
           epochs: int, cut_s: float = 600.0, game_s: float = 300.0, bot_every: int = 0) -> None:
    """Correction rounds back to back: round r collects ``games`` games (numbers ``start + (r-1) x games`` on) with
    the current weights into store ``<name>_<r>`` (:func:`collect`, the bot shadowing), trains ``epochs`` epochs from
    scratch on ``stores`` and every round's store so far into ``<name>_<r>.npz`` (:func:`train`), then prints one line
    with the self-play checks' games against the round's start weights (``ppo.checks``), then, every ``bot_every``-th
    round (0: never), a line of the bot check (``ppo.botcheck``). A round whose weights exist is skipped; a store partly collected is continued; no
    game starts after ``minutes``."""
    import multiprocessing as mp

    from net_lib.ppo import botcheck, checks, pools

    end, w, stores = time.time() + 60 * minutes, str(OUT / frm), list(stores)
    gm = gate_maps(False)
    for r in range(1, n + 1):
        store, out, lo = f"{name}_{r}", f"{name}_{r}.npz", start + (r - 1) * games
        stores.append(store)
        if (OUT / out).exists():
            print(f"round {r}: {out} exists: skipped", flush=True)
            w = str(OUT / out)
            continue
        if time.time() >= end:
            print(f"round {r}: no time left of {minutes:g} min: the same command goes on from here", flush=True)
            return
        t0 = time.time()
        collect(range(lo, lo + games), workers, (end - time.time()) / 60, OUT / store, w, False, cut_s, game_s)
        tc = time.time() - t0
        got = sum((OUT / store / f"g{g:05d}.npz").exists() for g in range(lo, lo + games))
        if got < games and time.time() >= end:
            print(f"round {r}: {got} of {games} games stored, no time left: the same command goes on from here",
                  flush=True)
            return
        t0 = time.time()
        tr = train(stores, epochs, out, 1.0)
        tt = time.time() - t0
        with mp.get_context("spawn").Pool(workers) as pool:
            line, _nums = checks(pool, str(OUT / out), w, pools(), gm[::2])
            print(f"ROUND {r}: collect {tc:.0f} s ({got} of {games} games), train {tt:.0f} s, {tr['rows']} rows, "
                  f"held-out accuracy on action rows {100 * tr['acc_act']:.1f}%, label masked {100 * tr['masked']:.2f}% "
                  f"| {line}", flush=True)
            if bot_every and r % bot_every == 0:
                print(f"ROUND {r} bot check: {botcheck(pool, str(OUT / out), gm)}", flush=True)
        w = str(OUT / out)


GATE_MAPS = 10


def gate_maps(other: bool) -> list[str]:
    """The gate's 10 maps: every (M // 10)-th plan map; ``other``: 10 spread over the rest."""
    from net_lib.data import plan_maps

    from ladder_lib.search import arena

    pm = plan_maps(arena()[0])
    first = pm[::max(1, len(pm) // GATE_MAPS)][:GATE_MAPS]
    rest = [m for m in pm if m not in first]
    return rest[::max(1, len(rest) // GATE_MAPS)][:GATE_MAPS] if other else first


#: the gate's folders: <GATE>_bot (today's bot), <GATE>_<weights name>; a new teacher gets a new prefix; each folder
#: carries the env's signature (:func:`signed`)
GATE = "gate6"
#: the gate's games: GATE_PASSIVE passive; each real league script on the first REAL_MAPS gate maps x REAL_CELLS
#: cells; each seed script on every second gate map (SEED_MAPS) x SEED_CELLS cells
GATE_PASSIVE, REAL_MAPS, REAL_CELLS, SEED_MAPS, SEED_CELLS = 4, 2, 1, 5, 2


def signed(d: Path, sig: str) -> None:
    """The folder ``d`` is for ``sig`` (``Env.sig``): a new one gets ``sig.json``; one holding games with another
    signature or none is refused (``ValueError``)."""
    from net_lib.mlp import check_sig

    f = d / "sig.json"
    if f.exists() or any(d.glob("g*.json")):
        check_sig(f.read_text(encoding="utf-8") if f.exists() else None, sig, f"folder {d}")
    else:
        d.mkdir(parents=True, exist_ok=True)
        f.write_text(sig, encoding="utf-8")


def gate_games() -> int:
    """The number of gate games: :data:`GATE_PASSIVE` against the passive opponent, the real league's (R scripts x
    :data:`REAL_MAPS` x :data:`REAL_CELLS`), then 9 scripts x :data:`SEED_MAPS` maps x :data:`SEED_CELLS` cells."""
    from net_lib.data import scripts

    return GATE_PASSIVE + len(scripts("real_league.json")) * REAL_MAPS * REAL_CELLS + SEED_MAPS * len(scripts()) * SEED_CELLS


def gate_game(g: int, weights: str | None, other: bool) -> dict:
    """Gate game ``g``: ``g < GATE_PASSIVE``: the passive opponent (``net_lib.data.PASSIVE``, the game to round 30)
    on map ``g`` of :func:`gate_maps`, cell 0 (first: the longest games); then ``j < R x REAL_MAPS x REAL_CELLS``:
    real league script ``j % R`` on map ``(j // R) % REAL_MAPS``, cell ``j // (R x REAL_MAPS)``; then ``h``: map
    ``2 (h % 5)``, script ``(h // 5) % 9``, cell ``h // 45``; the arena's result."""
    from league_lib import arena as A

    from net_lib.data import PASSIVE, scripts

    sc, real, gm = scripts(), scripts("real_league.json"), gate_maps(other)
    j = g - GATE_PASSIVE
    h = j - len(real) * REAL_MAPS * REAL_CELLS
    if j < 0:
        b, m, seed = PASSIVE, gm[g], 0
    elif h < 0:
        b, m, seed = real[j % len(real)], gm[(j // len(real)) % REAL_MAPS], j // (len(real) * REAL_MAPS)
    else:
        sm = gm[::2][:SEED_MAPS]
        b, m, seed = sc[(h // SEED_MAPS) % len(sc)], sm[h % SEED_MAPS], h // (SEED_MAPS * len(sc))
    a = dict(A.BOT) if weights is None else {"kind": "net", "name": "net", "weights": weights}
    seen: dict[str, list[int]] = {"leak": [], "send": [], "answer": []}
    seat_act = A._Seat.act

    def act(self, obs):  # noqa: ANN001 - a's lives at each call, a's placements / upgrades, b's sends (ticks)
        out = seat_act(self, obs)
        t, kinds = int(obs.tick), {type(x).__name__ for x in out or ()}
        if self.who == "a":
            lv = int(self.player.view.state.players[self.i].lives)
            if seen.get("lives", lv) > lv and not seen["leak"]:
                seen["leak"].append(t)
            seen["lives"] = lv
            if kinds & {"PlaceTower", "UpgradeTower"}:
                seen["answer"].append(t)
        elif "SendBloons" in kinds:
            seen["send"].append(t)
        return out

    A._Seat.act = act
    try:
        res = A.play(a, b, m, seed, int(b.get("max_round") or 30))
    finally:
        A._Seat.act = seat_act
    lead = None  # (first leak, his first send in the LEAD_WINDOW before it, our first placement / upgrade from then)
    if seen["leak"]:
        L = seen["leak"][0]
        s = next((t for t in seen["send"] if L - LEAD_WINDOW <= t <= L), None)
        lead = [L, s, None if s is None else next((t for t in seen["answer"] if s <= t <= L), None)]
    return {"g": g, "map": m, "opp": b["name"], "seed": seed, "lead": lead, **res}


#: :func:`gate_game`'s lead: his sends within this many ticks before our first leak are the rush
LEAD_WINDOW = 1200


def _gate_one(args: tuple) -> None:
    """Gate game ``g`` (:func:`gate_game`) for ``weights`` (None: today's bot) to game_data/net/<tag>/g.json,
    unless stored or past ``end``."""
    g, weights, tag, end, other = args
    f = OUT / tag / f"g{g:04d}.json"
    if f.exists() or time.time() > end:
        return
    res = gate_game(g, weights, other)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({k: res.get(k) for k in ("g", "map", "opp", "seed", "winner", "why", "round", "lives",
                                                     "errors", "rounds", "lead")}))


def gate(weights: str | None, workers: int, minutes: float, other: bool = False) -> None:
    """Both players' gate games (module docstring) on one shared queue (the passive games first), then the table."""
    import multiprocessing as mp

    from ladder_lib.search import arena

    from net_lib.env import Env

    from net_lib import freeze as F

    sfx = ("_other" if other else "") + ("_check" if F.tag() == F.UNUSABLE else "")  # a check run: its own folders
    runs = [(None, f"{GATE}_bot{sfx}")] + ([(weights, f"{GATE}_{Path(str(weights)).stem}{sfx}")] if weights else [])
    sig = Env(arena()[0]).sig
    for _w, tag in runs:
        signed(OUT / tag, sig)
    end = time.time() + 60 * minutes
    jobs = sorted(((g, w, tag, end, other) for w, tag in runs for g in range(gate_games())),
                  key=lambda j: j[0])  # passive, real, seed (the longest first); each game for both players
    with mp.get_context("spawn").Pool(workers) as pool:
        for _ in pool.imap_unordered(_gate_one, jobs):
            pass
    if not weights:  # the bot's games only
        return lives_table([OUT / runs[0][1]])
    rows = {}
    both = set.intersection(*({int(f.stem[1:]) for f in (OUT / tag).glob("g*.json")} for _w, tag in runs))
    for w, tag in runs:
        rs = [json.loads((OUT / tag / f"g{g:04d}.json").read_text()) for g in sorted(both)]  # the games both played
        n = len(rs)
        deaths = sum(r["why"] == "death" and r["winner"] == 1 for r in rs)
        kills = sum(r["why"] == "death" and r["winner"] == 0 for r in rs)
        errs = sum(r["why"] == "error" for r in rs)
        lives = sum(int((r["lives"] or [0])[0]) for r in rs) / max(1, n)
        rows[tag] = (n, deaths, kills, errs, lives)
        print(f"{tag}: {n} games, deaths {deaths}, kills {kills}, errors {errs}, mean lives left {lives:.1f}" +
              "".join(f"; game {r['g']}: {r['errors'][0][:300]}" for r in [r for r in rs if r["errors"]][:2]))
    lives_table([OUT / tag for _w, tag in runs])
    nb, db, _kb, _eb, lb = rows[runs[0][1]]
    nn, dn, _kn, _en, ln = rows[runs[1][1]]
    ok = nn == gate_games() and dn <= db and ln >= lb - 5
    print(f"gate: {'PASS' if ok else 'FAIL'} (the network dies {dn} times against {db}, mean lives {ln:.1f} against "
          f"{lb:.1f}; games both played {nn} of {gate_games()})")


def lives_table(dirs: list[Path]) -> None:
    """Per script, the mean lives each player of ``dirs`` (the bot's gate games, the network's) has at the end; per
    round, the mean lives lost in it (from the games' round-start lives; a player's games without them are left out)."""
    from net_lib.data import scripts

    rs = [[json.loads(f.read_text()) for f in sorted(d.glob("g*.json"))] for d in dirs]
    names = [d.name for d in dirs]
    real = {p["name"] for p in scripts("real_league.json")}
    grp = lambda r: "passive" if r["opp"] == "passive30" else "real" if r["opp"] in real else "seed"  # noqa: E731
    for nm, x in zip(names, rs):  # gate_game's lead: first leak after his sends, our first answer from his send
        ld = [r["lead"] for r in x if r.get("lead") and r["lead"][1] is not None]
        gap = sorted(L - a for L, _s, a in ld if a is not None)
        print(f"rush leaks ({nm}): {sum(bool(r.get('lead')) for r in x)} games leak, {len(ld)} after his sends; "
              f"answered before the leak {len(gap)}, ticks from the answer to the leak p25/50/75 "
              f"{[gap[int(q * (len(gap) - 1))] for q in (0.25, 0.5, 0.75)] if gap else []}")
    for gname in ("seed", "real", "passive"):
        print(f"{gname}: " + "; ".join(
            f"{nm} {len(x)} games, deaths {sum(r['why'] == 'death' and r['winner'] == 1 for r in x)}, "
            f"mean lives {sum(int(r['lives'][0]) for r in x) / max(1, len(x)):.1f}"
            for nm, x in zip(names, ([r for r in y if grp(r) == gname] for y in rs))))
    print("lives left by script: " + "; ".join(
        f"{s} " + " / ".join(f"{sum(int(r['lives'][0]) for r in x if r['opp'] == s) / max(1, sum(r['opp'] == s for r in x)):.0f}"
                             for x in rs) for s in dict.fromkeys(r["opp"] for r in rs[0])) + f" ({' / '.join(names)})")
    for name, x in zip(names, rs):
        lost: dict[int, list[int]] = {}
        for r in x:
            rd = r.get("rounds") or []
            for a, b in zip(rd, rd[1:] + [[None, None, int(r["lives"][0])]]):
                lost.setdefault(int(a[0]), []).append(int(a[2]) - int(b[2]))
        if lost:
            print(f"lives lost by round ({name}): " + ", ".join(f"r{k} {sum(v) / len(v):.1f}"
                                                                for k, v in sorted(lost.items())))


def deaths(weights: str) -> None:
    """Each gate game the network died in, replayed: script, map, cell, lives at each round start (network, script)
    and the network's moves in its last two rounds (tick, round, move, cash)."""
    from ladder_lib.search import arena

    from net_lib.env import Env

    signed(OUT / f"{GATE}_{Path(weights).stem}", Env(arena()[0]).sig)
    for f in sorted((OUT / f"{GATE}_{Path(weights).stem}").glob("g*.json")):
        r = json.loads(f.read_text())
        if not (r["why"] == "death" and r["winner"] == 1):
            continue
        res = gate_game(int(r["g"]), weights, False)
        last = int(res["round"])
        mv = [m for m in (res.get("stats") or [{}])[0].get("moves", []) if m[1] >= last - 1]
        print(f"game {r['g']}: {r['opp']} on {r['map']} cell {r['seed']}: died in round {last} (replay: {res['why']}, "
              f"winner {res['winner']}); lives at round starts {[x[2:] for x in res['rounds']]}")
        print(f"  its moves in rounds {last - 1}-{last}: {mv if mv else 'none'}")


def _botdeath_game(job: tuple) -> list[str]:
    """One game of the weights ``w`` (most probable move) against today's bot (``arena.BOT``, ``arena.play`` to round
    30, as ``ppo.botcheck``) on ``map`` cell ``seed``, watched through a ``ladder_lib.game.Driver`` subclass (nothing
    frozen edited): its lines (:func:`botdeaths`)."""
    import numpy as np

    import ladder_lib.game as LG
    from league_lib import arena as A
    from ladder_lib.search import arena

    w, map_name, seed = job
    gd = arena()[0]
    rec: dict = {"rows": [], "kill": set(), "log": None}

    def row(d: "LG.Driver", m: int | str) -> list:
        ms, ni = d.r.r.state, rec["net"]
        s = [LG.snapshot(ms, p, gd) for p in (0, 1)]
        npl = rec["np"]
        mk = npl.env.mask(npl.view.state, npl.index)
        avail = [npl.env.name(j) for j in np.flatnonzero(mk) if npl.env.moves[j][0] in ("place", "up", "power")]
        return [m, int(ms.tick), s[ni], s[1 - ni], avail, dict(ms.sides[ni].stats)]

    class D(LG.Driver):
        def __init__(self, r, slots, *a) -> None:  # noqa: ANN001
            super().__init__(r, slots, *a)
            rec["drv"], rec["log"] = self, self.pro_log
            for i, s in enumerate(slots):
                seat, inner = s.player, s.player.player
                if hasattr(inner, "env"):
                    rec["net"], rec["np"] = i, inner
                if hasattr(inner, "_kill_sent"):
                    rec["bot"] = i

                    def act(obs, orig=seat.act, inner=inner):  # noqa: ANN001, ANN202
                        out = orig(obs)
                        rec["kill"].update(id(x) for x in out or () if id(x) in inner._kill_sent)
                        return out

                    seat.act = act

        def to_round(self, target: int) -> bool:
            ok = super().to_round(target)
            if ok:
                rec["rows"].append(row(self, target))
            return ok

    from net_lib import env as E

    def mask(self, st, me):  # noqa: ANN001, ANN202 - Env.mask, its place / up moves noted at each decision's first call
        m = keep_mask(self, st, me)
        tk = int(st.tick)
        if rec["masks"] and rec["masks"][-1][0] == tk:
            return m
        cash = self._free(st, me)[0]
        rows = []
        for i, (mv, (c, a)) in enumerate(zip(self.moves, self._mbase[1])):
            if mv[0] not in ("place", "up"):
                continue
            tw = st.sides[me].towers.get(a) if mv[0] == "up" and a is not None else None
            tiers = "-" if tw is None else f"{int(tw.p1)}{int(tw.p2)}"
            rows.append(f"{self.name(i)}{'' if mv[0] == 'place' else ' on ' + tiers}: "
                        f"{'Y' if m[i] else 'n'} {'None' if c is None else f'{c:.0f}'}")
        rec["masks"].append((tk, P.clock(st)[0], round(cash), rows))
        return m

    from bloonsim.decision_core import plan as P

    rec["masks"] = []
    keep, LG.Driver = LG.Driver, D
    keep_mask, E.Env.mask = E.Env.mask, mask
    try:
        res = A.play({"kind": "net", "name": "learner", "weights": w, "sample": False}, dict(A.BOT), map_name, seed, 30)
    finally:
        LG.Driver, E.Env.mask = keep, keep_mask
    if "drv" not in rec:
        return [f"{map_name} cell {seed}: no game ({res.get('errors')})"]
    rec["rows"].append(row(rec["drv"], "end"))
    ni, bi = rec["net"], rec["bot"]
    last = int(res.get("round") or 0)
    who = {0: "network", 1: "bot"}.get(res.get("winner"), "nobody")
    out = [f"== {map_name} cell {seed}: {res.get('why')}, winner {who}, round {last}, lives (network, bot) "
           f"{res.get('lives')}, tick {res.get('tick')}" + (f", errors {res['errors'][:1]}" if res.get("errors") else "")]
    tw = lambda s: " ".join(f"{t[0]}{t[1]}{t[2]}" for t in s["towers"])  # noqa: E731
    for m, tick, n, b, avail, stt in rec["rows"]:
        out.append(f"  r{m} t{tick}: net lives {n['lives']} cash {n['cash']:.0f} income {n['income']:.0f} farms "
                   f"{n['farms']} | bot lives {b['lives']} cash {b['cash']:.0f} income {b['income']:.0f} | net towers "
                   f"[{tw(n)}] | net leaks {stt.get('leaks', 0)} rbe {stt.get('leaked_rbe', 0)} sent rbe "
                   f"{stt.get('leaked_sent_rbe', 0)}")
        if m == "end" or int(m) >= last - 2:
            out.append(f"    net moves available (place/up/power): {avail}")
    lo = last - 2
    out.append(f"  bot sends / powers in rounds {lo}-{last} (apply tick, round, what, kill stream):")
    for at, rnd, slot, _seq, x in rec["log"] or ():
        k = type(x).__name__
        if slot != bi or rnd < lo or k not in ("SendBloons", "ActivatePower"):
            continue
        what = (f"{x.bloonset}" + (" camo" if x.camo else "") + (" regrow" if x.regrow else "")
                if k == "SendBloons" else f"power {x.power}")
        out.append(f"    t{at} r{rnd} {what}" + (" KILL" if id(x) in rec["kill"] else ""))
    mv = [m for m in rec["np"].stats()["moves"] if m[1] >= lo]
    out.append(f"  network moves in rounds {lo}-{last} (tick, round, move, cash): {mv if mv else 'none'}")
    out.append(f"  network's place / up moves at each decision of rounds {last - 1}-{last} (move on tiers: allowed, "
               f"the env's price):")
    for tk, rnd, cash, rows in rec["masks"]:
        if rnd >= last - 1:
            out.append(f"    t{tk} r{rnd} cash {cash}: " + "; ".join(rows))
    ev = [e for e in rec["drv"].r.r.state.events.events
          if getattr(e.kind, "name", "") == "BLOON_LEAKED" and e.side == ni]
    lk: dict = {}
    for e in ev:
        key = f"{e.data.get('type')}" + (" sent" if e.data.get("sent") else "")
        lk[key] = lk.get(key, 0) + 1
    out.append(f"  leak events on the network's side (whole game, type: count): {lk if lk else 'none recorded'}")
    return out


def botdeaths(run: str, games: int) -> None:
    """The run's newest snapshot against today's bot on ``games`` gate maps (cell 0), 2 processes: per game the
    lines of :func:`_botdeath_game`."""
    import multiprocessing as mp

    snaps = sorted((OUT / "runs" / run / "snaps").glob("s*.npz"))
    if not snaps:
        raise SystemExit(f"botdeaths: no snapshot in {OUT / 'runs' / run / 'snaps'}")
    gm = gate_maps(False)
    print(f"snapshot {snaps[-1].name}", flush=True)
    jobs = [(str(snaps[-1]), gm[i % len(gm)], i // len(gm)) for i in range(games)]
    with mp.get_context("spawn").Pool(2) as pool:
        for lines in pool.imap(_botdeath_game, jobs):
            print("\n".join(lines), flush=True)


def _botlive_game(job: tuple) -> dict:
    """One game of ``decision_core.net_player.NetLivePlayer`` (the weights ``w``, its stage 5 checks on; made as
    ``league.bots.make_bot`` makes the bot: no kill job thread, so the kill check runs in the think) against today's
    bot (``arena.BOT``, ``arena.play`` to round 30) on ``map`` cell ``seed``, or ``opp`` (a job of
    ``net_lib.ppo.checks``: ``seat`` ``arena.seat_game``, else ``arena.play`` to its ``max_round`` or 30); a game
    still running after :data:`BOTLIVE_CUT_S` is cut (a draw): the result and the checks' counts."""
    import signal

    from bloonsim.decision_core.net_player import NetLivePlayer
    from bloonsim.decision_core.plan import params_from
    from bloonsim.league import game as G
    from league_lib import arena as A

    import ladder_lib.game as LG
    from ladder_lib.search import arena

    w, map_name, seed, holding_kill, idle_farm, opp, tested = (tuple(job) + (None,))[:7]
    rec: dict = {"answers": [], "at": {}}

    class D(LG.Driver):  # the tested seat ("a") at the round starts of TEST_ROUNDS (test)
        def to_round(self, target: int) -> bool:
            ok = super().to_round(target)
            a = next((i for i, s in enumerate(self.slots) if getattr(s.player, "who", None) == "a"), 0)
            if ok:
                rec["last"] = (int(target), [int(self.r.r.lives(a)), int(self.r.r.lives(1 - a))])
            if ok and target == (opp or {}).get("push_round"):  # the push opponent: its build ends, the push's cash given
                from bloonsim.decision_core import plan as P
                from bloonsim.match.actions import SendBloons

                ms, sp = self.r.r.state, self.slots[1 - a].player.player
                sp.i = len(sp.spec["build"])
                rec["grant"] = sum(int(it.get("n", 1)) * P.cost([SendBloons(str(it["send"]), camo=bool(it.get("camo")),
                                                                            regrow=bool(it.get("regrow")))], ms, 1 - a,
                                                                    getattr(self.r.r, "gd", None) or arena()[0])
                                   for it in opp["opp"]["sends"])
                ms.players[1 - a].cash = float(ms.players[1 - a].cash) + rec["grant"]
                self.r.r.invalidate()
            if ok and target in TEST_ROUNDS:
                gd = getattr(self.r.r, "gd", None) or rec.setdefault("gd", arena()[0])
                rec["at"][target] = _test_row(LG.snapshot(self.r.r.state, a, gd))
            return ok

    def make_player(spec, gd, sd):  # noqa: ANN001, ANN202 - the net spec as NetLivePlayer, any other as it is
        if spec.get("kind") != "net":
            return keep(spec, gd, sd)
        p = NetLivePlayer(gd, weights=spec["weights"], log_sink=None, seed=int(sd), towers=tuple(G.BOT_TOWERS),
                          params=params_from({}), plan=None)
        p.kill_when_holding = holding_kill
        p.farm_idle_cash = idle_farm

        def checks(st, me, tick, t0, orig=p._checks):  # noqa: ANN001, ANN202
            acts, kill = orig(st, me, tick, t0)
            if acts:
                rec["answers"].append((int(st.round.current or 0), [G.action_row(tick, a, {
                    i: t.type_name for i, t in st.sides[me].towers.items()}, None)[1:3] for a in acts]))
            return acts, kill

        p._checks = checks
        rec["p"] = p
        return p

    cut_s = int((opp or {}).get("cut_s") or BOTLIVE_CUT_S)

    def cut(*_a):  # noqa: ANN002, ANN202 - raised again every second until it ends the game (a caller may catch it)
        rec["cut"] = True
        signal.alarm(1)
        raise TimeoutError(f"cut after {cut_s} s")

    keep, G.make_player = G.make_player, make_player
    keep_drv, LG.Driver = LG.Driver, D
    spec, t0 = tested or {"kind": "net", "name": "live", "weights": w}, time.time()
    signal.signal(signal.SIGALRM, cut)
    signal.alarm(cut_s)
    try:
        if opp is None:
            res = A.play(spec, dict(A.BOT), map_name, seed, 30)
        elif opp["how"] == "seat":
            res = A.seat_game(spec, opp["opp"], opp["seed"])
        else:
            res = A.play(spec, opp["opp"], opp["map"], opp["seed"], int(opp["opp"].get("max_round") or 30))
    except TimeoutError:
        res = {"winner": None, "why": "cut", "lives": None, "seconds": round(time.time() - t0, 1)}
    finally:
        signal.alarm(0)
        G.make_player, LG.Driver = keep, keep_drv
    if rec.get("cut") or any("cut after" in str(e) for e in res.get("errors") or []):  # also taken for an error
        res = {**res, "winner": None, "why": "cut", "errors": []}
    if res["why"] == "cut" and "last" in rec:  # the round and lives (a, b) at the last round start reached
        res = {**res, "round": rec["last"][0], "lives": rec["last"][1]}
    p = rec.get("p")
    vet = dict(getattr(p, "vetoed", {}) or {})
    who = "bot" if opp is None else str(opp["opp"].get("name", "?"))
    if opp is not None:
        map_name, seed = opp.get("map") or "seat", opp["seed"]
    return {"id": f"{'bot' if opp is None else opp['kind']}|{who}|{map_name}|{seed}", "at": rec["at"],
            "kind": None if opp is None else opp["kind"], "map": map_name, "seed": seed, "winner": res.get("winner"), "why": res.get("why"), "round": res.get("round"),
            "lives": res.get("lives"), "seconds": res.get("seconds"), "errors": (res.get("errors") or [])[:1],
            "no_kill": sum(v for k, v in vet.items() if k.endswith(": no kill")), "push": _push_of(res, opp, rec.get("grant")),
            "kills": getattr(p, "kills", None), "farm_steps": getattr(p, "farm_steps", 0), "answers": rec["answers"], "vetoed": vet}


def botlive(run: str | None, weights: str | None, games: int, workers: int, holding_kill: bool = True,
            idle_farm: bool = False, others: bool = False) -> None:
    """The run's newest snapshot (or the weights file ``weights``) as ``NetLivePlayer`` (stage 5 checks on) against
    today's bot: ``games`` games on the gate maps (map i % 10, cell i // 10), ``workers`` processes; a line as each
    game ends with the running total, then the totals."""
    import multiprocessing as mp

    if weights is None:
        snaps = sorted((OUT / "runs" / str(run) / "snaps").glob("s*.npz"))
        if not snaps:
            raise SystemExit(f"botlive: no snapshot in {OUT / 'runs' / str(run) / 'snaps'}")
        weights = str(snaps[-1])
    if not Path(weights).is_file():
        raise SystemExit(f"botlive: no weights file {weights}")
    gm = gate_maps(False)
    print(f"weights {weights}, {games} games on {workers} processes, a kill started while our side holds: "
          f"{'yes' if holding_kill else 'no'}, farm step on idle cash: {'yes' if idle_farm else 'no'}", flush=True)
    jobs = [(weights, gm[i % len(gm)], i // len(gm), holding_kill, idle_farm, None) for i in range(games)]
    if others:  # the self-play check's games (net_lib.ppo.checks' jobs, its games against a snapshot left out)
        jobs = [(weights, None, 0, holding_kill, idle_farm, j) for j in _check_jobs(weights, gm[::2])]
        print(f"opponents: net_lib.ppo.checks' {len(jobs)} games, a game cut after {BOTLIVE_CUT_S} s", flush=True)
    rs = []
    with mp.get_context("spawn").Pool(workers) as pool:
        for r in pool.imap_unordered(_botlive_game, jobs):
            rs.append(r)
            who = {0: "network", 1: "bot" if r["kind"] is None else "opponent"}.get(r["winner"], "nobody")
            bought = _count(f"{k} {x}" for _rd, acts in r["answers"] for k, x in acts)
            print(f"{r['map']} cell {r['seed']}: winner {who}, {r['why']}, round {r['round']}, lives (network, bot) "
                  f"{r['lives']}, {r['seconds']} s | all-ins refused (no kill) {r['no_kill']}, kills started "
                  f"{r['kills']} | defence answers {len(r['answers'])} (rounds {[x[0] for x in r['answers']]}), bought "
                  f"{bought} | farm steps {r['farm_steps']}" + (f" | errors {r['errors']}" if r["errors"] else ""), flush=True)
            print(f"  so far {_botlive_total(rs)}", flush=True)
    print(f"{_botlive_total(rs)}, all-ins refused {sum(r['no_kill'] for r in rs)}, defence answers "
          f"{sum(len(r['answers']) for r in rs)}, {sum(float(r['seconds'] or 0) for r in rs) / max(1, len(rs)):.1f} s "
          f"a game")
    for k in ("held", "scripts", "real") if others else ():
        g = [r for r in rs if r["kind"] == k]
        kills = sum(r["why"] == "death" and r["winner"] == 0 for r in g)
        dead = sum(r["why"] == "death" and r["winner"] == 1 for r in g)
        print(f"{k}: {len(g)} games, kills {kills}, deaths {dead}, draws {len(g) - kills - dead} (cut "
              f"{sum(r['why'] == 'cut' for r in g)}, errors {sum(r['why'] == 'error' for r in g)}), mean lives left "
              f"{sum(int((r['lives'] or [0])[0]) for r in g) / max(1, len(g)):.1f}, "
              f"{sum(float(r['seconds'] or 0) for r in g) / max(1, len(g)):.1f} s a game", flush=True)


#: botlive: a game still running this long is cut (a draw)
BOTLIVE_CUT_S = 300


def _push_of(res: dict, opp: dict | None, grant: float | None) -> dict | None:
    """A push game's (``opp`` with ``push_round``) ``lost``: the tested seat's lives at the push round's start less
    its lives at the end (None: that round not reached, or the game cut); ``sent``: the script's sends out and
    scheduled (``ScriptPlayer.stats``); ``grant``: the cash given at the push round's start. None for any other game."""
    pr = (opp or {}).get("push_round")
    if pr is None:
        return None
    row = next((x for x in res.get("rounds") or () if x[0] == pr), None)
    st = (res.get("stats") or [None, None])[1] or {}
    return {"lost": None if row is None or not res.get("lives") else int(row[2]) - int(res["lives"][0]),
            "sent": [st.get("sends_sent"), st.get("sends_scheduled")], "grant": grant}


def push_specs() -> tuple[list[dict], list[str]]:
    """``league_lib/push_league.json``'s players (``net_lib.data.PASSIVE`` with each push's name, ``push_round`` and
    sends, ``max_round`` the push round + 3) and its maps."""
    from net_lib.data import PASSIVE

    d = json.loads((ROOT / "tools" / "league_lib" / "push_league.json").read_text(encoding="utf-8"))
    return [{**PASSIVE, **p, "max_round": int(p["push_round"]) + 3} for p in d["pushes"]], list(d["maps"])


def _check_jobs(weights: str, maps5: list[str]) -> list[dict]:
    """``net_lib.ppo.checks``' jobs on ``maps5`` (its ``checks`` called with a pool that keeps them), the games
    against a snapshot left out."""
    from net_lib import ppo

    class Keep:
        def map(self, _fn, jobs, chunksize=1):  # noqa: ANN001, ANN202, ARG002
            self.jobs = list(jobs)
            raise StopIteration

    k = Keep()
    try:
        ppo.checks(k, weights, weights, ppo.pools(), maps5)
    except StopIteration:
        pass
    return [j for j in k.jobs if j["kind"] != "copy"]


#: test: the round starts at which the tested seat's state is kept
TEST_ROUNDS = (5, 8, 10, 12, 15, 18, 20, 22, 25, 28)
TEST_DIR = ROOT / "game_data" / "test"
#: test: a game of the ``long`` group still running this long is cut (a draw)
LONG_CUT_S = 600


def _test_row(s: dict) -> dict:
    """The kept fields of a ``ladder_lib.game.snapshot`` ``s``: income, cash, the tiers ("p1p2", highest first) of
    the farms, Apprentices and Chippers, and ``tower_value``: what selling every tower pays (its ``sell_total``)."""
    tiers = lambda t: sorted((f"{x[1]}{x[2]}" for x in s["towers"] if x[0] == t), reverse=True)  # noqa: E731
    return {"income": s["income"], "cash": s["cash"], "farms": tiers("BananaFarm"),
            "apprentices": tiers("MonkeyApprentice"), "chippers": tiers("Bloonchipper"), "tower_value": s["sell_total"]}


def _result(r: dict) -> str:
    return ("win" if r["winner"] == 0 else "loss") if r["why"] == "death" and r["winner"] in (0, 1) else "draw"


def _means(rs: list[dict]) -> dict:
    """Per kept round: (games reaching it, mean income, mean farms, mean tower value)."""
    out = {}
    for m in TEST_ROUNDS:
        xs = [r["at"][str(m)] for r in rs if str(m) in r["at"]]
        if xs:
            out[m] = (len(xs), sum(x["income"] for x in xs) / len(xs), sum(len(x["farms"]) for x in xs) / len(xs),
                      sum(x["tower_value"] for x in xs) / len(xs))
    return out


def _groups(rs: list[dict]) -> dict:
    out = {}
    for r in rs:
        g = out.setdefault(r["id"].split("|")[0], {"games": 0, "win": 0, "loss": 0, "draw": 0, "lives": 0, "s": 0.0})
        g["games"] += 1
        g[r["result"]] += 1
        g["lives"] += int((r["lives"] or [0])[0])
        g["s"] += float(r["seconds"] or 0)
    return out


def test(name: str, player: str, weights: str | None, workers: int, groups: str = "a,b,c,d,e") -> None:
    """The fixed test, its ``groups``: (a) ``net_lib.ppo.checks``' 77 games (:func:`_check_jobs`) with ``player``
    (``bot``: ``arena.BOT``; ``net``: ``NetLivePlayer`` with ``weights``) in the tested seat; (b) for ``net`` the 16
    games against today's bot (:func:`botlive`'s, map i % 10, cell i // 10); (c) ``long``: ``net_lib.data.PASSIVE``
    to its round 30 on the first 8 plan maps x cells 0 and 1, cut after :data:`LONG_CUT_S`; (d) ``humans_train``:
    ``ppo.pools``' training human seats once each, as (a)'s seats; (e) ``push``: each :func:`push_specs` player on
    each of its maps, cell 0, cut after :data:`LONG_CUT_S`, with :func:`_push_of` stored. Other games are cut after
    :data:`BOTLIVE_CUT_S`. Per game its id, result, round, lives, seconds and :func:`_test_row` at
    :data:`TEST_ROUNDS`, to ``game_data/test/<name>.json``."""
    import multiprocessing as mp

    from league_lib.arena import BOT
    from net_lib import ppo
    from net_lib.data import PASSIVE

    if player == "net" and not (weights and Path(weights).is_file()):
        raise SystemExit(f"test: --player net needs --weights W.npz (got {weights})")
    gs = set(groups.split(","))
    gm = gate_maps(False)
    tested = dict(BOT) if player == "bot" else None
    pl = ppo.pools() if gs & {"c", "d"} else None
    opps = _check_jobs(weights or "", gm[::2]) if "a" in gs else []
    opps += [{"kind": "long", "how": "arena", "opp": dict(PASSIVE), "map": m, "seed": c, "cut_s": LONG_CUT_S}
             for m in pl[0][:8] for c in (0, 1)] if "c" in gs else []
    opps += [{"kind": "humans_train", "how": "seat", "opp": e, "seed": 0} for e in pl[1]] if "d" in gs else []
    ps, pm = push_specs()
    opps += [{"kind": "push", "how": "arena", "opp": p, "map": m, "seed": 0, "cut_s": LONG_CUT_S,
              "push_round": p["push_round"]} for p in ps for m in pm] if "e" in gs else []
    jobs = [(weights, None, 0, True, False, j, tested) for j in opps]
    jobs += [] if player == "bot" or "b" not in gs else [(weights, gm[i % len(gm)], i // len(gm), True, False, None,
                                                          None) for i in range(16)]
    t0 = time.time()
    print(f"test {name}: player {player}{'' if player == 'bot' else ' ' + str(weights)}, {len(jobs)} games on "
          f"{workers} processes, cut after {BOTLIVE_CUT_S} s", flush=True)
    rs = []
    with mp.get_context("spawn").Pool(workers) as pool:
        for r in pool.imap_unordered(_botlive_game, jobs):
            r = {"id": r["id"], "result": _result(r), "why": r["why"], "round": r["round"], "lives": r["lives"],
                 "seconds": r["seconds"], "errors": r["errors"], "at": {str(k): v for k, v in r["at"].items()},
                 **({"push": r["push"]} if r.get("push") else {})}
            rs.append(r)
            print(f"{r['id']}: {r['result']} ({r['why']}), round {r['round']}, lives {r['lives']}, {r['seconds']} s"
                  + (f" | errors {str(r['errors'])[:160]}" if r["errors"] else ""), flush=True)
    rs.sort(key=lambda r: r["id"])
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    (TEST_DIR / f"{name}.json").write_text(json.dumps({"name": name, "player": player, "weights": weights,
                                                       "wall_s": round(time.time() - t0, 1), "games": rs}, indent=1),
                                           encoding="utf-8")
    for k, g in _groups(rs).items():
        print(f"{k}: {g['games']} games, wins {g['win']}, losses {g['loss']}, draws {g['draw']}, mean lives left "
              f"{g['lives'] / g['games']:.1f}, {g['s'] / g['games']:.1f} s a game")
        if k == "long":
            g_ = [r for r in rs if r["id"].startswith("long|")]
            print(f"  long: mean round {sum(int(r['round'] or 0) for r in g_) / len(g_):.1f}, reached r20 / r25 / r28: "
                  + " / ".join(str(sum(str(m) in r["at"] for r in g_)) for m in (20, 25, 28)))
    for p in (ps if "e" in gs else ()):  # push: per push, per map the lives lost (result, its sends out / scheduled)
        g_ = [r for r in rs if r["id"].startswith(f"push|{p['name']}|")]
        print(f"  {p['name']} (round {p['push_round']}): " + "; ".join(
            f"{r['id'].split('|')[2]} lost {r['push']['lost']} ({r['result']}, sent {r['push']['sent'][0]}/"
            f"{r['push']['sent'][1]})" if r.get("push") else f"{r['id'].split('|')[2]} - ({r['result']})" for r in g_)
            + f" | deaths {sum(r['result'] == 'loss' for r in g_)} of {len(g_)}, lives lost "
              f"{sum(int((r.get('push') or {}).get('lost') or 0) for r in g_)}")
    if "e" in gs:
        print("  push deaths by map: " + ", ".join(f"{m} {sum(r['result'] == 'loss' for r in rs if r['id'].startswith('push|') and r['id'].split('|')[2] == m)}" for m in pm))
    for m, (n, inc, fa, tv) in _means(rs).items():
        print(f"  r{m} ({n} games): income {inc:.0f}, farms {fa:.2f}, tower value {tv:.0f}")
    for k in sorted({r["id"].split("|")[0] for r in rs}):
        print(f"  {k}: " + "; ".join(f"r{m} n {n} income {inc:.0f} farms {fa:.2f}" for m, (n, inc, fa, _tv) in
                                     _means([r for r in rs if r["id"].startswith(k + "|")]).items()))
    print(f"wall {time.time() - t0:.0f} s; {TEST_DIR / (name + '.json')}", flush=True)


def test_compare(a: str, b: str) -> None:
    """Game for game: the games ``b`` won and ``a`` did not, the reverse, per group the change, the by-round means."""
    path = lambda x: Path(x) if x.endswith(".json") else TEST_DIR / f"{x}.json"  # noqa: E731 - a name or a file
    A_, B_ = ({r["id"]: r for r in json.loads(path(x).read_text(encoding="utf-8"))["games"]} for x in (a, b))
    both = sorted(set(A_) & set(B_))
    print(f"{a} vs {b}: {len(both)} games in both" + (f"; only in {a} {len(set(A_) - set(B_))}, only in {b} "
                                                       f"{len(set(B_) - set(A_))}" if set(A_) ^ set(B_) else ""))
    for x, y, nx, ny in ((A_, B_, a, b), (B_, A_, b, a)):
        ids = [i for i in both if y[i]["result"] == "win" and x[i]["result"] != "win"]
        print(f"won by {ny}, not {nx} ({len(ids)}): " + ", ".join(f"{i} ({x[i]['result']})" for i in ids))
    ga, gb = _groups([A_[i] for i in both]), _groups([B_[i] for i in both])
    for k in sorted(set(ga) | set(gb)):
        p, q = ga.get(k), gb.get(k)
        if p and q:
            print(f"{k}: wins {p['win']} -> {q['win']}, losses {p['loss']} -> {q['loss']}, draws {p['draw']} -> "
                  f"{q['draw']}, lives {p['lives'] / p['games']:.1f} -> {q['lives'] / q['games']:.1f}")
    ma, mb = _means([A_[i] for i in both]), _means([B_[i] for i in both])
    for m in TEST_ROUNDS:
        p, q = ma.get(m), mb.get(m)
        f = lambda v: "-" if v is None else f"n {v[0]} income {v[1]:.0f} farms {v[2]:.2f} value {v[3]:.0f}"  # noqa: E731
        if p or q:
            print(f"  r{m}: {a} {f(p)} | {b} {f(q)}")


def _botlive_total(rs: list[dict]) -> str:
    dead = [r for r in rs if r["why"] == "death" and r["winner"] == 1]
    wins = sum(r["why"] == "death" and r["winner"] == 0 for r in rs)
    err = sum(r["why"] == "error" for r in rs)
    return (f"{len(rs)} games: network wins {wins}, deaths {len(dead)}, draws {len(rs) - wins - len(dead) - err}"
            + (f", errors {err}" if err else "") + ", mean round "
            f"of death {sum(int(r['round']) for r in dead) / max(1, len(dead)):.1f}, bot's mean lives left "
            f"{sum(int((r['lives'] or [0, 0])[1]) for r in rs) / max(1, len(rs)):.1f}")


def mapsum() -> None:
    counts: dict[str, int] = {}
    n = 0
    for f in sorted(OUT.glob("mapcheck_*.json")):
        d = json.loads(f.read_text())
        n += len(d["games"])
        for k, v in d["counts"].items():
            counts[k] = counts.get(k, 0) + v
    mapped = sum(v for k, v in counts.items() if not k.startswith("unmapped"))
    allc = sum(counts.values())
    print(f"{n} games, {allc} actions (banana clicks left out): {mapped} mapped ({100 * mapped / max(1, allc):.1f}%)")
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {v:6d} {k}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tools/net.py")
    ap.add_argument("cmd", choices=("layout", "speed", "tracecheck", "mapcheck", "collect", "train", "toy", "gate",
                                    "deaths", "ppotoy", "selfplay", "freeze", "shadow", "botdeaths", "botlive", "rounds", "test"))
    ap.add_argument("--player", choices=("bot", "net"), default="net", help="test: the player in the tested seat")
    ap.add_argument("--groups", default="a,b,c,d,e", help="test: the groups played (a others, b the bot, c long, "
                                                           "d humans_train, e push)")
    ap.add_argument("--compare", nargs=2, default=None, metavar=("A", "B"), help="test: two stored tests game for game")
    ap.add_argument("--cut-seconds", type=float, default=600.0,
                    help="collect / rounds: a game still running this long after it started is killed (nothing stored)")
    ap.add_argument("--no-holding-kill", action="store_true",
                    help="botlive: a kill found while our side holds only lets the network's all-in through")
    ap.add_argument("--opp", choices=("bot", "others"), default="bot",
                    help="botlive: others = net_lib.ppo.checks' held-out humans, scripts and real league scripts")
    ap.add_argument("--farm-idle-cash", action="store_true",
                    help="botlive: the network's wait with our side holding plays the plan bot's farm step")
    ap.add_argument("--bot-every", type=int, default=0, help="rounds: the bot check every N-th round (0: never)")
    ap.add_argument("--game-seconds", type=float, default=300.0,
                    help="collect / rounds: past this a game stops at its next decision and is stored (cut)")
    ap.add_argument("--name", default=None, help="rounds: the stores and weights <name>_<r>")
    ap.add_argument("--from", dest="frm", default=None, help="rounds: the start weights under game_data/net/")
    ap.add_argument("--stores", default="", help="rounds: the stores trained on besides the rounds', comma-separated")
    ap.add_argument("--allow-open", default="", help="freeze: the precheck rows left open on purpose, e.g. \"7,8\"")
    ap.add_argument("--no-freeze", action="store_true", help="collect / train / gate / selfplay: a check run (at most "
                                                             "20 games, 2 minutes), its output unusable for training")
    ap.add_argument("--other", action="store_true", help="gate: 10 other maps")
    ap.add_argument("--maps", action="store_true", help="layout: spots and the track power's point on every plan map")
    ap.add_argument("--run", default=None, help="selfplay: the run's name (game_data/net/runs/NAME)")
    ap.add_argument("--bot", action="store_true", help="selfplay: only the 40 games against today's bot")
    ap.add_argument("--init", choices=("random",), default=None, help="selfplay: a new run from a random network")
    ap.add_argument("--passive", action="store_true", help="collect: only the passive games of the range")
    ap.add_argument("--start", type=int, default=0, help="collect: the first game of the schedule")
    ap.add_argument("trace", nargs="?", default=None)
    ap.add_argument("--games", type=int, default=None)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--map", default=MAPS[0])
    ap.add_argument("--part", type=int, default=0)
    ap.add_argument("--of", type=int, default=1)
    ap.add_argument("--sum", action="store_true")
    ap.add_argument("--every", action="store_true", help="shadow: the shadow called at every call of the bot")
    ap.add_argument("--check", action="store_true", help="speed: main's env beside today's on the same states, "
                                                         "the obs / masks / actions that differ counted")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--minutes", type=float, default=12.5)
    ap.add_argument("--dir", default="bot", help="collect: the store under game_data/net/")
    ap.add_argument("--weights", default=None, help="collect: the network (a weights file under game_data/net/) "
                                                    "plays, the bot shadows it; gate: the network")
    ap.add_argument("--dirs", default="bot", help="train: stores under game_data/net/, comma-separated")
    ap.add_argument("--epochs", type=int, default=None, help="train: 10; rounds: 60")
    ap.add_argument("--out", default="copy.npz", help="train: the weights file under game_data/net/")
    ap.add_argument("--wait-weight", type=float, default=1.0, help="train: the weight of a wait row (times)")
    a = ap.parse_args(argv)
    if a.weights is not None:
        a.weights = str(OUT / a.weights)
    from net_lib import freeze as F

    if a.cmd == "freeze":
        F.make(a.allow_open)
        return 0
    if a.cmd in ("collect", "train", "gate", "selfplay", "shadow", "rounds"):
        F.require(a.no_freeze, a.minutes, len(range(a.start, a.games or 5000)) if a.cmd == "collect" else
                  (a.games or 400) * a.rounds if a.cmd == "rounds" else None)
    if a.cmd == "layout":
        maps_table() if a.maps else layout(a.weights)
    elif a.cmd == "toy":
        from net_lib.train import toy

        toy()
    elif a.cmd == "ppotoy":
        from net_lib.ppo import toy as ppo_toy

        ppo_toy()
    elif a.cmd == "train":
        train(a.dirs.split(","), 10 if a.epochs is None else a.epochs, a.out, a.wait_weight)
    elif a.cmd == "speed":
        speed(a.games or 10, a.rounds, a.map, a.check)
    elif a.cmd == "tracecheck":
        tracecheck(a.trace)
    elif a.sum:
        mapsum()
    else:
        from bloonsim.league import game as G
        from bloonsim.league import version as V

        if G.hash_seed_problem() is not None:  # the arena needs fixed string hashes: run again as a game process
            p = subprocess.run(V.game_cmd(ROOT, "tools/net.py", *argv), env=V.game_env(), check=False)
            return p.returncode
        if a.cmd == "collect":
            collect(range(a.start, a.games or 5000), a.workers, a.minutes, OUT / a.dir, a.weights, a.passive,
                    a.cut_seconds, a.game_seconds)
        elif a.cmd == "gate":
            gate(a.weights, a.workers, a.minutes, a.other)
        elif a.cmd == "deaths":
            deaths(a.weights)
        elif a.cmd == "shadow":
            shadowcheck(a.start, a.weights, a.every)
        elif a.cmd == "botdeaths":
            if not a.run:
                raise SystemExit("botdeaths: --run NAME is needed")
            botdeaths(a.run, a.games or 4)
        elif a.cmd == "rounds":
            if not (a.name and a.frm):
                raise SystemExit("rounds: --name N and --from W.npz are needed")
            rounds(a.name, a.frm, [s for s in a.stores.split(",") if s], a.rounds, a.games or 400, a.workers,
                   a.minutes, a.start or 1200, 60 if a.epochs is None else a.epochs, a.cut_seconds, a.game_seconds,
                   a.bot_every)
        elif a.cmd == "test":
            if a.compare:
                test_compare(*a.compare)
            elif not a.name:
                raise SystemExit("test: --name NAME or --compare A B is needed")
            else:
                test(a.name, a.player, a.weights, a.workers, a.groups)
        elif a.cmd == "botlive":
            if not (a.run or a.weights):
                raise SystemExit("botlive: --run NAME or --weights W.npz is needed")
            botlive(a.run, a.weights, a.games or 8, a.workers if "--workers" in argv else 4, not a.no_holding_kill,
                a.farm_idle_cash, a.opp == "others")
        elif a.cmd == "selfplay":
            from net_lib.ppo import run

            if not a.run:
                raise SystemExit("selfplay: --run NAME is needed")
            gm = gate_maps(False)
            run(a.run, "random" if a.init == "random" else a.weights, a.minutes, a.workers, gm[::2], gm, a.bot)
        else:
            mapcheck(a.part, a.of, a.games or 40)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
