"""Games of today's bot recorded as (observation, mask, move) at every :data:`~net_lib.env.DECIDE_TICKS` point
(``docs/PLAN_2026-11-26_GENERATE.md`` stage 2).

**Schedule** (:func:`schedule`): game ``g`` is map ``g % M`` of the M maps with a plan file (sorted), script
``(g // M) % 9`` of ``league_lib/seed_league.json``, cell ``(g // 9M) % 4`` (the arena's seed rule: slot
``seed % 2``, side ``(seed // 2) % 2``), repeat ``k = g // 36M``; arena seed ``4 k + cell``. The played seat is spec
``a``.

**Record** (:func:`record`): one arena game (``league_lib.arena.play``); at the seat's first call at or after each
decision point the observation and mask (``Env.obs`` / ``Env.mask``) of the state it decides on; every action it
issues until the next point is mapped (``Env.move_of``): one row per distinct move (the same observation), "wait"
when it issued none, the point dropped when it issued only unmapped ones (counted); a move the mask refuses is
unmasked in its row (counted). ``a`` is today's bot (``arena.BOT``), or with ``shadow`` the network (spec kind
``net``) while the bot thinks on the network's position at each point without acting (:class:`Shadow`): the
rows' moves are the bot's. A game is stored as ``<dir>/g<g>.npz`` (``x`` float32, ``m`` bool, ``y`` int16, ``meta``
json): a file there is never played again.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
COPY = ROOT / "game_data" / "net" / "copy"


def scripts() -> list[dict]:
    d = json.loads((ROOT / "tools" / "league_lib" / "seed_league.json").read_text(encoding="utf-8"))
    return [p for p in d["players"] if p.get("kind") == "script"]


def plan_maps(gd: Any) -> list[str]:
    from bloonsim.decision_core.plan import PLANS_DIR

    names = {str(r[0]) for r in gd.map_list}
    return sorted(p.stem for p in PLANS_DIR.glob("*.json") if p.stem in names)


def schedule(g: int, maps: list[str], sc: list[dict]) -> tuple[dict, str, int]:
    """(script spec, map, arena seed) of game ``g`` (module docstring)."""
    nm, ns = len(maps), len(sc)
    cell, k = (g // (nm * ns)) % 4, g // (4 * nm * ns)
    return sc[(g // nm) % ns], maps[g % nm], 4 * k + cell


class Shadow:
    """Today's bot thinking on another player's position: a ``PlanPlayer`` bound to the same view, called with the
    same observations; what it returns is kept as its would-be move and never submitted. Its own pending actions
    (``PlanPlayer._pending``) are cleared at each call, since none of them is ever played, so it decides afresh."""

    def __init__(self, gd: Any, seed: int) -> None:
        from bloonsim.league import game as G

        self.bot = G.make_player({"kind": "bot", "params": {}, "plan": None}, gd, seed)

    def bind(self, view: Any, index: int, info: Any) -> None:
        self.bot.bind_match(view, index)
        self.bot.reset(info)

    def act(self, obs: Any) -> list[Any]:
        self.bot._pending = []
        return list(self.bot.act(obs) or ())


def record(g: int, out_dir: Path, weights: str | None = None, env: Any = None) -> dict:
    """Play and store game ``g`` (module docstring); its meta row."""
    from league_lib import arena as A

    from net_lib.env import DECIDE_TICKS, Env

    from ladder_lib.search import arena

    gd = arena()[0]
    env = env or Env(gd)
    env.reset()
    b, m, seed = schedule(g, plan_maps(gd), scripts())
    a = dict(A.BOT) if weights is None else {"kind": "net", "name": "net", "weights": weights}
    rows: list[tuple[np.ndarray, np.ndarray, int]] = []
    cnt = {"points": 0, "wait": 0, "unmapped": {}, "masked": 0, "rows": 0}
    cur: dict[str, Any] = {"next": 0, "x": None}
    shadow = Shadow(gd, seed) if weights is not None else None

    def close() -> None:
        if cur["x"] is None:
            return
        x, msk, ys, bad = cur["x"], cur["m"], cur["ys"], cur["bad"]
        cur["x"] = None
        if not ys and bad:
            return
        for y in ys or [env.index[("wait",)]]:
            cnt["masked"] += not msk[y]
            mm = msk.copy()
            mm[y] = True
            rows.append((x, mm, y))
        cnt["wait"] += not ys

    seat_act, seat_bind = A._Seat.act, A._Seat.bind_match

    def bind(self: Any, view: Any, index: int) -> Any:
        if self.who == "a" and shadow is not None:
            shadow.bind(view, index, None)
        return seat_bind(self, view, index)

    def act(self: Any, obs: Any) -> Any:
        out = seat_act(self, obs)
        if self.who != "a":
            return out
        st, me, t = self.player.view.state, self.i, int(obs.tick)
        if t >= cur["next"]:
            close()
            cur.update(next=t - t % DECIDE_TICKS + DECIDE_TICKS, x=env.obs(st, me), m=env.mask(st, me), ys=[], bad=0)
            cnt["points"] += 1
        acts = out if shadow is None else shadow.act(obs)
        for x in acts or ():
            k = env.move_of(st, me, x)
            if k is None:
                continue
            if isinstance(k, str):
                cnt["unmapped"][k] = cnt["unmapped"].get(k, 0) + 1
                cur["bad"] += 1
            elif k not in cur["ys"]:
                cur["ys"].append(k)
        return out

    A._Seat.act, A._Seat.bind_match = act, bind
    t0 = time.perf_counter()
    try:
        res = A.play(a, b, m, seed, int(b.get("max_round") or 30))
        close()
    finally:
        A._Seat.act, A._Seat.bind_match = seat_act, seat_bind
    cnt["rows"] = len(rows)
    meta = {"g": g, "opp": b["name"], "map": m, "seed": seed, "winner": res.get("winner"), "why": res.get("why"),
            "round": res.get("round"), "lives": res.get("lives"), "errors": res.get("errors", [])[:2],
            "seconds": round(time.perf_counter() - t0, 1), "weights": weights, **cnt}
    out_dir.mkdir(parents=True, exist_ok=True)
    n_obs, n_mv = env.n_obs, len(env.moves)
    np.savez_compressed(out_dir / f"g{g:05d}.tmp.npz",
                        x=np.array([r[0] for r in rows], dtype=np.float32).reshape(-1, n_obs),
                        m=np.array([r[1] for r in rows], dtype=bool).reshape(-1, n_mv),
                        y=np.array([r[2] for r in rows], dtype=np.int16), meta=json.dumps(meta))
    (out_dir / f"g{g:05d}.tmp.npz").replace(out_dir / f"g{g:05d}.npz")
    return meta


def run(games: range, part: int, of: int, minutes: float, out_dir: Path, weights: str | None = None) -> None:
    """Games ``g`` of ``games`` with ``g % of == part`` not stored yet, until ``minutes`` have passed."""
    from ladder_lib.search import arena

    from net_lib.env import Env

    end = time.time() + 60 * minutes
    env = Env(arena()[0])
    for g in games:
        if g % of != part or (out_dir / f"g{g:05d}.npz").exists():
            continue
        if time.time() > end:
            break
        try:
            meta = record(g, out_dir, weights, env)
        except Exception as e:  # noqa: BLE001 - a game that fails is printed and left for a later run
            print(json.dumps({"g": g, "crash": f"{type(e).__name__}: {e}"}), flush=True)
            continue
        print(json.dumps({k: meta[k] for k in ("g", "opp", "map", "seed", "winner", "round", "rows", "seconds")}),
              flush=True)


def load(dirs: list[Path]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[dict]]:
    """(x, m, y, the game index of each row, the metas) of every stored game in ``dirs``."""
    xs, ms, ys, gs, metas = [], [], [], [], []
    for d in dirs:
        for f in sorted(Path(d).glob("g*[0-9].npz")):
            with np.load(f) as z:
                xs.append(z["x"])
                ms.append(z["m"])
                ys.append(z["y"])
                meta = json.loads(str(z["meta"]))
            gs.append(np.full(len(ys[-1]), len(metas), dtype=np.int32))
            metas.append(meta)
    if not xs:
        return np.zeros((0, 0), np.float32), np.zeros((0, 0), bool), np.zeros(0, np.int16), np.zeros(0, np.int32), []
    return np.concatenate(xs), np.concatenate(ms), np.concatenate(ys), np.concatenate(gs), metas


__all__ = ["COPY", "Shadow", "load", "plan_maps", "record", "run", "schedule", "scripts"]
