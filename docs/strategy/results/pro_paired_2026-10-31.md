### pro defaults (book_pro, per-map loadout, pro openings) vs champion 0, 2026-10-31

2026-10-31, commit `718086b`, seed 1, 80 games (5 maps x 2 sides per block, batch 40, max 200), rounds unlimited / 40 min (adjudication: lives, 0 games adjudicated), maps park, the_rift, offside, shipwreck, hydro_dam.
Jitter per player: decision period U{4..8} ticks, random phase, reaction delay U{0..12} ticks, no network latency. Visibility: memory.
Versions: behaviour `pro` `60ae549b4246d42b` (not a registered champion), compute `default` `716c2274fa018f76`, opponent model `a157bde22f0e3f20`, decider `fc9ef731a38968e6`, engine `4e225c0ef309bd86`, commit `718086b`.

**Overall: 0-0-80 0% [0, 5] (W-D-L, score [95% CI]), Elo -883* [-inf, -527].** SPRT elo0 0 / elo1 50, alpha 0.05 beta 0.05: LLR -12.34 in [-2.94, +2.94] -> **H0** (stopped by all decided).

| map | side | W-D-L score [95% CI] | Elo [95% CI] |
|---|---|---|---|
| park | 0 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| park | 1 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| the_rift | 0 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| the_rift | 1 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| offside | 0 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| offside | 1 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| shipwreck | 0 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| shipwreck | 1 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| hydro_dam | 0 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| hydro_dam | 1 | 0-0-8 0% [0, 32] | -492* [-inf, -127] |
| all | 0 | 0-0-40 0% [0, 9] | -763* [-inf, -407] |
| all | 1 | 0-0-40 0% [0, 9] | -763* [-inf, -407] |

Bot deaths 80/80, death round {3: 7, 4: 8, 5: 3, 6: 1, 8: 1, 13: 2, 14: 8, 15: 1, 16: 4, 17: 17, 18: 9, 19: 9, 20: 6, 21: 1, 23: 2, 25: 1} (q10/50/90 [4, 17, 20]); leaks in 79 games, leak time q10/50/90 28/55/296 s, first-leak round q10/50/90 [1, 1, 6]; lives lost by round {'1-5': 4758, '6-10': 791, '11-15': 1369, '16-20': 2945, '21-25': 31}.

Exploitability (killfinder): best response won 80/80; kill by an attempt (bot dead within 60 s of it) in 74% of games, lethal rush predicted in 80% (first predicted kill round q10/50/90 [8, 12, 17], 1297 finder forks/game); killing families {'LeadSpaced+c+r +boost': 17, 'CeramicSpaced+c+r +boost': 16, 'ZebraSpaced +boost': 12, 'ZebraSpaced': 5, 'PinkSpaced +boost': 2, 'BlackSpaced +boost': 2, 'MOABSpaced +boost': 1, 'ZebraSpaced+LeadSpaced +boost': 1, 'ZebraSpaced+c+r +boost': 1, 'ZebraGroup +boost': 1, 'CeramicSpaced+c+r': 1}, kill rounds {5: 2, 6: 1, 8: 1, 13: 2, 14: 8, 15: 1, 16: 4, 17: 17, 18: 9, 19: 7, 20: 4, 21: 1, 23: 1, 25: 1}; 1.2 attempts/game (rounds q10/50/90 [12, 16, 20], 61% of attempts killed), families tried {'LeadSpaced+c+r +boost': 30, 'CeramicSpaced+c+r +boost': 16, 'ZebraSpaced +boost': 13, 'ZebraSpaced': 10, 'ZebraSpaced+MOABSpaced +boost': 7, 'LeadSpaced +boost': 4, 'PinkSpaced +boost': 3, 'MOABSpaced +boost': 3}.

**Ablation `behaviour=default,loadout=none`** (`search:default,behaviour=pro,behaviour=default` on the same 80 games): variant vs opponent 40-0-40 50% [39, 61], Elo -0 [-76, +76]; pairs variant-better / equal / worse 40 / 40 / 0, pair Elo +191 [+104, +278], mean score difference +0.500 [+0.390, +0.610]; SPRT on the pairs: LLR +4.93 in [-2.94, +2.94] -> **H1**.

