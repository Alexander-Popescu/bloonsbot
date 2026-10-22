# Conformance suite (WS8)

`tests/conformance/` pins every number the simulator must reproduce: the WORK_BREAKDOWN §2 acceptance numbers,
the values in `docs/simulator/engine_semantics.md` ("ES"), and the research tables (`research/**`). This page
maps each test to its expected value and source, lists the tests that wait on an in-game (lldb) check, and lists
the gaps: places where the simulator can differ from the game and no workstream covers it.

## Running

```
python -m pytest -q tests/conformance                 # < 20 s with the real data
python -m pytest -q tests/conformance -m slow         # + placement sweep of every map, 2-worker what-ifs, perf
python -m pytest -q tests/conformance -m "not pending" # without the tests that wait on lldb results
python tools/conformance_report.py [--dynamic] [--all-orders] [--towers A,B] [--md out.md] [--json out.json]
```

Markers: every test is `conformance`. `pending` tests are `xfail(strict=True, raises=AssertionError)` and declared
through `_support.pending(check, *names)`, which validates the dynamic check id and every `knob:` (UnknownsConfig
field), `const:` (constants attribute), `rule:` (RulesInfo field) or `gap:` (`_support.KNOWN_GAPS`) name. A pending
test ends with `assert_confirmed(check, observed)`, which fails until the in-game value is recorded in
`_support.CONFIRMED`; recording it turns the test into an XPASS failure, which forces the PR to drop `pending`.

When a workstream has not landed, its seam raises `NotImplementedError` and `conftest.py` turns that into a skip;
an action the match answers with `RejectReason.UNSUPPORTED` skips too; a `knob:` that a later workstream adds
(`_support.LANDING_KNOBS`) skips the pending test until the knob exists.

Golden digests (`golden_digests.json`): three scripted matches (WS7 `ScriptedPlayer`, strategies `meta`/`easy`,
3600 ticks, digest every 600) keyed by match, GameData fingerprint and the set of UNIMPLEMENTED features reached.
A change of that set (a feature lands) gives a new key and the test skips with "regenerate"; otherwise any digest
change fails. Regenerate with `BLOONSIM_REGEN_GOLDEN=1` and review.

### Golden regeneration policy (ROADMAP H4)

The goldens were regenerated in 16 commits over 8 days (5 on 2026-10-17), several of them inside merges (e.g.
`5321be1`, `cef9361`) or mixed with code (`5d9e7d1`, `e0f849e`), so a digest change could not be traced to the engine
change that caused it. From 2026-10-21:

1. **Own commit.** `tests/conformance/golden_digests.json` changes only in a commit that touches nothing else: no
   code, no test, no doc, and never inside a merge commit. It comes right after the engine commit that causes it, on
   the same branch.
2. **The message names the engine change and the evidence**, as in `4327d0b`: subject "Regenerate golden digests
   after <engine change>"; body = the justifying engine commit(s) and the rule they changed, the changed keys (match,
   number of changed digests, first changed tick) and the unchanged ones, the GameData fingerprint, why the change is
   expected, and that the **real-trace tests pass on the same tree**: `tests/trace_real` with the slow tests
   (`BLOONSIM_REQUIRE_TRACES=1`, the pass/fail/skip counts) and `tests/fast` (`test_golden_digests_both_cores`, Python
   == C++).
3. **Merges.** A merge that conflicts in the goldens takes either side; the digests are then regenerated on the merged
   tree in a commit of their own after the merge (rule 2, naming the engine commits of both sides).
