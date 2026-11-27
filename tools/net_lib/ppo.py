"""Stage 4 of ``docs/PLAN_2026-11-26_GENERATE.md``: self-play with PPO for :class:`~net_lib.mlp.MLP` (numpy).

**Trainer** (:func:`update`): each pick of a decision (``NetPlayer`` with ``"sample": true``) is one step of the
episode; the policy is the masked softmax over the moves, the value head is linear on the second layer. Discount
:data:`GAMMA` per step, GAE lambda :data:`LAM`, advantages normalised over the batch, clipped ratio :data:`CLIP`,
clipped value loss (same range) times :data:`VF`, entropy bonus :data:`ENT`, Adam (:data:`LR`), :data:`EPOCHS`
passes over minibatches of :data:`MINIBATCH` steps, gradient norm clipped to :data:`MAX_NORM`. The values are those of
the network at the update. The first batch only fits the value head (ridge regression of the steps' returns on the
second layer, the policy untouched). :func:`toy` is the known-answer check.

**Games** (:func:`draw`): game ``g`` is drawn by ``default_rng([SEED, g])``: against the current network
(:data:`MIX`'s shares; both players' steps are learned from), a past snapshot (one kept every :data:`SNAP_EVERY`
updates; the first is the start), a human opponent (``league_lib/humans.json``, neither dropped nor held out:
``arena.seat_game``, to the recording's last round), a script of the real league (``league_lib/real_league.json``)
or of the seed league (``league_lib/seed_league.json``; both ``arena.play`` to its ``max_round``), today's bot
(``arena.BOT``, ``arena.play`` to round 30, as in :func:`botcheck`) or the passive
opponent (``data.PASSIVE``, to round ``env.ROUND_CAP``); a game against a network
ends at the start of round ``env.ROUND_CAP + 1`` (alive then: 0); maps: the plan maps; the seed draws slot and
side. All networks sample. Reward: +1 when the
opponent dies, -1 when we die, 0 otherwise (a death also -:func:`shaping` x (1 - its round / the game's round
cap)); plus (lives taken - lives lost) / 150 between decisions times
:func:`shaping` of the games learned from (1 to :data:`SHAPING_FULL`, linearly to 0 at :data:`SHAPING_END`). The
real league's scripts play with ``defend`` off (:func:`pools`).

**Run** (:func:`run`): ``workers`` processes play games (at most two per process waiting), the main process updates
every :data:`BATCH_GAMES` finished games and saves everything (``state.pkl``: weights, Adam, counters, snapshots,
the sums since the last check, the env's signature ``Env.sig``) under ``game_data/net/runs/<name>/``; a run started
again goes on from there (the games still playing when a run stops are not used), and is refused when its
signature is not this env's; a new run starts from the weights given or a random network (:func:`_new`). Every :data:`CHECK_MINUTES` of training (and at the start) the checks
(:func:`checks`) run with the network playing its most probable move; their line is printed and appended to
``log.txt``.
"""

from __future__ import annotations

import json
import math
import os
import pickle
import time
from pathlib import Path
from typing import Any

import numpy as np

from net_lib.mlp import MLP, NAMES

ROOT = Path(__file__).resolve().parents[2]
#: the runs: game_data/net/runs/<name> (the old game_data/net/selfplay is never read)
RUNS = ROOT / "game_data" / "net" / "runs"
OUT = RUNS / "unnamed"  # set by :func:`run`
CLIP, LAM, GAMMA, ENT, VF, LR, EPOCHS, MINIBATCH, MAX_NORM = 0.2, 0.95, 1.0, 0.02, 0.5, 1e-4, 4, 4096, 0.5
#: the check's games against the run's first snapshot; the check against today's bot runs at every BOT_EVERY-th check
START_GAMES, BOT_EVERY = 16, 6
BATCH_GAMES, SNAP_EVERY, CHECK_MINUTES, SEED = 64, 10, 20.0, 2026112604
#: a ``--no-freeze`` check run updates every CHECK_BATCH games
CHECK_BATCH = 2
PLANNED_GAMES = 100_000
#: the lives bonus at full weight for the first SHAPING_FULL games, then falling linearly to 0 at SHAPING_END
SHAPING_FULL, SHAPING_END = 50_000, 100_000


def shaping(games: int) -> float:
    return min(1.0, max(0.0, (SHAPING_END - games) / (SHAPING_END - SHAPING_FULL)))
