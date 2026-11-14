"""Where the league keeps its data: ``game_data/league/`` of the MAIN checkout, also when the code runs from a
worktree under ``<main>/wt/`` (every version's game process writes into the same league).

The constants are names relative to :func:`league_dir`; :func:`path` joins them.
"""

from __future__ import annotations

from pathlib import Path

from bloonsim.trace.dataset_tables import PRO_ROOMS_EXACT

#: pool/pool.json (seats), written by ``pool``
POOL = "pool"
#: queue/<UTC stamp>-<version id>.json, one per submitted challenger
QUEUE = "queue"
#: versions/<version id>.json
VERSIONS = "versions"
#: games/<version id>/<tier>.jsonl, one game row per line
GAMES = "games"
#: logs/: full decision logs kept for a loss or a crash
LOGS = "logs"
#: positions/: the seat-takeover positions (M1)
POSITIONS = "positions"
#: reference.json: the winners' per-round ranges
REFERENCE = "reference.json"
#: champion.json: the current champion
CHAMPION = "champion.json"
#: history.jsonl: one line per promotion
HISTORY = "history.jsonl"
#: REPORT.md
REPORT = "REPORT.md"
#: cores: one integer, the cores the league may use (0 pauses it)
CORES = "cores"
#: validity.json: the opponent validity run (pro against pro, ``docs/league/DESIGN_OPPONENT.md`` §3)
VALIDITY = "validity.json"
#: a version's pinned worktree is ``<main checkout>/wt/<PINNED_PREFIX><version id>``
PINNED_PREFIX = "v-"
#: the pro seats (``game.make_opponent``: recorded and reacting) play the bank withdrawals inferred from the record's
#: cash samples (the sidecars ``<dataset>/withdrawals/<id>.json`` of ``trace.withdrawals``); False: none
PRO_WITHDRAWALS = True
#: a replayed pro seat's recorded ``SendBloons`` inputs are submitted this many engine ticks after their recorded tick
#: (``ProReplayPlayer`` / ``ReactingProPlayer`` via ``game.make_opponent``, and ``trace.propos.replay_record`` by
#: default): in the game the bloons reach the other field about 8-10 ticks after the sender's click. Only recorded
#: sends shift (placements, upgrades, sells, targeting, powers keep their ticks; a reacting seat's own and the bot's
#: sends are not touched). 0 = off. 10: the best summed survive agreement of rounds 6-20 in the validity base run over
#: 0, 6, 8, 9, 10, 12 (``tools/validity_base.py --send-lag N``, 116 records, 2026-11-13; 9 was within one seat).
PRO_SEND_LAG_TICKS = 10
#: [recv-tick] a replayed pro seat's recorded input that carries ``tick_recv`` (replay records v7: a ``SendBloons`` or a
#: cross-field power, its relay time read on the RECEIVER's game clock) is submitted at ``tick_recv`` + this many
#: ticks (the transit left after the receiver's clock); an input without ``tick_recv`` keeps
#: :data:`PRO_SEND_LAG_TICKS`. None = ignore ``tick_recv`` (the constant lag for every send). Fitted with
#: ``tools/probe_lag.py run --send-rtt 0`` / ``resid`` (record leak tick - sim leak tick of untouched sent bloons): 7 =
#: the rounded median over the 116 pool records (2026-11-13, rounds 1-10, n 49 pairs, mean 6.1, sd 10.7, slope on
#: cross - stamp -0.15; v7 records in ``wt/lives-dx/tmp_check/ds7``).
PRO_SEND_RTT_TICKS: int | None = 7
#: [retime] a replayed pro seat's recorded inputs are played on the simulator's round clock: an input of record round r
#: (the last round whose recorded start is at or before its due tick) is due at the tick the simulator's round r started
#: plus its offset into the record's round r, and not before that round starts; inputs before round 1 keep their ticks;
#: order is kept (``ProReplayPlayer`` [retime], via ``game.make_opponent``). The simulator's fields clear sooner than
#: the record's, so its rounds start 100-530 ticks earlier and the recorded ticks fall behind. Off where the record's
#: round starts are imposed (``trace.propos.replay_record``, ``tools/probe_deaths.py --impose``,
#: ``tools/probe_rounds.py``). False = the recorded (due) ticks. ``tools/validity_base.py --retime on|off`` overrides it.
PRO_PHASE_RETIME = True
#: [rc-transit] in bot games (league ``game.match_config``, ladder ``tools/ladder_lib/game.py::setup_game``) the guest
#: field's round-complete message reaches the host this many ticks after the guest's field clears
#: (``MatchConfig.round_complete_transit_ticks``). 10 = the median over the 89 ZOMG records of (the host's 4.0 s
#: schedule tick - the guest's event-14 stamp), per-record medians median 10, p10 -3, p90 24
#: (``tools/probe_diverge.py clears``, 2026-11-13). 0 = off (the next tick). Base games (both seats replayed:
#: ``validity.run_match`` "base", ``tools/probe_diverge.py``) impose the record's round starts instead and play the
#: inputs on the recorded ticks (``PRO_PHASE_RETIME`` off for them only).
ROUND_COMPLETE_TRANSIT_TICKS = 10
#: the manual-aim towers: their recorded pointer aims replayed open loop pop far less than the real game. The list the
#: two switches below are made of, and the one the reports name; no reader decides with it directly.
POOL_EXCLUDE_TOWERS: tuple[str, ...] = ("DartlingGun", "MortarTower")
#: [pool-roles] a seat's two kinds of use, switched apart. A pool seat is the bot's chair: the pro who sat in it is P,
#: the other slot the opponent.
#: ``POOL_EXCLUDE_TOWERS_AS_OPPONENT``: every use that SIMULATES a seat's own recorded play and trusts the result: the
#: opponent of a pool seat (his recorded inputs replayed against the bot; ``pool.seat_excluded``), the validity run and
#: its bands (``validity.pool_records`` via ``pool.excluded_towers``), the league's base / reference games and
#: reacting-seat fits (over the league seats and ``validity.pool_records``), the takeover positions
#: (``takeover.unusable_reason``), ``tools/probe_cash.py`` / ``tools/probe_diverge.py``. A record with such a tower in
#: either seat is in none of these.
#: ``POOL_EXCLUDE_TOWERS_AS_P``: the ladder's P seat, judged from the record (``LadderParams.P_SOURCE`` "record"). ()
#: (2026-11-13, the coordinator): a Dartling / Mortar pro whose opponent holds none enters as a P seat only
#: (``pool["p_seats"]``, ``p_only``): the ladder plays and judges it, the league skips it (``pool.schedule`` without
#: ``ladder``), and its run P (his own aims replayed open loop) is untrusted (``ref.untrusted_slots``) and never fills a
#: quantity.
POOL_EXCLUDE_TOWERS_AS_P: tuple[str, ...] = ()
POOL_EXCLUDE_TOWERS_AS_OPPONENT: tuple[str, ...] = POOL_EXCLUDE_TOWERS
#: records that used the lobby's random-roll ("lottery") 4th tower slot are left out of the pool for the bot's games
#: (``pool.build_pool``). False: they are in, the pro seat plays his 4 towers (``pool.record_towers``) under
#: ``MatchConfig.lottery_tower`` and the bot keeps its 3. Validity's games always play the 4 towers.
POOL_EXCLUDE_LOTTERY = False
#: [pool-rooms] the arena rooms whose records enter the pool (``pool.build_pool``): a record enters only when its room
#: name (the record's ``room.name``, recorder v8 / the replay file's metadata) is exactly one of these strings (case
#: and spelling as the data names them: ``"ZOMG"`` is the ZOMG Superdome room; ``"ZOMG_Club"``, ``"BFB"``,
#: ``"BFB_Club"``, ``"Current_Tournament"`` are other rooms and do not match). A record without a room name is left
#: out while the filter is on (its own skip reason). () = no room filter beyond the pro selection's own (which is
#: [zomg-only] the same exact-name set). Owner 2026-11-13: only ZOMG-arena matches are the pro pool. The one
#: definition is ``dataset_tables.PRO_ROOMS_EXACT``.
POOL_ROOMS: tuple[str, ...] = PRO_ROOMS_EXACT
#: [records-dataset] the dataset the pro seats' records, inputs and withdrawal sidecars are loaded from: a folder name
#: under ``<main checkout>/game_data/datasets/`` (an absolute path is taken as is). The pool (its ids, the screening
#: facts: ``positions_v6``, fidelity) stays on the pool's own dataset; a record is played from this folder when it holds
#: the record (``matches.jsonl``) and ``inputs/<id>.json``, else from the pool's dataset (counted in
#: :data:`RECORDS_FALLBACK`). ``real_matches_v7``: the extractor-version-7 re-extraction of the same replay files
#: (inputs carry ``tick_recv``, :data:`PRO_SEND_RTT_TICKS`). None = the pool's dataset for every record.
#: ``tools/validity_base.py --dataset DIR`` overrides it. ``real_matches_v8`` (2026-11-13, retime): extractor
#: version 8, the Knock Out's victim tower named by his placement ordinal ([opp-ref]); otherwise as v7.
#: ``real_matches_v9`` (2026-11-13, sim-audit): extractor version 9, every event-31 pickup per seat (``collects``:
#: ``players.pro`` rule (n) replays them instead of the player's own clicks); withdrawal sidecars as v8's.
#: ``real_matches_v10`` (2026-11-13, sim-audit 3): extractor version 10, the Temple's sacrifice echoes (event 16
#: after a Temple Of The Monkey God upgrade) and the receiver's overclock echoes (event 30 on the other client's
#: tower) dropped instead of refused as SellTower / TowerCommand inputs; otherwise as v9; sidecars as v9's.
#: ``real_matches_v11`` (2026-11-13, sim-audit 3): extractor version 11, [clock-stall] a message whose stamp on a
#: stalled client clock lay past the next GT's game time is stamped on the resumed clock (24 of the 89 probe records
#: move, DUEFYPH's round-1 start 458 -> about 359); otherwise as v10; sidecars as v10's.
#: ``real_matches_v12`` (2026-11-13, sim-audit 6): extractor version 12, [end-tick] ``result.end_tick`` (the message
#: that ended the match; a surrender / disconnect stops there: ``validity.record_end_tick``) and [modified-client]
#: ``modified_client`` (``dataset_tables.modified_client``: DUEKSOE seat 0, left out of the pool and the probe);
#: every other field and every inputs file as v11's (310 records); sidecars as v11's.
#: ``real_matches_v13`` (2026-11-13, ladder-rec): extractor version 13, [ledger] the cash fields from the
#: record-side cash rules (``replay.ledger``): send ``cost`` with CamoCostMod / RegenCostMod, ``cash_before`` /
#: ``income_before`` moved by pickups, round-start tower pay, the opponent's cash multipliers, economy powers, the
#: village aura, bank sales and withdrawals; ``bananas`` values x CollectableIncomeMul. Every inputs file equal to
#: v12's (310 records); sidecars as v12's.
#: ``real_matches_v14`` (2026-11-13, ladder-rec round 4): extractor version 14 ([ledger] the withdrawal inference
#: behind ``cash_before``: stamp jitter, a bank emptied below its rule balance). Inputs and sidecars as v13's.
#: ``real_matches_v15`` (2026-11-13, ladder-rec round 5): extractor version 15 ([leak-reports] the Salted Wounds
#: victim's leak reports, event 63). Inputs and sidecars as v14's.
#: ``real_matches_v16`` (2026-11-13, ladder-rec round 6): extractor version 16 ([ledger] behind ``cash_before``: a
#: bank sale's balance off its interval's midpoint is no withdrawal; [bank-stamp] a withdrawal with a stamp beside
#: it). Inputs and sidecars as v15's.
#: ``real_matches_v17`` (2026-11-13, sim-audit round 10): extractor version 17 ([bank-swap] behind ``cash_before``:
#: the low bound of a bank weapon swapped in mid-round holds the deposit on the tick after the swap). Inputs and
#: sidecars as v16's.
#: ``real_matches_v18`` (2026-11-13, sim-audit round 12): extractor version 18 ([bank-cycle] behind ``cash_before``: a
#: bank's deposits one ``ceil(window / MaxShots * 60) + 1``-tick cycle apart). Inputs and sidecars as v17's.
PRO_RECORDS_DATASET: str | None = "real_matches_v18"
#: [base-replay] the positions folder (under the pool's dataset) the pool screening (``pool.screen_records``: the seat
#: fidelity), ``reference.json`` (the winner rows) and the takeover positions (``takeover``: the rows at S and E)
#: read. ``"positions_v6"``: the resync replay of 2026-11-06 (SetCash / SetLives mirror). ``"positions_v18_base"``
#: (``tools/build_positions.py`` with ``trace.positions.BASE_REPLAY``, 2026-11-13, core ABI 21): the league's base
#: game of the v18 records; with it the pool's fidelity >= 0.4 holds 18 records (the [local-lives] check; 17 of the
#: current 31: a seat that dies early in the base game fails its unreached rows), so the switch waits for the
#: coordinator.
POOL_POSITIONS: str = "positions_v6"
#: the match ids :func:`records_dataset` sent back to the pool's dataset in this process (not in the records dataset)
RECORDS_FALLBACK: set[str] = set()