4. **No change, said so.** An engine change that leaves the goldens equal says it in its own message ("goldens
   unchanged: no golden match reaches it"), as `fb22a8d` ([s-sentry]) and `ed581a0` ([s-bolt]) did.
5. **CI.** `tools/ci_local.py` compares the checkout's goldens with `main` (`git diff --quiet main --
   tests/conformance/golden_digests.json`, working tree included). When they differ it runs `tests/trace_real` as a
   second pass with every test, slow ones included, and `BLOONSIM_REQUIRE_TRACES=1` (a missing trace fails, it does
   not skip); the first pass then leaves `tests/trace_real` out. `--golden-gate always|never` forces the pass on or
   off, `--golden-base REF` compares with another ref; a git error counts as "differ". Unit test:
   `tests/ci/test_ci_local_golden_gate.py`.

**`semantics-v1`** (the branch pointer the C++ engine targets: ROADMAP C1, `PERFORMANCE.md` §9 item 1) moves only when
a trace-verified engine change is merged into `main`, and only the coordinator moves it, after that merge: to a `main`
commit that holds the fix and its golden commit (the merge, as `a21011e` for the Red Hot Spikes camo fix and
`1305318` for [p-pursuit] / [p-wave]; or the branch's last commit once merged, as `286bc6f` for [s-sentry] / [s-bolt]
and `450b757` for the round-start timer list; with a golden regeneration, at or after it, as `02d7afa` and `917d368` +
`3af14c5`). The engine branch's commit message says "semantics-v1 must move"; implementer branches never move the
pointer. The coordinator records each move in a docs commit: the move list in `PERFORMANCE.md` §9 item 1, the session
section of this file, the ROADMAP item (`615fc96`, `514d847`, `1abcabb`).

Results on main (fdba044, WS1-WS7 merged), overlay of this branch's suite: **1182 passed, 27 xfailed (pending),
2 failed (findings F1, F2 below), 4 slow (all pass with `-m slow`)**. On a checkout without the workstreams the
suite skips cleanly (419 passed, 811 skipped).

| File | Tests | Area |
|---|---|---|
| test_rules.py | 92 | rules layering, typed fields, untyped keys, Boosts Only ruleset |
| test_data_json_bloons.py | 52 | lenient JSON, bloon table vs research |
| test_data_sends_rounds.py | 198 | 25 sends, rounds 0-43, wave timing |
| test_data_towers.py | 95 | 22 towers, 462 combos, costs, incremental resolution, swap reading |
| test_data_powers.py | 137 | 65 powers, Boosts Only set, boost weapons |
| test_data_maps.py | 148 | 66 maps, routes, masks, placement |
| test_gamedata_meta.py | 6 | fingerprint, read-only GameData |
| test_model_ticks.py | 70 | float32 tick model (the oracle itself) |
| test_registries.py | 63 | PROVISIONAL, UNKNOWN knobs, task registry, static determinism |
| test_engine_bloons.py | 103 | speed, HP, pop timing, children, regrow |
| test_engine_spawning.py | 8 | natural and sent spawning |
| test_round_flow.py | 71 | round timers, fail-safe, leaks, freeplay |
| test_engine_towers.py | 93 | weapon timing, damage, pierce, targeting, RNG, top-tier smoke |
| test_engine_special.py | 18 | farm, bank, village, statuses |
| test_engine_powers.py | 24 | trackers, Tower Boost, Bloon Boost, Red Hot Spikes |
| test_match_economy.py | 17 | start state, income, sends, network, observation |
| test_determinism.py | 18 | digests, fork, clone, pacer, what-ifs, replay, goldens, perf |
| test_scenario.py | 2 | scenario builder |

## Traceability

Tick convention: "tick N" = `MatchState.tick == N` right after it; action/result ticks are 0-based indices. The
float32 model (`_oracle.ticks_until`): a float32 timer `t += f32(1/60)` reaches 6 s at 360, 12 s at 721, 3 s at
181, 4.5 s at 270, 4.0 s at 241, 2.0 s at 121, 30 s from 15 s at 901.

### Rules, data (WS1)

| Test | Expected | Source |
|---|---|---|
| test_rules::test_raw_layering_gives_research_values, test_rules_value[*] | StartingCash 650, StartingIncome 250, Lives 150, PriceModifier 1.0, SpeedModifier 0.05, PowerCooldownMultiplier 0.5556, TargetRound 43, ... | ES §2.1-2.2 (rule stack Default.mode -> Assault -> Medium.mode -> FreePowerups_BoostsOnly), research/rules.md |
| test_rules::test_mode_file_stack, test_rules_files, test_round_files_are_appended | Default/Default.mode, Difficulty/Medium.mode, ruleset FreePowerups_BoostsOnly, round files appended | ES §2.1, constants |
| test_rules::test_untyped_behaviour_keys_are_neutral_in_this_arena | TowerBoost*/BloonBoost*/LoseLives*/MaxNumberOf* keys untyped and neutral in Assault/Boosts Only | research/rules.md (guards gap G6) |
| test_rules::test_no_sudden_death_round_in_this_arena | SuddenDeathRound unset | research/rules.md (gap G7) |
| test_rules::test_speed_modifier_is_game_confirmed (pending) | 0.05 | ARCHITECTURE §14.1 |
| test_data_json_bloons::test_raw_bloon_matches_research[*], test_bloon_def[*] | 14 bloons: speed, RBE, children, immunities, radius = scale x 13 | research/bloons.md §1-3 |
| test_data_json_bloons::test_bloon_rbe_recursion_equals_file | RBE = 1 + sum(children RBE) | research/bloons.md |
| test_data_sends_rounds::test_raw_send_matches_research[25], test_send_def | cost, eco, unlock round, camo/regrow mods, menu order | research/bloon_sends.md |
| test_data_sends_rounds::test_raw_round_matches_research[44], test_round_waves_match_research[43] | waves (bloon, count, start, duration) for rounds 0-43, RBE, spawn window | research/rounds.md §2-4 |
| test_data_sends_rounds::test_wave_timing_formula | eff start = start x TimeMul, duration clamped to >= 0.1 s | rounds.md §2 |
| test_data_sends_rounds::test_round_43_is_a_single_zomg | round 43 = 1 ZOMG | rounds.md |
| test_data_towers::test_raw_tower_costs_and_combos[22], test_tower_base_cost_and_legal_combos[22] | base cost, 21 legal combos, combo cost and sell = trunc(0.8 x cost) | research/towers/*.md |
| test_data_towers::test_dart_incremental_breakdown | 1/0 range 125; 3/0 SpikeOPult pierce 50, camo | WORK_BREAKDOWN WS1, research |
| test_data_towers::test_banana_farm_incremental_breakdown | 2/0 MaxShots 7, 4/0 6 x $600, 0/2 x1.5 for 25 s | banana_farm.md |
| test_data_towers::test_bank_deposits_when_path1_follows_the_bank | 45 / 49 / 63 / 100 / 118 deposits | banana_farm.md |
| test_data_towers::test_bank_deposits_pure_incremental_when_path1_first | 45 (path 1 first) under swap_replay "none" | upgrade_diff_report.md §0 |
| test_data_towers::test_every_purchase_order_resolves[22] | 2002 sequences resolve, cost = combo cost, memoized | ARCHITECTURE §8 |
| test_data_powers::test_raw_power_matches_research[65], test_power_def | 65 powers: cost, cooldown, uses, initial cooldown | research/powers.md |
| test_data_powers::test_boosts_only_powers | Tower Boost, Bloon Boost, Red Hot Spikes | ES §9 |
| test_data_powers::test_boost_weapon_specs | Tower Boost x0.55556 rate 12 s; Bloon Boost x1.2 speed 12 s | ES §9.2-9.3 |
| test_data_maps::test_raw_route_lengths_match_research, test_map_matches_research[66] | route lengths, spawn nodes, send path, link flags | research/maps/_index.md |
| test_data_maps::test_all_masks_decode_like_the_reference, test_placement_agrees_with_reference_* | mask decode and placement equal tools/decode_mask.py | placement.md |
| test_gamedata_meta::* | stable fingerprint; resolving everything / a match never mutates GameData | ARCHITECTURE §6 rule 4 |

### Registries and determinism (static)

| Test | Expected | Source |
|---|---|---|
| test_registries::test_provisional_only_shrinks | PROVISIONAL subset of {GRID_CELL_PX, SLOT_ORDER host=slot0} | WORK_BREAKDOWN WS8 |
| test_registries::test_es_unknowns_all_have_a_home | ES UNKNOWN 1-14 each map to a knob, constant or listed gap | ES UNKNOWN list |
| test_registries::test_every_unknowns_field_has_a_reference_comment | every knob cites ES/research | WORK_BREAKDOWN WS8 |
| test_registries::test_pending_tests_are_strict_and_named, test_no_plain_xfail_in_the_suite | pending = strict xfail with names | WORK_BREAKDOWN WS8 |
| test_registries::test_es_constant[*] | DT f32(1/60), 6 ticks/frame, 0.001 remainder, 4.5/4.0/2.0/1.0 s round timers, fail-safe +10 s, queue 5, net 2 s / 0.5 s / 0.2 s, MINSTD 48271, Lehmer 16807, 240x320 side, 24x16 grid, ... | ES §1-9 |
| test_registries::test_regrow_pause_mask | 0x25800001 | ES §3.5 |
| test_registries::test_every_player_tower_task_type_is_registered, test_boosts_only_power_task_types_are_registered, test_conformance_report_tool_static | no task type without a handler | ARCHITECTURE §11 |
| test_registries::test_no_nondeterministic_imports, test_no_builtin_hash_or_id_ordering | no random/time/uuid; no ordering by hash()/id() | ARCHITECTURE §6 rule 1 |

### Bloons, spawning, rounds (WS2)

| Test | Expected | Source |
|---|---|---|
| test_engine_bloons::test_bloon_speed_formula[70], test_red_speed_is_73_5_up_to_round_31 (pending) | base x mult x (1 + SpeedModifier) ramps from round 31; Red 73.5 | ES §3.1 |
| test_engine_bloons::test_late_speed_factor | 1.0 to r85, x(r-85)/115 x 6.6 later (2.009 at 120) | ES §3.1 |
| test_engine_bloons::test_move_is_one_euler_step, test_zomg_floor_half_base_speed | d += f32(speed x dt); ZOMG >= 0.5 base | ES §3.1 |
| test_engine_bloons::test_initial_health[*], test_sent_bfb_children_full_health, test_freeplay_ceramic; trace_real/test_sent_moab_health (traces 4, 7, 8, 9) | MOAB 200 (+ramp), sent MOAB-class x0.5, children full; freeplay Ceramic 38 | ES §3.6, §8.3 "Verified" |
| test_engine_bloons::test_pop_resolves_next_tick_after_one_more_move, test_marked_bloon_at_path_end_leaks_first | marked -> pops next tick; leak wins | ES §3.4 |
| test_engine_bloons::test_children_positions_with_explicit_spacing, test_children_inherit_hit_memory | spacing offsets; hit ring and MOAB ancestors copied | ES §3.3 |
| test_engine_bloons::test_regrow_three_seconds, test_regrow_glued_takes_twice_as_long, test_regrow_paused_while_frozen, test_regrow_never_above_spawned_type | 181 ticks (+-1), x2 glued, paused frozen, capped at spawned type | ES §3.5 |
| test_engine_spawning::test_round1_natural_spawn_ticks | round-1 reds at 36, 71, ..., 701 after round start | rounds.md §2, ES §8.3 |
| test_engine_spawning::test_sent_wave_spawn_spacing | RedGroup1 offsets 13, 19, ..., 55 | bloon_sends.md, ES §8.3 |
| test_engine_spawning::test_sixth_enqueue_is_accepted_by_the_receiver | the receiver never refuses (6 queued) | ES §8.2 |
| test_round_flow::test_round1_starts_on_tick_360 | 360 | ES §2.4 (InitialRoundDelay 6 s) |
| test_round_flow::test_idle_round2_start_is_the_failsafe | idle vs idle: round 2 at 360 + 1361 (window 11.675 + 10 + 1 s) | ES §2.4, UNKNOWN 9 |
| test_round_flow::test_both_cleared_round2_start, test_host_only_clear_starts_after_4_5, test_failsafe_start | min(host + 4.5, guest + 4.0, host-last + 2.0); fail-safe | ES §2.4 |
| test_round_flow::test_sent_bloons_never_hold_a_round_open | sends don't keep a round open | ES §2.4 |
| test_round_flow::test_idle_lives_after_round_1 / _3, test_idle_vs_idle_both_dead_in_round_4 (slow) | 130 / 45 lives; both dead in round 4 | rounds.md RBE |
| test_round_flow::test_freeplay_* | groups 3 + 0.2x, type weights, rainbow 44 / ceramic 23 at r44, same round on both fields | rounds.md §6, ES §7.2 |

### Towers, damage, targeting (WS3)

| Test | Expected | Source |
|---|---|---|
| test_engine_towers::test_dart_attack_interval_58_and_first_shot_after_12 | first shot +12, then every 58 (46 + 12) | ES §6.1 |
| test_engine_towers::test_sniper_attack_interval_110, test_glue_gunner_attack_interval_61 | 110 (98 + 12), 61 (49 + 12) | ES §6.1 |
| test_engine_towers::test_projectile_collides_next_tick_and_pop_resolves_after | fired N, hits N+1, pops N+2 | ES §5.2, §3.4 |
| test_engine_towers::test_damage_immunity_matrix[14], test_lead_bounce, test_explosive_on_black_does_nothing, test_frozen_bloon_gains_piercing_immunity, test_can_pop_all_overrides_immunity, test_damage_marks_only | immunity table, bounce, freeze adds Piercing immunity | ES §5.4-5.6, bloons.md §3 |
| test_engine_towers::test_spike_o_pult_damages_at_most_50_distinct, test_piercing_ball_dies_on_lead, test_once_projectile_never_hits_descendants | pierce 50, lead stops it, Once never hits children | ES §5.4 |
| test_engine_towers::test_first_*, test_strong_uses_file_rbe_not_hp, test_close_picks_smallest_distance, test_range_includes_hit_addon, test_camo_detection | targeting modes; d^2 <= (range + HitAddon)^2 | ES §4 |
| test_engine_towers::test_upgrade_advances_rng_one_minstd_step, test_reseed_* | one MINSTD step per upgrade; round-start reseed host first | ES §7.2 |
| test_engine_towers::test_swapped_in_weapon_is_idle | new CWeapon is idle | ES §6.1 |
| test_engine_towers::test_dart_overlap, test_sell_value | overlap rule; sell trunc(0.8 x spent) | placement.md, ES §6 |
| test_engine_towers::test_top_tier_tower_runs_against_a_bloon_column[44] | every 4/2 and 2/4 runs 240 ticks without raising | ARCHITECTURE §11 (UNIMPLEMENTED, never crash) |

### Economy, statuses, powers (WS4)

| Test | Expected | Source |
|---|---|---|
| test_engine_special::test_farm_two_shots_at_half_window_and_window | shots at window/2 and window (+ wind-up) | ES §6.4 |
| test_engine_special::test_banana_value_and_collection, test_valuable_bananas_pay_90 | $60, $90 | ES §6.4, banana_farm.md |
| test_engine_special::test_uncollected_banana_vanishes_after_15s | 901 ticks, no cash | ES §6.4 |
| test_engine_special::test_bank_deposits_675_per_round, test_bank_income_change_at_round_completion, test_bank_cap_and_withdraw | 45 x $15; +30 income; cap 5000, x1.1 | banana_farm.md |
| test_engine_special::test_two_villages_do_not_stack | same-stat auras don't stack | ES §6.2 |
| test_engine_special::test_moab_class_ignore_glue_and_stun, test_white_zebra_ignore_ice, test_glue_reapply_without_override_is_discarded, test_statuses_process_in_ascending_bit_order | status rules | ES §5.7 |
| test_engine_powers::test_trackers_start_half_charged, test_boost_first_ready_on_tick_901, test_boost_first_ready_game_confirmed | 15 s elapsed at start; boosts ready at 901 (trace-confirmed, G2) | ES §9.1 |
| test_engine_powers::test_boost_cooldown_is_raw_30s, test_power_cooldown_multiplier_unused | 30 s; multiplier unused | ES §9.1 |
| test_engine_powers::test_rhs_ready_on_tick_0_and_three_uses, test_both_boosts_same_tick | RHS ready at 0, 3 uses; no global cooldown | ES §9.1, §9.4 |
| test_engine_powers::test_tower_boost_dart_interval_33, test_tower_boost_shortens_running_cooldown, test_tower_boost_lasts_12s, test_tower_boost_boosts_exactly_720_tower_phases, test_tower_placed_during_boost_is_not_boosted, test_projectile_keeps_fire_time_snapshot | 33 ticks (26 + 7); 12 s = 720 boosted TOWERS phases, 721 modifier updates (trace-confirmed, G3); scope; snapshot | ES §9.2 |
| test_engine_powers::test_bloon_boost_* | arrives 1 tick (latency 0) / 15-16 ticks (0.25 s); only sends spawning in the window; remaining duration | ES §9.3, §8.2 |
| test_engine_powers::test_rhs_* | path pixels only; pierce 20; 25 reds -> 20 pop, 5 leak; Continual ceramic -1/tick; survives round change | ES §9.4, powers.md |

### Match, network, observation, determinism (WS5-WS7)

| Test | Expected | Source |
|---|---|---|
| test_match_economy::test_start_state | 650 / 250 / 150, powers TB, BB, RHS | rules, ES §9 |
| test_match_economy::test_income_first_payment_at_round_1_start, test_income_after_one_minute, test_income_ticks_follow_float32_timer_with_carry | 900 at 360; 3150 at 3600; pays at 360, 720, 1080 (carry, not 721) | ES §2.3 |
| test_match_economy::test_send_locked_in_round_1, test_red_group_round_2_price_and_eco | SEND_LOCKED; 625 cash, 251 income | bloon_sends.md |
| test_match_economy::test_send_arrival_latency | next tick; 15-16 ticks at 0.25 s | ES §8.2 |
| test_match_economy::test_camo_blue_group_round_12, test_camo_locked_in_round_11 | 92.4; MODIFIER_LOCKED | bloon_sends.md |
| test_match_economy::test_sixth_send_is_queue_full, test_five_moab_groups_clamp_income_to_zero | QUEUE_FULL; income 0 | ES §8.1 |
| test_match_economy::test_synced_opponent_cash_is_at_most_one_net_tick_old, test_net_synced_visibility, test_opponent_cash_hidden_by_default, test_observation_is_immutable_and_detached | 2 s net tick; NET_SYNCED; hidden; frozen | ES §1.3, ARCHITECTURE §9 |
| test_determinism::test_two_runs_equal_digests_every_60_ticks, test_observing_never_changes_the_state, test_fork_*, test_clone_and_bytes_round_trip, test_restored_state_continues_identically | equal digests; fork lockstep 600 ticks | ARCHITECTURE §6-7 |
| test_determinism::test_pacer_*, test_speed_1_and_8_reach_the_same_digest | <= 6 ticks/frame; 0.25 s -> 6; 60 fps -> 1/frame; speed independence | ES §1.1 |
| test_determinism::test_what_ifs_* , test_replay_reproduces_every_digest | workers 2 == inline; replay equal digests | WORK_BREAKDOWN WS5 |
| test_determinism::test_gamedata_unchanged_by_a_match | rules/bloons/rounds/sends bytes unchanged | ARCHITECTURE §6 rule 4 |
| test_determinism::test_golden_digest[3] | stored digests | this suite |
| test_determinism::test_idle_match_runs_faster_than_10x_realtime (slow) | >= 600 ticks/s (measured ~16000) | WORK_BREAKDOWN WS8 |

## Pending tests and the dynamic checks they wait on

| Test | Check (ES "Dynamic confirmation plan" #) | Knob / constant | What to read in-game |
|---|---|---|---|
| test_rules::test_speed_modifier_is_game_confirmed; test_engine_bloons::test_red_speed_is_73_5_up_to_round_31 | ARCH§14.1 | rule:speed_modifier | Red speed in Assault (73.5 vs 70) |
| test_data_towers::test_bank_2_3_deposits_every_order[10] | ES#29 extension | knob:upgrade_swap_replay | bank MaxShots after Farm 1,1,2,2,2 (45 / 63) |
| test_data_towers::test_ring_of_fire_cooldown_wiki | ES#29 extension (with #10) | knob:upgrade_swap_replay | Ring of Fire CooldownTime after Tack 1,1,1,1 (1.324 / 0.202) |
| test_data_towers::test_triple_darts_centre_pierce_wiki | ES#29 extension | knob:upgrade_swap_replay | centre dart NumPersists after Dart 2,2,2 (1 / 5) |
| test_data_towers::test_spike_o_pult_keeps_path1_range | ES#29 extension | knob:upgrade_swap_replay | Spike-o-pult TargetRange (100 / 150) |
| test_data_towers::test_rebuild_model_matches_resolution_for_single_path_combos | ES#29 extension | knob:upgrade_swap_replay | any of the above |
| test_engine_bloons::test_children_default_spacing_is_game_confirmed[*] | ES#20 | knob:child_spacing_px | child offsets per parent type |
| test_engine_bloons::test_regrow_exact_181 | ES#22 | const:REGROW_INTERVAL_S | first regrow tick after a pop |
| test_round_flow::test_both_cleared_round2_start_exact | ES#7 | knob:host_slot | which round timer wins, exact tick |
| test_engine_towers::test_dart_interval_game_confirmed | ES#10 | const:DT | dart interval (58) |
| test_engine_special::test_farm_shot_ticks_game_confirmed | ES#29 | knob:farm_between_rounds | banana shot ticks; farm placed between rounds. Shot timing is inside the clean mirror regions (ES §6.4); farm **cash** per round: **done in Sandbox** (session S 2026-10-21, trace_real/test_sandbox_farm_table: 7 × 60 per round for a 2/0 farm, the A12 table in ES §6.4); on an authoritative non-Sandbox client: test_private_park_economy::test_p1_local_economy_diffs_clean_through_round_15 (pending P1) |
| test_engine_special::test_bank_interest_after_first_round | OQ:banana_farm#2 | knob:bank_interest_order | deposit / interest / cap order. Bank IncomeChange per round start verified on park / swamp (trace_real/test_send_eco_ledger, ES §6.4); **balance verified every tick in Sandbox** (session S 2026-10-21: recorder v5 `balance`, deposits 694 / 763 / 780 per round with the truncated interest at the round start, the click paid the full 2162, test_sandbox_farm_table::test_s1_withdrawal_equals_the_recorded_balance and the slow diff to 7000; the withdrawal is derived from the balance, `inputs` [s-bank]); the cap and a non-Sandbox client: test_private_park_economy (P1) |
| trace_real/test_unlock_round_bounds (bounds: regrow <= 8 on mine, camo <= 14 on swamp; excludes True under offset 2) | ROADMAP A8 | knob:camo_regrow_unlock_offset_applies | exact unlock round: a camo and a regrow send in the first round the button lights up (test_private_park_economy::test_p1_camo_and_regrow_bought_in_their_unlock_round, pending P1) |
| test_engine_powers::test_rhs_game_confirmed | ES#30 | knob:track_power_seed, knob:track_power_limited_amount_cap | RHS spread seed, persistence, LimitedAmount |

### Session S (Sandbox park, 2026-10-21; branch `sim-s-audit`)

Traces `sandbox_park_S` (`validation/btdb_20261021_120854_park_Sandbox_m1.btrace`, 16 381 ticks) and `sandbox_park_S2`
(`validation/btdb_20261021_135056_park_Sandbox_m1.btrace`, 11 969 ticks), recorder v5, local slot 1. ROADMAP A10
(Sandbox half), A12 (farm half), A14 (R1, R3, R5, R6, T8; R2, R7, R8 no data).

| Test | Expected | Source |
|---|---|---|
| trace_real/test_sandbox_session_s_diff::test_s_trace_clean_through_16351, test_s_trace_tail_differs_only_in_the_income_timer (slow) | NO DIVERGENCE through tick 16351; from 16352 only `player.income_timer` (one dt, the leave-match transition) | ES "Sandbox session S" |
| trace_real/test_sandbox_session_s_diff::test_s2_trace_no_divergence (slow) | NO DIVERGENCE on all 11 969 ticks | same |
| trace_real/test_sandbox_audit_session::test_power_uses_are_read_from_the_frames [S] | the nine Sandbox uses (RHS 4869 / 7100, Lightning Bolts 8690 / 9321, Glue Storm 9676, Juggerlanche 9838 / 10324, Pineapples 10552, Lots of Glue 10754) from the power towers' tasks; trackers never count | `inputs` [s-powers]; ES §9.1 |
| trace_real/test_sandbox_audit_session::test_r1_* [S, S2] | the RHS pile pops camo bloons: S (2 piles, 39 hits, 12 camo), S2 (1, 19, 19) | ES §9.4 (R1) |
| trace_real/test_sandbox_audit_session::test_r3_* [S, S2] | a sold Engineer's sentry is listed with `removed` = 1 in the sale frame and gone the next; no last shot observed | ES §6.3 [s-sentry] |
| trace_real/test_sandbox_audit_session::test_r5_* [S] | Lightning Bolts' first bolt hurts no bloon (9321: 13 camo Reds in range, chain target 0) | powers/track.md §2 [s-bolt] |
| trace_real/test_sandbox_audit_session::test_r6_* [S] | Juggerlanche's out-of-range slot = start + 0.0 (x 286 replaced by x 256 in both uses) | powers/track.md §2.2, knob 0.0 |
| trace_real/test_sandbox_audit_session::test_t8_* [S2] | tower vector order = stable sort after 9 placements at 24-32 towers; no tie observed | audit N3 |
| trace_real/test_sandbox_audit_session::test_r2_* [S2], test_r7_* [S, S2], test_r8_* [S] | skip: no data (the skip reason names the top-up) | audit N1, E7, item 1 |
| trace_real/test_sandbox_farm_table (5 tests; the diff one slow) | rounds 1, 2, 4; withdrawal (6328, 2162); sales (6676, 2400), (6795, 6390); banana values in the data range; diff clean to 7000; writes the ES §6.4 table | ES §6.4 A12 |
| trace/test_sandbox_power_inputs (3), ws4/test_ws4_abilities_subtowers::test_sentry_outlives_its_engineer_by_one_process, powers/test_track_powers::test_lightning_bolts, trace/test_spectator_inputs::test_track_power_uses_are_late_on_a_mirror | the unit side of [s-powers], [s-bank], [s-sentry], [s-bolt], [s-late] | same |

Engine changes with unchanged goldens (no golden match reaches them): [s-sentry], [s-bolt]. `semantics-v1` moved to
`286bc6f` for both (coordinator, 2026-10-21).

### Session P (private match, wattle_resorts, 2026-10-21; branch `sim-p-audit`)

Trace `private_wattle_P1` (`validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace`, recorder v5, a live
online private match, the recording client is the guest slot 1, 18 168 frames, both slots to round 17, game over at
17973; `private_park_P1` names the same file). Lobby Assault + ClassicRules + Private (no Boosts Only). ROADMAP A1
(private row), A2, A3 cost, A4 receiver, A5 guest half, A7 (ClassicRules), A8 (upper bound), A10 money + cap, A11,
A14 R8. The second match (host-slot swap) was not played: `private_park_P2` stays PENDING.

| Test | Expected | Source |
|---|---|---|
| trace_real/test_private_wattle_session_p::test_p_trace_clean_through_the_game_over_frame (slow) | NO DIVERGENCE on both slots through frame 17972 in client mode (`MatchConfig.local_slot` 1; the mirror's cash / income / global lock not compared) | ES "Private match session P" |
| trace_real/test_private_wattle_session_p::test_p_trace_differs_only_in_the_game_over_frame (slow) | `--scan`: first and only divergence frame 17973 slot 1 (`round.active` 0 and the frozen weapon timers / targets of the game-over tick); the sim's result `winner 0, lives` in that tick | same |
| trace_real/test_private_park_economy (9 tests; the round-15 diff slow) | guest client, host slot 0, 17 round starts equal on both slots; the guest's timers = its `(1, 6.0)` + the host's converted messages; 49 payouts every 360 frames; 27 send costs exact; opponent camo regrow sends in round 12; queue heads at `−Interval + dt`; bank +15 / truncated interest / cap 5000 at 16995; skips: A8 exact lower bound (no local camo send), the withdrawal (never clicked) | ES §2.3, §2.4, §6.4, §8.1, §8.3 |
| trace_real/test_private_park_powers (7 tests; the diff to 17900 slow) | loadout powers (not Boosts Only); local Monkey Glue 9298 (lock 4.0 − dt in the use frame) and Improved Boost 17461; FollowPlayer span 10049-13860 on the v4 target; 239 pursuit changes = 237 step-0 re-picks + 2 regrow redirects (16809, 17039) with the Pursuit step toward the regrown bloon; skip: Tower Boost / Bloon Boost / RHS twice each (ClassicRules lobby, the opponent pressed nothing) | ES §6.3a [p-pursuit], §9.1 |
| trace/test_client_mode (9), verify/test_heli_pursuit_regrow (3, Python + C++ digest-equal) | the unit side of [client] (guest timers, mirror inputs, the local send in the purchase tick, the native fallback) and [p-pursuit] | same |
| verify/test_sent_wave_start_timer (4, Python + C++ digest-equal) | [p-wave]: a sent wave's timer starts at the raw `−Interval` (YellowGroup1 −0.05999999866, not −0.05999999493; P 14507); no send's spawn ticks change; the observation's head lookup and the C++ engine use the same start | ES §8.3 |

Engine changes with unchanged goldens: [p-pursuit] (no golden match has a pursued bloon regrow) and [p-wave] (no spawn
tick moves; only YellowGroup1's carried timer, by one float32 ulp). `semantics-v1` moved to `1305318` for both
(coordinator, 2026-10-21). Accepted differences: the game-over frame (the game stops the tick in which the local lives reach 0; the sim
ends the match in that tick after running it out); projectile positions within the diff's float32 floor
(`trace.view.POS_ABS_TOL`, [verify1]: the sim integrates projectiles side-local, the game in screen coordinates; P's
first excess over the floor at a near-exact tolerance is a mirror Super Monkey projectile at 17377, 2.6e-4, inside the
standard 1e-5 relative tolerance the whole-trace tests use).

## Gaps (the simulator can differ from the game; no knob or workstream covers it)

Refreshed 2026-10-17 (G11, G12) against main `36e50b4`; G4 closed 2026-10-17 (A4); G2 and G3 closed 2026-10-19 (A6,
branch `sim-a-powers`, from a real trace; `_support.CONFIRMED` "ES#13" / "ES#12"). G10 is a Phase B target in
`docs/ROADMAP.md` (B4b).

| # | Gap | Where it matters |
|---|---|---|
| G1 | ES UNKNOWN 10 (`CGameProfile+0x240` timer): no knob (`gap:profile_0x240_timer`) | unknown; possibly a global power lock |
| ~~G2~~ | CLOSED 2026-10-19 (ROADMAP A6): the first boost is ready after **901** float32 tracker updates. Evidence: Battles TV trace `btdb_20261017_163720_mine_Arena_m1`, slot 0, Tower Boost and Bloon Boost `elapsed` = 29.96644 (frame 898), 29.98310 (899), 29.99977 (900), 30.01644 (901), then frozen. Frame t holds 15 + t float32 dt, so the first update is in frame 1 and `IsReady` first holds in frame 901. The sim has the same float32 values in the same frames (standard offset 1) and accepts the first use in tick index 901 (frame 902): a use precedes the tick's tracker update (the mirror's use at frame 10817 shows `elapsed` = dt). Tests `tests/trace_real/test_boost_ready_tick_mine.py`, `test_engine_powers::test_boost_first_ready_game_confirmed` (CONFIRMED "ES#13" = 901). Caveat: seen on a mirror; that a local button press also comes before the tracker update is for P1 to confirm | first Tower/Bloon Boost of a match |
| ~~G3~~ | CLOSED 2026-10-19 (ROADMAP A6): Tower Boost boosts **720** TOWERS phases, its modifier is updated **721** times. Evidence: same trace, slot 0, use in frame 10817; the `CApplyTowerModifierTask` is listed alive in frames 10817-11536 (720) and with dead = 1 in frame 11537, whose update takes `elapsed` from 11.999989 to 12.016655. Tasks run before towers (ES §2.1), so the towers of frame 11537 are not boosted, and those of frame 10817 are: the Apprentice's three weapons fire there on the boosted cooldowns. The sim creates the modifier in tick index 10816 (frame 10817) and removes it in the TASKS phase of tick index 11536 (frame 11537), and `diff --ignore player.cash --ignore player.income --max-ticks 11560` is clean. Tests `tests/trace_real/test_tower_boost_window_mine.py`, `test_engine_powers::test_tower_boost_boosts_exactly_720_tower_phases` (CONFIRMED "ES#12" = 720; the old pending test expected 721 boosted phases, which was wrong) | one tick of boosted fire |
| ~~G4~~ | CLOSED 2026-10-17 (ROADMAP A4): a sent wave arriving in an empty queue **ticks in its arrival tick**. Evidence: Battles TV trace `btdb_20261017_164552_swamp_Arena_m1`, field 1 frames 38 and 1239: the wave is first seen with timer −Interval + dt (−0.0833333 for Interval 0.1) and the frame before has no wave, while waves queued behind a head are first seen at −Interval. Implemented in `engine/spawning.py` and `cpp/full/fs_round.cpp` (`head_starts_next_tick` and `gap:sent_head_first_tick` deleted); test `test_engine_spawning::test_sent_wave_head_ticks_in_its_arrival_tick`. Confirmed on an authoritative receiver 2026-10-21 (session P, local field: heads 1869 / 6387 / 13079 / 13195 at `−Interval + dt`, `test_private_park_economy::test_sent_wave_head_ticks_in_its_arrival_tick_on_the_receiver`) | every send's spawn tick |
| G5 | `.map` `PathPointDistanceFromEnd` / `SentPathPointDistanceFromEnd`: purpose UNKNOWN, no knob | leak distance / send spawn point |
| G6 | Untyped rule keys with gameplay meaning (TowerBoost*, BloonBoost*, LoseLives*, MaxNumberOf*, ...): neutral in Assault/Boosts Only, guarded only by test_rules | other rulesets |
| G7 | `CGameScreen::ProcessSuddenDeath` (per tick) not modelled; SuddenDeathRound unset in this arena | other arenas |
| G8 | Placement UI dead zones (HUD areas) UNKNOWN and ignored; rect mask-bounds strictness without a knob. (Overlap part CLOSED 2026-10-17, [fix-place]: rect/circle is `Collide(AABoundingBox2D, BoundingCircle2D)` @0x100852933 with its centre-distance early-outs and segment edge tests, rect/rect and circle/circle strict, all float32 on world positions, ES §6.2b; the swamp m1 Battles TV placements at ticks 1892, 2826, 4171 and 27423 that the nearest-point rule rejected now pass, `tests/verify/test_placement_overlap_trace2.py`) | edge placements |
| G9 | Simultaneous death (`both_dead`) in the real two-client game: which client reports first is unknown | match result on a tie |
| G10 | Per-client round-1 StartGame offset and real latency jitter; the opponent mirror and empty-region sync are not simulated (observe_opponent_field = "authoritative") | visibility, Bloon Boost / send arrival |
| ~~G11~~ | FIXED (RE-AIR, verify2). Heli Pilot and Monkey Ace fly and attack: `bloonsim/engine/aircraft.py` (ES §6.3a; flight modes FollowPath, Patrol, FollowPlayer, LockInPlace, Pursuit; `SetCursor` drives FollowPlayer from v3 traces' recorded cursor). Both are among the 21 towers verified against the full-roster Sandbox trace (main `36e50b4`; `engine_semantics.md` "Verified against real trace 2026-10-17"). Left: flight mode RedeployTower (0x10) reports `aircraft:RedeployTower` | Heli redeploy only |
| G12 | Handlers still stubbed (checked 2026-10-17 in `bloonsim/engine/tasks/special.py` and `aircraft.py`): **TransferGame** (Cobra) and **RedeployTower** (Heli task and flight mode) report UNIMPLEMENTED. Implemented since this table was written: RestoreAmmo, BloonAdjustment, BoostReducer, PlayerDamage, EnableWeaponSlot, ChangeSubtaskEnabled, OverclockTask (`engine/abilities.py`), RBEProjectile (`engine/projectiles.py`), TrapBloon, Sacrifice; statuses BloonChipperSuck, MoveToPath, TempestTornado move (`engine/status.py`, ES §5.8/§5.9). `PercentageChance` for statuses other than MoveToPath/Tornado is still ES UNKNOWN 4 | Cobra TransferGame upgrade; Heli redeploy |
| G13 | Task types used only by non-Boosts-Only powers have no handler (AddCashMult, DisableUIFeature, ForceSellTower, GiveCashForLeaks, GrantCashPerPop, IncomeOverTime, IncomeTax, MoneyChange, ParticleEffect, TargetAlLBloonsInRange, UITowerCostMult, WeaponBurstFire) | other rulesets only |

Formerly listed gaps now covered by knobs: ES UNKNOWN 14 (Bloon Boost on children, `bloon_boost_child_copy`, WS4) and
the incremental-vs-rebuild upgrade question (`upgrade_swap_replay`, WS1; default `rebuild_file_order`).

## Findings against main (fdba044)

> **Historical (marked 2026-10-17).** Findings from the WS8 validation against `fdba044`; not re-checked against
> current main. Kept for the record.

| # | Test | Expected | Actual |
|---|---|---|---|
| F1 | test_engine_towers::test_top_tier_tower_runs_against_a_bloon_column[MonkeyBuccaneer-111122] (and every Buccaneer sequence with path-1 tier 4, 21 of 91 in the dynamic report) | runs; unimplemented parts reported as UNIMPLEMENTED | `KeyError: "unknown tower 'AircraftCarrier.tower'"`: the Aircraft Carrier's tower reference keeps its `.tower` file suffix when passed to `gd.resolved` (data/upgrades.py `_check`) |
| F2 | test_scenario::test_scenario_bloon_position_matches_its_distance | a scenario bloon at distance 150 of route 0 is at the route point (193.9, 99.4) | (208.0, -47.0), the spawn point: `build_state` sets `distance` (and `route`) after `add_bloon` but not `x`/`y`/`underground`; positions are only fixed by the first BLOONS-phase move, so a stunned/frozen scenario bloon stays at the spawn point and observations before the first tick are wrong. Scenario bloons also count as natural and advance the pattern rotation |

Notes from validation (not mismatches): income pays at 360, 720, 1080 (ES §2.3 carry-over timer); idle vs idle
round 2 starts by the fail-safe at tick 1721, before the round-1 reds have leaked; bank deposits continue after a
field completes its round (shots spread over `GetDuration()` plus wind-ups and RandomFire delays), so interest at
completion applies to 39 of the 45 deposits of round 2 in the cleared-field scenario; `ResolutionPolicy` docstring
in data/upgrades.py still says the default is `none` while the default is `rebuild_file_order`.

## Conformance report snapshot (main fdba044, natural purchase order, 300 ticks)

> **Historical (marked 2026-10-17).** Snapshot from `fdba044`; several fallbacks listed here (for example
> `child_spacing_px`, now from world-x sprite bounds) were resolved by the real-trace fixes. Regenerate with the
> command below for the current state.

UNKNOWN fallbacks reached by player towers: `child_spacing_px` (almost every tower: no per-type spacing data),
`projectile_default_radius`, `random_fire_model` (Farm, Engineer, Mortar, Spike Factory), `chain_tasks_model`
(Apprentice, Village), `ray_intersect_model` (Dartling 4/x), `strong_glue_moab_speed_mult` (Glue 3/x+),
`diminishing_returns` (Ice), `return_to_sender_movement` (Bloonchipper). UNIMPLEMENTED: see G11/G12. Regenerate
with `python tools/conformance_report.py --dynamic --all-orders`.
