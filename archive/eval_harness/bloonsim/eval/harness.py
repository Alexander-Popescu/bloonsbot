"""Adversarial evaluation harness: randomised, stratified matches on the strict C++ pool, Elo with confidence
intervals, SPRT stopping and exploitability summaries.

``evaluate(EvalConfig(bot="search", opponent="br"))`` plays the evaluated bot against an opponent kind in
batches of complete map x side blocks on :func:`bloonsim.match.pool.run_matches` (C++ engine, a Python tick fails
the run) until the SPRT decides or ``max_games`` is reached, and returns a JSON-able summary;
:func:`to_markdown` formats it. CLI: ``tools/evaluate.py``.

Player specs (bot and opponent, :func:`parse_spec`)
---------------------------------------------------

* ``meta``, ``easy``, ``scripted:<strategy>[,k=v...]`` -- a ``ScriptedPlayer`` (``<strategy>``: ``meta``, ``easy``,
  ``pool:<name>`` for ``tests/ws7/strategies``, or a JSON path; options ``build_until_round``, ``rushes``);
  scripted mirrors are a smoke test, not a yardstick;
* ``search[:<preset>][@<behaviour>]`` -- the decision player (``SearchPlayer``), preset string of
  ``decision.config.preset`` (``search:anytime,kill_finder_forks=8``), and after the last ``@`` the behaviour file
  of ``decision/behaviours/<behaviour>.json`` (or a path) the player decides with (``search:anytime@test_alt``;
  default ``default``); ``behaviour=<name>`` inside the preset means the same. ``EvalConfig.behaviour`` /
  ``--behaviour`` sets it for a bot spec without its own ``@`` (:attr:`EvalConfig.bot_spec`); ``loadout=map``
  inside the preset is a player param, not a ``SearchConfig`` field: the job's loadout for that player is the
  per-map choice of :mod:`bloonsim.decision.loadouts` (``search:default,behaviour=pro,loadout=map``; the strategy's
  tower list when the table has no row for the map) and the player plays it; without it every job is as before;
  ``line=<path>`` / ``line=pro_full:<match_id>/<slot>`` (:func:`split_line`) is a player param too: the player plays
  that stored line on every map with its scheduled rushes and brings its towers (``eval/players.py``);
* ``br[:killfinder|greedy|external][,k=v...]`` -- the best-response rusher (an eco line plus a kill finder
  aimed at the bot's board, :class:`bloonsim.eval.players.BestResponsePlayer`): ``killfinder`` (default) is the
  exact finder of ``decision.killfinder`` (options: ``SearchConfig`` overrides such as ``kill_finder_forks=12``),
  ``greedy`` the no-simulation fallback stub;
* ``exploiters`` / ``exploiters:<name>`` / ``exploiters:@<tag>`` -- a saved opponent configuration from
  ``bloonsim/eval/exploiters.json`` (schema 2: rows with ``spec``, ``tags``, ``champion_id``, ``stats``; all
  members, or the members of a tag in name order: one drawn per game from the game's seed; the summary's
  ``versions.opponent`` names the member list and its sha16). ``br`` specs also take the exploiter params of
  :mod:`bloonsim.eval.exploit` (``genome=``, ``bank_until=``, ``trigger=`` ...);
* ``mixture:<name>`` / ``mixture:<path>`` -- a weighted pool draw (``bloonsim/eval/mixtures/<name>.json``,
  :mod:`bloonsim.eval.mixture`): its members in sorted name order, member ``k`` of game ``i`` drawn by one extra
  ``rng.random()`` after the draws of the ``exploiters`` path against the cumulative weights of the game's map
  (map, side, seed and jitter equal the ``exploiters`` game of the same index); ``versions.opponent`` names the
  mixture file's sha16 and the member list's;
* ``replay:<path>`` -- replay-driven opponent (interface stub, ``players.ReplayPlayer``);
* ``pro[:<match_id>/<slot>][,k=v...]`` -- one recorded pro slot's inputs replayed open loop
  (:class:`bloonsim.players.pro.ProReplayPlayer`) from the real-match dataset (``EvalConfig.dataset`` /
  ``--dataset``, default ``trace.dataset.default_dataset_dir()``). Without a match id each game samples one candidate
  slot of its map (:func:`bloonsim.players.pro.pro_candidates`: ``dataset_tables.pro_slots``, both slots of a match)
  from the game's match seed (an rng of its own: the other draws are unchanged), preferring the slots recorded on the
  map side the opponent has in that game; when the chosen slot was recorded on the other side the game's
  ``map_sides`` are swapped so the pro plays its own side (placements are side-local, the masks differ). With a match
  id every game of that record's map plays it (another map: ``PoolError``). A map without a candidate fails the run
  with a ``PoolError`` naming the map. The loadout (towers, and its recorded powers under the game's rules; option
  ``powers=0``: none) and the rules (mode / ruleset, unless ``--mode`` / ``--ruleset``) are the record's; the rest of
  the match configuration is the harness's own (the record's lives / cash samples are not reproduced). The pro acts every tick with no reaction delay (its recorded
  ticks already carry the human's timing; the opponent's jitter draws are still made, so every other draw is as
  before) unless ``jitter=1``; options ``max_defer_s`` (10), ``queue_retry_ticks`` (60), ``collect`` (1: click its
  own settled pickups, recorded banana pulls skipped), ``ace_phase`` (1: the Ace's re-path bursts fire on their
  plane's phase, ``players/pro.py`` rule (i); 0: at the recorded ticks). Every game record carries ``pro_match_id``, ``pro_slot``,
  ``pro_name``, ``pro_rank``, ``pro_side`` and the player's counters (``pro_stats``); the summary's ``pro`` block and
  its markdown line count the distinct records used;
* ``proline[:<match_id>/<slot>][,k=v...]`` -- the reacting pro: the record is drawn exactly as for ``pro`` (:func:`pro_game`: the seeded candidate of the map and side, the side
  swap, the record's rules, loadout and powers; option ``powers=0``: none), and the opponent is the decision player
  ``search:defence_only,line=pro_full:<match_id>/<slot>`` (option ``preset=<name>`` replaces ``defence_only``): the
  slot's full recorded line (``decision.prolines.full_line``: every place / upgrade / sell / target step at its
  recorded round and cash, the reactive steps dropped, the eco windows, the recorded rush events as scheduled rushes)
  as its spend prior, with its scheduled rushes; the finders buy the fixes. The line file
  (``decision/plans/pro_full/<match>_<slot>.json``) is built when the job is built if it is missing. The opponent
  keeps the harness's jitter draws (a decision player, not recorded ticks). Every game record carries
  ``pro_match_id``, ``pro_slot``, ``pro_name``, ``pro_rank``, ``pro_side``, ``pro_mode`` / ``pro_ruleset`` and
  ``pro_line`` (no ``pro_stats``); the summary's ``pro`` block counts its games under ``lines``;
* ``<module>:<function>`` -- any ``PlayerSpec`` factory ``fn(spec, gd)`` (its player needs ``cfg.towers``).

Randomisation (per game ``i``, all drawn from ``numpy.random.SeedSequence([seed, i])``)
-------------------------------------------------------------------------------------

* the match seed;
* per player: decision period ``U{period}`` ticks, first decision ``U[0, period)`` (phase), reaction delay
  ``U{delay}`` ticks (one value per match: the pool stamps every action of a player with the same delay);
* map and side by stratification: game ``i`` is cell ``i mod 2M`` of the ``M`` maps x 2 sides, so every complete
  block of ``2M`` games has each map x side once;
* observation latency ``UnknownsConfig.network_latency_s`` from ``latency_s`` when it is not (0, 0); the C++ pool
  refuses configurations it cannot run (``PoolError`` "config"), never falls back silently;
* observation noise (``EvalConfig.obs_noise`` / ``obs_noise_opponent``, off by default; :mod:`bloonsim.eval.noise`):
  drawn per (match seed, side) inside the player's ``NoisyPlayer``, stamped in the game record's ``noise``.

Outcomes of game ``i`` depend only on ``(seed, i)`` and the specs, never on the batch size or worker count; the
SPRT is evaluated after each batch, so where it stops depends on ``batch`` (and ``max_games``).

Ablation (``ablate="vuln_finder=0;kill_finder=0"``, ``"belief=ledger"``, ``"checkpoint_reserve=1"``,
``"b:spend.kill_save_payouts=0"``; decision-player bots only): every game is played by the bot and by each variant
(the bot with that variant's ``SearchConfig`` overrides; a ``b:<param>`` key overrides a behaviour parameter, an
alias field name after ``b:`` is accepted and resolved to its dotted parameter; variants separated by ``;``) on
identical draws (seed, map, side, jitter, opponent). A pair is a win for the variant when it scored more on that
game, a loss when less, a draw when equal; the pair Elo, its interval and the SPRT are computed on the pairs (a
paired comparison through a common opponent, not a direct match), plus the mean score difference with a normal 95%
interval.

Rules (``EvalConfig.mode`` / ``ruleset``, ``--mode`` / ``--ruleset``): None = the ``MatchConfig`` defaults (Assault /
FreePowerups_BoostsOnly, every result before 2026-10-31), a ``pro`` game its record's own. Each game is checked with
``match.match.validate_config`` under its rules' GameData when its job is built (``PoolError`` "config" naming the
rules); a batch with several rules runs ``run_matches`` once per rules (:func:`run_grouped`). Every game record has
``mode`` / ``ruleset``, the summary ``rules`` (``"<mode>/<ruleset>" -> games``) and the markdown header names them.
The bot's powers: the rules' forced set when they force one (BoostsOnly: as before), else ``EvalConfig.bot_powers``
(``--bot-powers a,b,c`` / ``none``; default :data:`BOT_POWERS`, the three its PowerPolicy uses); stamped per game
(``bot_powers``) and counted in the summary / header.

A game that reaches the round / tick limit is adjudicated (``adjudicate="lives"``: more lives wins, equal lives is a
draw; ``"draw"``: every limit is a draw).

Scorecard (``EvalConfig.score_round`` / ``--score-round R``; off by default, records byte-equal without it): the win
does not separate bots against an opponent that never reacts (the ``pro`` replay), so each game record gets
``scorecard``: ``{"score_round": R, "round", "tick", "ended_before", "bot": {...}, "opp": {...}}``, both seats' state
at the first tick of round R (``match.pool.scorecard_of``: ``alive``, ``lives``, ``cash``, ``income`` per round,
``tower_value`` = cash paid for the placed towers and their upgrades, ``towers``, ``tiers``); a game that ended before
R is scored on its final state (``ended_before: true``, ``round`` = its end round). The summary's ``scorecard``
(:func:`scorecard_summary`, the variants' too) has the survival at R over all games, per seat the games it ended
dead before R, and the mean / median of every field's bot-minus-opponent difference over the games with both seats
alive at R (that n stated: an early rush kills a replayed pro that cannot react, so the opponent is often dead by
R); an ablation's ``scorecard_pairs`` (:func:`scorecard_pairs`) counts the pairs where the variant
is better / equal / worse on survival and on the income difference. The markdown has one table per bot and one
pairs line per variant. The intended pairing is a bot that does not rush (``SearchConfig.attack=False``: preset
``defence_only`` or ``attack=0`` in the bot spec) against ``pro``, so the pro's recorded sends arrive on schedule:
the scorecard's measure is the bot at ``attack=0`` vs the pro's recorded sends at round 14.

Version stamps (:func:`versions_of`, :func:`game_versions`): the summary's ``versions`` block names the bot's
behaviour (name, hash, registered ``champion_id`` of ``decision/champions.json``), its compute and opponent-model
hashes and ``decider_hash`` (``Decider.hashes``), the engine stamp and the code commit; every game record carries
the same hashes for the bot as it actually played (its jittered reaction delay is a compute field, so the record's
``compute_hash`` is the one in that game's decision log). Opponents that are decision players (``search`` specs)
are stamped too; other kinds name their spec only.
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import json
import math
import subprocess
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
from bloonsim.eval.stats import SPRT, WDL, Z95, elo, fmt_elo, fmt_rate, quantiles, rate

FACTORY = "bloonsim.eval.players:player"
EXPLOITERS = Path(__file__).with_name("exploiters.json")
#: the five competitive maps of the strategy docs
COMPETITIVE_MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")
TICKS_PER_S = 60
SCRIPTED_SHORT = ("meta", "easy")
#: the bot's default powers under rules that force none: the ones its PowerPolicy knows how to use
BOT_POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")


# ----------------------------------------------------------------------------------------------------------------
# configuration
# ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class Jitter:
    """Per-player randomisation ranges (inclusive integer tick ranges; ``latency_s`` uniform)."""

    period: tuple[int, int] = (4, 8)
    phase: bool = True
    delay: tuple[int, int] = (0, 12)
    latency_s: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True, slots=True)
class EvalConfig:
    bot: str = "search"
    opponent: str = "meta"  # [W10] the best-response kill-finder opponent ("br") was deleted with the kill scans
    maps: tuple[str, ...] = COMPETITIVE_MAPS
    seed: int = 1
    rounds: int | None = None
    max_minutes: float = 40.0
    max_games: int = 200
    batch: int = 40
    workers: int | None = None
    sprt: SPRT = field(default_factory=SPRT)
    sprt_stop: bool = True
    adjudicate: str = "lives"
    jitter: Jitter = field(default_factory=Jitter)
    check_fraction: float = 0.0
    #: a best-response attempt "killed" the bot when the bot died within this many seconds of it
    kill_window_s: float = 60.0
    timeout_s: float | None = None
    #: ablation: ``"key=value[,...]"`` SearchConfig overrides, several variants separated by ``;``; every game is
    #: also played by each variant (same seed, map, side, jitter, opponent) and the SPRT decides on the pairs
    ablate: str | None = None
    #: what both players' Observations show (``match.config.visibility_preset``): "memory" (default: the live bot's
    #: memory feed, the opponent's cash / income / send queue exact as the client holds them), "hidden" (the screen
    #: view used by every result before 2026-10-19), "full"; stamped in every summary through ``config``
    visibility: str = "memory"
    #: decision / fork logs (``bloonsim.decision.declog``): every decision player of every game writes
    #: ``<log_dir>/g<i>_<map>_bot<side>[_v<k>].decisions.jsonl`` (the opponent's ``..._opp.decisions.jsonl`` when it
    #: is a decision player too; ``_v<k>`` = the k-th ``--ablate`` variant). None = no files
    log_dir: str | None = None
    #: the behaviour of the evaluated bot (``decision/behaviours/<name>.json`` or a path) when ``bot`` is a
    #: ``search`` spec without its own ``@<behaviour>``; None = the spec's (default ``default``)
    behaviour: str | None = None
    #: every job records its action stream (``MatchJob.record_actions``; ``MatchOutcome.action_log``): what
    #: ``evaluate(on_batch=)`` turns into ``decision.positions.Stream`` s (``tools/exploitability.py --streams-out``)
    record_actions: bool = False
    #: observation noise (``bloonsim.eval.noise.ObsNoiseSpec``, e.g. ``"cash_lag:0-4,cash_sigma:0.05,tower_lag:0-30"``)
    #: of the evaluated bot's Observations, and of the opponent's: seeded per (match seed, side), stamped in the game
    #: record's ``noise``; "" = off (byte-equal). Robustness runs only
    obs_noise: str = ""
    obs_noise_opponent: str = ""
    #: the real-match dataset of ``pro`` opponents (``matches.jsonl`` + ``inputs/``); None = the default dataset
    #: (``bloonsim.trace.dataset.default_dataset_dir``)
    dataset: str | None = None
    #: the rules of every game (``MatchConfig.mode`` / ``ruleset``, ``--mode`` / ``--ruleset``); None = the
    #: MatchConfig defaults (Assault / FreePowerups_BoostsOnly), except a ``pro`` game, which plays its record's own
    mode: str | None = None
    ruleset: str | None = None
    #: the bot's powers in every game whose rules force none (Arena/Default, RandomTrio; rules that force a set, e.g.
    #: BoostsOnly, give it that set as before): None = :data:`BOT_POWERS`, () = none (``--bot-powers none``)
    bot_powers: tuple[str, ...] | None = None
    #: the scorecard round (``--score-round``): every game record gets ``scorecard``, both seats' state at the first
    #: tick of this round (or the final state of a game that ended before it), and the summary its aggregate
    #: (:func:`scorecard_summary`, :func:`scorecard_pairs`); None = no scorecard (records byte-equal)
    score_round: int | None = None

    @property
    def block(self) -> int:
        return 2 * len(self.maps)

    @property
    def bot_spec(self) -> str:
        """The bot spec that is played: ``bot`` with :attr:`behaviour` appended as ``@<behaviour>``."""
        return with_behaviour(self.bot, self.behaviour)


# ----------------------------------------------------------------------------------------------------------------
# player specs
# ----------------------------------------------------------------------------------------------------------------

def _value(v: str) -> Any:
    low = v.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    for conv in (int, float):
        try:
            return conv(v)
        except ValueError:
            pass
    return v


def _options(parts: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in parts:
        if not p:
            continue
        if "=" not in p:
            raise ValueError(f"option {p!r} is not key=value")
        k, v = p.split("=", 1)
        out[k.strip()] = _value(v.strip())
    return out


def _packaged() -> tuple[str, ...]:
    from bloonsim.players.scripted import available_strategies

    return available_strategies()


def split_behaviour(text: str) -> tuple[str, str | None]:
    """A ``search`` spec -> (the spec without its ``@<behaviour>`` suffix, the behaviour or None); any other spec
    is returned as is."""
    t = text.strip()
    if not t.startswith("search") or "@" not in t:
        return t, None
    head, _, beh = t.rpartition("@")
    return head, (beh.strip() or None)


def split_line(text: str) -> tuple[str, str | None]:
    """A ``search`` spec -> (the spec without its ``line=`` option, the option's value or None): the stored line the
    decision player plays with its rushes (``line=<path>`` / ``line=pro_full:<match>/<slot>``, ``eval/players.py``).
    Any other spec, and a ``search`` spec without the option, is returned as is."""
    t = text.strip()
    if not t.startswith("search") or "line=" not in t:
        return t, None
    head, at, beh = t.rpartition("@") if "@" in t else (t, "", "")
    name, colon, rest = head.partition(":")
    keep, value = [], None
    for part in (rest.split(",") if colon else []):
        k, eq, v = part.partition("=")
        if eq and k.strip() == "line":
            value = v.strip()
        else:
            keep.append(part)
    if value is None:
        return t, None
    if not value:
        raise ValueError(f"line= in {text!r}: give a line path or pro_full:<match_id>/<slot>")
    out = f"{name}:{','.join(keep)}" if keep else name
    return out + (f"@{beh}" if at else ""), value


def with_behaviour(bot: str, behaviour: str | None) -> str:
    """``bot`` with ``@<behaviour>`` appended (a ``search`` spec without its own ``@``; None = ``bot``)."""
    if not behaviour:
        return bot
    base, own = split_behaviour(bot)
    if not base.startswith("search"):
        raise ValueError(f"--behaviour needs a decision-player bot (search[:preset]), not {bot!r}")
    if own is not None and own != behaviour:
        raise ValueError(f"bot {bot!r} names behaviour {own!r} and --behaviour names {behaviour!r}: give one")
    return f"{base}@{behaviour}"


def variant_spec(bot: str, ablate: str) -> str:
    """The bot spec with ``ablate`` (``"key=value[,key=value]"``, ``SearchConfig`` fields; ``b:<param>=<value>`` a
    behaviour parameter, ``b:<alias field>`` resolved to its dotted parameter) applied: only for the decision player
    (``search[:preset][@behaviour]``); the keys, values and behaviour parameters are validated now, not in a
    worker."""
    base, beh = split_behaviour(bot)
    (label, params), = parse_spec(base)
    if params["kind"] != "search":
        raise ValueError(f"--ablate needs a decision-player bot (search[:preset]), not {bot!r}")
    from bloonsim.decision.behaviour import ALIASES, behaviour_for
    from bloonsim.decision.config import preset

    parts = []
    loadout_override: str | None = None  # [pro-defaults] ``loadout=map|none`` in --ablate: the variant's player param
    for p in ablate.split(","):
        k, _, v = p.partition("=")
        if k.strip() == "loadout":
            loadout_override = v.strip() or "none"
            continue
        if beh and k.strip() == "behaviour":
            # [train-followups] the @ suffix is appended after the ablation's behaviour= and the preset's last
            # value wins: the variant would play the base arm's behaviour too (a paired run of one arm twice)
            raise ValueError(f"--ablate {ablate!r} on {bot!r}: the bot's @{beh} overrides the ablation's "
                             f"behaviour=, so both arms would play {beh!r}; give the base arm as "
                             f"'search:{params['preset']},behaviour={beh}' (or plain 'search' for default)")
        if k.startswith("b:") and k[2:] in ALIASES:
            k = "b:" + ALIASES[k[2:]]
        parts.append(f"{k}={v}" if _ else k)
    spec = f"{params['preset']},{','.join(parts)}" if parts else str(params["preset"])  # loadout-only ablation
    scfg = preset(spec)  # validates the SearchConfig keys and values
    if beh:
        scfg = dataclasses.replace(scfg, behaviour=beh)
    try:
        behaviour_for(scfg)  # validates the behaviour file and its ``b:`` parameters
    except KeyError as e:
        raise ValueError(f"--ablate {ablate!r}: {e.args[0]}") from None
    # the variant keeps the base arm's loadout param unless the ablation names one: ``loadout=none`` drops it (the
    # strategy's fixed loadout, champion 0's arm of the pro-defaults paired run), ``loadout=map`` adds it
    if loadout_override is not None:
        lo_val: str | None = None if loadout_override == "none" else loadout_override
        if lo_val is not None:
            from bloonsim.decision.loadouts import MODES

            if lo_val not in MODES:
                raise ValueError(f"--ablate loadout={lo_val!r}: expected one of {sorted(MODES)} or none")
    else:
        lo_val = params.get("loadout")
    lo = f",loadout={lo_val}" if lo_val is not None else ""
    lo += f",line={params['line']}" if params.get("line") else ""  # [proline] the base arm's stored line
    return f"search:{spec}{lo}" + (f"@{beh}" if beh else "")


def load_exploiter_entries(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """The pool's full rows (``exploiters.json`` schema 2: ``{"spec", "tags", "champion_id", "stats", ...}``; a
    schema-1 string member reads as ``{"spec": <string>, "tags": []}``), by name. ``path`` None = the module's
    :data:`EXPLOITERS` (read at call time)."""
    with open(path if path is not None else EXPLOITERS, encoding="utf-8") as fh:
        doc = json.load(fh)
    if int(doc.get("schema", 1)) > 3:
        raise ValueError(f"exploiters.json schema {doc.get('schema')!r} (this code reads 1-3)")
    members = doc["members"]
    return {str(k): ({"spec": v, "tags": []} if isinstance(v, str) else dict(v)) for k, v in members.items()}


def load_exploiters(path: str | Path | None = None) -> dict[str, str]:
    """``name -> spec`` of the pool (a dict row gives its ``spec``)."""
    return {k: str(v["spec"]) for k, v in load_exploiter_entries(path).items()}


def exploiter_names(selector: str, path: str | Path | None = None, *, allow_empty: bool = False) -> list[str]:
    """The members ``selector`` names: ``""`` = all, ``@<tag>`` = the members with that tag, else the one name;
    sorted by name (a name that matches nothing raises; so does a tag unless ``allow_empty``)."""
    rows = load_exploiter_entries(path)
    if not selector:
        return sorted(rows)
    if selector.startswith("@"):
        tag = selector[1:]
        names = sorted(k for k, v in rows.items() if tag in (v.get("tags") or ()))
        if not names and not allow_empty:
            tags = sorted({t for v in rows.values() for t in (v.get("tags") or ())})
            raise ValueError(f"no exploiter has tag {tag!r} (tags {tags})")
        return names
    if selector not in rows:
        raise ValueError(f"no exploiter {selector!r} (have {sorted(rows)})")
    return [selector]


def parse_spec(text: str) -> list[tuple[str, dict[str, Any]]]:
    """``text`` -> candidate ``(label, params)`` (one, or several for ``exploiters``: one is drawn per game)."""
    t = text.strip()
    if t in SCRIPTED_SHORT or ("," not in t and ":" not in t and t in _packaged()):
        return [(t, {"kind": "scripted", "strategy": t})]
    if t.startswith("search") and (len(t) == 6 or t[6] in ":@"):
        from bloonsim.decision.loadouts import split_loadout

        # ``loadout=map`` is a player param next to the preset (decision/loadouts.py), not a SearchConfig field;
        # so is ``line=<path | pro_full:<match>/<slot>>`` (eval/players.py: the stored line with its rushes)
        u, lo = split_loadout(t)
        u, ln = split_line(u)
        base, beh = split_behaviour(u)
        spec = base[len("search"):].lstrip(":") or "default"
        if beh:
            from bloonsim.decision.behaviour import available, resolve_path

            if not resolve_path(beh).exists():
                raise ValueError(f"no behaviour {beh!r} in {t!r} (have {available()})")
            spec = f"{spec},behaviour={beh}"
        return [(t, {"kind": "search", "preset": spec, **({"loadout": lo} if lo is not None else {}),
                     **({"line": ln} if ln is not None else {})})]
    head, _, rest = t.partition(":")
    if head == "scripted":
        strat, *opts = rest.split(",")
        return [(t, {"kind": "scripted", "strategy": strat, **_options(opts)})]
    if t == "br" or t.startswith(("br:", "br,")):
        name, *opts = t[2:].lstrip(":").split(",")
        return [(t, {"kind": "br", "finder": name or "killfinder", **_options(opts)})]
    if head == "exploiters":  # all members, one (``exploiters:<name>``) or a tag (``exploiters:@<tag>``)
        members = load_exploiters()
        return [(f"exploiters:{k}", parse_spec(members[k])[0][1]) for k in exploiter_names(rest)]
    if head == "mixture":  # a weighted pool draw (eval.mixture): its members in sorted name order
        from bloonsim.eval.mixture import load_mixture

        mix = load_mixture(rest)
        members = load_exploiters()
        bad = [k for k in mix.members if k not in members]
        if bad:
            raise ValueError(f"mixture {rest!r} names {bad}, not pool members")
        return [(f"exploiters:{k}", parse_spec(members[k])[0][1]) for k in mix.members]
    if head == "replay":
        return [(t, {"kind": "replay", "path": rest})]
    if t == "pro" or t.startswith(("pro:", "pro,")):
        return [(t, parse_pro(t))]
    if t == "proline" or t.startswith(("proline:", "proline,")):
        return [(t, parse_proline(t))]
    if rest and "." in head:
        return [(t, {"kind": "factory", "factory": t})]
    if head == "pool" and rest:  # bloonsim.decision.arena naming
        return [(t, {"kind": "scripted", "strategy": t})]
    raise ValueError(f"unknown player spec {text!r}")


#: the options of a ``pro`` spec (``pro[:<match_id>/<slot>][,k=v]``)
PRO_OPTIONS = ("max_defer_s", "queue_retry_ticks", "collect", "jitter", "powers", "ace_phase")
#: the extra entropy word of a ``pro`` game's sample (``SeedSequence([match seed, PRO_SALT])``)
PRO_SALT = 0x5052


def parse_pro(text: str, kind: str = "pro", options: Sequence[str] = PRO_OPTIONS) -> dict[str, Any]:
    """``pro[:<match_id>/<slot>][,k=v...]`` -> the params ``{"kind": "pro", "match_id", "slot", **options}``
    (``match_id`` / ``slot`` None = sampled per game; options :data:`PRO_OPTIONS`). ``kind`` / ``options``: the
    same grammar under another head (:func:`parse_proline`)."""
    t = text.strip()
    rest = t[len(kind):]
    head, *opts = rest.split(",")
    mid: str | None = None
    slot: int | None = None
    if head.startswith(":"):
        body = head[1:].strip()
        if body:
            m, sep, s = body.rpartition("/")
            if not sep or not m or s.strip() not in ("0", "1"):
                raise ValueError(f"{kind} spec {text!r}: expected {kind}:<match_id>/<slot> with slot 0 or 1")
            mid, slot = m.strip(), int(s)
    elif head:
        raise ValueError(f"unknown player spec {text!r}")
    o = _options(opts)
    bad = sorted(set(o) - set(options))
    if bad:
        raise ValueError(f"{kind} spec {text!r}: unknown options {bad} (have {list(options)})")
    return {"kind": kind, "match_id": mid, "slot": slot, **o}


#: the options of a ``proline`` spec (``proline[:<match_id>/<slot>][,k=v]``): ``powers`` (1: the record's powers,
#: 0: none), ``preset`` (the decision player's preset, default :data:`PROLINE_PRESET`; one preset name, no commas)
PROLINE_OPTIONS = ("powers", "preset")
#: the reacting pro's decision player: no attack (its sends are the line's scheduled rushes), the finders' fixes
PROLINE_PRESET = "defence_only"


def parse_proline(text: str) -> dict[str, Any]:
    """``proline[:<match_id>/<slot>][,k=v...]`` -> ``{"kind": "proline", "match_id", "slot", **options}`` (the
    grammar of :func:`parse_pro`; options :data:`PROLINE_OPTIONS`)."""
    return parse_pro(text, "proline", PROLINE_OPTIONS)


def proline_player(cfg: EvalConfig, params: dict[str, Any]) -> dict[str, Any]:
    """The ``proline`` opponent's player params for its drawn record (``params``: :func:`pro_game`'s): the decision
    player ``search:<preset>,line=pro_full:<match>/<slot>``, its line file built now when missing (in this process,
    before the pool's workers read it; ``decision.prolines.ensure_full``)."""
    from bloonsim.decision import prolines as PL
    from bloonsim.match.pool import PoolError

    mid, slot = str(params["match_id"]), int(params["slot"])
    try:
        PL.ensure_full(mid, slot, dataset=params.get("dataset"))
    except (KeyError, ValueError) as e:
        raise PoolError("config", f"proline opponent: the full line of {mid}/{slot} cannot be built: {e}") from e
    spec = f"search:{params.get('preset') or PROLINE_PRESET},line={PL.FULL_REF}{mid}/{slot}"
    (_, out), = parse_spec(spec)
    return out


def pro_dataset(cfg: EvalConfig) -> Path:
    """The dataset of ``pro`` opponents: ``cfg.dataset``, else ``trace.dataset.default_dataset_dir()``."""
    if cfg.dataset:
        return Path(cfg.dataset).expanduser()
    from bloonsim.trace.dataset import default_dataset_dir

    return default_dataset_dir()


def pro_game(cfg: EvalConfig, gd: Any, params: dict[str, Any], map_name: str, bot_side: int,
             mseed: int) -> tuple[dict[str, Any], tuple[str, ...], tuple[str, str]]:
    """A ``pro`` opponent's game: (its player params with the record's ``match_id`` / ``slot`` / ``dataset`` /
    ``name`` / ``rank`` / ``side``, its loadout, the game's map sides). The record is the spec's, or one candidate of
    the map drawn from ``SeedSequence([mseed, PRO_SALT])`` among those recorded on the opponent's default side (all
    candidates when none is); the map sides are swapped when the record's side is not the opponent's default.
    ``PoolError`` ("config") when the map has no candidate or the spec's record is missing / on another map."""
    from bloonsim.match.pool import PoolError
    from bloonsim.players import pro as P

    ds = pro_dataset(cfg)
    opp_slot = 1 - int(bot_side)
    default = ("left", "right")[opp_slot]
    if params.get("match_id"):
        mid = str(params["match_id"])
        rec = P.load_records(ds).get(mid)
        if rec is None:
            raise PoolError("config", f"pro opponent: no record {mid!r} in the dataset {ds}")
        if rec.get("map") != map_name:
            raise PoolError("config", f"pro opponent: record {mid} is on map {rec.get('map')!r}, not {map_name!r} "
                                      f"(run it with --maps {rec.get('map')})")
        row = P.record_slot(rec, int(params["slot"]))
    else:
        cands = P.pro_candidates(ds, map_name, gd)
        if not cands:
            raise PoolError("config", f"pro opponent: no pro record on map {map_name!r} in the dataset {ds} "
                                      f"(dataset_tables.pro_slots, attributed sends, native loadout); drop "
                                      f"{map_name} from --maps")
        pick = [c for c in cands if c["side"] == default] or cands
        rng = np.random.default_rng(np.random.SeedSequence([int(mseed), PRO_SALT]))
        row = pick[int(rng.integers(0, len(pick)))]
    sides = ("left", "right") if row["side"] == default else ("right", "left")
    out = {**params, "match_id": row["match_id"], "slot": int(row["slot"]), "dataset": str(ds), "name": row["name"],
           "rank": row["rank"], "side": row["side"]}
    return out, tuple(row["towers"]), sides, row  # type: ignore[return-value]


_GD_RULES: dict[tuple[str, str, str], Any] = {}


def game_data_for(gd: Any, mode: str, ruleset: str) -> Any:
    """The GameData of ``mode`` / ``ruleset`` from ``gd``'s data root (``gd`` itself when its rules are those; the
    pool's workers get it pickled). ``PoolError`` ("config") naming the rules when they cannot be loaded."""
    r = getattr(gd, "rules", None)
    if r is not None and getattr(r, "mode", None) == mode and getattr(r, "ruleset", None) == ruleset:
        return gd
    key = (str(getattr(gd, "root", "")), mode, ruleset)
    if key not in _GD_RULES:
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.match.pool import PoolError

        try:
            _GD_RULES[key] = load_game_data(getattr(gd, "root", None), mode, ruleset)
        except Exception as e:  # noqa: BLE001 - an unknown mode / ruleset
            raise PoolError("config", f"rules {mode}/{ruleset}: the simulator cannot load them "
                                      f"({type(e).__name__}: {e})") from e
    return _GD_RULES[key]


def player_spec(params: dict[str, Any], period: int, phase: int, delay: int,
                log: tuple[str, str, int] | None = None, noise: tuple[str, int] | None = None) -> Any:
    """``log``: ``(log_dir, game, seed)`` -> the ``Recorder`` of ``eval.players`` writes the player's decision log
    to ``<log_dir>/<game>.decisions.jsonl`` (decision players only). ``noise``: ``(obs noise spec, match seed)`` ->
    the player sees its Observations through ``eval.noise.NoisyPlayer`` (an empty spec adds no params)."""
    from bloonsim.match.pool import PlayerSpec

    if params.get("kind") == "search" and delay > 0:
        # the decision player knows its own actuation delay (its reaction policy stamps actions that much later)
        params = {**params, "preset": f"{params['preset']},react_stamp_ticks={delay}"}
    if log is not None:
        params = {**params, "log_dir": str(log[0]), "log_game": str(log[1]), "log_seed": int(log[2])}
    if noise is not None and noise[0]:
        params = {**params, "obs_noise": str(noise[0]), "obs_noise_seed": int(noise[1])}
    return PlayerSpec(factory=FACTORY, decision_period_ticks=period, decision_offset_ticks=phase,
                      reaction_delay_ticks=delay, params=tuple(sorted(params.items())))


# ----------------------------------------------------------------------------------------------------------------
# jobs
# ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class GameMeta:
    index: int
    map_name: str
    bot_side: int
    seed: int
    opponent: str
    jitter: tuple[tuple[int, int, int], tuple[int, int, int]]  # per player index: (period, phase, delay)
    latency_s: float
    #: the rules the game is played under (``MatchConfig.mode`` / ``ruleset``); repr=False: the job / meta reprs
    #: some tests pin stay as they were
    mode: str = field(default="", repr=False)
    ruleset: str = field(default="", repr=False)
    #: a ``pro`` game: the record's own (mode, ruleset)
    pro_rules: tuple[str, str] | None = field(default=None, repr=False)
    #: the bot's powers in this game (the rules' forced set, else its loadout's)
    bot_powers: tuple[str, ...] = field(default=(), repr=False)
    #: a ``proline`` game: (match_id, slot, name, rank, side, line ref) of the record its decision player plays
    pro: tuple[Any, ...] | None = field(default=None, repr=False)


def _draw_player(rng: np.random.Generator, j: Jitter) -> tuple[int, int, int]:
    lo, hi = j.period
    period = int(rng.integers(max(1, lo), max(1, hi) + 1))
    phase = int(rng.integers(0, period)) if j.phase else 0
    dlo, dhi = j.delay
    delay = int(rng.integers(max(0, dlo), max(0, dhi) + 1))
    return period, phase, delay


def build_jobs(cfg: EvalConfig, gd: Any, start: int, count: int,
               _loadouts: dict[str, tuple[str, ...]] | None = None, log_tag: str = "") -> tuple[list[Any], list[GameMeta]]:
    """Jobs ``start .. start+count-1`` (see the module docstring for the randomisation). ``log_tag``: suffix of the
    decision-log file names (``EvalConfig.log_dir``; the ablation variants' ``v<k>``)."""
    from bloonsim.eval.players import loadout
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.pool import MatchJob, PlayerSpec
    from bloonsim.unknowns import UnknownsConfig

    bots = parse_spec(cfg.bot_spec)
    if len(bots) != 1:
        raise ValueError("the evaluated bot must be one player spec")
    bot_label, bot_params = bots[0]
    opps = parse_spec(cfg.opponent)
    mix = None
    if cfg.opponent.strip().startswith("mixture:"):  # the weighted draw: one extra rng.random() after today's draws
        from bloonsim.eval.mixture import load_mixture

        mix = load_mixture(cfg.opponent.strip()[len("mixture:"):])
    cache = _loadouts if _loadouts is not None else {}
    noise_b = noise_o = ""
    if cfg.obs_noise or cfg.obs_noise_opponent:  # validated here (not in a worker), canonical text in the params
        from bloonsim.eval.noise import ObsNoiseSpec

        noise_b, noise_o = ObsNoiseSpec.parse(cfg.obs_noise).text(), ObsNoiseSpec.parse(cfg.obs_noise_opponent).text()

    def towers(params: dict[str, Any], map_name: str, slot: int, side: str | None = None) -> tuple[str, ...]:
        key = json.dumps(params, sort_keys=True, default=str)
        if params.get("loadout") is None:  # the strategy's tower list, whatever the map (cache key as before)
            if key not in cache:
                cache[key] = loadout(PlayerSpec(factory=FACTORY, params=tuple(sorted(params.items()))), gd)
            return cache[key]
        side = side or ("left", "right")[slot]  # MatchConfig.map_sides default (a ``pro`` game may swap them)
        key = f"{key}|{map_name}|{side}"  # ``loadout=map``: decision/loadouts.py, per map and side
        if key not in cache:
            cache[key] = loadout(PlayerSpec(factory=FACTORY, params=tuple(sorted(params.items()))), gd,
                                 map_name=map_name, side=side)
        return cache[key]

    jobs, metas = [], []
    for i in range(start, start + count):
        rng = np.random.default_rng(np.random.SeedSequence([int(cfg.seed), int(i)]))
        cell = i % cfg.block
        map_name = cfg.maps[cell // 2]
        bot_side = cell % 2
        mseed = int(rng.integers(1, 2**31 - 1))
        jb = _draw_player(rng, cfg.jitter)
        jo = _draw_player(rng, cfg.jitter)
        lo, hi = cfg.jitter.latency_s
        lat = float(rng.uniform(lo, hi)) if hi > 0 else 0.0
        k = int(rng.integers(0, len(opps)))
        if mix is not None:
            k = mix.draw(map_name, float(rng.random()))
        opp_label, opp_params = opps[k]
        sides: tuple[str, str] = ("left", "right")
        pro_towers: tuple[str, ...] | None = None
        pro_row: dict[str, Any] | None = None
        pro_powers = bool(opp_params.get("powers", 1))
        pro_id: tuple[Any, ...] | None = None
        if opp_params.get("kind") == "pro":  # the record of this game (players/pro.py), after every other draw
            opp_params, pro_towers, sides, pro_row = pro_game(cfg, gd, opp_params, map_name, bot_side, mseed)
            if not opp_params.get("jitter"):
                jo = (1, 0, 0)  # every tick, no reaction delay: the recorded ticks carry the human's timing
        elif opp_params.get("kind") == "proline":
            # the reacting pro: the record drawn as for ``pro`` (same seeded candidate, side swap, rules, loadout
            # and powers), played by the decision player on its full recorded line (with the opponent's jitter)
            drawn, pro_towers, sides, pro_row = pro_game(cfg, gd, opp_params, map_name, bot_side, mseed)
            opp_params = proline_player(cfg, drawn)
            pro_id = (drawn["match_id"], int(drawn["slot"]), drawn["name"], drawn["rank"], drawn["side"],
                      str(opp_params["line"]))
        # the rules: --mode / --ruleset, else a pro game's record's own, else the MatchConfig defaults
        mode = cfg.mode or (pro_row["mode"] if pro_row is not None else DEFAULT_MODE)
        ruleset = cfg.ruleset or (pro_row["ruleset"] if pro_row is not None else DEFAULT_RULESET)
        gdm = game_data_for(gd, mode, ruleset)
        game = f"g{i}_{map_name}_bot{bot_side}" + (f"_{log_tag}" if log_tag else "")
        pb = player_spec(bot_params, *jb, log=(cfg.log_dir, game, mseed) if cfg.log_dir else None,
                         noise=(noise_b, mseed) if noise_b else None)
        po = player_spec(opp_params, *jo, log=(cfg.log_dir, game + "_opp", mseed) if cfg.log_dir else None,
                         noise=(noise_o, mseed) if noise_o else None)
        players = (pb, po) if bot_side == 0 else (po, pb)
        def slot_towers(slot: int) -> tuple[str, ...]:
            if slot != bot_side and pro_towers is not None:
                return pro_towers
            return towers(bot_params if slot == bot_side else opp_params, map_name, slot, sides[slot])

        def slot_powers(slot: int) -> tuple[str, ...]:
            # a pro slot keeps its recorded powers (``trace.diff._rules_powers`` under the game's rules, as
            # ``trace.propos.record_config``; ``powers=0`` in the spec: none); every other loadout names none
            if slot == bot_side:
                # the bot: the rules' forced set (an empty loadout entry) when they force one, else --bot-powers /
                # BOT_POWERS
                if gdm.rules.forced_powers:
                    return ()
                return tuple(BOT_POWERS if cfg.bot_powers is None else cfg.bot_powers)
            if pro_row is None or not pro_powers:
                return ()
            from bloonsim.trace import diff as D

            return tuple(D._rules_powers(list(pro_row["powers"]), gdm, slot, []))

        lo0 = Loadout(slot_towers(0), slot_powers(0))
        lo1 = Loadout(slot_towers(1), slot_powers(1))
        unk = dataclasses.replace(UnknownsConfig(), network_latency_s=lat) if lat > 0 else UnknownsConfig()
        mc = MatchConfig(map_name=map_name, loadouts=(lo0, lo1), seed=mseed, max_round=cfg.rounds, map_sides=sides,
                         max_ticks=int(cfg.max_minutes * 60 * TICKS_PER_S), unknowns=unk, core="cpp_full",
                         visibility=visibility_preset(cfg.visibility), mode=mode, ruleset=ruleset)
        _validate(mc, gdm, f"g{i}:{map_name}:bot{bot_side}:{opp_label}")
        jit = (jb, jo) if bot_side == 0 else (jo, jb)
        jobs.append(MatchJob(config=mc, players=players, tag=f"g{i}:{map_name}:bot{bot_side}:{opp_label}",
                             record_actions=bool(cfg.record_actions), score_round=cfg.score_round))
        metas.append(GameMeta(index=i, map_name=map_name, bot_side=bot_side, seed=mseed, opponent=opp_label,
                              jitter=jit, latency_s=lat, mode=mode, ruleset=ruleset,
                              pro_rules=(pro_row["mode"], pro_row["ruleset"]) if pro_row is not None else None,
                              bot_powers=tuple(gdm.rules.forced_powers or mc.loadouts[bot_side].powers),
                              pro=pro_id))
    return jobs, metas


def _validate(mc: Any, gd: Any, tag: str) -> None:
    """``match.match.validate_config`` (what ``Match.new`` / the pool's state builder check) up front: a
    configuration the simulator cannot play under its rules is a ``PoolError`` ("config") naming the rules."""
    from bloonsim.match.match import validate_config
    from bloonsim.match.pool import PoolError

    try:
        validate_config(mc, gd)
    except ValueError as e:
        raise PoolError("config", f"rules {mc.mode}/{mc.ruleset} on {mc.map_name}: {e}", tag=tag) from e


def run_grouped(jobs: Sequence[Any], gd: Any, **kw: Any) -> list[Any]:
    """``run_matches`` once per (mode, ruleset) of ``jobs`` with that rules' GameData (one run, as before, when every
    job plays ``gd``'s rules); outcomes in job order, ``index`` = the job's position."""
    from bloonsim.match.pool import run_matches

    groups: dict[tuple[str, str], list[int]] = {}
    for i, j in enumerate(jobs):
        groups.setdefault((j.config.mode, j.config.ruleset), []).append(i)
    r = getattr(gd, "rules", None)
    if len(groups) == 1 and next(iter(groups)) == (getattr(r, "mode", None), getattr(r, "ruleset", None)):
        return run_matches(list(jobs), gd=gd, **kw)
    out: list[Any] = [None] * len(jobs)
    on_result = kw.pop("on_result", None)
    for (mode, ruleset), idx in groups.items():
        extra = {} if on_result is None else {
            "on_result": lambda j, o, idx=idx: on_result(idx[j], dataclasses.replace(o, index=idx[j]))}
        res = run_matches([jobs[i] for i in idx], gd=game_data_for(gd, mode, ruleset), **kw, **extra)
        for i, o in zip(idx, res):
            out[i] = dataclasses.replace(o, index=i)
    return out


# ----------------------------------------------------------------------------------------------------------------
# records
# ----------------------------------------------------------------------------------------------------------------

def bot_score(winner: int | None, reason: str | None, lives: tuple[int, int], bot: int,
              adjudicate: str = "lives") -> tuple[float, bool]:
    """(score, adjudicated) from the bot's side."""
    if winner is not None:
        return (1.0 if winner == bot else 0.0), False
    if reason == "limit" and adjudicate == "lives":
        mine, theirs = lives[bot], lives[1 - bot]
        return (1.0 if mine > theirs else 0.0 if mine < theirs else 0.5), True
    return 0.5, reason == "limit"


def make_record(cfg: EvalConfig, m: GameMeta, o: Any) -> dict[str, Any]:
    b = m.bot_side
    score, adj = bot_score(o.winner, o.reason, o.lives, b, cfg.adjudicate)
    rb, ro = o.reports[b] or {}, o.reports[1 - b] or {}
    rec: dict[str, Any] = {
        "index": m.index, "map": m.map_name, "bot_side": b, "seed": m.seed, "opponent": m.opponent,
        "winner": o.winner, "reason": o.reason, "end_round": o.end_round, "end_tick": o.end_tick,
        "bot_lives": o.lives[b], "opp_lives": o.lives[1 - b], "score": score, "adjudicated": adj,
        "jitter": {"bot": list(m.jitter[b]), "opp": list(m.jitter[1 - b])}, "latency_s": m.latency_s,
        "bot_leaks": rb.get("leaks", []), "state_hash": o.state_hash, "rejected": o.rejected,
        "visibility": cfg.visibility, "versions": game_versions(cfg.bot_spec, m.jitter[b][2]),
        "mode": m.mode or DEFAULT_MODE, "ruleset": m.ruleset or DEFAULT_RULESET, "bot_powers": list(m.bot_powers),
    }
    if m.pro_rules is not None:  # the pro record's own rules (played unless --mode / --ruleset said otherwise)
        rec["pro_mode"], rec["pro_ruleset"] = m.pro_rules
    if rb.get("decision_log"):
        rec["decision_log"] = rb["decision_log"]
    noise = {k: r["noise"] for k, r in (("bot", rb), ("opp", ro)) if r.get("noise")}
    if noise:  # observation noise (eval.noise.NoisyPlayer): absent without a spec (records byte-equal)
        rec["noise"] = noise
    card = getattr(o, "scorecard", None)
    if card is not None:  # EvalConfig.score_round: absent without it (records byte-equal)
        rec["scorecard"] = {**{k: v for k, v in card.items() if k != "players"},
                            "bot": dict(card["players"][b]), "opp": dict(card["players"][1 - b])}
    pro = ro.get("pro")
    if pro is not None:  # a ``pro`` opponent (players/pro.py): the record it played and its counters
        rec.update(pro_match_id=pro.get("match_id"), pro_slot=pro.get("slot"), pro_name=pro.get("name"),
                   pro_rank=pro.get("rank"), pro_side=pro.get("side"))
        rec["pro_stats"] = {k: v for k, v in pro.items() if k not in ("match_id", "slot", "name", "rank", "side")}
    elif m.pro is not None:  # a ``proline`` opponent: the record its decision player's line comes from
        mid, slot, name, rank, side, line = m.pro
        rec.update(pro_match_id=mid, pro_slot=slot, pro_name=name, pro_rank=rank, pro_side=side, pro_line=line)
    br = ro.get("br")
    if br is not None:
        attempts = br.get("attempts", [])
        bot_dead = o.winner == 1 - b and o.reason == "lives"
        window = int(cfg.kill_window_s * TICKS_PER_S)
        killer = None
        if bot_dead:
            before = [a for a in attempts if a["tick"] <= o.end_tick and o.end_tick - a["tick"] <= window]
            if before:
                killer = before[-1]["family"]
        rec["br"] = {"finder": br.get("finder"), "verified": br.get("verified"), "attempts": attempts,
                     "lethal_found": bool(br.get("lethal_found")), "killed_by": killer,
                     "first_lethal_round": br.get("first_lethal_round"), "kill_thinks": br.get("kill_thinks"),
                     "kill_forks": br.get("kill_forks"), "checkpoints": br.get("checkpoints", [])}
        for k in ("genome", "bank", "trigger", "forced"):  # the exploiter rows (eval.exploit; absent for plain br)
            if k in br:
                rec["br"][k] = br[k]
    return rec


# ----------------------------------------------------------------------------------------------------------------
# summary
# ----------------------------------------------------------------------------------------------------------------

def summarize(cfg: EvalConfig, records: Sequence[dict[str, Any]], *, wall_s: float = 0.0,
              meta: dict[str, Any] | None = None) -> dict[str, Any]:
    x = WDL.of([r["score"] for r in records])
    cells = []
    for mp in cfg.maps:
        for side in (0, 1):
            xs = WDL.of([r["score"] for r in records if r["map"] == mp and r["bot_side"] == side])
            cells.append({"map": mp, "side": side, **{"rate": rate(xs), "elo": elo(xs)}})
    sides = [{"side": s, "rate": rate(WDL.of([r["score"] for r in records if r["bot_side"] == s])),
              "elo": elo(WDL.of([r["score"] for r in records if r["bot_side"] == s]))} for s in (0, 1)]
    by_opp: dict[str, Any] = {}
    for lab in sorted({r["opponent"] for r in records}):
        xo = WDL.of([r["score"] for r in records if r["opponent"] == lab])
        by_opp[lab] = {"rate": rate(xo), "elo": elo(xo)}
    out: dict[str, Any] = {
        "config": _config_dict(cfg), "meta": meta or {}, "versions": versions_of(cfg), "games": len(records),
        "wall_s": wall_s, "games_per_s": len(records) / wall_s if wall_s > 0 else None,
        "overall": {"rate": rate(x), "elo": elo(x)}, "sprt": cfg.sprt.as_dict(x), "cells": cells, "sides": sides,
        "by_opponent": by_opp, "adjudicated": sum(1 for r in records if r["adjudicated"]),
        "bot": _bot_summary(records), "exploitability": _exploit_summary(records),
        #: the rules the games were played under ("<mode>/<ruleset>" -> games)
        "rules": dict(sorted(Counter(f"{r.get('mode') or DEFAULT_MODE}/{r.get('ruleset') or DEFAULT_RULESET}"
                                     for r in records).items())),
        #: the bot's powers ("a+b+c" or "none" -> games)
        "bot_powers": dict(sorted(Counter("+".join(r.get("bot_powers") or ()) or "none" for r in records).items())),
    }
    pro = _pro_summary(records)
    if pro is not None:
        out["pro"] = pro
    card = scorecard_summary(records)
    if card is not None:
        out["scorecard"] = card
    return out


#: the scorecard fields whose bot-minus-opponent difference the summary aggregates
SCORECARD_FIELDS = ("lives", "cash", "income", "tower_value", "towers", "tiers")


def scorecard_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The records' ``scorecard`` s (``EvalConfig.score_round``): the bot's and the opponent's survival over all games
    (alive at the scorecard; a game that ended before the round is scored on its final state), the games that ended
    before the round (``ended_before``) and, per seat, those it ended dead before the round (``bot_dead_before`` /
    ``opp_dead_before``: an early rush kills a replayed pro that cannot react); and per field of
    :data:`SCORECARD_FIELDS` the mean and median of bot minus opponent over the ``both_alive`` games only (both seats
    alive at the round; None when there is none). None: no scorecard."""
    import statistics

    cs = [r["scorecard"] for r in records if r.get("scorecard") is not None]
    if not cs:
        return None
    n = len(cs)
    both = [c for c in cs if c["bot"]["alive"] and c["opp"]["alive"]]
    diff: dict[str, Any] = {}
    for f in SCORECARD_FIELDS:
        d = [float(c["bot"][f]) - float(c["opp"][f]) for c in both]
        diff[f] = {"mean": sum(d) / len(d), "median": float(statistics.median(d))} if d else None
    bot_alive = sum(1 for c in cs if c["bot"]["alive"])
    opp_alive = sum(1 for c in cs if c["opp"]["alive"])
    return {"games": n, "score_round": cs[0]["score_round"], "ended_before": sum(1 for c in cs if c["ended_before"]),
            "bot_dead_before": sum(1 for c in cs if c["ended_before"] and not c["bot"]["alive"]),
            "opp_dead_before": sum(1 for c in cs if c["ended_before"] and not c["opp"]["alive"]),
            "bot_alive": bot_alive, "opp_alive": opp_alive, "survival": bot_alive / n, "opp_survival": opp_alive / n,
            "both_alive": len(both), "diff": diff}


def scorecard_pairs(base: Sequence[dict[str, Any]], variant: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Paired scorecards on common games (the ablation's): the variant is "better" on a pair when the bot is alive
    at the scorecard in the variant's game and not in the base's (survival), or when its income minus the
    opponent's is higher (income difference); "worse" the other way, "equal" else. ``income_diff.mean``: the mean
    of (variant's income difference - base's). None: no paired scorecards."""
    ps = [(a["scorecard"], b["scorecard"]) for a, b in zip(base, variant)
          if a.get("scorecard") is not None and b.get("scorecard") is not None]
    if not ps:
        return None

    def count(vals: list[tuple[float, float]]) -> dict[str, int]:
        return {"better": sum(1 for v, u in vals if v > u), "equal": sum(1 for v, u in vals if v == u),
                "worse": sum(1 for v, u in vals if v < u)}

    surv = [(float(bool(b["bot"]["alive"])), float(bool(a["bot"]["alive"]))) for a, b in ps]
    inc = [(float(b["bot"]["income"]) - float(b["opp"]["income"]), float(a["bot"]["income"]) - float(a["opp"]["income"]))
           for a, b in ps]
    return {"games": len(ps), "survival": count(surv),
            "income_diff": {**count(inc), "mean": sum(v - u for v, u in inc) / len(inc)}}


def fmt_scorecard(card: dict[str, Any] | None, who: str = "bot") -> list[str]:
    """The markdown lines of a :func:`scorecard_summary` (none for None): one header line and one table."""
    if not card:
        return []
    n, nb = card["games"], card["both_alive"]
    lines = ["", f"Scorecard at round {card['score_round']} ({n} games, {card['ended_before']} ended before the round: "
                 f"{who} dead before it in {card['bot_dead_before']}, opponent in {card['opp_dead_before']}): {who} "
                 f"alive {card['bot_alive']}/{n} ({100 * card['survival']:.0f}%), opponent alive "
                 f"{card['opp_alive']}/{n}; {who} minus opponent over the {nb} games with both alive at the round:",
             "", f"| field | mean diff (n={nb}) | median diff (n={nb}) |", "|---|---|---|"]
    lines += [f"| {f} | {d['mean']:+.1f} | {d['median']:+.1f} |" if d else f"| {f} | - | - |"
              for f, d in card["diff"].items()]
    return lines


#: the ``pro_stats`` counters the summary totals
PRO_TOTALS = ("actions", "submitted", "accepted", "deferred", "deferred_done", "dropped", "refused", "retried")


def _pro_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The ``pro`` opponents' games: distinct records / slots used and the totals of their counters (None: none).
    A ``proline`` game's record has no ``pro_stats`` (its counters count 0) and a ``pro_line``: ``lines`` = those
    games (the key only when there are any)."""
    rs = [r for r in records if r.get("pro_match_id") is not None]
    if not rs:
        return None
    n_lines = sum(1 for r in rs if r.get("pro_line"))
    tot = {k: sum(int((r.get("pro_stats") or {}).get(k) or 0) for r in rs) for k in PRO_TOTALS}
    dropped: Counter[str] = Counter()
    refused: Counter[str] = Counter()
    refused_kind: Counter[str] = Counter()  # ``<reason>:<input kind>`` (players/pro.py ``input_kind``)
    for r in rs:
        dropped.update((r.get("pro_stats") or {}).get("dropped_by") or {})
        refused.update((r.get("pro_stats") or {}).get("refused_by") or {})
        refused_kind.update((r.get("pro_stats") or {}).get("refused_by_kind") or {})
    out = {"games": len(rs), "records": len({r["pro_match_id"] for r in rs}),
           "slots": len({(r["pro_match_id"], r.get("pro_slot")) for r in rs}), "totals": tot,
           "dropped_by": dict(dropped.most_common()), "refused_by": dict(refused.most_common()),
           "refused_by_kind": dict(refused_kind.most_common())}
    if n_lines:
        out["lines"] = n_lines
    return out


def _bot_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    deaths = [r["end_round"] for r in records if r["score"] == 0.0 and r["reason"] == "lives"]
    leak_s = [t / TICKS_PER_S for r in records for (t, _rnd, _n) in r["bot_leaks"]]
    first = [r["bot_leaks"][0][1] for r in records if r["bot_leaks"]]
    lost_by_round: Counter[int] = Counter()
    for r in records:
        for (_t, rnd, n) in r["bot_leaks"]:
            lost_by_round[(rnd - 1) // 5 * 5 + 1 if rnd > 0 else 0] += n
    return {"deaths": len(deaths), "death_round": dict(sorted(Counter(deaths).items())),
            "death_round_q": quantiles(deaths), "leak_events": len(leak_s), "leak_s_q": quantiles(leak_s),
            "first_leak_round_q": quantiles(first), "games_with_leak": len(first),
            "lives_lost_by_round_bucket": {f"{k}-{k + 4}" if k else "0": v for k, v in sorted(lost_by_round.items())}}


def _exploit_summary(records: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    rs = [r for r in records if "br" in r]
    if not rs:
        return None
    n = len(rs)
    verified = [r for r in rs if r["br"]["verified"]]
    killed = [r for r in rs if r["br"]["killed_by"] is not None]
    att = [len(r["br"]["attempts"]) for r in rs]
    att_rounds = [a["round"] for r in rs for a in r["br"]["attempts"]]
    first = [r["br"]["first_lethal_round"] for r in verified if r["br"].get("first_lethal_round") is not None]
    forks = [r["br"]["kill_forks"] for r in verified if r["br"].get("kill_forks") is not None]
    return {
        "games": n, "finders": sorted({r["br"]["finder"] for r in rs}),
        "br_wins": sum(1 for r in rs if r["score"] == 0.0),
        "lethal_found_frac": (sum(1 for r in verified if r["br"]["lethal_found"]) / len(verified)) if verified else None,
        "kill_frac": len(killed) / n, "killed_by": dict(Counter(r["br"]["killed_by"] for r in killed).most_common()),
        "attempts_per_game": sum(att) / n, "attempt_round_q": quantiles(att_rounds),
        "attempt_families": dict(Counter(a["family"] for r in rs for a in r["br"]["attempts"]).most_common(8)),
        "kill_round": dict(sorted(Counter(r["end_round"] for r in killed).items())),
        #: verified finders: the round of the first predicted kill, and the share of attempts that killed (a
        #: predicted kill the bot survived = a reaction or purchase the finder's defender model does not make)
        "first_lethal_round_q": quantiles(first),
        "attempt_success": (len(killed) / sum(att)) if sum(att) else None,
        "forks_per_game": (sum(forks) / len(forks)) if forks else None,
    }


def _config_dict(cfg: EvalConfig) -> dict[str, Any]:
    d = dataclasses.asdict(cfg)
    d["maps"] = list(cfg.maps)
    d["bot_spec"] = cfg.bot_spec
    return d


# ----------------------------------------------------------------------------------------------------------------
# version stamps
# ----------------------------------------------------------------------------------------------------------------

_STAMPS: dict[str, dict[str, Any] | None] = {}


def stamp_spec(text: str) -> dict[str, Any] | None:
    """The version stamp of one player spec: for a ``search`` spec the ``Decider`` it builds (``spec``, ``preset``,
    ``behaviour`` name and version, ``behaviour_hash``, ``compute_hash``, ``opponent_model_hash``, ``decider_hash``,
    ``champion_id``); for any other single spec ``{"spec", "kind"}``; None for several candidates (``exploiters``).
    Cached per spec text."""
    if text in _STAMPS:
        return _STAMPS[text]
    cands = parse_spec(text)
    out: dict[str, Any] | None
    if len(cands) != 1:
        out = None
    else:
        label, params = cands[0]
        if params.get("kind") != "search":
            out = {"spec": label, "kind": params.get("kind")}
        else:  # [W10] the root player (search.player.RootPlayer): no preset / behaviour / Decider hashes
            out = {"spec": label, "kind": "search", "player": "root", "preset": params.get("preset"),
                   "behaviour": None, "behaviour_hash": None, "compute_hash": None, "opponent_model_hash": None,
                   "decider_hash": None, "champion_id": None}
    _STAMPS[text] = out
    return out


def game_versions(bot: str, delay: int = 0) -> dict[str, Any] | None:
    """The hashes of the bot as it plays one game: ``delay`` is the game's jittered reaction delay, which
    ``player_spec`` writes into the preset (``react_stamp_ticks``), so these equal the ``versions`` of that game's
    decision log. None for a bot that is not a decision player."""
    cands = parse_spec(bot)
    if len(cands) != 1 or cands[0][1].get("kind") != "search":
        return None
    text = bot if delay <= 0 else f"search:{cands[0][1]['preset']},react_stamp_ticks={int(delay)}"
    s = stamp_spec(text)
    if not s or s.get("kind") != "search":
        return None
    return {k: s[k] for k in ("behaviour_hash", "compute_hash", "opponent_model_hash", "decider_hash",
                              "champion_id")}


def versions_of(cfg: EvalConfig) -> dict[str, Any]:
    """The summary's ``versions`` block: the bot's and the opponent's :func:`stamp_spec`, the engine stamp (and its
    sha16) and the code commit."""
    from bloonsim.decision.declog import engine_stamp, git_ref, sha

    eng = engine_stamp()
    if cfg.opponent.strip().startswith("mixture:"):
        # a weighted pool draw: the mixture file's sha16 and its member list (labels and params) with its sha16
        from bloonsim.eval.mixture import file_sha16, load_mixture

        mix = load_mixture(cfg.opponent.strip()[len("mixture:"):])
        cands = parse_spec(cfg.opponent)
        opp = {"spec": cfg.opponent, "kind": "mixture", "name": mix.name, "mixture_sha16": file_sha16(mix),
               "champion_id": mix.champion_id, "members": [lab for lab, _ in cands],
               "members_sha16": sha([[lab, params] for lab, params in cands])}
        return {"bot": stamp_spec(cfg.bot_spec), "opponent": opp, "engine": eng,
                "engine_hash": sha(eng), "code_commit": git_ref("HEAD", short=True)}
    opp = stamp_spec(cfg.opponent)
    if opp is None and cfg.opponent.strip().startswith("exploiters"):
        # a pool draw: the member list (labels and the params each parses to) and its sha16
        cands = parse_spec(cfg.opponent)
        opp = {"spec": cfg.opponent, "kind": "exploiters", "members": [lab for lab, _ in cands],
               "members_sha16": sha([[lab, params] for lab, params in cands])}
    return {"bot": stamp_spec(cfg.bot_spec), "opponent": opp, "engine": eng,
            "engine_hash": sha(eng), "code_commit": git_ref("HEAD", short=True)}


def fmt_versions(v: dict[str, Any] | None) -> str:
    """One markdown line of a summary's ``versions`` block."""
    if not v:
        return ""
    b = v.get("bot") or {}
    parts = []
    if b.get("kind") == "search":
        ch = b.get("champion_id")
        parts.append(f"behaviour `{b.get('behaviour')}` `{str(b.get('behaviour_hash', ''))[:16]}`"
                     + (f" (champion {ch})" if ch is not None else " (not a registered champion)"))
        parts.append(f"compute `{b.get('preset')}` `{b.get('compute_hash')}`")
        if b.get("rng_samples") is not None:  # summaries before dec-threat-classes have no vote stamp
            parts.append(f"vote {b.get('rng_samples')} samples (threat {b.get('threat_rng_samples')}, "
                         f"{b.get('threat_vote')})")
        parts.append(f"opponent model `{b.get('opponent_model_hash')}`")
        parts.append(f"decider `{b.get('decider_hash')}`")
    o = v.get("opponent") or {}
    if o.get("kind") == "search":
        parts.append(f"opponent behaviour `{o.get('behaviour')}` `{str(o.get('behaviour_hash', ''))[:16]}`")
    parts.append(f"engine `{v.get('engine_hash')}`, commit `{v.get('code_commit')}`")
    return "Versions: " + ", ".join(parts) + "."


# ----------------------------------------------------------------------------------------------------------------
# run
# ----------------------------------------------------------------------------------------------------------------

def git_commit(root: str | Path | None = None) -> str:
    try:
        out = subprocess.run(["git", "-C", str(root or Path(__file__).resolve().parents[2]), "rev-parse", "--short",
                              "HEAD"], capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def evaluate(cfg: EvalConfig, gd: Any = None, progress: Callable[[str], None] | None = None, *,
             on_batch: Callable[[list[Any], list[Any]], None] | None = None,
             resume: dict[str, Any] | None = None,
             on_game: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Run the evaluation (see the module docstring); returns :func:`summarize` plus ``records``.

    ``on_batch(jobs, outcomes)``: called after every batch with the bot's games of that batch (the ``MatchJob`` s
    and their ``MatchOutcome`` s, in game order; ablation variants left out), e.g. to keep the action streams of
    ``record_actions``. ``resume``: an earlier summary of the same configuration (its ``records``; no ablation):
    its games are kept and the run continues at the next game index up to ``max_games`` (game ``i`` depends only
    on ``(seed, i)``, so the result equals one run to ``max_games``). ``on_game(record)``: each bot game's record
    as soon as that game finishes (completion order; ablation variants left out)."""
    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    block = cfg.block
    batch = max(1, math.ceil(max(cfg.batch, 1) / block)) * block
    max_games = max(1, math.ceil(cfg.max_games / block)) * block
    _check_nested(cfg)
    flags = [f.strip() for f in (cfg.ablate or "").split(";") if f.strip()]
    cfg_bs = [dataclasses.replace(cfg, bot=variant_spec(cfg.bot_spec, f), ablate=None, behaviour=None)
              for f in flags]
    records: list[dict[str, Any]] = []
    rec_bs: list[list[dict[str, Any]]] = [[] for _ in cfg_bs]
    if resume is not None:
        if cfg_bs:
            raise ValueError("evaluate(resume=) does not continue ablation runs")
        records = [dict(r) for r in resume.get("records") or ()]
        if [r["index"] for r in records] != list(range(len(records))):
            raise ValueError("evaluate(resume=): the summary's records are not games 0..n-1")
    loadouts: dict[str, tuple[str, ...]] = {}
    t0 = time.perf_counter()
    decision = None
    while len(records) < max_games:
        n = min(batch, max_games - len(records))
        jobs, metas = build_jobs(cfg, gd, len(records), n, loadouts)
        for k, cb in enumerate(cfg_bs):  # the same games (seed, map, side, jitter, opponent) with the flags flipped
            jobs = jobs + build_jobs(cb, gd, len(records), n, loadouts, log_tag=f"v{k + 1}")[0]
        cb = None
        if on_game is not None:
            def cb(i: int, o: Any, metas: Any = metas, n: int = n) -> None:
                if i < n:
                    on_game(make_record(cfg, metas[i], o))
        outs = run_grouped(jobs, gd, workers=cfg.workers, check_fraction=cfg.check_fraction, timeout=cfg.timeout_s,
                           **({"on_result": cb} if cb is not None else {}))
        records.extend(make_record(cfg, m, o) for m, o in zip(metas, outs[:n]))
        if on_batch is not None:
            on_batch(list(jobs[:n]), list(outs[:n]))
        for k, cb in enumerate(cfg_bs):
            rec_bs[k].extend(make_record(cb, m, o) for m, o in zip(metas, outs[n * (k + 1):n * (k + 2)]))
        if cfg_bs:  # SPRT per variant on its pairs; stop when every variant is decided
            xs = [(f, pair_wdl(records, rb)) for f, rb in zip(flags, rec_bs)]
            ds = [cfg.sprt.decide(x) for _, x in xs]
            decision = "all decided" if all(ds) else None
            line = "; ".join(f"{f}: pairs {x.w}-{x.d}-{x.l} Elo {fmt_elo(elo(x))} LLR {cfg.sprt.llr(x):+.2f}"
                             + (f" -> {d}" if d else "") for (f, x), d in zip(xs, ds))
            xb = WDL.of([r["score"] for r in records])
            line = f"base {xb.w}-{xb.d}-{xb.l} Elo {fmt_elo(elo(xb))}; " + line
        else:
            x = WDL.of([r["score"] for r in records])
            decision = cfg.sprt.decide(x)
            line = (f"{x.w}-{x.d}-{x.l} Elo {fmt_elo(elo(x))}, LLR {cfg.sprt.llr(x):+.2f} "
                    f"{cfg.sprt.bounds[0]:+.2f}..{cfg.sprt.bounds[1]:+.2f}" + (f" -> {decision}" if decision else ""))
        if progress is not None:
            progress(f"[{time.perf_counter() - t0:7.1f}s] {len(records)} games: {line}")
        if decision and cfg.sprt_stop:
            break
    wall = time.perf_counter() - t0
    meta = {"date": _dt.date.today().isoformat(), "commit": git_commit(), "stopped_by": decision or "max_games",
            "batch": batch, "max_games": max_games, "workers": cfg.workers}
    out = summarize(cfg, records, wall_s=wall, meta=meta)
    out["records"] = records
    if cfg_bs:
        out["ablations"] = [_ablation(cfg, f, cb, records, rb, meta) for f, cb, rb in zip(flags, cfg_bs, rec_bs)]
        out["games_per_s"] = (1 + len(cfg_bs)) * len(records) / wall if wall > 0 else None
    return out


def _ablation(cfg: EvalConfig, flag: str, cfg_b: EvalConfig, records: Sequence[dict[str, Any]],
              rec_b: Sequence[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    vs = summarize(cfg_b, rec_b, meta=meta)
    x = pair_wdl(records, rec_b)
    diffs = [b["score"] - a["score"] for a, b in zip(records, rec_b)]
    mean = sum(diffs) / len(diffs)
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / max(1, len(diffs) - 1))
    half = Z95 * sd / math.sqrt(len(diffs))
    out = {"flag": flag, "variant": cfg_b.bot, "variant_summary": vs, "pairs": rate(x), "pair_elo": elo(x),
           "sprt": cfg.sprt.as_dict(x), "mean_score_diff": mean, "mean_score_diff_ci": [mean - half, mean + half],
           "records": list(rec_b)}
    cp = scorecard_pairs(records, rec_b)
    if cp is not None:  # EvalConfig.score_round
        out["scorecard_pairs"] = cp
    return out


def _check_nested(cfg: EvalConfig) -> None:
    """Matches run on ``run_matches`` worker processes; a decision player with ``fork_workers > 0`` would start its
    own fork pool inside each of them (nested pools oversubscribe the cores). Refused unless ``workers == 0``."""
    if cfg.workers == 0:
        return
    from bloonsim.decision.config import preset

    for text in [cfg.bot_spec, cfg.opponent] + [variant_spec(cfg.bot_spec, f) for f in (cfg.ablate or "").split(";")
                                                 if f.strip()]:
        for _, params in parse_spec(text):
            if params.get("kind") == "search" and preset(params["preset"]).fork_workers > 0:
                raise ValueError(f"{text!r} has fork_workers > 0: nested fork pools inside run_matches workers; "
                                 "use fork_workers=0 (the default) or workers=0")


def pair_wdl(base: Sequence[dict[str, Any]], variant: Sequence[dict[str, Any]]) -> WDL:
    """Paired comparison on common games: the variant "wins" a pair when it scored more than the base on the same
    game (seed, map, side, jitter, opponent), "loses" when less, "draws" when equal."""
    w = d = l = 0  # noqa: E741
    for a, b in zip(base, variant):
        if b["score"] > a["score"]:
            w += 1
        elif b["score"] < a["score"]:
            l += 1  # noqa: E741
        else:
            d += 1
    return WDL(w, d, l)


# ----------------------------------------------------------------------------------------------------------------
# markdown
# ----------------------------------------------------------------------------------------------------------------

def to_markdown(s: dict[str, Any], title: str | None = None) -> str:
    c, m = s["config"], s["meta"]
    j = c["jitter"]
    sp = s["sprt"]
    ov = s["overall"]
    lines = [f"### {title or c.get('bot_spec', c['bot']) + ' vs ' + c['opponent']}", "",
             f"{m.get('date', '?')}, commit `{m.get('commit', '?')}`, seed {c['seed']}, {s['games']} games "
             f"({len(c['maps'])} maps x 2 sides per block, batch {m.get('batch')}, max {m.get('max_games')}), "
             f"rounds {c['rounds'] or 'unlimited'} / {c['max_minutes']:g} min (adjudication: {c['adjudicate']}, "
             f"{s['adjudicated']} games adjudicated), maps {', '.join(c['maps'])}.",
             f"Jitter per player: decision period U{{{j['period'][0]}..{j['period'][1]}}} ticks"
             f"{', random phase' if j['phase'] else ''}, reaction delay U{{{j['delay'][0]}..{j['delay'][1]}}} ticks"
             + (f", network latency U[{j['latency_s'][0]:g}, {j['latency_s'][1]:g}] s" if j["latency_s"][1] > 0
                else ", no network latency") + f". Visibility: {c.get('visibility', 'hidden')}."
             + (" Rules: " + ", ".join(f"{k} ({v} games)" for k, v in s["rules"].items()) + "."
                if s.get("rules") else "")
             + (" Bot powers: " + ", ".join(f"{k} ({v} games)" for k, v in s["bot_powers"].items()) + "."
                if s.get("bot_powers") else ""),
             fmt_versions(s.get("versions")),
             "",
             f"**Overall: {fmt_rate(ov['rate'])} (W-D-L, score [95% CI]), Elo {fmt_elo(ov['elo'])}.** "
             f"SPRT elo0 {sp['elo0']:g} / elo1 {sp['elo1']:g}, alpha {sp['alpha']:g} beta {sp['beta']:g}: LLR "
             f"{sp['llr']:+.2f} in [{sp['lower']:+.2f}, {sp['upper']:+.2f}] -> "
             f"**{sp['decision'] or 'undecided'}** (stopped by {m.get('stopped_by', '?')}).",
             "", "| map | side | W-D-L score [95% CI] | Elo [95% CI] |", "|---|---|---|---|"]
    for cell in s["cells"]:
        lines.append(f"| {cell['map']} | {cell['side']} | {fmt_rate(cell['rate'])} | {fmt_elo(cell['elo'])} |")
    for sd in s["sides"]:
        lines.append(f"| all | {sd['side']} | {fmt_rate(sd['rate'])} | {fmt_elo(sd['elo'])} |")
    if len(s["by_opponent"]) > 1:
        lines += ["", "| opponent | W-D-L score [95% CI] | Elo [95% CI] |", "|---|---|---|"]
        lines += [f"| {k} | {fmt_rate(v['rate'])} | {fmt_elo(v['elo'])} |" for k, v in s["by_opponent"].items()]
    b = s["bot"]
    lines += ["", f"Bot deaths {b['deaths']}/{s['games']}, death round {b['death_round'] or '-'} (q10/50/90 "
                  f"{b['death_round_q'] or '-'}); leaks in {b['games_with_leak']} games, leak time q10/50/90 "
                  f"{_q(b['leak_s_q'], 's')}, first-leak round q10/50/90 {b['first_leak_round_q'] or '-'}; lives "
                  f"lost by round {b['lives_lost_by_round_bucket'] or '-'}."]
    ex = s.get("exploitability")
    if ex:
        lf = ex["lethal_found_frac"]
        lines += ["", f"Exploitability ({', '.join(ex['finders'])}): best response won {ex['br_wins']}/{ex['games']}; "
                      f"kill by an attempt (bot dead within {c['kill_window_s']:g} s of it) in "
                      f"{100 * ex['kill_frac']:.0f}% of games"
                      + (f", lethal rush predicted in {100 * lf:.0f}% (first predicted kill round q10/50/90 "
                         f"{ex['first_lethal_round_q'] or '-'}, {ex['forks_per_game'] or 0:.0f} finder forks/game)"
                         if lf is not None else
                         " (greedy stub: no lethality prediction)")
                      + f"; killing families {ex['killed_by'] or '-'}, kill rounds {ex['kill_round'] or '-'}; "
                        f"{ex['attempts_per_game']:.1f} attempts/game (rounds q10/50/90 {ex['attempt_round_q']}"
                        + (f", {100 * ex['attempt_success']:.0f}% of attempts killed"
                           if ex["attempt_success"] is not None else "") + "), "
                        f"families tried {ex['attempt_families']}."]
    pro = s.get("pro")
    if pro and pro.get("lines") == pro["games"]:  # every game a ``proline`` one: no replay counters
        lines += ["", f"Pro opponent (proline: the decision player on the recorded slot's full line): "
                      f"{pro['records']} distinct records ({pro['slots']} slots) in {pro['games']} games."]
    elif pro:
        t = pro["totals"]
        lines += ["", f"Pro opponent: {pro['records']} distinct records ({pro['slots']} slots) in {pro['games']} games; "
                      f"inputs {t['actions']}, submitted {t['submitted']}, accepted {t['accepted']}, deferred "
                      f"{t['deferred']} ({t['deferred_done']} bought later), dropped {t['dropped']} "
                      f"{pro['dropped_by'] or ''}, refused {t['refused']} {pro['refused_by'] or ''}, queue retries "
                      f"{t['retried']}."]
    lines += fmt_scorecard(s.get("scorecard"))
    for ab in s.get("ablations") or ():
        vs, ps = ab["variant_summary"], ab["sprt"]
        lo, hi = ab["mean_score_diff_ci"]
        lines += ["", f"**Ablation `{ab['flag']}`** (`{ab['variant']}` on the same {s['games']} games): variant vs "
                      f"opponent {fmt_rate(vs['overall']['rate'])}, Elo {fmt_elo(vs['overall']['elo'])}; pairs "
                      f"variant-better / equal / worse {ab['pairs']['w']} / {ab['pairs']['d']} / {ab['pairs']['l']}, "
                      f"pair Elo {fmt_elo(ab['pair_elo'])}, mean score difference {ab['mean_score_diff']:+.3f} "
                      f"[{lo:+.3f}, {hi:+.3f}]; SPRT on the pairs: LLR {ps['llr']:+.2f} in "
                      f"[{ps['lower']:+.2f}, {ps['upper']:+.2f}] -> **{ps['decision'] or 'undecided'}**.",
                  "", "| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |", "|---|---|---|---|"]
        lines += [f"| {c['map']} | {c['side']} | {fmt_rate(c['rate'])} | {fmt_elo(c['elo'])} |" for c in vs["cells"]]
        lines += fmt_scorecard(vs.get("scorecard"), "variant")
        cp = ab.get("scorecard_pairs")
        if cp:
            sv, ic = cp["survival"], cp["income_diff"]
            lines += ["", f"Scorecard pairs (variant vs bot on the same {cp['games']} games): survival better / equal "
                          f"/ worse {sv['better']} / {sv['equal']} / {sv['worse']}; income difference better / equal "
                          f"/ worse {ic['better']} / {ic['equal']} / {ic['worse']} (mean {ic['mean']:+.1f})."]
    if s.get("games_per_s"):
        lines += ["", f"Wall {s['wall_s']:.0f} s, {s['games_per_s']:.3f} games/s on {m.get('workers') or 'all'} "
                      f"workers."]
    return "\n".join(lines)


def _q(q: list[float] | None, unit: str) -> str:
    return "-" if not q else "/".join(f"{v:.0f}" for v in q) + f" {unit}"