#: real-loadout opponents (the humans and the real league's scripts) are 45 % of the games
MIX = (("self", 0.27), ("bot", 0.03), ("past", 0.15), ("human", 0.2), ("real", 0.25), ("script", 0.05),
       ("passive", 0.05))


# ---- the network's training math ----
def _forward(w: dict, x: np.ndarray) -> tuple:
    h1 = np.maximum(x @ w["w1"] + w["b1"], 0.0)
    h2 = np.maximum(h1 @ w["w2"] + w["b2"], 0.0)
    return h1, h2, h2 @ w["wp"] + w["bp"], (h2 @ w["wv"] + w["bv"])[:, 0]


def _logp(z: np.ndarray, m: np.ndarray) -> np.ndarray:
    z = np.where(m, z, -np.inf)
    z = z - z.max(axis=1, keepdims=True)
    return z - np.log(np.exp(z).sum(axis=1, keepdims=True))


def values(w: dict, x: np.ndarray, batch: int = 16384) -> tuple[np.ndarray, np.ndarray]:
    """(value, second layer) of each row."""
    v, h = np.zeros(len(x), np.float32), np.zeros((len(x), w["w2"].shape[1]), np.float32)
    for i in range(0, len(x), batch):
        _h1, h[i:i + batch], _z, v[i:i + batch] = _forward(w, x[i:i + batch])
    return v, h


def _grads(w: dict, x, m, a, lp0, adv, ret, v0) -> tuple[dict, dict]:
    """The PPO loss's gradients on one minibatch, and its numbers."""
    n = len(a)
    h1, h2, z, v = _forward(w, x)
    lp = _logp(z, m)
    p = np.exp(lp)
    r = np.arange(n)
    ratio = np.exp(lp[r, a] - lp0)
    s1, s2 = ratio * adv, np.clip(ratio, 1 - CLIP, 1 + CLIP) * adv
    lp_ = np.where(m, lp, 0.0)
    ent = -(p * lp_).sum(axis=1)
    g = np.where(s1 <= s2, -adv * ratio, 0.0) / n  # d loss / d log p(a): only where the unclipped term is the minimum
    dz = -g[:, None] * p
    dz[r, a] += g
    dz += (ENT / n) * p * (lp_ + ent[:, None])  # the entropy bonus
    vc = v0 + np.clip(v - v0, -CLIP, CLIP)
    l1, l2 = (v - ret) ** 2, (vc - ret) ** 2
    dv = np.where(l1 >= l2, v - ret, np.where(np.abs(v - v0) < CLIP, vc - ret, 0.0)) * (VF / n)
    gr = {"wp": h2.T @ dz, "bp": dz.sum(axis=0), "wv": h2.T @ dv[:, None], "bv": dv.sum(keepdims=True)}
    dh = (dz @ w["wp"].T + dv[:, None] * w["wv"].T) * (h2 > 0)
    gr["w2"], gr["b2"] = h1.T @ dh, dh.sum(axis=0)
    dh = (dh @ w["w2"].T) * (h1 > 0)
    gr["w1"], gr["b1"] = x.T @ dh, dh.sum(axis=0)
    info = {"policy": float(-np.minimum(s1, s2).mean()), "value": float(0.5 * np.maximum(l1, l2).mean()),
            "entropy": float(ent.mean()), "kl": float((lp0 - lp[r, a]).mean()),
            "clipped": float((np.abs(ratio - 1) > CLIP).mean())}
    return gr, info


class Adam:
    def __init__(self, w: dict) -> None:
        self.m = {k: np.zeros_like(v) for k, v in w.items()}
        self.v = {k: np.zeros_like(v) for k, v in w.items()}
        self.t = 0

    def step(self, w: dict, g: dict, lr: float) -> float:
        """One step on the gradients ``g`` scaled to norm :data:`MAX_NORM` at most; their norm before."""
        norm = math.sqrt(sum(float((x.astype(np.float64) ** 2).sum()) for x in g.values()))
        s = min(1.0, MAX_NORM / max(norm, 1e-12))
        self.t += 1
        b1, b2 = 0.9, 0.999
        for k in w:
            gk = g[k] * s
            self.m[k] = b1 * self.m[k] + (1 - b1) * gk
            self.v[k] = b2 * self.v[k] + (1 - b2) * gk * gk
            w[k] -= (lr * (self.m[k] / (1 - b1 ** self.t)) / (np.sqrt(self.v[k] / (1 - b2 ** self.t)) + 1e-5)
                     ).astype(np.float32)
        return norm