def datasets_dir() -> Path:
    """``<main checkout>/game_data/datasets``."""
    return main_checkout() / "game_data" / "datasets"


def records_dir() -> Path | None:
    """The folder of :data:`PRO_RECORDS_DATASET` (None when it is None or empty)."""
    v = PRO_RECORDS_DATASET
    if not v:
        return None
    p = Path(str(v))
    return p if p.is_absolute() else datasets_dir() / p


def missing_reason(d: Path, match_id: str) -> str | None:
    """None when ``d`` holds ``inputs/<id>.json`` and the record in ``matches.jsonl``, else why not."""
    from bloonsim.trace.dataset import INPUTS_DIR

    if not (Path(d) / INPUTS_DIR / f"{match_id}.json").is_file():
        return "no inputs file"
    from bloonsim.players.pro import load_records

    try:
        return None if str(match_id) in load_records(str(d)) else "not in matches.jsonl"
    except (OSError, ValueError) as e:
        return f"matches.jsonl unreadable ({type(e).__name__})"


def holds_record(d: Path, match_id: str) -> bool:
    """``d`` holds ``inputs/<id>.json`` and the record in ``matches.jsonl``."""
    return missing_reason(d, match_id) is None


def records_dataset(pool_dataset: str | Path | None, match_id: str) -> Path:
    """[records-dataset] The directory a pool record's record, inputs and withdrawal sidecar are loaded from: the
    :data:`PRO_RECORDS_DATASET` folder when it is set and holds the record (:func:`holds_record`), else
    ``pool_dataset`` (None / "": the default dataset); a fallback while the constant is set is added to
    :data:`RECORDS_FALLBACK`."""
    d = records_dir()
    if d is not None and holds_record(d, str(match_id)):
        return d
    if d is not None:
        RECORDS_FALLBACK.add(str(match_id))
    if pool_dataset:
        return Path(pool_dataset)
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(default_dataset_dir())


