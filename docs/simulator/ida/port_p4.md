# Port P4: rounds, sends, cash, game flow and powers against the decompile

Decompiles from `tools/ida_run.py --db portP4c decomp` (files in `game_data/ida/out_portP4c/`). The copies `portP4` and
`portP4b` broke during the pass (IDA "Database is empty", internal error 1228, after an `--asm` call); `portP4`'s
first batch showed shifted string and float constants and is not used. One line per function: address, what was
compared, result. The ledger rows (`ledger.tsv`) carry the same note.

## Changed

- 0x1000938ea CRoundFactory::Create, 0x100093680 ConstructFreeplayRound: `(start, duration) *= (TimeMul, f32(GapMul *
  TimeMul))` in one mulps (CGameRules +0xbc TimeMul, +0xcc GapMul). The sim rounded twice, `f32(f32(d * TimeMul) *
  GapMul)`. Same result with GapMul 1.0 (Default.mode); differs by an ulp with Speed.mode (0.4666662 / 0.7).
  `engine/spawning.py wave_timing`, `cpp/full/fs_round.cpp generated_wave` and `freeplay_round`.
- 0x1000938ea Create reads IsRegen after `ModifyWave`, so `ModifyWave`'s DisableRegenBloons clear (CGameRules +0x18c =
  SGameRulesInfo +0xbc) never reaches a file wave. The sim cleared regrow when the rule was set.
  `engine/spawning.py natural_wave_runtime`.
- 0x100093680 ConstructFreeplayRound, 0x1000932ec GenerateInterval: the interval is computed in double and returned as
  a float; the group's duration is `f32((float)count * interval)` and the start accumulator is a float. The sim kept
  the interval, the duration and the start in double. `engine/freeplay.py`, `cpp/full/fs_round.cpp freeplay_round`.

## Equal or not gameplay

- 0x100093104 GenerateBloonType, 0x100093205 GetBloonCount: one MINSTD step, roll % 100 against the float weights
  `(int)f32(f32(A - (float)x) * B)` clamped at 0 (Rainbow 1024, Ceramic 2048, MOAB 4096, BFB 0x2000, else ZOMG
  0x4000); counts 4x+40, 3x+20, 3 + (rng & 3), 1 + (rng & 1), 1. Equal to `engine/freeplay.py`.
- 0x10009386e ModifyWave: BloonLevelOffsets shift (empty in the data), forced-camo mask, DisableRegenBloons.
- 0x1000943da Instantiate, 0x10029bdc2 CRound::AddWave, 0x10034aeb6 CBloonWave::RemoveModifier, 0x1000933d2 /
  0x100093676 CRoundFactory ctor (round seed from `clock()`, ES 7.1).
- 0x100155b50 / 0x100155bc4 CRoundManager ctor, 0x100155c20 Clear, 0x100155dca AddRoundHierarchy, 0x100155ef2
  ClearRoundHierarchy, 0x1001572a0 CalculateDuration, 0x1001572b8 CalculateRBE, 0x100155dc0 SetSpawnBloons,
  0x100156ff6 RemoveModifier (callers: CBloonManager::Process 0x10010b8d8 when a spawn modifier is dropped).
- Not gameplay: 0x1001572ce EndRound (only caller CSandboxHud::ClearBloons), 0x100156038 RemoveBloonWave (tutorial
  overlay and its event 19 only), 0x100156138 SendBloonWave(card) (card modes), 0x10015702e StartGame (a tower-info
  cache), 0x100155d50 GetRoundHint (UI text).
- 0x1002122b6 / 0x100212a92 CGame ctor: +0xe17 = 1 until the first round start; empty-region sync settings.
- 0x1002137f0 EndGame: +0xe16 = 1, rm+0x40 = 0, profile+0x220 = 1 (the flag rounds.md left unidentified).
- 0x1002178a2 HandleEvent(CRoundStartedEvent): +0xe17 = 0, profile round = rm round, +0xe1c = LoseLivesGracePeriod +
  LoseLivesTimer (-1 / -1 in Default.mode).
- 0x100217d70 HandleEvent(CGiveMoneyEvent): unless +0xe16, AddMoney((double)(int)amount, 0x80).
- 0x100217ef8 HandleEvent(CTowerSpawnedEvent): local field: tower and +0x128 children seeded from `clock()` (ES 7.2),
  network event 15; mirror: placement check for analytics.
- 0x100215dc8 LoadGameProfile, 0x100214cda LoadRules, 0x100214944 ResetGame.
- 0x100086c58 CGameRuleFactory::Create, 0x10008a1ba SGameRulesInfo ctor, 0x10029c3cc CGameRules ctor,
  0x10029cd12 GetBloonLevelOffset, 0x10029cd76 GetMaxTowerPathUpgrade, 0x10029ce0a HasSpaceForTower.
- Not gameplay: 0x100216498 AddRainFall, 0x100215fde AddSnowFall, 0x1002169a2 / 0x1002167ae tower sparkles,
  0x100217eec HandleEvent(CTowerPurchaseAgentEvent) (empty), 0x100218a2e HandleEvent(CPowerPlayedEvent) (network
  event 51), 0x100218ba4 HandleEvent(CCollectedCollectablesEvent) (id list for the network), getters 0x100212ef0,
  0x1002177b2, 0x1002177c0.

## Open

- 0x100215a92 CGame::LoadMap: builds 64 region ends per path (weights k^2/100 + 44.8) for the empty-region sync; the
  sim removes the bloons a recording shows vanishing and has no regions.
- 0x100215094 CGame::LoadSetup: towers whose STowerInfo +0x4c is non-zero become limited towers; the sim has no
  limit. MoneyModifier and StartRound come from the screen packet, not the mode file.
- 0x10029cca4 CGameRules::GetBloonInitialHealthModifier: the product `round factor x BloonInitialHealthModifier`
  is formed first, and CBloonManager::Add skips it for a sent MOAB-class bloon before DifficultyMOABFullStrengthRound
  (0.5 only). The sim (`engine/bloons.py initial_health`) multiplies the health by each factor in turn and applies
  them before the 0.5. Equal in the data (the map is empty; the round factor starts after round 31 and the halving
  ends at 30). The health multiply in Add is hidden in the decompile (bloons port).