def returns(w: dict, r: np.ndarray, done: np.ndarray, x: np.ndarray) -> tuple:
    """(GAE advantages, value targets, values) of the steps (episodes one after another, ``done`` on each last)."""
    v, _h = values(w, x)
    adv = np.zeros(len(r), np.float32)
    last = 0.0
    for i in range(len(r) - 1, -1, -1):
        nv = 0.0 if done[i] else float(v[i + 1])
        if done[i]:
            last = 0.0
        last = float(r[i]) + GAMMA * nv - float(v[i]) + GAMMA * LAM * last
        adv[i] = last
    return adv, adv + v, v


def warm_value(w: dict, x: np.ndarray, r: np.ndarray, done: np.ndarray) -> float:
    """The value head fitted to the steps' returns (ridge regression on the second layer); the fit's mean squared
    error."""
    g = np.zeros(len(r), np.float64)
    acc = 0.0
    for i in range(len(r) - 1, -1, -1):
        acc = (0.0 if done[i] else GAMMA * acc) + float(r[i])
        g[i] = acc
    _v, h = values(w, x)
    hb = np.hstack([h.astype(np.float64), np.ones((len(h), 1))])
    sol = np.linalg.solve(hb.T @ hb + 1e-3 * len(h) * np.eye(hb.shape[1]), hb.T @ g)
    w["wv"], w["bv"] = sol[:-1, None].astype(np.float32), sol[-1:].astype(np.float32)
    return float(((hb @ sol - g) ** 2).mean())


def update(w: dict, opt: Adam, b: dict, rng: np.random.Generator, warm: bool = False) -> dict:
    """One PPO update of ``w`` on the batch ``b`` (``x``, ``m``, ``a``, ``lp``, ``r``, ``done``); ``warm``: only the
    value head (:func:`warm_value`). The mean of the minibatches' numbers."""
    if warm:
        return {"warm_mse": warm_value(w, b["x"], b["r"], b["done"]), "steps": len(b["r"])}
    adv, ret, v0 = returns(w, b["r"], b["done"], b["x"])
    adv = ((adv - adv.mean()) / (adv.std() + 1e-8)).astype(np.float32)
    a = b["a"].astype(np.int64)
    tot: dict[str, float] = {}
    k = 0
    for _ in range(EPOCHS):
        order = rng.permutation(len(a))
        for i in range(0, len(a), MINIBATCH):
            j = order[i:i + MINIBATCH]
            g, info = _grads(w, b["x"][j], b["m"][j], a[j], b["lp"][j], adv[j], ret[j], v0[j])
            info["grad_norm"] = opt.step(w, g, LR)
            for kk, vv in info.items():
                tot[kk] = tot.get(kk, 0.0) + vv
            k += 1
    return {**{kk: vv / max(1, k) for kk, vv in tot.items()}, "steps": len(a)}