def records_dataset_facts(match_ids: list[str] | tuple[str, ...] | set[str]) -> dict:
    """``{name, path, manifest_sha256, records, fallback, fallback_ids}`` of :data:`PRO_RECORDS_DATASET` over
    ``match_ids`` (``records``: how many it holds; None facts when the constant is None)."""
    d = records_dir()
    if d is None:
        return {"name": None, "path": None, "manifest_sha256": None, "records": 0, "fallback": 0,
                "fallback_ids": []}
    from bloonsim.trace.dataset import MANIFEST, sha256_file

    why = {str(m): missing_reason(d, str(m)) for m in sorted(match_ids)}
    miss = [f"{m} ({r})" for m, r in why.items() if r is not None]
    man = d / MANIFEST
    return {"name": str(PRO_RECORDS_DATASET), "path": str(d),
            "manifest_sha256": sha256_file(man) if man.is_file() else None, "records": len(why) - len(miss),
            "fallback": len(miss), "fallback_ids": miss}


def main_checkout() -> Path:
    """The main checkout: of the repository roots above this file (``trace.dataset.repo_roots``, nearest first) the
    one whose ``.git`` is a directory (a worktree's ``.git`` is a file), else the outermost."""
    from bloonsim.trace.dataset import repo_roots

    roots = repo_roots(Path(__file__))
    for r in roots:
        if (r / ".git").is_dir():
            return r
    return roots[-1] if roots else Path.cwd()


def league_dir() -> Path:
    """``<main checkout>/game_data/league`` (not created here)."""
    return main_checkout() / "game_data" / "league"


def path(*parts: str) -> Path:
    """``league_dir()`` joined with ``parts`` (e.g. ``path(POOL, "pool.json")``)."""
    return league_dir().joinpath(*parts)
