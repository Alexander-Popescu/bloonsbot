"""Adversarial evaluation: the bot against an opponent kind, randomised and stratified, Elo +- 95% CI, SPRT stop.

Usage (from the worktree root, through tools/venv_run.py):
  tools/evaluate.py [--bot search] [--opponent br] [--max-games 200] [--batch 40] [--workers 16]
                    [--maps park,the_rift,offside,shipwreck,hydro_dam] [--seed 1] [--rounds N] [--max-minutes 40]
                    [--elo0 0] [--elo1 50] [--alpha 0.05] [--beta 0.05] [--no-sprt-stop]
                    [--period 4,8] [--delay 0,12] [--no-phase] [--latency 0,0] [--adjudicate lives|draw]
                    [--check-fraction 0] [--kill-window 60] [--json out.json] [--md out.md] [--title T]
                    (--json also writes out.json.games.jsonl: each game's record as soon as it finishes)
                    [--ablate key=value[,key=value]] [--visibility memory|hidden|full]
                    [--behaviour NAME] [--log-dir DIR] [--dataset DIR] [--mode MODE] [--ruleset RULESET]
                    [--score-round R]

--mode / --ruleset: the rules of every game (Arena / Default for the Arena ladder); default the MatchConfig defaults
(Assault / FreePowerups_BoostsOnly), except a pro game, which plays its record's own.
Every game record and the summary header carry the rules played.
--score-round R: every game record gets "scorecard", both seats' state (alive, lives, cash, income, tower value, towers,
tiers) at the first tick of round R (a game that ended before R: its final state, ended_before true); the summary and
the markdown add the bot-minus-opponent mean / median, the survival at R and, with --ablate, the paired survival and
income-difference counts (bloonsim/eval/harness.py "Scorecard"). Off by default (records unchanged). Field means /
medians are over the games with both seats alive at R (n stated); each seat's dead-before-R count is reported. Meant
for a bot that does not rush (attack=0: preset defence_only, or attack=0 in the bot spec) vs --opponent pro at round
14, so the pro's recorded sends arrive on schedule.
--bot-powers a,b,c | none: the bot's powers under rules that force none (default the three boosts its PowerPolicy
uses: TowerPower_Boost, BloonPower_Boost, TrackPower_RedHotSpikes); forcing rules (BoostsOnly) give their set.
                    [--obs-noise SPEC] [--obs-noise-opponent SPEC] [--belief-noise SPEC]

--obs-noise / --obs-noise-opponent / --belief-noise (robustness runs only):
observation noise of the bot's / the opponent's Observations (bloonsim/eval/noise.py, stamped in every game
record's "noise") and belief noise of a search bot's fork clones (bloonsim/decision/noise.py, put into the bot's
preset as belief_noise=..., so it is in the compute hash). Empty = off.

--visibility: what both players' Observations show (default memory: the live bot's memory feed, the opponent's
cash / income / send queue exact; hidden = the screen view). Stamped in the
summary (config.visibility).

--ablate (decision-player bots): every game is played twice on identical draws, by the bot and by the bot with
the SearchConfig overrides (belief=ledger, kill_finder=0, checkpoint_reserve=1, ...) or behaviour parameter
overrides (b:spend.kill_save_payouts=0; an alias field name after b: is accepted); the SPRT decides on the pairs.

--behaviour: the behaviour file (decision/behaviours/<name>.json) of a search bot without its own @<behaviour>.
--log-dir: every decision player writes its decision / fork log there (<dir>/g<i>_<map>_bot<side>.decisions.jsonl;
tools/analysis_table.py renders one).

Player specs (--bot / --opponent): meta, easy, scripted:<strategy>[,k=v], search[:<preset>][@<behaviour>],
br[:killfinder|greedy|external][,k=v] (default killfinder: the exact kill finder; greedy: fallback stub), exploiters[:<name>], replay:<path> (stub), <module>:<function> (a PlayerSpec
factory), pro[:<match_id>/<slot>][,k=v] (a recorded pro slot's inputs replayed open loop, sampled per game from the
--dataset's pro slots of the map; bloonsim/players/pro.py), proline[:<match_id>/<slot>][,powers=0|1,preset=<name>]
(the reacting pro: the record drawn as for pro, played by the decision player search:defence_only,line=pro_full:
<match_id>/<slot> on the slot's full recorded line with its recorded rushes, the finders buying the fixes;
bloonsim/decision/prolines.py full_line, the file built on demand). A search spec takes line=<path> or
line=pro_full:<match_id>/<slot> (play that stored line with its rushes, bring its towers). See
bloonsim/eval/harness.py. Every summary and game record carries the bot's behaviour / compute /
opponent-model / decider hashes, the engine stamp and the champion id (decision/champions.json).

Prints one progress line per batch and the markdown summary; --json writes the summary with every game record,
--md the markdown. Exit 2 on a PoolError (unsupported config, a Python tick, a crash).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _pair(text: str, conv: type) -> tuple:
    a, b = (conv(v) for v in text.split(","))
    return (a, b)


def belief_noise_bot(bot: str, behaviour: str | None, belief_noise: str) -> tuple[str, str | None]:
    """``--belief-noise``: the bot spec with ``belief_noise=<canonical spec>`` in its preset (a decision-player bot
    only; the behaviour folded into the spec), so ablation variants and the version stamps carry it. Empty = the
    arguments unchanged."""
    if not belief_noise:
        return bot, behaviour
    from bloonsim.decision.noise import canonical
    from bloonsim.eval.harness import variant_spec, with_behaviour

    text = canonical(belief_noise)
    if not text:
        return bot, behaviour
    return variant_spec(with_behaviour(bot, behaviour), f"belief_noise={text}"), None


def bot_powers(text: str | None) -> tuple[str, ...] | None:
    """``--bot-powers``: None (not given) -> None (the harness default), ``none`` -> (), ``a,b,c`` -> the tuple."""
    if text is None:
        return None
    if text.strip().lower() in ("", "none"):
        return ()
    return tuple(p.strip() for p in text.split(",") if p.strip())


def _args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", default="search")
    ap.add_argument("--opponent", default="br")
    ap.add_argument("--max-games", type=int, default=200)
    ap.add_argument("--batch", type=int, default=40)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rounds", type=int, default=None)
    ap.add_argument("--max-minutes", type=float, default=40.0)
    ap.add_argument("--elo0", type=float, default=0.0)
    ap.add_argument("--elo1", type=float, default=50.0)
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--beta", type=float, default=0.05)
    ap.add_argument("--no-sprt-stop", action="store_true")
    ap.add_argument("--period", default="4,8")
    ap.add_argument("--delay", default="0,12")
    ap.add_argument("--no-phase", action="store_true")
    ap.add_argument("--latency", default="0,0")
    ap.add_argument("--adjudicate", default="lives", choices=("lives", "draw"))
    ap.add_argument("--check-fraction", type=float, default=0.0)
    ap.add_argument("--kill-window", type=float, default=60.0)
    ap.add_argument("--timeout", type=float, default=None)
    ap.add_argument("--ablate", default=None, help="SearchConfig overrides, e.g. belief=ledger or kill_finder=0: "
                                                   "every game is also played with them; SPRT on the pairs")
    ap.add_argument("--visibility", default="memory", choices=("memory", "hidden", "full"),
                    help="what both players see: memory (default, the live bot's memory feed: opponent cash, income "
                         "and send queue exact), hidden (the screen view), full")
    ap.add_argument("--behaviour", default=None,
                    help="behaviour file of the bot (decision/behaviours/<name>.json) when the spec has no @")
    ap.add_argument("--log-dir", default=None, help="write every decision player's decision / fork log here")
    ap.add_argument("--obs-noise", default="", help="observation noise of the bot (eval/noise.py), e.g. "
                                                    "cash_lag:0-4,cash_sigma:0.05,income_sigma:0.05,tower_lag:0-30")
    ap.add_argument("--obs-noise-opponent", default="", help="observation noise of the opponent (same grammar)")
    ap.add_argument("--belief-noise", default="", help="belief noise of a search bot (decision/noise.py), e.g. "
                                                       "cash:0.10,income:0.05 (SearchConfig.belief_noise)")
    ap.add_argument("--dataset", default=None, help="real-match dataset of the pro opponent (matches.jsonl + inputs/; "
                                                    "default: game_data/datasets/real_matches)")
    ap.add_argument("--mode", default=None, help="game mode of every game (e.g. Arena); default: the MatchConfig "
                                                 "default (Assault), a pro game: its record's mode")
    ap.add_argument("--ruleset", default=None, help="ruleset of every game (e.g. Default); default: the MatchConfig "
                                                    "default (FreePowerups_BoostsOnly), a pro game: its record's")
    ap.add_argument("--bot-powers", default=None, help="the bot's powers under rules that force none (a,b,c or none; "
                                                       "default TowerPower_Boost,BloonPower_Boost,"
                                                       "TrackPower_RedHotSpikes); forcing rules give their set")
    ap.add_argument("--score-round", type=int, default=None,
                    help="score both seats' state at the first tick of this round (records' scorecard, summary table); "
                         "intended with a bot that does not rush (attack=0, e.g. --bot search:defence_only) vs "
                         "--opponent pro at round 14, so the pro's recorded sends arrive on schedule")
    ap.add_argument("--json", default=None)
    ap.add_argument("--md", default=None)
    ap.add_argument("--title", default=None)
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    A = _args(argv)
    from bloonsim.eval.harness import EvalConfig, Jitter, evaluate, to_markdown
    from bloonsim.eval.stats import SPRT
    from bloonsim.match.pool import PoolError

    bot, behaviour = belief_noise_bot(A.bot, A.behaviour, A.belief_noise)
    cfg = EvalConfig(
        bot=bot, opponent=A.opponent, maps=tuple(m.strip() for m in A.maps.split(",") if m.strip()), seed=A.seed,
        rounds=A.rounds, max_minutes=A.max_minutes, max_games=A.max_games, batch=A.batch, workers=A.workers,
        sprt=SPRT(A.elo0, A.elo1, A.alpha, A.beta), sprt_stop=not A.no_sprt_stop, adjudicate=A.adjudicate,
        jitter=Jitter(period=_pair(A.period, int), phase=not A.no_phase, delay=_pair(A.delay, int),
                      latency_s=_pair(A.latency, float)),
        check_fraction=A.check_fraction, kill_window_s=A.kill_window, timeout_s=A.timeout, ablate=A.ablate,
        visibility=A.visibility, behaviour=behaviour, log_dir=A.log_dir, obs_noise=A.obs_noise,
        obs_noise_opponent=A.obs_noise_opponent, dataset=A.dataset, mode=A.mode, ruleset=A.ruleset,
        bot_powers=bot_powers(A.bot_powers), score_round=A.score_round)
    print(f"evaluate: {cfg.bot_spec} vs {cfg.opponent}, maps {','.join(cfg.maps)}, seed {cfg.seed}, max "
          f"{cfg.max_games} games, batch {cfg.batch}, workers {cfg.workers or 'all'}, visibility {cfg.visibility}",
          flush=True)
    on_game = None
    if A.json:
        # each finished game's record at once (a stopped run keeps its table): <json>.games.jsonl
        part = Path(str(A.json) + ".games.jsonl")
        part.write_text("", encoding="utf-8")

        def on_game(rec: dict) -> None:
            with open(part, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, default=str) + "\n")
    try:
        s = evaluate(cfg, progress=lambda line: print(line, flush=True), on_game=on_game)
    except PoolError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 2
    md = to_markdown(s, A.title)
    print()
    print(md)
    if A.md:
        with open(A.md, "w", encoding="utf-8") as fh:
            fh.write(md + "\n")
    if A.json:
        with open(A.json, "w", encoding="utf-8") as fh:
            json.dump(s, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