# ---- the known-answer check ----
def toy(iters: int = 300, episodes: int = 4096, seed: int = 0) -> bool:
    """A 3-step masked episode: at each step the observation is ``train.toy``'s (the first 8 inputs a permutation of
    0, 1/8, ..., 7/8, the other 197 noise; a random mask over the first 8 moves); the reward, only at the last step,
    is the share of the 3 steps whose move was the unmasked one of the first 8 with the largest input. The best
    policy's return is 1; the trainer must bring its sampled return to 0.95."""
    g = np.random.default_rng(seed)
    w = MLP.random(205, 48, seed).w
    opt, n_steps = Adam(w), 3

    def obs(n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        x = g.random((n, 205), dtype=np.float32)
        x[:, :8] = g.permuted(np.tile(np.arange(8, dtype=np.float32) / 8, (n, 1)), axis=1)
        m = np.zeros((n, 48), dtype=bool)
        m[:, :8] = g.random((n, 8)) < 0.6
        m[np.arange(n), g.integers(0, 8, n)] = True
        return x, m, np.where(m[:, :8], x[:, :8], -1.0).argmax(axis=1)

    ret = 0.0
    for it in range(iters):
        xs, ms, acts, lps, hits = [], [], [], [], np.zeros(episodes)
        for _t in range(n_steps):
            x, m, best = obs(episodes)
            lp = _logp(_forward(w, x)[2], m)
            p = np.exp(lp)
            c = p.cumsum(axis=1)
            a = np.minimum((c < g.random((episodes, 1)) * c[:, -1:]).sum(axis=1), 47)
            hits += a == best
            xs.append(x), ms.append(m), acts.append(a), lps.append(lp[np.arange(episodes), a])
        # steps of episode e: (e, 0), (e, 1), (e, 2)
        st = lambda zs: np.stack(zs, axis=1).reshape(episodes * n_steps, *zs[0].shape[1:])  # noqa: E731
        r = np.zeros((episodes, n_steps), np.float32)
        r[:, -1] = hits / n_steps
        done = np.zeros((episodes, n_steps), bool)
        done[:, -1] = True
        b = {"x": st(xs), "m": st(ms), "a": st(acts), "lp": st(lps).astype(np.float32), "r": r.ravel(),
             "done": done.ravel()}
        info = update(w, opt, b, g, warm=it == 0)
        ret = float(hits.mean() / n_steps)
        if it % 25 == 0 or ret >= 0.95:
            print(f"toy iteration {it}: sampled return {ret:.3f} " + ", ".join(f"{k} {v:.4f}" for k, v in info.items()
                                                                                 if k != "steps"), flush=True)
        if ret >= 0.95:
            break
    print(f"toy: {'pass' if ret >= 0.95 else 'FAIL'} (sampled return {ret:.3f}, 0.95 needed; best 1.0)")
    return ret >= 0.95


# ---- games ----
_AR: list[Any] = []


def game(job: dict) -> dict:
    """One game of ``job`` (:func:`draw`; ``job["how"]``: ``net`` ``net_lib.play`` against the network
    ``job["opp"]``, ``seat`` ``arena.seat_game``, ``arena`` ``arena.play`` on ``job["map"]``): the result and the
    sampled steps of the learner (and of the opponent when ``job["both"]``)."""
    from league_lib import arena as A

    from ladder_lib.search import arena

    from net_lib.env import ROUND_CAP
    from net_lib.play import play

    if not _AR:
        _AR.append(arena())
    a = {"kind": "net", "name": "learner", "weights": job["w"], "sample": job["sample"]}
    t0 = time.time()
    if job["how"] == "net":
        b = {"kind": "net", "name": "opp", "weights": job["opp"], "sample": job["sample"]}
        res, cap = play(a, b, job["map"], job["seed"], ROUND_CAP, _AR[0]), ROUND_CAP
        res["why"] = "death" if res["winner"] is not None else "cap"
    elif job["how"] == "seat":
        from bloonsim.league.game import seat_facts

        res, cap = A.seat_game(a, job["opp"], job["seed"]), int(seat_facts(job["opp"])["last_round"])
    else:
        cap = int(job["opp"].get("max_round") or 30)
        res = A.play(a, job["opp"], job["map"], job["seed"], cap)
    z = {0: 1, 1: -1}.get(res.get("winner"), 0) if res.get("why") == "death" else 0
    st = res.get("stats") or [None, None]
    keep = [0, 1] if job.get("both") else [0]
    return {"g": job.get("g"), "kind": job["kind"], "z": z, "why": res.get("why"), "round": res.get("round"), "cap": cap,
            "lives": res.get("lives"), "errors": (res.get("errors") or [])[:1], "seconds": time.time() - t0,
            "steps": [(st[i] or {}).get("steps") for i in keep]}


def episodes(res: dict, bonus: float) -> list[dict]:
    """The episodes of a finished game: per kept player the steps with their rewards and ``done`` on the last."""
    out = []
    for i, s in enumerate(res["steps"]):
        if s is None or not len(s["a"]):
            continue
        lv = s["lives"].astype(np.float64)
        fin = np.minimum(np.maximum(np.array(res["lives"] or [0, 0], np.float64), 0), 150)
        fin = fin if i == 0 else fin[::-1]
        nxt = np.vstack([lv[1:], fin[None]])
        r = bonus * ((lv[:, 1] - nxt[:, 1]) - (lv[:, 0] - nxt[:, 0])) / 150.0
        r[-1] += res["z"] if i == 0 else -res["z"]
        if (res["z"] < 0) if i == 0 else (res["z"] > 0):  # this side died: an earlier death costs more
            r[-1] -= bonus * (1.0 - min(int(res["round"] or 0), int(res["cap"])) / max(1, int(res["cap"])))
        done = np.zeros(len(r), bool)
        done[-1] = True
        out.append({"x": s["x"], "m": s["m"], "a": s["a"], "lp": s["lp"], "r": r.astype(np.float32), "done": done})
    return out


def pools() -> tuple[list[str], list[dict], list[dict], list[dict], list[dict]]:
    """(plan maps, the training humans, the held-out humans, the seed scripts, the real league's scripts)."""
    from ladder_lib.search import arena

    from net_lib.data import plan_maps, scripts

    hs = json.loads((ROOT / "tools" / "league_lib" / "humans.json").read_text(encoding="utf-8"))["players"]
    use = [e for e in hs if not e["dropped"]]
    real = [{**s, "defend": False} for s in scripts("real_league.json")]  # no forking reaction: seconds, not minutes
    return (plan_maps(arena()[0]), [e for e in use if not e["held_out"]], [e for e in use if e["held_out"]], scripts(),
            real)


def draw(g: int, st: dict, pl: tuple) -> dict:
    """Game ``g``'s job (module docstring)."""
    maps, hum, _held, sc, real = pl
    r = np.random.default_rng([SEED, g])
    u, acc, kind = r.random(), 0.0, MIX[-1][0]
    for k, share in MIX:
        acc += share
        if u < acc:
            kind = k
            break
    job = {"g": g, "kind": kind, "w": st["cur"], "sample": True, "seed": int(r.integers(1 << 20)),
           "map": maps[int(r.integers(len(maps)))]}
    if kind in ("self", "past"):
        opp = st["cur"] if kind == "self" else st["snaps"][int(r.integers(len(st["snaps"])))]
        job.update(how="net", opp=opp, both=kind == "self")
    elif kind == "human":
        job.update(how="seat", opp=hum[int(r.integers(len(hum)))])
    elif kind == "bot":
        from league_lib.arena import BOT

        job.update(how="arena", opp=dict(BOT))
    elif kind == "passive":
        from net_lib.data import PASSIVE
        from net_lib.env import ROUND_CAP

        job.update(how="arena", opp={**PASSIVE, "max_round": ROUND_CAP})
    else:
        pick = real if kind == "real" else sc
        job.update(how="arena", opp=pick[int(r.integers(len(pick)))])
    return job


def _end(r: dict) -> str:
    return "kill" if r["z"] > 0 else "death" if r["z"] < 0 else "cap"


def _count(xs: Any) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


# ---- checks ----
def _kdl(rs: list[dict]) -> str:
    n = len(rs)
    k, d = sum(r["z"] > 0 for r in rs), sum(r["z"] < 0 for r in rs)
    lv = sum(int((r["lives"] or [0])[0]) for r in rs) / max(1, n)
    e = sum(r["why"] == "error" for r in rs)
    return f"{n} games: kills {k}, deaths {d}, mean lives {lv:.1f}" + (f", errors {e}" if e else "")


def checks(pool: Any, w: str, start: str, pl: tuple, maps5: list[str]) -> tuple[str, dict]:
    """(a) the held-out humans, (b) the nine scripts on the first 2 of ``maps5`` x 2 cells, (b') each real league
    script (defend off) once on ``maps5[0]``, (c) :data:`START_GAMES` games against the run's first snapshot
    (``net_lib.play``, map ``i % M``, seed ``i``); the network plays its most probable move. Their line
    and numbers."""
    maps, _hum, held, sc, real = pl
    base = {"w": w, "sample": False}
    jobs = ([{**base, "kind": "held", "how": "seat", "opp": e, "seed": 0} for e in held]
            + [{**base, "kind": "scripts", "how": "arena", "opp": s, "map": m, "seed": c}
               for m in maps5[:2] for s in sc for c in range(2)]
            + [{**base, "kind": "real", "how": "arena", "opp": s, "map": maps5[0], "seed": 0} for s in real]
            + [{**base, "kind": "copy", "how": "net", "opp": start, "map": maps[i % len(maps)], "seed": i}
               for i in range(START_GAMES)])
    rs = pool.map(game, jobs, chunksize=1)
    by = {k: [r for r in rs if r["kind"] == k] for k in ("held", "scripts", "real", "copy")}
    c = by["copy"]
    wn, ls = sum(r["z"] > 0 for r in c), sum(r["z"] < 0 for r in c)
    line = (f"held-out humans {_kdl(by['held'])} | scripts {_kdl(by['scripts'])} | real league {_kdl(by['real'])} | "
            f"vs start: wins {wn}, losses {ls}, "
            f"draws {len(c) - wn - ls} (wins per 100 decided {100 * wn / max(1, wn + ls):.0f})")
    errs = [r["errors"][0][:200] for r in rs if r["errors"]][:2]
    return line + (f" | errors: {errs}" if errs else ""), {"copy_wins": wn, "copy_losses": ls}


def botcheck(pool: Any, w: str, maps10: list[str]) -> str:
    """8 games against today's bot (``arena.BOT``): the first 8 of ``maps10``, cell 0."""
    from league_lib.arena import BOT

    jobs = [{"w": w, "sample": False, "kind": "bot", "how": "arena", "opp": dict(BOT), "map": m, "seed": 0}
            for m in maps10[:8]]
    rs = pool.map(game, jobs, chunksize=1)
    k, d = sum(r["z"] > 0 for r in rs), sum(r["z"] < 0 for r in rs)
    return (f"against today's bot: {_kdl(rs)}; wins per 100 decided {100 * k / max(1, k + d):.0f}; "
            f"{_bot_tail(rs)}")


def _bot_tail(rs: list[dict]) -> str:
    """Of games against the bot: the mean round the learner died in, the bot's mean lives left, seconds a game."""
    dr = [int(r["round"] or 0) for r in rs if r["z"] < 0]
    bl = sum(int((r["lives"] or [0, 0])[1]) for r in rs) / max(1, len(rs))
    return (f"mean round of death {sum(dr) / max(1, len(dr)):.1f}, bot's mean lives left {bl:.1f}, "
            f"{sum(r['seconds'] for r in rs) / max(1, len(rs)):.1f} s a game")


# ---- the run ----
def _save(st: dict) -> None:
    tmp = OUT / "state.pkl.tmp"
    tmp.write_bytes(pickle.dumps(st))
    tmp.replace(OUT / "state.pkl")


def _weights(w: dict, path: Path, sig: str) -> str:
    from net_lib.mlp import save

    return save(path, w, sig)


def _log(s: str) -> None:
    print(s, flush=True)
    with open(OUT / "log.txt", "a", encoding="utf-8") as fh:
        fh.write(s + "\n")


def _new(start: str | None, sig: str) -> dict:
    """A new run's state from the weights ``start``, or (None) a random network (``MLP.random`` seeded with
    :data:`SEED`: small policy weights, the first policy near uniform over the unmasked moves; the value head zero);
    the start is the run's first snapshot (``snaps/s000000.npz``), the one the checks compare with."""
    if start is None:
        from net_lib.env import Env

        from ladder_lib.search import arena

        env = Env(arena()[0])
        w = MLP.random(env.n_obs, len(env.moves), SEED).w
        w["wv"], w["bv"] = np.zeros_like(w["wv"]), np.zeros_like(w["bv"])
    else:  # start weights of another freeze whose env signature is otherwise this one are taken (signed anew)
        with np.load(start) as z:
            found = str(z["sig"]) if "sig" in z.files else None
        same = found is not None and {**json.loads(found), "freeze": 0} == {**json.loads(sig), "freeze": 0}
        w = MLP.load(start, found if same else sig).w
    s0 =_weights(w, OUT / "snaps" / "s000000.npz", sig)
    return {"w": w, "opt": Adam(w), "rng": np.random.default_rng(SEED), "start": s0, "games": 0,
            "next_g": 0, "updates": 0, "train_s": 0.0, "last_check_s": None, "snaps": [s0],
            "cur": _weights(w, OUT / "w" / "u000000.npz", sig), "acc": {}, "checks": 0, "sig": sig}


def _state(name: str, start: str | None) -> dict:
    """The run ``name``'s state (module docstring): its ``state.pkl``, refused when its signature is not this env's;
    a new run's from the weights ``start`` (needed then; ignored for a run that exists)."""
    from ladder_lib.search import arena

    from net_lib.env import Env
    from net_lib.mlp import check_sig

    global OUT
    OUT = RUNS / name
    sig = Env(arena()[0]).sig
    f = OUT / "state.pkl"
    if f.exists():
        st = pickle.loads(f.read_bytes())
        check_sig(st.get("sig"), sig, f"self-play state {f}")
        if start:
            print(f"run {name} exists: --weights {start} not used, the run goes on from its state", flush=True)
        return st
    if not start:
        raise ValueError(f"run {name} is new: --weights or --init random is needed")
    st = _new(None if start == "random" else start, sig)  # makes the folder
    _save(st)
    return st


def _acc(st: dict, rs: list[dict], info: dict) -> None:
    a = st["acc"]
    for r in rs:
        k = r["kind"]
        a[f"n_{k}"] = a.get(f"n_{k}", 0) + 1
        a["kills"] = a.get("kills", 0) + (r["z"] > 0)
        a["deaths"] = a.get("deaths", 0) + (r["z"] < 0)
        lv = r["lives"] or [0, 0]
        a["cap_wins"] = a.get("cap_wins", 0) + (r["z"] == 0 and lv[0] > lv[1])
        a["rounds"] = a.get("rounds", 0) + int(r["round"] or 0)
        a["errors"] = a.get("errors", 0) + (r["why"] == "error")
        a["seconds"] = a.get("seconds", 0.0) + r["seconds"]
    for k in ("entropy", "value", "kl", "clipped"):
        if k in info:
            a[k] = a.get(k, 0.0) + info[k]
    a["updates"] = a.get("updates", 0) + ("entropy" in info)
    a["games"] = a.get("games", 0) + len(rs)
    a["steps"] = a.get("steps", 0) + info.get("steps", 0)


def _acc_line(st: dict) -> str:
    a, n = st["acc"], max(1, st["acc"].get("games", 0))
    u = max(1, a.get("updates", 0))
    wins = a.get("kills", 0) + a.get("cap_wins", 0)
    return (f"training since last check: {a.get('games', 0)} games ("
            + ", ".join(f"{k} {a.get('n_' + k, 0)}" for k, _s in MIX)
            + f"), kills {a.get('kills', 0)}, deaths {a.get('deaths', 0)}, errors {a.get('errors', 0)}; "
            f"kills per win {a.get('kills', 0) / max(1, wins):.2f} (wins = kills + more lives at the end); "
            f"mean game length {a.get('rounds', 0) / n:.1f} rounds; entropy {a.get('entropy', 0) / u:.3f}; "
            f"value loss {a.get('value', 0) / u:.4f}; kl {a.get('kl', 0) / u:.4f}; clipped {a.get('clipped', 0) / u:.3f}")


def run(name: str, start: str | None, minutes: float, workers: int, maps5: list[str], maps10: list[str],
        bot: bool = False) -> None:
    """Train the run ``name`` for ``minutes`` from its saved state (a new run: from the weights ``start``,
    :func:`_state`); ``bot``: only the 40 games against today's bot with the current weights (module docstring)."""
    import multiprocessing as mp

    from net_lib import freeze as F

    few = os.environ.get(F.VAR) == F.UNUSABLE  # a --no-freeze check run: CHECK_BATCH games an update
    batch = CHECK_BATCH if few else BATCH_GAMES
    t0 = time.time()
    end = t0 + 60 * minutes
    st = _state(name, start)
    pl = pools()
    pool = mp.get_context("spawn").Pool(workers)
    try:
        if bot:
            _log(f"update {st['updates']}, games {st['games']}: {botcheck(pool, st['cur'], maps10)}")
            return
        _log(f"run {name} ({OUT}): from update {st['updates']}, games {st['games']}, {st['train_s'] / 3600:.2f} h trained, "
             f"{minutes} min, {workers} workers; {len(pl[1])} training humans, {len(pl[2])} held out; entropy "
             f"coefficient {ENT}; lives bonus weight 1 to {SHAPING_FULL} games, falling linearly to 0 at {SHAPING_END} "
             f"(now {shaping(st['games']):.2f}); a death's extra reward -(lives bonus weight) x (1 - round of death / "
             f"the game's round cap); real league scripts defend off")
        last, every, t10 = [], [], time.time()  # the games since the last progress line, those of this run
        done: list[dict] = []
        sent, back_n = [0], [0]  # games submitted (main thread), games returned (the pool's result thread)

        def back(res: dict) -> None:
            done.append(res)
            back_n[0] += 1

        def fail(e: BaseException) -> None:
            print(f"game crashed: {type(e).__name__}: {e}", flush=True)
            back_n[0] += 1

        per_update = None
        while True:
            if st["last_check_s"] is None or st["train_s"] - st["last_check_s"] >= 60 * CHECK_MINUTES:
                if time.time() + 1.5 * st.get("check_s", 0.0 if few else 300.0) > end:
                    break
                q = time.time()
                line, _nums = checks(pool, st["cur"], st["start"], pl, maps5)
                check_s = st["check_s"] = time.time() - q
                st["checks"] += 1
                _log(f"CHECK {st['checks']} at update {st['updates']}, games {st['games']}, "
                     f"{st['train_s'] / 3600:.2f} h trained ({check_s:.0f} s wall): {line}")
                if st["checks"] % BOT_EVERY == 0:  # the slow one: every BOT_EVERY-th check, not the first
                    q = time.time()
                    bl = botcheck(pool, st["cur"], maps10)
                    _log(f"  BOT CHECK ({time.time() - q:.0f} s wall): {bl}")
                if st["acc"]:
                    _log("  " + _acc_line(st))
                st["acc"], st["last_check_s"] = {}, st["train_s"]
                _save(st)
            if per_update is not None and time.time() + 1.2 * per_update > end:
                break
            q = time.time()
            while len(done) < batch:
                while sent[0] - back_n[0] < 2 * workers:
                    sent[0] += 1
                    pool.apply_async(game, (draw(st["next_g"], st, pl),), callback=back, error_callback=fail)
                    st["next_g"] += 1
                time.sleep(0.05)
            rs, done[:] = done[:batch], done[batch:]
            eps = [e for r in rs for e in episodes(r, shaping(st["games"]))]
            last += rs
            b = {k: np.concatenate([e[k] for e in eps]) for k in ("x", "m", "a", "lp", "r", "done")}
            q2 = time.time()
            info = update(st["w"], st["opt"], b, st["rng"], warm=st["updates"] == 0)
            st["updates"] += 1
            st["games"] += len(rs)
            old = st["cur"]
            st["cur"] = _weights(st["w"], OUT / "w" / f"u{st['updates']:06d}.npz", st["sig"])
            if st["updates"] % SNAP_EVERY == 0:
                st["snaps"].append(_weights(st["w"], OUT / "snaps" / f"s{st['updates']:06d}.npz", st["sig"]))
            stale = OUT / "w" / f"u{st['updates'] - 6:06d}.npz"  # games still playing use the last few
            if stale.exists() and str(stale) != old:
                os.remove(stale)
            _acc(st, rs, info)
            per_update = time.time() - q
            st["train_s"] += per_update
            _save(st)
            if st["updates"] % 10 == 0:
                n, ends = len(last), _count(_end(r) for r in last)
                bg = [r for r in last if r["kind"] == "bot"]
                print(f"u{st['updates']} games {st['games']}, {n / (time.time() - t10):.2f} g/s, entropy "
                      f"{info.get('entropy', 0):.3f}, value loss {info.get('value', info.get('warm_mse', 0)):.4f}, ends "
                      + ", ".join(f"{k} {100 * ends.get(k, 0) / n:.0f}%" for k in ("kill", "death", "cap"))
                      + f", mean round {sum(int(r['round'] or 0) for r in last) / n:.1f}, lives bonus "
                      f"{shaping(st['games']):.2f}; bot games {len(bg)}: wins {sum(r['z'] > 0 for r in bg)}, "
                      f"deaths {sum(r['z'] < 0 for r in bg)}, {_bot_tail(bg)}", flush=True)
                every += last
                last, t10 = [], time.time()
        every += last
        by = {}
        for r in every:
            by.setdefault(r["kind"], []).append(r["seconds"])
        _log(f"run end: update {st['updates']}, games {st['games']}, {st['train_s'] / 3600:.2f} h trained; "
             f"{len(every)} games this run in {time.time() - t0:.0f} s ({len(every) / (time.time() - t0):.2f} g/s on "
             f"{workers} workers); seconds a game (one process): " + ", ".join(
                 f"{k} {sum(v) / len(v):.1f} ({len(v)})" for k, v in sorted(by.items())) + f"; weights {st['cur']}")
    finally:
        pool.terminate()


__all__ = ["Adam", "botcheck", "checks", "draw", "episodes", "game", "run", "toy", "update"]
