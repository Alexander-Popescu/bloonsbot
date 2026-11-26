"""One league game: the bot against a recorded pro seat (``docs/league/DESIGN.md`` §2 "One game", §1).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/league.py game --fid FID --version ID --tier fast [--out F]

**Configuration.** ``MatchConfig(map, map_sides, mode, ruleset, seed, loadouts, visibility=visibility_preset("memory"),
max_ticks=last_tick + END_PAD_TICKS, core="cpp_full")``: the pro keeps his recorded slot and map side, the bot takes
the other slot and side. Pro: his recorded towers (his lottery tower included, ``MatchConfig.lottery_tower``) and
powers (made legal for the rules, ``trace.diff._rules_powers``),
``players.pro.ProReplayPlayer`` (unchanged) every tick with no delay. Bot (``bots.make_bot``): towers
:data:`BOT_TOWERS` (one loadout on every map); powers
:data:`BOT_POWERS` unless the rules force a set; actions landing as live (:func:`land_at`: ``react.delay`` of the action's kind)
later; observed every :data:`BOT_PERIOD_TICKS`. GameData: ``load_game_data(None, mode, ruleset)``.

**Loop.** ``match.runner.run_headless_match`` rewritten in :data:`CHUNK_TICKS` (60) chunks with ``row.Sampler.sample``
after each, on a ``fast.Rollout`` (the C++ engine; ``match.runner.drive_rollout``'s loop, also recording the bot's
submissions). The match ends by lives, or at ``max_ticks`` (the seat's last input + 600 ticks) adjudicated by lives
(``stats.bot_score``; equal lives draw).

**Versions.** Until ``version.py`` exists (M0-C), ``--version worktree`` is the only version: this working tree, bot
``tables``, params ``{}``; :func:`worktree_version` builds it in the shape of
design §5. With ``version.py`` built, any other id is read with ``version.load_version``.

**Opponent kinds** (``docs/league/DESIGN_OPPONENT.md`` §2, :func:`make_opponent` by ``fixture["opp_kind"]``, default
``pro_reacting``; ``--opp-kind`` overrides): ``pro_reacting`` (``league.reacting.ReactingProPlayer``: his record plus
a defence reacting to his field), ``pro_strongest`` (the same at the recorded extremes, the confirm game) and
``pro_recorded`` (the open-loop ``ProReplayPlayer``, the survival game: his lives are raised by
:data:`LIVES_OFFSET` after ``new_state`` so nothing we send ends the game; the row's lives, per-round ``o_lives`` and
``opp_dead_tick`` are his real lives, read from his ``LIVES_LOST`` / ``LIVES_GAINED`` events, without the offset). The
reacting seat reads the live match through clones only (``bind_match``). ``row["score"]`` is the raw result score
(``stats.bot_score`` on the real lives; ``raw_score`` the same); the final scores are ``scoring.py``'s. A fixture
with a ``spec`` (the arena, ``tools/league_lib/arena.py``) gets :func:`make_player`'s player of it, no pro seat.

**Never raises.** Any failure becomes a crash row (``result: "loss"``, ``crash``: type, message, the last 600
characters of the traceback). The full decision log is kept under ``logs/`` for a loss or a crash, removed otherwise.

Determinism: the seed is the fixture's; the table bot's lab budget is a fork count (``bots.step_forks``) and the core
draws from ``random.Random(seed)``; no wall clock reaches play (``wall_s`` is information only); string hashes are
fixed: ``main`` refuses to play (a crash row) unless ``PYTHONHASHSEED=0`` is set and in effect
(:func:`hash_seed_problem`; ``--allow-hash-seed`` overrides, for a check by hand only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.league.row import DEFAULT_OPP_KIND as _ROW_DEFAULT_OPP_KIND

#: the bot's loadout on every map; no tower aimed or positioned by hand. The one
#: constant: the league, the ladder's ``own`` loadout and the live default (``live.run.default_live_loadout``) read it
BOT_TOWERS = ("BananaFarm", "Bloonchipper", "MonkeyApprentice")
#: the bot's powers: the three equipped on the account's profile (``tools/live_run.py powers --equip`` sets them;
#: the arena lobby has no power picker)
BOT_POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
#: the bot's slot is delayed: each action lands :func:`land_at` (``react.delay``: a send 9 ticks, a panel action 50)
from bloonsim.decision_core.react import DELAY_TICKS as REACTION_DELAY_TICKS  # noqa: E402


def land_at(slot: Any, tick: int, a: Any) -> int:
    """The tick at which the action ``a`` a slot decided at ``tick`` lands: the live delay of its kind for a delayed
    slot (the bot's), at once for the pro's."""
    from bloonsim.decision_core.react import delay

    return int(tick) + (delay(a) if slot.reaction_delay_ticks else 0)
#: the bot is observed every this many ticks (its own decision period is 60; this is how often it may issue the due
#: steps of a running transaction and collect bananas)
BOT_PERIOD_TICKS = 6
#: the loop's chunk: the sampler runs after each
CHUNK_TICKS = 60
#: the game ends this many ticks after the seat's last recorded input (design §11.5)
END_PAD_TICKS = 600
#: the crash field keeps this many characters of the traceback
CRASH_TAIL = 600
#: the bot's banana clicks are not listed in the row's ``actions``
_CLICKS = ("CollectAt", "HoverCollect")
#: ``pro_recorded``: his lives are raised by this at the start (``fork/vulnfinder.UNBOUNDED_LIVES``'s device)
LIVES_OFFSET = 100_000
#: the default opponent kind of a fixture without ``opp_kind`` (one definition: ``row.DEFAULT_OPP_KIND``)
DEFAULT_OPP_KIND = _ROW_DEFAULT_OPP_KIND


def raise_lives(ms: Any, p: int, bot: Any = None) -> None:
    """Player ``p`` of the fresh state ``ms`` gets :data:`LIVES_OFFSET` more lives, so nothing sent ends the game
    (the league's ``pro_recorded`` game, the ladder game, the plan search), and ``bot`` is told (its kill is judged
    against his real lives, ``react.kill``'s ``offset``)."""
    ms.players[p].lives = int(ms.players[p].lives) + LIVES_OFFSET
    if bot is not None:
        bot.his_extra_lives = LIVES_OFFSET


# ------------------------------------------------------------------------------------------------------------------
# versions (until M0-C's version.py)
# ------------------------------------------------------------------------------------------------------------------
def repo_root() -> Path:
    """The working tree this code runs from."""
    return Path(__file__).resolve().parents[2]


def _git_head(root: Path) -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                             timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    s = out.stdout.strip()
    return s if out.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", s) else None


def params_sha256(params: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def worktree_version(bot: str = "tables", params: Mapping[str, Any] | None = None,
                     root: Path | None = None) -> dict[str, Any]:
    """The working tree as a version (design §5 shape): ``{id, name, worktree, commit, bot, params, params_sha256,
    parent, baseline, status, stage, verdict}``, ``id = <name>-<commit[:7]>-<params_sha256[:8]>``."""
    root = repo_root() if root is None else Path(root)
    p = dict(params or {})
    sha = params_sha256(p)
    commit = _git_head(root) or "0" * 40
    name = "worktree" if bot == "tables" else f"worktree-{bot}"
    return {"id": f"{name}-{commit[:7]}-{sha[:8]}", "name": name, "worktree": str(root), "commit": commit,
            "bot": bot, "params": p, "params_sha256": sha, "parent": None, "baseline": False, "status": "worktree",
            "stage": None, "verdict": None}


def resolve_version(vid: str, bot: str | None = None, core: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """``worktree`` (with ``bot``, default ``tables``; ``core``: ``RuleCoreV2`` fields for its params, a check of a
    switch, never a row that counts), else ``version.load_version(vid)`` once M0-C built it."""
    if vid == "worktree":
        return worktree_version(bot or "tables", {"core": dict(core)} if core else None)
    if core:
        raise ValueError("--core is for the worktree version only")
    try:
        from bloonsim.league import version as V  # type: ignore[attr-defined]
    except ImportError as e:
        raise ValueError(f"version {vid!r}: only 'worktree' until version.py is built ({e})") from e
    v = dict(V.load_version(vid))
    if bot is not None and bot != v.get("bot"):
        raise ValueError(f"version {vid!r} is bot {v.get('bot')!r}, not {bot!r}")
    return v


# ------------------------------------------------------------------------------------------------------------------
# configuration
# ------------------------------------------------------------------------------------------------------------------
def bot_towers_for(map_name: str, gd: Any) -> tuple[str, ...]:
    """:data:`BOT_TOWERS`, on every map."""
    return BOT_TOWERS


def bot_powers_for(gd: Any) -> tuple[str, ...]:
    """:data:`BOT_POWERS` made legal for the rules (a forced set: ``()``, the engine applies it)."""
    r = gd.rules
    if r.forced_powers:
        return ()
    out = [p for p in BOT_POWERS if p in gd.powers and p not in r.banned_powers]
    if r.maximum_powers > 0:
        out = out[: r.maximum_powers]
    return tuple(out)


def match_config(fixture: Mapping[str, Any], gd: Any) -> tuple[Any, dict[str, Any]]:
    """(``MatchConfig``, the game facts of the row) of a fixture (``pool.fixture``: ``seat_row``, ``seed``; ``dataset``
    read for a seat row without ``towers_full``). The pro plays his loadout as recorded (``pool.seat_towers``: his
    lottery tower included, under ``MatchConfig.lottery_tower``); the bot keeps its three."""
    from bloonsim.league.pool import seat_towers
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.trace.diff import _rules_powers

    seat = fixture["seat_row"]
    pro = int(seat["slot"])
    bot = 1 - pro
    side = str(seat["side"])
    other = "right" if side == "left" else "left"
    sides = [side, side]
    sides[bot] = other
    pro_towers = tuple(seat_towers(seat))
    lottery = len(pro_towers) > int(getattr(gd.rules, "selectable_tower_count", 3) or 3)
    pro_powers = tuple(_rules_powers(list(seat.get("powers") or ()), gd, pro, []))
    bot_towers = bot_towers_for(str(seat["map"]), gd)
    los = [Loadout(pro_towers, pro_powers), Loadout(pro_towers, pro_powers)]
    los[bot] = Loadout(bot_towers, bot_powers_for(gd))
    max_ticks = int(seat.get("last_tick") or 0) + END_PAD_TICKS
    cfg = MatchConfig(map_name=str(seat["map"]), loadouts=(los[0], los[1]), seed=int(fixture["seed"]),
                      map_sides=(sides[0], sides[1]), mode=str(seat["mode"]), ruleset=str(seat["ruleset"]),
                      visibility=visibility_preset("memory"), max_ticks=max_ticks, core="cpp_full",
                      lottery_tower=lottery, round_complete_transit_ticks=rc_transit())
    game = {"map": cfg.map_name, "bot_side": other, "bot_slot": bot, "mode": cfg.mode, "ruleset": cfg.ruleset,
            "seed": cfg.seed, "bot_towers": list(bot_towers), "opp_towers": list(pro_towers),
            "bot_powers": list(los[bot].powers), "opp_powers": list(pro_powers), "max_ticks": max_ticks}
    return cfg, game


def opp_kind_of(fixture: Mapping[str, Any]) -> str:
    """The fixture's ``opp_kind`` (``row.opp_kind_of_fixture``: without one, ``pro_recorded`` for a ``"~s"`` id, else
    :data:`DEFAULT_OPP_KIND`); ValueError for an unknown kind."""
    from bloonsim.league.reacting import KINDS
    from bloonsim.league.row import opp_kind_of_fixture

    kind = opp_kind_of_fixture(fixture)
    if kind not in KINDS:
        raise ValueError(f"opp_kind {kind!r} is not one of {KINDS}")
    return kind


def make_opponent(fixture: Mapping[str, Any], gd: Any, slot: int) -> Any:
    """The pro seat of ``fixture`` by its ``opp_kind`` (``DESIGN_OPPONENT.md`` §2): ``pro_recorded`` the open-loop
    ``ProReplayPlayer``; ``pro_reacting`` / ``pro_strongest`` a ``ReactingProPlayer`` seeded with the fixture's seed
    (``withhold`` from ``fixture["withhold"]``; ``fixture["react_dry"]``: the digest check of ``--react-dry``).
    The seat's record, inputs and withdrawal sidecar are read from ``paths.records_dataset(match_id)``
    ([records-dataset])."""
    from bloonsim.league import paths
    from bloonsim.league.reacting import ReactingProPlayer
    from bloonsim.players.pro import ProReplayPlayer

    if fixture.get("spec") is not None:  # the arena's seat (``tools/league_lib/arena.py``): a spec, no record
        return make_player(fixture["spec"], gd, int(fixture.get("seed") or 0))
    seat = fixture["seat_row"]
    kind = opp_kind_of(fixture)
    dataset = paths.records_dataset(str(seat["match_id"]))
    # [impose] a base game (validity "base": the record's round starts imposed) plays the recorded ticks
    rt = fixture.get("retime")
    retime = bool(getattr(paths, "PRO_PHASE_RETIME", False)) if rt is None else bool(rt)
    if kind == "pro_recorded":
        return ProReplayPlayer(slot=int(slot), gd=gd, dataset=str(dataset), match_id=str(seat["match_id"]),
                               side=str(seat["side"]), withdrawals=bool(paths.PRO_WITHDRAWALS),
                               send_lag=int(paths.PRO_SEND_LAG_TICKS), send_rtt=_rtt(paths), retime=retime)
    return ReactingProPlayer(slot=int(slot), gd=gd, dataset=str(dataset), match_id=str(seat["match_id"]),
                             side=str(seat["side"]), seed=int(fixture["seed"]), strongest=kind == "pro_strongest",
                             withhold=bool(fixture.get("withhold", False)), dry=fixture.get("react_dry") or None,
                             withdrawals=bool(paths.PRO_WITHDRAWALS), send_lag=int(paths.PRO_SEND_LAG_TICKS),
                             send_rtt=_rtt(paths), retime=retime)


def make_player(spec: Mapping[str, Any], gd: Any, seed: int) -> Any:
    """The player of an arena spec: ``{"kind": "bot", "params", "plan"}`` the league bot (``bots.make_bot``: its
    params are the ``plan.Params`` names and values, an unknown name raises; the plan passed through; no decision
    log); ``{"kind": "script", ...}`` ``league.script.ScriptPlayer``; ``{"kind": "net", "name", "weights": path |
    null}`` ``tools/net_lib/env.NetPlayer`` (``tools/`` on the import path, as the arena has it); ``{"kind": "seat",
    "name", "record", "slot"}`` the pool record's player in his recorded slot as the league's ``pro_reacting``
    fixture has him (:func:`make_opponent`, seeded with ``seed``), or with ``"inputs"`` (a path under the main
    checkout: ``trace.inputs`` JSON of a real session) that slot's inputs open-loop (``ProReplayPlayer``); its facts
    :func:`seat_facts`."""
    kind = spec.get("kind")
    if kind == "net":
        from net_lib.env import NetPlayer

        return NetPlayer(gd, dict(spec), seed)
    if kind == "bot":
        from bloonsim.league.bots import make_bot

        return make_bot("tables", gd, BOT_TOWERS, "fast", seed, {"core": dict(spec.get("params") or {})}, None,
                        spec.get("plan"))
    if kind == "script":
        from bloonsim.league.script import ScriptPlayer

        return ScriptPlayer(gd, spec)
    if kind == "seat":
        f = seat_facts(spec)
        if spec.get("inputs"):  # a real session's opponent: his trace-derived inputs, open-loop
            from bloonsim.players.pro import ProReplayPlayer
            from bloonsim.trace.inputs import load

            acts = load(paths.main_checkout() / str(spec["inputs"]))[0]
            return ProReplayPlayer(acts, int(f["slot"]), gd=gd, side=f["side"],
                                   send_lag=int(paths.PRO_SEND_LAG_TICKS))
        return make_opponent({"seat_row": {"match_id": f["record"], "slot": f["slot"], "side": f["side"]},
                              "seed": int(seed), "opp_kind": "pro_reacting"}, gd, int(f["slot"]))
    raise ValueError(f"player kind {kind!r} is not 'bot', 'script', 'net' or 'seat'")


def seat_facts(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The game facts of a ``seat`` spec: ``{record, slot, map, side, mode, ruleset, towers, powers, last_round,
    won}``. A pool record's (``{"kind": "seat", "record", "slot"}``) from the record (``players.pro.record_slot``;
    towers as played, ``pool.record_towers``; ``won``: the record's winner is this slot, None without one); a real
    session's opponent (``"inputs"``: his derived inputs) carries them in the spec."""
    if spec.get("inputs"):
        return {k: spec.get(k) for k in ("record", "slot", "map", "side", "mode", "ruleset", "towers", "powers",
                                        "last_round", "won")}
    from bloonsim.league.pool import record_towers
    from bloonsim.players.pro import load_records, record_slot

    mid, slot = str(spec["record"]), int(spec["slot"])
    rec = load_records(str(paths.records_dataset(mid)))[mid]
    row, res = record_slot(rec, slot), rec.get("result") or {}
    return {"record": mid, "slot": slot, "map": row["map"], "side": row["side"], "mode": row["mode"],
            "ruleset": row["ruleset"], "towers": record_towers(rec, slot), "powers": list(row["powers"]),
            "last_round": int(res.get("final_round") or 0),
            "won": None if res.get("winner") is None else int(res["winner"]) == slot}


def rc_transit() -> int:
    """[rc-transit] ``league.paths.ROUND_COMPLETE_TRANSIT_TICKS`` (``MatchConfig.round_complete_transit_ticks`` of a
    bot game; 0 = off)."""
    from bloonsim.league import paths

    return max(0, int(getattr(paths, "ROUND_COMPLETE_TRANSIT_TICKS", 0) or 0))


def _rtt(paths: Any) -> int | None:
    """``league.paths.PRO_SEND_RTT_TICKS`` (None: off)."""
    v = getattr(paths, "PRO_SEND_RTT_TICKS", None)
    return None if v is None else int(v)


# ------------------------------------------------------------------------------------------------------------------
# the loop
# ------------------------------------------------------------------------------------------------------------------
def _drive(r: Any, slots: Sequence[Any], n_ticks: int, bot: int, log: list[tuple[int, int, Any]]) -> None:
    """``match.runner.drive_rollout`` for ``n_ticks``, recording the bot's submissions ``(apply tick, seq, action)``."""
    vis = r.config.visibility
    end = r.tick + max(0, int(n_ticks))
    while r.tick < end and not r.over:
        t = r.tick
        for i, s in enumerate(slots):
            if t < s.next_decision_tick:
                continue
            obs = r.observe(i, vis[i], s.last_observed_tick)
            s.last_observed_tick = t
            acts = s.player.act(obs)
            if acts:
                for a in acts:
                    at = land_at(s, t, a)
                    sa = r.submit(i, a, at_tick=at)
                    if i == bot:
                        log.append((at, int(sa.seq), a))
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        nxt = min(min(s.next_decision_tick for s in slots), end)
        r.step(max(1, nxt - t))


def _num(x: Any) -> Any:
    if isinstance(x, bool) or x is None or isinstance(x, (int, str)):
        return x
    try:
        return round(float(x), 1)
    except (TypeError, ValueError):
        return str(x)


def action_row(tick: int, a: Any, types: Mapping[int, str], ok: bool | None) -> list[Any]:
    """``[tick, type, what, a, b, ok]`` of one bot action (design §3)."""
    name = type(a).__name__
    tid = getattr(a, "tower_id", None)
    what: Any = None
    x: Any = None
    y: Any = None
    if name == "PlaceTower":
        what, x, y = a.tower, a.x, a.y
    elif name == "UpgradeTower":
        what, x, y = types.get(int(tid)), tid, a.path
    elif name in ("SellTower", "WithdrawBank"):
        what, x = types.get(int(tid)), tid
    elif name == "SendBloons":
        what, x, y = a.bloonset, bool(a.camo), bool(a.regrow)
    elif name == "ActivatePower":
        what, x, y = a.power, a.x, a.y
    elif name == "SetTargeting":
        what, x, y = types.get(int(tid)), tid, a.mode
    elif name in ("UseAbility", "TowerCommand", "SetAimPoint"):
        what, x = types.get(int(tid)) if tid is not None else None, tid
        y = getattr(a, "slot", None) if name == "UseAbility" else getattr(a, "command", None)
    return [int(tick), name, what, _num(x), _num(y), ok]


def _crash_text(e: BaseException) -> str:
    tb = traceback.format_exc()
    return f"{type(e).__name__}: {e}"[:300] + "\n" + tb[-CRASH_TAIL:]


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s))


def run_game(fixture: Mapping[str, Any], version: Mapping[str, Any], tier: str, log_dir: Path | None,
             keep_log: bool = False) -> dict:
    """Play one game and return its row (``row.build_row``); never raises. ``fixture``: ``pool.fixture`` (plus
    ``dataset``: the dataset path, default the main checkout's); ``log_dir``: where the full decision log is kept
    for a loss or a crash (None: no log file)."""
    from bloonsim.league import row as R

    t0 = time.perf_counter()
    game: dict[str, Any] = {}
    sink: Any = None
    bot: Any = None
    out: dict[str, Any] = {}
    sampler = None
    actions: list[list[Any]] = []
    counts: dict[str, Any] = {}
    opp_stats: dict[str, Any] = {}
    opp_react: dict[str, Any] | None = None
    extra: dict[str, Any] = {}
    forks = None
    crash = None
    log_path: Path | None = None
    pro: Any = None
    try:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.fast import Rollout
        from bloonsim.league.bots import make_bot
        from bloonsim.league.stats import bot_score
        from bloonsim.match.match import new_state
        from bloonsim.match.runner import PlayerSlot, start_players
        from bloonsim.opponent.types import band_key, band_of

        kind = opp_kind_of(fixture)
        seat = fixture["seat_row"]
        gd = load_game_data(None, str(seat["mode"]), str(seat["ruleset"]))
        cfg, game = match_config(fixture, gd)
        b, p = int(game["bot_slot"]), 1 - int(game["bot_slot"])
        if log_dir is not None:
            log_path = Path(log_dir) / f"{_safe(version.get('id'))}__{_safe(fixture['fid'])}__{tier}.jsonl.gz"
        sink = R.ForecastSink(log_path)
        bot = make_bot(str(version.get("bot") or "tables"), gd, cfg.loadouts[b].towers, tier, int(cfg.seed),
                       version.get("params") or {}, sink)
        bot.log_match_id = str(fixture["fid"])
        pro = make_opponent(fixture, gd, p)
        slots = [PlayerSlot(pro, decision_period_ticks=1, reaction_delay_ticks=0) for _ in (0, 1)]
        slots[b] = PlayerSlot(bot, decision_period_ticks=BOT_PERIOD_TICKS, reaction_delay_ticks=REACTION_DELAY_TICKS)
        ms0 = new_state(cfg, gd)
        start_lives = [int(ms0.players[0].lives), int(ms0.players[1].lives)]
        off = LIVES_OFFSET if kind == "pro_recorded" else 0
        if off:  # the survival game: nothing we send ends it (his real lives are read from his events)
            raise_lives(ms0, p, bot)
        r = Rollout(ms0, gd, copy=False, require_native=False)
        for i, s in enumerate(slots):
            bind = getattr(s.player, "bind_match", None)
            if bind is not None:
                bind(r, i)
        start_players(r, (slots[0], slots[1]))
        sampler = R.Sampler(gd, b, real_lives={p: start_lives[p]} if off else None)
        submitted: list[tuple[int, int, Any]] = []
        cap = int(cfg.max_ticks) + CHUNK_TICKS
        while not r.over and r.tick < cap:
            _drive(r, slots, CHUNK_TICKS, b, submitted)
            sampler.sample(r.state)
        ms = r.state
        res = ms.result
        if res is None:
            raise RuntimeError(f"no result at tick {ms.tick} (cap {cap})")
        lives = [int(ms.players[0].lives), int(ms.players[1].lives)]
        if off:
            lives[p] = int(sampler.real_lives(p))
        score, adj = bot_score(res.winner, res.reason, lives, b)
        if off:
            extra["opp_dead_tick"] = sampler.dead_tick(p)
            extra["survival"] = {"alive": lives[b] > 0, "lives_lost": start_lives[b] - lives[b], "econ_share": None,
                                 "score": None}
        elif res.winner == b and lives[p] <= 0:
            extra["opp_dead_tick"] = int(res.tick)
            extra["kill"] = {"round": int(res.round), "tick": int(res.tick), "band": band_key(band_of(int(res.round))),
                             "trusted": None, "confirmed": None}
        mine = {int(x.seq): x for x in ms.action_results if int(x.player) == b}
        types = {tid: v[0] for tid, v in sampler._placed.items()}
        refused_by: dict[str, int] = {}
        for at, seq, a in submitted:
            if type(a).__name__ in _CLICKS:
                continue
            res_a = mine.get(seq)
            ok = None if res_a is None else bool(res_a.accepted)
            if ok is False:
                why = res_a.reason.value if res_a.reason is not None else "unknown"
                refused_by[why] = refused_by.get(why, 0) + 1
            actions.append(action_row(at, a, types, ok))
        rep = bot.report() if hasattr(bot, "report") else {}
        forks = rep.get("forks_run")
        counts = {"decisions": int(getattr(bot, "decisions", 0) or 0),
                  "held_back": int(getattr(bot, "held_back", 0) or 0),
                  "refused": sum(refused_by.values()), "refused_by": dict(sorted(refused_by.items())),
                  **sampler.counts()}
        opp_stats = dict(pro.stats())
        opp_react = opp_stats.pop("react", None)
        if off:  # his engine lives with the offset (the offset device's own check)
            opp_stats["lives_engine"] = int(ms.players[p].lives)
        out = {"score": score, "adjudicated": adj, "reason": res.reason, "end_round": int(res.round),
               "end_tick": int(res.tick), "lives": [lives[b], lives[p]], "digest": r.digest()}
    except Exception as e:  # noqa: BLE001 - a game never raises: a crash row
        crash = _crash_text(e)
        if pro is not None and opp_react is None:
            try:
                opp_react = (pro.stats() or {}).get("react")
            except Exception:  # noqa: BLE001
                pass
    finally:
        if bot is not None:
            from bloonsim.league.bots import close_bot

            if forks is None:
                try:
                    forks = (bot.report() or {}).get("forks_run")
                except Exception:  # noqa: BLE001
                    pass
            close_bot(bot)
    wall = time.perf_counter() - t0
    keep = crash is not None or float(out.get("score", 0.0)) < 0.5 or bool(keep_log)
    log_str = None
    if sink is not None:
        if keep and log_path is not None:
            sink.close()
            log_str = str(log_path)
        else:
            sink.discard()
    try:
        return R.build_row(version=version, fixture=fixture, tier=tier, game=game, score=out.get("score"),
                           adjudicated=bool(out.get("adjudicated", False)), reason=out.get("reason"),
                           end_round=out.get("end_round"), end_tick=out.get("end_tick"), lives=out.get("lives"),
                           digest=out.get("digest"), sampler=sampler, actions=actions, counts=counts,
                           fc=sink.fc if sink is not None else [], opp_stats=opp_stats, forks=forks, wall_s=wall,
                           log=log_str, crash=crash, opp_react=opp_react,
                           decisions=sink.defence if sink is not None else (), **extra)
    except Exception as e:  # noqa: BLE001 - the row itself failed: a bare crash row
        return R.build_row(version=version, fixture=fixture, tier=tier, game=game, wall_s=wall,
                           crash=(crash + "\n" if crash else "") + _crash_text(e))


# ------------------------------------------------------------------------------------------------------------------
def hash_seed_problem() -> str | None:
    """None when string hashes are fixed (``sys.flags.hash_randomization == 0``: ``PYTHONHASHSEED=0`` in effect), else
    why not. Under ``python3 -I`` (or ``-E``) the variable is ignored and hashes are random: the runner starts games
    with ``version.game_cmd`` / ``game_env`` for that reason."""
    if sys.flags.hash_randomization:
        return (f"HashSeedError: sys.flags.hash_randomization is {sys.flags.hash_randomization} (PYTHONHASHSEED "
                f"{os.environ.get('PYTHONHASHSEED')!r}; ignored under -I / -E): a league game needs fixed string hashes "
                "to replay (the runner, throughput and smoke start games with PYTHONHASHSEED=0 and without -I; "
                "--allow-hash-seed plays anyway)")
    return None


def default_out(version: Mapping[str, Any], tier: str) -> Path:
    return paths.path(paths.GAMES, str(version.get("id")), f"{tier}.jsonl")


def main(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py game --fid FID --version ID --tier TIER [--out FILE] [--log-dir DIR]
    [--opp-kind KIND] [--react-dry read|none]``: play one game and append its row. Exit 0 when the row was written (a
    crash row too), 1 when it could not be. ``--opp-kind`` overrides the fixture's; ``--react-dry`` is the
    open-point check of ``DESIGN_OPPONENT.md`` §7.2 (the reacting seat reads but never acts / neither reads nor acts:
    equal digests mean the readings leave the live match untouched)."""
    from bloonsim.league import row as R
    from bloonsim.league.bots import TIERS
    from bloonsim.league.reacting import KINDS

    ap = argparse.ArgumentParser(prog="tools/league.py game", description="Play one league game, append its row.")
    ap.add_argument("--fid", required=True)
    ap.add_argument("--version", required=True, help="a version id, or 'worktree' (this working tree)")
    ap.add_argument("--tier", required=True, choices=sorted(TIERS))
    ap.add_argument("--out", default=None, help="the games file (default games/<version id>/<tier>.jsonl)")
    ap.add_argument("--bot", default=None, choices=("tables",), help="with --version worktree: the core")
    ap.add_argument("--log-dir", default=None, help="the decision log of a loss / crash (default: logs/<version>, "
                                                    "or <out dir>/logs with --out)")
    ap.add_argument("--opp-kind", default=None, choices=KINDS, help="the opponent kind (overrides the fixture's)")
    ap.add_argument("--react-dry", default=None, choices=("read", "none"),
                    help="check only: the reacting seat reads but never acts (read) / neither reads nor acts (none)")
    ap.add_argument("--keep-log", action="store_true",
                    help="keep the decision log of a won or drawn game too (the smoke check reads it)")
    ap.add_argument("--core", default=None,
                    help="with --version worktree: a JSON object of RuleCoreV2 fields over the defaults (the smoke's "
                         "check of a switch; the version id carries them)")
    ap.add_argument("--allow-hash-seed", action="store_true",
                    help="play although the hash seed is not fixed (PYTHONHASHSEED=0 in effect); never for a row "
                         "that counts")
    a = ap.parse_args(list(argv) if argv is not None else None)
    fixture: dict[str, Any] = {"fid": a.fid, "seat": R.seat_of_fid(a.fid), "seed": None}
    fixture["opp_kind"] = a.opp_kind or R.opp_kind_of_fixture(fixture)
    version: dict[str, Any] = {"id": a.version, "bot": a.bot}
    crash = None
    try:
        hs = hash_seed_problem()
        if hs is not None and not a.allow_hash_seed:
            raise RuntimeError(hs)
        version = resolve_version(a.version, a.bot, json.loads(a.core) if a.core else None)
        from bloonsim.league import pool as P

        pool = P.load_pool()
        fixture = dict(P.fixture(pool, a.fid))
        if (fixture.get("seat_row") or {}).get("p_only"):  # [pool-roles] the ladder's seat, never a league game
            raise RuntimeError(f"{a.fid}: {fixture['seat_row']['p_only']}")
        fixture["dataset"] = (pool.get("dataset") or {}).get("path")
        fixture["opp_kind"] = a.opp_kind or R.opp_kind_of_fixture(fixture)
        fixture.setdefault("seat", R.seat_of_fid(a.fid))
        if a.react_dry:
            fixture["react_dry"] = a.react_dry
    except Exception as e:  # noqa: BLE001 - a crash row
        crash = _crash_text(e)
    out = Path(a.out) if a.out else default_out(version, a.tier)
    if a.log_dir:
        log_dir = Path(a.log_dir)
    elif a.out:
        log_dir = out.parent / "logs"
    else:
        log_dir = paths.path(paths.LOGS, str(version.get("id")))
    if crash is None:
        row = run_game(fixture, version, a.tier, log_dir, keep_log=bool(a.keep_log))
    else:
        row = R.build_row(version=version, fixture=fixture, tier=a.tier, crash=crash)
    try:
        R.append_row(out, row)
    except Exception as e:  # noqa: BLE001
        print(f"game {a.fid}: could not write {out}: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    lives = row.get("lives") or [None, None]
    react = row.get("opp_react") or {}
    print(f"game {row['fid']} {row['version']} {a.tier} vs {row['opp_kind']}: {row['result']} ({row['reason']}) "
          f"round {row['end_round']} lives {lives[0]}-{lives[1]} forks {row['forks']} wall {row['wall_s']} s"
          + (f" react {react.get('type')} triggers {len(react.get('triggers') or [])} bursts "
             f"{len(react.get('bursts') or [])} reads {react.get('forks')}" if react else "")
          + f" digest {str(row.get('digest'))[:16]} hash_randomization {sys.flags.hash_randomization} -> {out}"
          + (f"\ncrash: {row['crash']}" if row.get("crash") else ""))
    return 0


__all__ = ["BOT_PERIOD_TICKS", "BOT_POWERS", "CHUNK_TICKS", "BOT_TOWERS", "DEFAULT_OPP_KIND","END_PAD_TICKS",
           "LIVES_OFFSET", "REACTION_DELAY_TICKS", "action_row", "bot_powers_for", "bot_towers_for", "main",
           "make_opponent", "make_player", "match_config", "seat_facts", "opp_kind_of", "resolve_version", "run_game", "worktree_version"]
