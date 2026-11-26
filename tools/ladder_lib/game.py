"""One ladder game (the hold test through :mod:`ladder_lib.hold`).

    tools/ladder.py one --fid F --version V --round K [--tier full] [--loadout own] [--hold-rounds 1]
    tools/ladder.py run --version V --round K [--procs 4] [--tier full] [--fids ...] [--rerun] [--cap-s 900]
        [--out-version NAME]

The tier default is ``ladder_lib.params.LADDER_TIER`` (shared with every search's replay of the bot's game).

A ladder game is the league's survival game (``league.game.run_game``'s construction, its loop constants) on the
record's round clock (:mod:`ladder_lib.clock`, as the plan search plays), driven by :class:`Driver`, which stops exactly when a round starts (``StopWhen(round_reached=R)``). ``--round K`` plays rounds
1..K and round K+1 with the bot still acting, and stops at T(K+2) (``hold_rounds`` 2: T(K+3)). At every stop T(j+1):
the snapshot of both seats, the state stored (``fork.pool.dumps``) and a clone of the rollout kept for the frozen hold
of round j (run once the main run has reached T(j+2), when the opponent's round-(j+1) submissions are known).

T(r) is the tick of the ``ROUND_STARTED`` event of round r (the Sampler's ``_round_tick``). The stop leaves
``r.tick`` at T(r) + 1: the engine sets the round during tick T(r) and the tick counter then moves on; ``StopWhen`` is
checked before the next tick. :class:`Driver` checks the round before the players act at a tick, so a stop splits the
league's loop between two ticks and play is the uninterrupted loop's.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping, Sequence

#: the bot's banana clicks are left out of the action lists (as ``league.game.run_game``)
CLICKS = ("CollectAt", "HoverCollect")
SCHEMA = "ladder-game/1"
#: the ``--core`` argument's help (``ladder_lib.params.core_arg``; the bot's ``decision_core.plan.Params`` fields,
#: ``league.bots.make_bot``)
CORE_HELP = ("with --version worktree: decision_core.plan.Params fields for the bot, e.g. '{\"DEFEND_MARGIN\": 2.0}', "
             "as a JSON object or a path to a JSON file holding one (the version id then carries their hash)")


# ------------------------------------------------------------------------------------------------------------------
# the snapshot of one seat
# ------------------------------------------------------------------------------------------------------------------
def snapshot(ms: Any, slot: int, gd: Any, sampler: Any = None) -> dict[str, Any]:
    """``{tick, round, lives, cash, income, towers: [[type, p1, p2, x, y]], farms, farm_tiers, def_value, farm_rate,
    sell_total, liquid}`` of seat ``slot`` of ``ms``. lives / cash / income / def_value as
    ``takeover.state_summary``; lives of a seat with the lives offset from the ``sampler``'s ``real_lives``;
    ``farm_rate`` as ``row.Sampler._seat`` (``economy.ledger.farm_rate`` of the eco towers); ``sell_total`` = what
    selling every tower of kind ``tower`` pays now (``engine.towers.sale_proceeds``, bank balance included)."""
    from bloonsim.economy.ledger import farm_rate
    from bloonsim.engine.towers import sale_proceeds
    from bloonsim.league.row import ECO_TOWERS, FARM
    from bloonsim.league.takeover import state_summary

    slot = int(slot)
    s = state_summary(ms, slot, gd)
    lives = int(s["lives"])
    if sampler is not None:
        real = sampler.real_lives(slot)
        if real is not None:
            lives = max(0, int(real))
    rnd = int(ms.round.current or 0)
    towers = [t for t in ms.sides[slot].towers.values() if getattr(t, "kind", "tower") == "tower"]
    farms = [t for t in towers if t.type_name == FARM]
    try:
        fr = float(farm_rate(gd, [(t.type_name, int(t.p1), int(t.p2)) for t in towers if t.type_name in ECO_TOWERS]))
    except Exception:  # noqa: BLE001 - no farm data: no rate
        fr = None
    sell = 0.0
    for t in towers:
        sell += float(sale_proceeds(t, gd, rnd))
    cash = float(ms.players[slot].cash)
    return {"tick": int(ms.tick), "round": rnd, "lives": lives, "cash": round(cash, 2),
            "income": round(float(ms.players[slot].income), 2),
            "towers": [[t.type_name, int(t.p1), int(t.p2), round(float(t.x), 1), round(float(t.y), 1)] for t in towers],
            "farms": len(farms), "farm_tiers": sum(int(t.p1) + int(t.p2) for t in farms),
            "def_value": s["def_value"], "farm_rate": None if fr is None else round(fr, 2),
            "sell_total": round(sell, 2), "liquid": round(cash + sell, 2)}


# ------------------------------------------------------------------------------------------------------------------
# the loop
# ------------------------------------------------------------------------------------------------------------------
class Driver:
    """``league.game._drive``'s loop with an exact stop at a round start. Logs every submission of both slots as
    ``(apply tick, simulator round at submission, slot, seq, action)`` (the bot's in ``bot_log``, the other slot's
    in ``pro_log``; ``bot`` -1: every slot's in ``pro_log``). Feeds ``sampler`` every ``CHUNK_TICKS`` and at every
    stop. ``cap``: no tick at or past it is run."""

    def __init__(self, r: Any, slots: Sequence[Any], bot: int, bot_log: list, pro_log: list, sampler: Any,
                 cap: int) -> None:
        from bloonsim.league.game import CHUNK_TICKS

        self.r, self.slots, self.bot = r, list(slots), int(bot)
        self.bot_log, self.pro_log = bot_log, pro_log
        self.sampler, self.cap = sampler, int(cap)
        self.chunk = int(CHUNK_TICKS)
        self.next_sample = (int(r.tick) // self.chunk + 1) * self.chunk
        #: ``r.tick`` at each stop (round -> tick)
        self.stop_ticks: dict[int, int] = {}

    def _sample(self) -> None:
        if self.sampler is not None:
            self.sampler.sample(self.r.state)
        self.next_sample = (int(self.r.tick) // self.chunk + 1) * self.chunk

    def to_round(self, target: int) -> bool:
        """Run until round ``target`` has started (True; ``r.tick`` = T(target) + 1) or the match ended / the cap
        (False)."""
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.league import game as G

        r = self.r
        target = int(target)
        stop = StopWhen(round_reached=target)
        vis = r.config.visibility
        slots = self.slots
        while True:
            if int(r.round) >= target:
                self._sample()
                self.stop_ticks[target] = int(r.tick)
                return True
            if r.over or int(r.tick) >= self.cap:
                self._sample()
                return False
            t = int(r.tick)
            for i, s in enumerate(slots):
                if t < s.next_decision_tick:
                    continue
                obs = r.observe(i, vis[i], s.last_observed_tick)
                s.last_observed_tick = t
                acts = s.player.act(obs)
                if acts:
                    rnd = int(r.round)
                    log = self.bot_log if i == self.bot else self.pro_log
                    for a in acts:
                        at = G.land_at(s, t, a)
                        sa = r.submit(i, a, at_tick=at)
                        log.append((int(at), rnd, i, int(sa.seq), a))
                s.next_decision_tick = t + max(1, s.decision_period_ticks)
            nxt = min(min(s.next_decision_tick for s in slots), self.next_sample, self.cap)
            r.step(max(1, nxt - t), stop=stop)
            if int(r.tick) >= self.next_sample:
                self._sample()


def drive_to_round(r: Any, slots: Sequence[Any], target_round: int, bot_slot: int, bot_log: list, pro_log: list,
                   *, sampler: Any = None, cap: int = 1 << 30) -> bool:
    """One :class:`Driver` run to ``target_round`` (a game keeps one :class:`Driver`)."""
    return Driver(r, slots, bot_slot, bot_log, pro_log, sampler, cap).to_round(target_round)


def _types_of(sampler: Any) -> dict[int, dict[int, str]]:
    """slot -> tower id -> type, from the sampler's ``TOWER_PLACED`` records (both seats)."""
    out: dict[int, dict[int, str]] = {0: {}, 1: {}}
    for s in (0, 1):
        for tid, v in (sampler._towers[s] or {}).items():
            out[s][int(tid)] = str(v[0])
    return out


def action_rows(log: Sequence[tuple], ms: Any, sampler: Any) -> list[list[Any]]:
    """``[tick, round, type, what, a, b, ok]`` of the logged submissions (``league.game.action_row`` with the
    simulator round at submission after the tick; ``ok`` the engine's acceptance, None while not applied); banana
    clicks left out."""
    from bloonsim.league.game import action_row

    res = {int(x.seq): x for x in ms.action_results}
    types = _types_of(sampler)
    out = []
    for at, rnd, slot, seq, a in log:
        if type(a).__name__ in CLICKS:
            continue
        x = res.get(int(seq))
        ok = None if x is None else bool(x.accepted)
        row = action_row(at, a, types[int(slot)], ok)
        out.append([row[0], int(rnd)] + row[1:])
    return out


def safe(s: Any) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s))


