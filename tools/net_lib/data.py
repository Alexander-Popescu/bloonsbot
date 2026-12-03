"""Games of today's bot recorded as (observation, mask, move) at every :data:`~net_lib.env.DECIDE_TICKS` point
(used for passive/scripted benchmark opponents).

**Schedule** (:func:`schedule`): in each block of 10 games, by ``g % 10`` (:data:`MIX`), 1 against today's bot
(``arena.BOT``; a seed script when the bot itself plays), 3 against the rushers of ``league_lib/real_league.json``, 6
against the scripts of ``league_lib/seed_league.json``; a correction game's (``weights`` given) in each block of 20,
by ``g % 20`` (:data:`NET_MIX`): 3 :data:`PASSIVE`, 2 today's bot, 4 rushers, 11 seed scripts; within a kind the opponents, then the M maps with
a plan file (sorted), then the arena seed (slot, side) rotate. The played seat is spec ``a``.

**Record** (:func:`record`): one arena game (``league_lib.arena.play``). At the seat's first call at or after each
decision point a decision starts: the observation and mask (``Env.obs`` / ``Env.mask``) of the state with the
seat's actions on their way (``Env.note``); each action the seat issues until the next point is noted on its way,
and each that maps onto a move (``Env.move_of``) is one row: the observation and mask before it, its move; then the
observation after it is the next row's. The decision ends with a "wait" row (none after :data:`~net_lib.env.
MAX_PICKS` moves; more are counted, not kept); a point whose actions are all unmapped is dropped (counted); a move
issued at a later tick than its row's observation and refused by that row's mask takes the observation and mask of
its own tick (the row before: a wait when it is the decision's first pick); a move the mask still refuses is unmasked
in its row (counted by move and why: ``masked_by``). ``a`` is today's bot (``arena.BOT``), or with ``weights`` the
network (spec kind ``net``) while the bot thinks on the network's position (with the network's actions on their way)
at each point before the network acts, without acting (:class:`Shadow`): the rows' moves are what the bot returns
there. A game is stored as ``<dir>/g<g>.npz`` (``x`` float32, ``m`` bool, ``y`` int16, ``meta`` json, ``sig`` the
env's signature, ``Env.sig``, checked by :func:`load`): a file there is never played again.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
COPY = ROOT / "game_data" / "net" / "copy"


def scripts(file: str = "seed_league.json") -> list[dict]:
    """The script players of ``league_lib/<file>`` (``real_league.json``: the real-loadout league), those whose
    ``status`` starts with ``dropped`` left out."""
    d = json.loads((ROOT / "tools" / "league_lib" / file).read_text(encoding="utf-8"))
    return [p for p in d["players"] if p.get("kind") == "script" and not str(p.get("status", "")).startswith("dropped")]


def plan_maps(gd: Any) -> list[str]:
    from bloonsim.decision_core.plan import PLANS_DIR

    names = {str(r[0]) for r in gd.map_list}
    return sorted(p.stem for p in PLANS_DIR.glob("*.json") if p.stem in names)


#: a scripted opponent that defends and never sends, with 100,000 lives more (``arena.play``'s ``extra_lives``): the
#: game runs to round 30 (the bot's late game)
PASSIVE = {"name": "passive30", "kind": "script", "loadout": ["BananaFarm", "Bloonchipper", "MonkeyApprentice"],
           "max_round": 30, "eco": None, "sends": [], "extra_lives": 100000,
           "build": [{"round": 0, "place": "MonkeyApprentice"}, {"round": 1, "place": "Bloonchipper"},
                     {"round": 2, "upgrade": 0, "path": 0}, {"round": 3, "upgrade": 1, "path": 0},
                     {"round": 4, "place": "MonkeyApprentice"}, {"round": 5, "upgrade": 0, "path": 0},
                     {"round": 6, "upgrade": 1, "path": 0}, {"round": 7, "place": "Bloonchipper"},
                     {"round": 8, "upgrade": 2, "path": 0}, {"round": 9, "upgrade": 3, "path": 0},
                     {"round": 10, "upgrade": 0, "path": 1}, {"round": 11, "upgrade": 1, "path": 1},
                     {"round": 12, "upgrade": 2, "path": 0}, {"round": 13, "upgrade": 3, "path": 0},
                     {"round": 14, "place": "MonkeyApprentice"}, {"round": 15, "upgrade": 0, "path": 0},
                     {"round": 16, "upgrade": 1, "path": 0}, {"round": 17, "upgrade": 4, "path": 0},
                     {"round": 18, "upgrade": 2, "path": 1}, {"round": 19, "upgrade": 3, "path": 1},
                     {"round": 20, "place": "Bloonchipper"}, {"round": 21, "upgrade": 4, "path": 0},
                     {"round": 22, "upgrade": 5, "path": 0}, {"round": 23, "upgrade": 5, "path": 0}]}


#: the kinds of game in each block of 10 (``g % 10``), longest first: today's bot 1 (a seed script when the bot itself
#: plays: no bot-against-bot game), the real league's rushers (``rush_*``) 3, the seed scripts 6 (no passive and no
#: economy-script games)
MIX = (("bot", 1), ("rush", 3), ("seed", 6))
#: the correction games' kinds (the network plays: ``weights`` given) in each block of 20 (``g % 20``): :data:`PASSIVE`
#: 3 (to its round 30), today's bot 2, the rushers 4, the seed scripts 11
NET_MIX = (("passive", 3), ("bot", 2), ("rush", 4), ("seed", 11))
#: seconds a game of each kind takes on one process (measured 2026-11-26 on 2-5 processes); a game is not started with
#: less than 1.1 times its kind's left before the run's end
SECONDS = {"passive": 700, "eco": 520, "bot": 105, "rush": 140, "seed": 46}
#: a correction game against today's bot ends at the start of this round at the latest (stored as usual)
BOT_GAME_LAST_ROUND = 20


def kind_of(g: int, net: bool = False) -> tuple[str, int]:
    """(kind, j): game ``g``'s kind (:data:`MIX`; ``net``, a correction game: :data:`NET_MIX`) and its number among
    the games of that kind."""
    mix = NET_MIX if net else MIX
    size = sum(n for _k, n in mix)
    r, lo = g % size, 0
    for k, n in mix:
        if r < lo + n:
            return k, g // size * n + r - lo
        lo += n
    raise AssertionError(g)


def held_out(g: int) -> bool:
    """Game ``g`` is held out of training: every tenth game of each kind."""
    return kind_of(g)[1] % 10 == 0


def schedule(g: int, maps: list[str], sc: list[dict], real: list[dict] = (), net: bool = True
             ) -> tuple[dict, str, int]:
    """(opponent spec, map, arena seed) of game ``g``: the ``j``-th of its kind (:func:`kind_of`) of a pool of P
    opponents (one for passive and the bot; the seed scripts for the bot's when ``net`` is False): opponent ``j % P``,
    map ``(j // P) % M``, arena seed ``j // PM`` (the arena's cell: slot ``seed % 2``, side ``(seed // 2) % 2``)."""
    from league_lib.arena import BOT

    k, j = kind_of(g, net)
    pool = {"passive": [PASSIVE], "seed": list(sc), "eco": [p for p in real if p["name"].startswith("eco_")],
            "rush": [p for p in real if not p["name"].startswith("eco_")],
            "bot": [{**BOT, "max_round": BOT_GAME_LAST_ROUND}] if net else list(sc)}[k]
    n, nm = len(pool), len(maps)
    return pool[j % n], maps[(j // n) % nm], j // (n * nm)


class Shadow:
    """Today's bot thinking on another player's position: a ``PlanPlayer`` bound to the same view, called with the
    same observations before the network acts; what it returns is kept as its would-be move and never submitted.
    Its pending actions (``PlanPlayer._pending``) are, at each call, the network's actions still on their way
    (``Env.flight``: the cash, queue room and powers the network's own decision counts), so it decides on the
    position as it is."""

    def __init__(self, gd: Any, seed: int) -> None:
        from bloonsim.league import game as G

        self.bot = G.make_player({"kind": "bot", "params": {}, "plan": None}, gd, seed)

    def bind(self, view: Any, index: int, info: Any) -> None:
        self.bot.bind_match(view, index)
        self.bot.reset(info)

    def act(self, obs: Any, net: Any, st: Any, me: int) -> list[Any]:
        t = int(obs.tick)
        self.bot._pending = [(a, t, None, self.bot._mark(st, me, a)) for land, _c, a in net.env.flight if land >= t]
        return list(self.bot.act(obs) or ())


def record(g: int, out_dir: Path, weights: str | None = None, env: Any = None, game_s: float | None = None) -> dict:
    """Play and store game ``g`` (module docstring); its meta row. ``game_s``: past that many seconds the game stops
    at the played seat's next call and is stored with the rows it has (``cut`` true, winner None)."""
    from league_lib import arena as A

    from bloonsim.decision_core.react import delay

    from net_lib.env import DECIDE_TICKS, MAX_PICKS, Env

    from ladder_lib.search import arena

    gd = arena()[0]
    env = env or Env(gd)
    env.reset()
    b, m, seed = schedule(g, plan_maps(gd), scripts(), scripts("real_league.json"), weights is not None)
    a = dict(A.BOT) if weights is None else {"kind": "net", "name": "net", "weights": weights}
    rows: list[tuple[np.ndarray, np.ndarray, int]] = []
    cnt = {"points": 0, "wait": 0, "unmapped": {}, "masked": 0, "masked_by": {}, "rows": 0, "over": 0, "picks": 0}
    cur: dict[str, Any] = {"next": 0, "x": None}
    shadow = Shadow(gd, seed) if weights is not None else None

    def close() -> None:
        if cur["x"] is None:
            return
        if (cur["n"] or not cur["bad"]) and cur["n"] < MAX_PICKS:  # the decision's last pick: wait
            rows.append((cur["x"], cur["m"], 0))
            cnt["wait"] += not cur["n"]
        cur["x"] = None

    def add(acts: Any, st: Any, me: int, t: int) -> None:
        for x in acts or ():
            k = env.move_of(st, me, x)
            if k is None:
                continue
            if isinstance(k, str):
                cnt["unmapped"][k] = cnt["unmapped"].get(k, 0) + 1
                cur["bad"] += 1
            elif cur["n"] >= MAX_PICKS:
                cnt["over"] += 1
            else:
                if not cur["m"][k] and t != cur["t"]:  # refused where the row was seen: the bot waited until now
                    if not cur["n"]:
                        rows.append((cur["x"], cur["m"], 0))
                    cur["x"], cur["m"], cur["t"] = env.obs(st, me), env.mask(st, me), t
                if not cur["m"][k]:
                    cnt["masked"] += 1
                    c = env._mbase[1][k][0]
                    why = "no price" if c is None else "cash" if c > env._free(st, me)[0] else "other"
                    cnt["masked_by"][f"{env.name(k)} {why}"] = cnt["masked_by"].get(f"{env.name(k)} {why}", 0) + 1
                mm = cur["m"].copy()
                mm[k] = True
                rows.append((cur["x"], mm, k))
                cur["n"] += 1
                cnt["picks"] += 1
            env.note(st, me, t + delay(x), [x])  # on its way: the next pick sees it
            if not isinstance(k, str):
                cur["x"], cur["m"], cur["t"] = env.obs(st, me), env.mask(st, me), t

    seat_act, seat_bind = A._Seat.act, A._Seat.bind_match

    def bind(self: Any, view: Any, index: int) -> Any:
        if self.who == "a" and shadow is not None:
            shadow.bind(view, index, None)
        return seat_bind(self, view, index)

    def act(self: Any, obs: Any) -> Any:
        if self.who != "a":
            return seat_act(self, obs)
        if game_s is not None and time.perf_counter() - t0 > game_s:  # the soft limit: the game ends here
            cur["cut"] = True
            raise A._Out(self.i)
        st, me, t = self.player.view.state, self.i, int(obs.tick)
        point = t >= cur["next"]
        if point:
            close()
            if shadow is not None:  # the network's actions on their way and its all-in count in the point
                env.flight, env.rush = list(self.player.env.flight), self.player.env.rush
            cur.update(next=t - t % DECIDE_TICKS + DECIDE_TICKS, x=env.obs(st, me), m=env.mask(st, me), n=0, bad=0, t=t)
            cnt["points"] += 1
            if shadow is not None:  # the bot's answer on the position the network decides on
                add(shadow.act(obs, self.player, st, me), st, me, t)
        out = seat_act(self, obs)
        if shadow is None:
            add(out, st, me, t)
        return out

    A._Seat.act, A._Seat.bind_match = act, bind
    t0 = time.perf_counter()
    try:
        res = A.play(a, b, m, seed, int(b.get("max_round") or 30))
        close()
    finally:
        A._Seat.act, A._Seat.bind_match = seat_act, seat_bind
    cnt["rows"] = len(rows)
    cut = bool(cur.get("cut"))
    meta = {"g": g, "opp": b["name"], "map": m, "seed": seed, "winner": None if cut else res.get("winner"),
            "why": "cut" if cut else res.get("why"), "cut": cut,
            "round": res.get("round"), "lives": res.get("lives"), "errors": res.get("errors", [])[:2],
            "seconds": round(time.perf_counter() - t0, 1), "weights": weights, **cnt}
    out_dir.mkdir(parents=True, exist_ok=True)
    n_obs, n_mv = env.n_obs, len(env.moves)
    np.savez_compressed(out_dir / f"g{g:05d}.tmp.npz",
                        x=np.array([r[0] for r in rows], dtype=np.float32).reshape(-1, n_obs),
                        m=np.array([r[1] for r in rows], dtype=bool).reshape(-1, n_mv),
                        y=np.array([r[2] for r in rows], dtype=np.int16), meta=json.dumps(meta), sig=np.array(env.sig))
    (out_dir / f"g{g:05d}.tmp.npz").replace(out_dir / f"g{g:05d}.npz")
    return meta


_ENV: list[Any] = []


def run_one(args: tuple) -> None:
    """Game ``g`` into ``out_dir`` unless stored, past ``end`` (epoch seconds) or with less than 1.1 times its
    kind's :data:`SECONDS` left before ``hard`` (the run's limit; a game cut there is played again by the next run);
    an optional sixth item: :func:`record`'s ``game_s``; the process keeps one Env."""
    g, out_dir, weights, end, hard = args[:5]
    game_s = args[5] if len(args) > 5 else None
    out_dir = Path(out_dir)
    need = min(SECONDS[kind_of(g, weights is not None)[0]], game_s or math.inf)  # the soft limit stops it there
    if (out_dir / f"g{g:05d}.npz").exists() or time.time() > min(end, hard - 1.1 * need):
        return
    if not _ENV:
        from ladder_lib.search import arena

        from net_lib.env import Env

        _ENV.append(Env(arena()[0]))
    try:
        meta = record(g, out_dir, weights, _ENV[0], game_s)
    except Exception as e:  # noqa: BLE001 - a game that fails is printed and left for a later run
        print(json.dumps({"g": g, "crash": f"{type(e).__name__}: {e}"}), flush=True)
        return
    print(json.dumps({k: meta[k] for k in ("g", "opp", "map", "seed", "winner", "round", "rows", "seconds")}
                     | ({"cut": True} if meta["cut"] else {})), flush=True)


def load(dirs: list[Path], sig: str) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[dict]]:
    """(x, m, y, the game index of each row in the metas, the metas) of every stored game in ``dirs``; a game whose
    signature is not ``sig`` (``Env.sig``) is refused (``ValueError``)."""
    from net_lib.mlp import check_sig

    xs, ms, ys, gs, metas = [], [], [], [], []
    for d in dirs:
        for f in sorted(Path(d).glob("g*[0-9].npz")):
            with np.load(f) as z:
                check_sig(str(z["sig"]) if "sig" in z.files else None, sig, f"data {f}")
                x, m, y = z["x"], z["m"], z["y"]
                meta = json.loads(str(z["meta"]))
            xs.append(x)
            ms.append(m)
            ys.append(y)
            gs.append(np.full(len(ys[-1]), len(metas), dtype=np.int32))
            metas.append(meta)
    if not xs:
        return np.zeros((0, 0), np.float32), np.zeros((0, 0), bool), np.zeros(0, np.int16), np.zeros(0, np.int32), []
    return np.concatenate(xs), np.concatenate(ms), np.concatenate(ys), np.concatenate(gs), metas


__all__ = ["COPY", "Shadow", "held_out", "kind_of", "load", "plan_maps", "record", "run_one", "schedule", "scripts"]