| map | side | variant W-D-L score [95% CI] | variant Elo [95% CI] |
|---|---|---|---|
| park | 0 | 2-0-6 25% [7, 59] | -191 [-445, +64] |
| park | 1 | 1-0-7 12% [2, 47] | -338 [-656, -20] |
| the_rift | 0 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| the_rift | 1 | 3-0-5 38% [14, 69] | -89 [-320, +142] |
| offside | 0 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| offside | 1 | 4-0-4 50% [22, 78] | -0 [-225, +225] |
| shipwreck | 0 | 7-0-1 88% [53, 98] | +338 [+20, +656] |
| shipwreck | 1 | 6-0-2 75% [41, 93] | +191 [-64, +445] |
| hydro_dam | 0 | 3-0-5 38% [14, 69] | -89 [-320, +142] |
| hydro_dam | 1 | 2-0-6 25% [7, 59] | -191 [-445, +64] |

Wall 11085 s, 0.014 games/s on 8 workers.

## Reading (coordinator, 2026-10-31)

**Verdict: `pro.json` + `loadout=map` is not champion 1.** 0-0-80 against the best-response rusher where champion 0
scores 40-0-40 on the same draws; pairs 40 better / 40 equal / 0 worse for champion 0; SPRT H1 for champion 0.

Why, from a two-game diagnostic on park with decision logs (`tools/evaluate.py ... --max-games 2 --log-dir`, rendered
with `tools/analysis_table.py`): the pro arm's **income never grows**. It starts at $250, reaches $299 by round 9 and
is still $299 at round 20, while the rusher's income grows to $650. Every decision row from round 3 on reads
"threat unsafe" and "eco held: danger / fix": the threat finder keeps finding a break (Pink, Black, Zebra, Ceramic,
MOAB spaced + boost), the arbiter holds cash for the fix, the fix is bought, the next threat appears; the line's
farm step (`line:7 place BananaFarm $1100`) is "held" from round 14 to round 20 and never bought. The pro line's eco
windows (quantiles of one member's sends: `r0+:off, r2+:eco keep $525, r3+:off, r8+:eco, r9+:off, ...`) are sparse
and are overridden by the danger / fix rungs anyway. The result is a defence-only bot with a frozen economy that is
out-scaled and dies at round 17 to 20 to boosted Lead / Ceramic rushes (death rounds q10/50/90 = 4 / 17 / 20 over the
80 games; the round-3 to 5 deaths are the maps where the one-member opening leaked from round 1).

So the failure is the **integration of a pro opening with the bot's own eco policy and finders**, not the data: a
pro plays that opening while sending eco continuously and reading the opponent; the bot plays the build steps, lets
the finders dictate every dollar, and never ecos. Champion 0's meta line carries a hand-tuned eco policy and a build
whose early defence makes the threat finder say "safe" often enough to eco.

Attribution runs (section 6.4, same size, after this verdict): (A) the pro book alone,
`--bot search:default,behaviour=pro --opponent br --ablate behaviour=default` (both arms the fixed loadout and the
meta line); (B) per-map loadout + pro openings alone, `--bot search:default,loadout=map --ablate loadout=none` (both
arms the hand book). Results below when they land.

**A landed (2026-10-31, 80 games, `pro_paired_A_book_2026-10-31.md`): the pro book is a gain.** The pro-book arm
(fixed loadout, meta line, `spot_rank.book = pro` + targeting) scores **53-0-27 (66 %)** against the rusher where
champion 0 scores 40-0-40 on the same draws; pairs 9 better / 49 equal / 22 worse for champion 0, pair Elo -57
[-134, +20], mean score difference -0.163 [-0.295, -0.030] (the interval excludes 0); SPRT LLR -2.70 against a
+-2.94 bound: undecided by 0.24. Per map the book wins on shipwreck (15-1), offside (13-3) and the_rift (11-5) and
loses on hydro_dam (4-12, where champion 0 is 5-11 too) and is even on park. The bot's deaths move late: death round
q10 / 50 / 90 = 19 / 22 / 32 (the refused run: 4 / 17 / 20); the killing families are the round-19+ BFB / Zebra+MOAB
boosted rushes, not the early Lead / Ceramic ones. So the refused result was the loadout + opening transplant, not
the placements: the book goes into the next champion candidate; the opening lines wait for the eco-rate / holds
branches of the same day.

**B stopped, superseded (coordinator, 2026-10-31).** Run B (loadout + openings alone, hand book) was started twice
and stopped both times: first because the machine was over the user's 8-core cap (8 workers beside three agents'
test gates), then by decision: it would have measured the openings as built that morning, which the `pro-eco-rate`
builder change (per-round eco rate in the line's windows, smoothed, no eco-off tail) and the `dec-eco-above-holds`
arbiter rule replace the same day, so its 7 hours at 4 workers would have bought a number about code already gone.
The attribution it was for is settled by A plus the refused run: book = gain, openings = loss. The rebuilt openings
are measured once in the wave's paired evaluation (`pro.json` + `loadout=map` against champion 0) and against the
recorded-pro opponent (`eval-pro-opponent`).

What this says for the design (`PRO_DATA_TO_DEFAULTS` §3, §8): the pro **line** should ship the build order and the
timing gates only, with the eco policy taken from the eco the members actually sent per round (a rate, not on / off
windows at the 2.0x change threshold) and the planner's reserve rule, or the opening should be played with the meta
line's eco policy; and the threat finder's permanent "unsafe" at low income is itself a question for the finder (it
asks for fixes the human never bought and still held).

## Arena rerun with the rebuilt lines (2026-10-31 evening, first batch, then stopped)

Command: `tools/evaluate.py --bot "search:default,behaviour=pro,loadout=map" --opponent br --ablate
"behaviour=default,loadout=none;behaviour=pro_book" --mode Arena --ruleset FreePowerups_BoostsOnly --max-games 120
--batch 40 --workers 7`. The lines were the rebuilt ones (per-round eco rate windows, the medoid's recorded spots,
commit of the same evening); `pro_book` is `pro.json` with `eco.above_fix_hold` / `eco.in_danger` back to False.

| arm, 40 games on the same draws | result | pairs vs the pro arm |
|---|---|---|
| pro behaviour + map loadout + rebuilt pro lines | 0-0-40 | |
| champion 0 (`behaviour=default,loadout=none`) | 22-0-18 | 22 better / 18 equal / 0 worse, Elo +215 [+89, +341] |
| pro book, eco keys off, map loadout | 0-0-40 | 0 / 40 / 0 |

Stopped after the batch (2 h): the result cannot turn. Two readings: the eco-above-holds keys change nothing (the
two pro arms lose identically), and the rebuilt lines did not touch the cause of the first refusal.

**Two-game diagnostic under Arena (park and offside, both sides, decision logs; `tools/analysis_table.py --every
20`).** The same picture as the first refusal: the pro arm's income is $250 at round 1, $261 at round 9 and $264 at
round 19 on park ($299 on offside) while the rusher's reaches $606 / $735. In 100 of 106 sampled decision rows on
park eco is held: `fix` (a fix need being bought or held), `danger` (the no-fix pause after a rush event), or
`response` (a reaction response), and the line's own steps hold cash ("hold step line:7:place:BananaFarm $1100"):
a pro line step becomes urgent at its recorded round, reserves its price and stops eco, while the fixes keep eating
the cash, so the farm is never bought. `eco.above_fix_hold` / `eco.in_danger` are True in this behaviour and still
nearly every row reads "eco held": the keys do not reach the holds that matter (the fix in its buy state, the
response hold, and whichever danger pause this is). The bot buys Dartling / Glue fixes every round against the
rusher's theoretical breaks (Pink / Black / Zebra / Ceramic spaced + boost) and dies at round 17-21 to the real
Ceramic / MOAB sends with 142 lives and a $264 income.

So the pro-derived bot fails the way a pro would fail if a best-response searcher dictated every dollar: it never
ecos. A pro ecos from round 1-2 and defends thinly against what the opponent actually sends. Fix in flight (branch
`dec-eco-floor`): an eco floor (the line's per-round quota runs above the fix / response / cash-only danger holds),
and pro line steps that are never urgent (`by_round` far, `min_cash` = the recorded cash at purchase). Then this
run again, and the reacting pro opponent (`proline`) as the second yardstick, since the br rusher is harder than
any human and punishes exactly the thin-defence eco play pros win with.