def crash_text(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"[:300] + "\n" + traceback.format_exc()[-600:]


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------------------------
# one game
# ------------------------------------------------------------------------------------------------------------------
def setup_game(fixture: Mapping[str, Any], version: Mapping[str, Any], tier: str, loadout: str,
               sink: Any) -> Any:
    """``league.game.run_game``'s construction up to ``start_players`` (gd, ``match_config``, the bot with its
    ``sink``, the pro seat, slots, the lives offset, bind, start), the bot's towers replaced in ``--loadout pro``
    (:mod:`ladder_lib.loadout`). A namespace: ``gd cfg game b p bot pro slots r sampler start_lives start
    loadout_note``. The caller closes the bot (``bots.close_bot``)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import game as G
    from bloonsim.league.bots import make_bot

    from ladder_lib.loadout import apply_loadout

    fid = str(fixture.get("fid"))
    kind = G.opp_kind_of(fixture)
    if kind != "pro_recorded":
        raise ValueError(f"fixture {fid}: opp_kind {kind!r}; the ladder plays survival fixtures (pro_recorded)")
    seat = fixture["seat_row"]
    gd = load_game_data(None, str(seat["mode"]), str(seat["ruleset"]))
    cfg, game = G.match_config(fixture, gd)
    cfg, note = apply_loadout(cfg, game, fixture, gd, loadout)
    b, p = int(game["bot_slot"]), 1 - int(game["bot_slot"])
    bot = make_bot(str(version.get("bot") or "tables"), gd, cfg.loadouts[b].towers, tier, int(cfg.seed),
                   version.get("params") or {}, sink)
    bot.log_match_id = fid
    try:
        return _setup_rest(fixture, gd, cfg, game, b, p, bot, note)
    except BaseException:
        from bloonsim.league.bots import close_bot

        close_bot(bot)
        raise


def _setup_rest(fixture: Mapping[str, Any], gd: Any, cfg: Any, game: dict, b: int, p: int, bot: Any,
                note: str | None) -> Any:
    from types import SimpleNamespace

    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import row as R
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players

    pro = G.make_opponent(fixture, gd, p)
    slots = [PlayerSlot(pro, decision_period_ticks=1, reaction_delay_ticks=0) for _ in (0, 1)]
    slots[b] = PlayerSlot(bot, decision_period_ticks=G.BOT_PERIOD_TICKS,
                          reaction_delay_ticks=G.REACTION_DELAY_TICKS)
    ms0 = new_state(cfg, gd)
    start_lives = [int(ms0.players[0].lives), int(ms0.players[1].lives)]
    start = {"lives": start_lives, "cash": [float(ms0.players[0].cash), float(ms0.players[1].cash)],
             "income": [float(ms0.players[0].income), float(ms0.players[1].income)]}
    G.raise_lives(ms0, p, bot)
    # one clock: the record's round starts and seeds, the clock of the opponent's inputs, of P and of the plan search
    from bloonsim.league import paths
    from bloonsim.players.pro import load_records

    from ladder_lib.clock import clocked, record_clock

    mid = str(fixture["seat_row"]["match_id"])
    dataset = paths.records_dataset(mid)
    rec = load_records(str(dataset))[mid]
    r = clocked(Rollout(ms0, gd, copy=False, require_native=False), *record_clock(rec))
    for i, s in enumerate(slots):
        bind = getattr(s.player, "bind_match", None)
        if bind is not None:
            bind(r, i)
    start_players(r, (slots[0], slots[1]))
    sampler = R.Sampler(gd, b, real_lives={p: start_lives[p]})
    return SimpleNamespace(gd=gd, cfg=cfg, game=game, b=b, p=p, bot=bot, pro=pro, slots=slots, r=r, sampler=sampler,
                           start_lives=start_lives, start=start, loadout_note=note, dataset=str(dataset))


def run_ladder_game(fixture: Mapping[str, Any], version: Mapping[str, Any], tier: str, k: int, out_dir: Path,
                    loadout: str = "own", hold_rounds: int = 1) -> dict[str, Any]:
    """Play one ladder game of ``fixture`` (a survival fixture, ``pool.fixture`` plus ``dataset``) to T(k +
    hold_rounds + 1); write ``<out_dir>/<fid>.ladder.json`` (schema ``ladder-game/1``), the decision log
    ``<fid>.jsonl.gz`` (always kept) and the states ``states/<fid>_T<j+1>.bin``. Never raises: a failure is
    ``crash`` text in the result (also written)."""
    from bloonsim.league import game as G
    from bloonsim.league import row as R

    t0 = time.perf_counter()
    out_dir = Path(out_dir)
    fid = str(fixture.get("fid"))
    sf = safe(fid)
    res: dict[str, Any] = {"schema": SCHEMA, "fid": fid, "seat": fixture.get("seat"), "version": version.get("id"),
                           "commit": version.get("commit"), "tier": tier, "loadout": loadout, "k": int(k),
                           "hold_rounds": int(hold_rounds), "bot_towers": None, "opp_towers": None,
                           "seed": fixture.get("seed"), "map": None, "bot_slot": None, "round_ticks": {},
                           "stop_ticks": {}, "snaps": {}, "bot_actions": [], "pro_actions": [], "hold": None,
                           "end": None, "forks": None, "wall_s": None, "digest": None, "crash": None,
                           "log": str(out_dir / f"{sf}.jsonl.gz"), "states": {}}
    sink: Any = None
    bot: Any = None
    try:
        from bloonsim.fork.pool import dumps

        out_dir.mkdir(parents=True, exist_ok=True)
        sink = R.ForecastSink(out_dir / f"{sf}.jsonl.gz")
        gs = setup_game(fixture, version, tier, loadout, sink)
        bot = gs.bot
        gd, cfg, game, b, p = gs.gd, gs.cfg, gs.game, gs.b, gs.p
        pro, slots, r, sampler, start_lives = gs.pro, gs.slots, gs.r, gs.sampler, gs.start_lives
        res.update({"bot_towers": game["bot_towers"], "opp_towers": game["opp_towers"], "map": game["map"],
                    "bot_slot": b, "seed": game["seed"], "max_ticks": game["max_ticks"],
                    "loadout_note": gs.loadout_note, "start": gs.start, "plan_sha256": plan_sha256(game["map"]),
                    "plan": plan_lists(game["map"], game["bot_side"])})
        bot_log: list[tuple] = []
        pro_log: list[tuple] = []
        drv = Driver(r, slots, b, bot_log, pro_log, sampler, int(cfg.max_ticks) + G.CHUNK_TICKS)
        clones: dict[int, Any] = {}
        holds: dict[str, Any] = {}
        last = int(k) + int(hold_rounds)
        ended = "rounds"
        for j in range(1, last + 1):
            if not drv.to_round(j + 1):
                ended = "over" if r.over else "cap"
                break
            ms = r.state
            res["snaps"][str(j)] = {"bot": snapshot(ms, b, gd, sampler), "opp": snapshot(ms, p, gd, sampler)}
            sp = out_dir / "states" / f"{sf}_T{j + 1}.bin"
            sp.parent.mkdir(parents=True, exist_ok=True)
            tmp = sp.with_name(sp.name + f".tmp{os.getpid()}")
            tmp.write_bytes(dumps(ms, gd))
            os.replace(tmp, sp)
            res["states"][str(j + 1)] = str(sp.relative_to(out_dir))
            if j <= int(k):
                clones[j] = r.clone()
            _run_due_holds(clones, holds, j, b, p, pro_log, sampler, drv, gd, int(k), int(hold_rounds))
        res["hold"] = holds or None
        res["round_ticks"] = {str(rr): int(t) for rr, t in sorted(sampler._round_tick.items())}
        res["stop_ticks"] = {str(rr): int(t) for rr, t in sorted(drv.stop_ticks.items())}
        ms = r.state
        res["end"] = {"why": ended, "tick": int(ms.tick), "round": int(ms.round.current or 0),
                      "bot_lives": int(ms.players[b].lives), "opp_lives": sampler.real_lives(p),
                      "bot_dead": bool(ms.players[b].lives <= 0), "opp_dead_tick": sampler.dead_tick(p)}
        res["bot_actions"] = action_rows(bot_log, ms, sampler)
        res["pro_actions"] = action_rows(pro_log, ms, sampler)
        res["start_lives"] = start_lives
        res["digest"] = r.digest()
        res["python_ticks"] = int(r.python_ticks)
        rep = bot.report() if hasattr(bot, "report") else {}
        res["forks"] = (rep or {}).get("forks_run")
        res["slowest_think_s"] = (rep or {}).get("slowest_think_s")
        res["thinks_pending"] = (rep or {}).get("thinks_pending")
        res["opp_stats"] = {kk: v for kk, v in dict(pro.stats()).items() if kk != "react"}
        res["kill"] = {kk: v for kk, v in (rep or {}).items() if kk.startswith("kill")}
    except Exception as e:  # noqa: BLE001 - a ladder game never raises
        res["crash"] = crash_text(e)
    finally:
        if bot is not None:
            from bloonsim.league.bots import close_bot

            if res.get("forks") is None:
                try:
                    res["forks"] = (bot.report() or {}).get("forks_run")
                except Exception:  # noqa: BLE001
                    pass
            close_bot(bot)
        if sink is not None:
            try:
                sink.close()
            except Exception:  # noqa: BLE001
                pass
    res["wall_s"] = round(time.perf_counter() - t0, 2)
    try:
        write_json(out_dir / f"{sf}.ladder.json", res)
    except Exception as e:  # noqa: BLE001
        res["crash"] = (res.get("crash") or "") + "\nwrite: " + crash_text(e)
    return res


def _run_due_holds(clones: dict[int, Any], holds: dict[str, Any], j: int, b: int, p: int, pro_log: list,
                   sampler: Any, drv: Driver, gd: Any, k: int, hold_rounds: int) -> None:
    """At the stop T(j+1): run the frozen holds whose opponent submissions are now all known: round i's hold through
    round i + h needs the main run at T(i + h + 1) (``h`` = 1, 2 up to ``hold_rounds``). Clones no longer needed are
    dropped."""
    from ladder_lib.hold import frozen_hold

    for i in sorted(clones):
        if i > k:
            continue
        h = j - i  # rounds i+1 .. i+h are complete in the main run
        if h < 1 or h > hold_rounds:
            continue
        rt = sampler._round_tick
        end_main = int(rt.get(i + h + 1, drv.r.tick))
        cap = end_main + int(_params().HOLD_PAD_TICKS)
        out = frozen_hold(clones[i], gd, b, p, pro_log, i + 1, i + h, cap)
        holds.setdefault(str(i), {})[f"h{h}"] = out
    for i in list(clones):
        if j - i >= hold_rounds or i > k:
            del clones[i]


def _params() -> Any:
    from ladder_lib.params import LadderParams

    return LadderParams()


# ------------------------------------------------------------------------------------------------------------------
# command lines
# ------------------------------------------------------------------------------------------------------------------
def _fixture(fid: str) -> dict[str, Any]:
    """``league.game.main``'s fixture resolution."""
    from bloonsim.league import pool as P
    from bloonsim.league import row as R

    pool = P.load_pool()
    fx = dict(P.fixture(pool, fid))
    fx["dataset"] = (pool.get("dataset") or {}).get("path")
    fx["opp_kind"] = R.opp_kind_of_fixture(fx)
    fx.setdefault("seat", R.seat_of_fid(fid))
    return fx


def main_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py one``: one ladder game; exit 0 when its ``.ladder.json`` was written (a crash too)."""
    from bloonsim.league import game as G
    from bloonsim.league.bots import TIERS

    from ladder_lib.params import LADDER_TIER, core_arg, out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py one", description="Play one round-capped ladder game.")
    ap.add_argument("--fid", required=True, help="a survival fixture id (<match>/<slot>~s)")
    ap.add_argument("--version", required=True, help="a version id, or 'worktree'")
    ap.add_argument("--round", type=int, required=True, dest="k", help="K: rounds 1..K judged, stop at T(K+2)")
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS))
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--hold-rounds", type=int, default=1, choices=(1, 2))
    ap.add_argument("--out-root", default=None, help="the output folder (default ladder/<version>/<loadout>/r<K>)")
    ap.add_argument("--allow-hash-seed", action="store_true", help="play without PYTHONHASHSEED=0 (checks only)")
    ap.add_argument("--core", default=None, help=CORE_HELP)
    a = ap.parse_args(list(argv) if argv is not None else None)
    hs = G.hash_seed_problem()
    if hs is not None and not a.allow_hash_seed:
        print(f"one {a.fid}: refused: {hs}", file=sys.stderr)
        return 2
    core, _ = core_arg(a.core)
    version = G.resolve_version(a.version, None, core)
    fx = _fixture(a.fid)
    od = Path(a.out_root) if a.out_root else out_dir(str(version.get("id")), a.loadout, a.k)
    res = run_ladder_game(fx, version, a.tier, a.k, od, a.loadout, a.hold_rounds)
    snaps = res.get("snaps") or {}
    last = snaps.get(str(a.k)) or {}
    bt = (last.get("bot") or {})
    print(f"one {a.fid} {res.get('version')} r{a.k}: end {res.get('end')} round_ticks {res.get('round_ticks')} "
          f"stop_ticks {res.get('stop_ticks')} at T{bt.get('round')} (t{bt.get('tick')}): bot lives {bt.get('lives')} cash {bt.get('cash')} income "
          f"{bt.get('income')} forks {res.get('forks')} slowest think {res.get('slowest_think_s')} s wall {res.get('wall_s')} s"
          + (f"\ncrash: {res['crash']}" if res.get("crash") else ""))
    return 0


def survival_fids(maps: Sequence[str] | None = None) -> list[str]:
    """Every ``pool.schedule`` fixture of kind ``pro_recorded``, in schedule order, the P seats only included
    ([pool-roles] ``schedule(ladder=True)``)."""
    from bloonsim.league import pool as P
    from bloonsim.league.scoring import RECORDED

    pool = P.load_pool()
    on = {s["seat"] for s in P.ladder_seats(pool) if maps is None or s["map"] in maps}
    return [str(f["fid"]) for f in P.schedule(pool, ladder=True) if f["opp_kind"] == RECORDED and f["seat"] in on]


def plan_sha256(map_name: str) -> str | None:
    """sha256 of the text of the map's plan file (``plan.PLANS_DIR``); None without one."""
    import hashlib

    from bloonsim.decision_core import plan as PL

    f = PL.PLANS_DIR / f"{map_name}.json"
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None


def plans_id(root: Path | None = None) -> dict[str, str]:
    """``{"plans": the plan folder of checkout ``root`` (None: this process's, ``plan.PLANS_DIR``), "plans_sha256":
    sha256 over its ``*.json`` files, each its name then its bytes, in name order}``."""
    import hashlib

    from bloonsim.decision_core import plan as PL

    d = PL.PLANS_DIR if root is None else Path(root) / PL.PLANS_DIR.relative_to(Path(PL.__file__).resolve().parents[2])
    h = hashlib.sha256()
    for f in sorted(Path(d).glob("*.json")):
        h.update(f.name.encode("utf-8") + b"\0" + f.read_bytes())
    return {"plans": str(d), "plans_sha256": h.hexdigest()}


def plans_words(pid: dict[str, str]) -> str:
    return f"plans {pid['plans']} sha256 {pid['plans_sha256'][:8]}"


def plan_lists(map_name: str, side: str) -> dict[str, list[dict[str, Any]]]:
    """The bot's plan of the map side as the game reads it (``plan.load``): ``{"economy": [item], "defence":
    [item]}`` (``Step.to_dict``)."""
    from bloonsim.decision_core import plan as PL

    p = PL.load(str(map_name), str(side))
    return {"economy": [s.to_dict() for s in p.economy], "defence": [s.to_dict() for s in p.defence]}


def no_plan(fids: Sequence[str]) -> list[str]:
    """The map sides of the fixtures ``fids`` whose bot has no plan steps (``plan.load``); the bot plays the side
    other than the pro's (``league.game.match_config``)."""
    from bloonsim.decision_core import plan as PL
    from bloonsim.league import pool as P

    pool = P.load_pool()
    out = set()
    for fid in fids:
        seat = P.fixture(pool, fid)["seat_row"]
        side = "right" if str(seat["side"]) == "left" else "left"
        if not PL.load(str(seat["map"]), side).all:
            out.add(f"{seat['map']} {side}")
    return sorted(out)


def script_path() -> Path:
    """This ``tools/ladder.py`` (absolute)."""
    return (Path(__file__).resolve().parents[1] / "ladder.py").resolve()


def main_run(argv: Sequence[str] | None = None) -> int:
    """``ladder.py run``: ``one`` for every survival fixture, in child processes (``version.game_cmd`` with the
    version's pinned worktree as the root and this ``tools/ladder.py`` as the script). A seat's map side with no
    plan steps (:func:`no_plan`) ends it at once with rc 2."""
    from bloonsim.league import game as G
    from bloonsim.league import version as V
    from bloonsim.league.bots import TIERS
    from bloonsim.league.takeover import run_procs

    from ladder_lib.params import LADDER_TIER, core_arg, out_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py run", description="Ladder games for every survival fixture.")
    ap.add_argument("--version", required=True)
    ap.add_argument("--round", type=int, required=True, dest="k")
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--tier", default=LADDER_TIER, choices=sorted(TIERS))
    ap.add_argument("--out-version", default=None, metavar="NAME",
                    help="play the same version a second time into another folder: games, logs and states go under "
                         "ladder/NAME/<loadout>/r<K> instead of the version id's folder (the version's code and "
                         "params are unchanged)")
    ap.add_argument("--loadout", default="own", choices=("own", "pro"))
    ap.add_argument("--hold-rounds", type=int, default=1, choices=(1, 2))
    ap.add_argument("--fids", nargs="*", default=None)
    ap.add_argument("--maps", nargs="*", default=None, help="only the seats on these maps")
    ap.add_argument("--first", type=int, default=None, help="only the first N fixtures of the schedule")
    ap.add_argument("--rerun", action="store_true")
    ap.add_argument("--cap-s", type=float, default=900.0, help="wall seconds a game may take (a round-6 game "
                                                              "takes up to 432 s: DUDOHXT/0)")
    # round 5 item 5: main's build by default (this checkout's root: its engine AND its bot code; the version id then
    # names the output folder and the version's params); "pinned" = the version's own worktree (its engine and bot)
    ap.add_argument("--engine", default="here", choices=("here", "pinned"))
    ap.add_argument("--core", default=None, help=CORE_HELP)
    a = ap.parse_args(list(argv) if argv is not None else None)
    core, core_child = core_arg(a.core)
    version = G.resolve_version(a.version, None, core)
    vid = str(version.get("id"))
    if a.engine == "here":
        root = Path(__file__).resolve().parents[2]
    else:
        root = Path(str(version.get("worktree"))) if a.version == "worktree" else V.pinned_path(vid)
    print(f"run {vid}: the games play {plans_words(plans_id(root))} (each game stores its map's plan_sha256)",
          flush=True)
    if not V.engine_built(root):
        print(f"run: {root}: no built engine (tools/league.py repin, or tools/build_core.py there)", file=sys.stderr)
        return 2
    fids = list(a.fids) if a.fids else survival_fids(a.maps)
    if a.first is not None:
        fids = fids[: int(a.first)]
    bare = no_plan(fids)
    if bare:  # a game without a plan is not played
        print(f"run: no plan steps for {', '.join(bare)}; no game is played", file=sys.stderr)
        return 2
    od = out_dir(a.out_version or vid, a.loadout, a.k)
    from bloonsim.league import pool as P

    pool = P.load_pool()
    jobs = []
    skipped = 0
    for fid in fids:
        f = od / f"{safe(fid)}.ladder.json"
        if not a.rerun and f.is_file():  # reused only when made at this commit with the plan it would play now
            try:
                g = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                g = {}
            sha = plan_sha256(str(P.fixture(pool, fid)["seat_row"]["map"]))
            same_commit = g.get("commit") is not None and g.get("commit") == version.get("commit")
            same_plan = sha is not None and g.get("plan_sha256") == sha
            if same_commit and same_plan:
                skipped += 1
                continue
            print(f"{fid}: made at {g.get('commit')} with {'the same' if same_plan else 'another'} plan, played again ("
                  + " and ".join(x for x, d in (("commit", not same_commit), ("plan", not same_plan)) if d)
                  + " differed)", flush=True)
        cmd = V.game_cmd(root, str(script_path()), "one", "--fid", fid, "--version", a.version, "--round",
                         str(a.k), "--tier", a.tier, "--loadout", a.loadout, "--hold-rounds", str(a.hold_rounds),
                         "--out-root", str(od), *(("--core", core_child) if core_child is not None else ()))
        jobs.append((fid, cmd, od / "_proc" / f"{safe(fid)}.log"))
    print(f"run {vid} r{a.k} {a.loadout} {a.tier}: {len(jobs)} games ({skipped} already on disk), {a.procs} at a "
          f"time, root {root}" + (f", out {od}" if a.out_version else ""), flush=True)
    t0 = time.perf_counter()
    n = [0]

    def done(fid: str, rc: Any, log: Path) -> None:
        n[0] += 1
        f = od / f"{safe(fid)}.ladder.json"
        line = f"rc {rc}"
        try:
            g = json.loads(f.read_text(encoding="utf-8"))
            sn = (g.get("snaps") or {}).get(str(a.k)) or {}
            bt, op = sn.get("bot") or {}, sn.get("opp") or {}
            line = (f"rc {rc} end {(g.get('end') or {}).get('why')} T {g.get('round_ticks')} at T{bt.get('round')} "
                    f"(t{bt.get('tick')}): bot lives "
                    f"{bt.get('lives')} cash {bt.get('cash')} inc {bt.get('income')} | opp lives {op.get('lives')} "
                    f"wall {g.get('wall_s')} s" + (" CRASH" if g.get("crash") else ""))
        except (OSError, ValueError):
            line += f" (no ladder.json; log {log})"
        print(f"[{n[0]}/{len(jobs)}] {fid}: {line}", flush=True)

    rcs = run_procs(jobs, a.procs, a.cap_s, done)
    bad = sum(1 for v in rcs.values() if v != 0)
    print(f"run {vid} r{a.k}: {len(rcs)} games, {bad} non-zero exits, wall {time.perf_counter() - t0:.0f} s -> {od}")
    return 0


__all__ = ["Driver", "action_rows", "drive_to_round", "main_one", "main_run", "run_ladder_game", "snapshot",
           "survival_fids"]
