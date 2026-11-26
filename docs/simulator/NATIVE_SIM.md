# Running the game's own simulation for forecasts: feasibility (static reading, BTDB-Steam v6.24)

Sources: the IDA database (`tools/ida_run.py --db spike`, Hex-Rays output in `game_data/ida/out_spike/`), the
recorder dylib (`tools/trace/recorder.cpp`, `tools/trace/build.py`), its log (`game_data/traces/recorder.log`) and
`docs/simulator/ida/*.md`. Nothing was loaded or run. "Unverified" marks every statement not read in a decompile or
a file. Addresses are unslid image addresses (base 0x100000000).

## 1. The binary

- Format: Mach-O `MH_EXECUTE`, x86_64, one slice (IDA loader: "Mach-O file (EXECUTE). X86_64", `game_data/ida/init.log`
  lines 8 and 19; no slice choice was offered). The recorder is built `-arch x86_64` for "the Rosetta-translated
  BTDB-Steam process" (`tools/trace/build.py:1`, `:87`); the game runs under Rosetta 2 on this machine.
- Position independence: the recorder logs `_dyld_get_image_vmaddr_slide(0)` at load (`recorder.cpp:4392`, `:4414`);
  `recorder.log` has a different non-zero slide per launch (0xc38000, 0x25f3000, 0x9b9000, 0xffd000, 0x6d0000), so
  the image is PIE and ASLR-slid. The `MH_PIE` header bit itself was not read (unverified, implied by the slides).
- Symbols: 43 563 functions in the database; 1 788 have IDA's `sub_` placeholder names (`find sub_1`), the rest carry
  Itanium-mangled C++ names (classes, methods, argument types), e.g. `CGame::ProcessGame`,
  `CBloonManager::PopBloon(CBloon*, ...)`, `__ZN5CGame4InitEP17SGameScreenPacket`. Vtables have `__ZTV` symbols
  (`vtable CBloon` lists 72 named entries). Source paths are embedded in log strings
  (`.../Battles/Game/Managers/TowerManager.cpp`, `CTowerManager::Process` @0x10016de4c). Field names are not present:
  object layouts are known only as offsets.
- Linked dynamically (load-command strings in the header, `find .dylib`, `find .framework/`): `libz`,
  `@loader_path/libsteam_api.dylib`, `@rpath/discord_game_sdk.dylib`, `libobjc`, `libc++`, `libSystem`, and the
  frameworks ApplicationServices, AppKit, AudioToolbox, IOKit, OpenAL, OpenGL, QuartzCore, Security,
  SystemConfiguration, Foundation, CFNetwork, CoreFoundation, CoreServices.
- Linked statically into `__text` (named functions found): libcurl (`_curl_easy_init` @0x1009804fe), libpng
  (`_png_create_read_struct` @0x1007e79dc), TinyXML / ticpp (@0x1007ab..0x1007b2..), json_spirit, boost (bind,
  function, variant), a zip writer (`_zipOpenNewFileInZip3` @0x1007a50b8), the Ninja Kiwi NK* client library
  (`NKFileClient`, `NKModuleStorage`, `NKModulePubSub`), the game's own renderer classes (`CCompoundSprite`,
  `CRenderableTextureObject`, `CTextureManager`), particles (`PARTICLES::CParticleEmitter`), sound
  (`C_GameSFXManager`). OpenGL and OpenAL are system frameworks (dynamic); Steam and Discord are bundled dylibs.

## 2. What one simulation step needs

### The object graph of one field
`CGame` (0xee8 bytes, `operator new(0xEE8)` in `CGameScreen::Init` @0x1004c41a2, lines 769/781/787 of the
decompile). `CGame::CGame(CGameSystemPointers*, eSimulationType, SPlayerPacket*)` @0x1002122b6:
`+0xe0` = the field's `CGameSystemPointers` (GSP), `+0xe10` = simulation type (0 = the local player's field, 1 = the
other field and both fields when spectating; `CGameScreen::Init` passes 0 / 1), `+0xe40` = the player packet; type 0
also reads `NKSKUSettings::GetInstance()` "settings/network/empty_region_sync_*" into `+0xea8..+0xeb4`.

GSP (0x2a0 bytes). `CGameSystemPointers::CGameSystemPointers` @0x1000c3b7e copies an `IBasePointers` block into
`+0x08..+0xd8` and stores the managers; offsets read in `CreateRemotePlayerGSP`, `ProcessGame`, `UpdatePointers`:

| GSP offset | object | per field? |
|---|---|---|
| +0x08 | `CTextureManager` (`CGame::Init` @0x10021381e: `GetSpriteInfoPtr(gsp+8, "InGame", "sparkle_shared")`) | shared (copied from the local GSP) |
| +0x30 | copied into each factory's `+0x48` by `UpdatePointers` (type not read, unverified) | shared |
| +0x78 | `CLegacyNetworkQueue` (`SendNetworkEvent(..., gsp+0x78)` in `CGame::Process`) | shared |
| +0xc8 | `CEventManager` (0xf8) | new per field |
| +0xe0 | `CBloonManager` (0x3170) | new |
| +0xe8 | `CWeaponTaskManager` (0x60) | new |
| +0xf0 | `CTowerManager` (0xf0), `SetIsRemote(true)` on the remote GSP | new |
| +0xf8 | `CRoundManager` (0x78) | new |
| +0x100 | `CPathManager` (0xb8) | new |
| +0x108 | `CAircraftManager` (0x120) | new |
| +0x110 | `CManualWeaponManager` (0x50) | new |
| +0x120 / +0x128 / +0x130 / +0x140 | `CTowerFactory` / `CWeaponFactory` / `CBloonFactory` / `CPowerFactory` | cloned per field (`::Clone(gsp)`) |
| +0x148 | `CRoundFactory` (0xb0) | new |
| +0x138, +0x150.. | `CBloonSetFactory`, `CUpgradeFactory`, `CLabFactory`, lists (constructor argument order) | shared (memcpy) |
| +0x1c8 | `CPlayerProfileV1` (0x1420; the remote one is a fake, file name "ProfileFake.save") | new |
| +0x1d0 | `CGameProfile` (0x388: cash, lives, income, round, power trackers) | new |
| +0x1d8 | the rules (`ProcessGame` reads lose-lives `+0x174`, interval `+0x170`) | shared (unverified that it is the same object) |

`CGame+0xe28` = `CMap`, `+0xe30` = `CGameRules` (`+1` PauseBetweenRounds), `+0xe48` an object list processed by
`vt+0x18`, `+0xe60` particle emitters.

`CGameScreen::CreateRemotePlayerGSP` @0x1004c86d4 is the game's own "build a second field" routine: it copies the
local GSP's `IBasePointers` block and its pointer table (`memcpy(v2+0xe0, local+0xe0, 0x1c0)`), then allocates new
profile, event manager, bloon / path / weapon-task / round / tower / aircraft / manual-weapon managers and a round
factory, clones the tower, weapon (`+0xa0` = 1 on the clone), bloon and power factories, wires every manager to the
new GSP (`vt+0x38(gsp)` or `+0x30 = gsp`) and calls `CGameSystemPointers::Load` @0x1000c4706 (=
`CBloonManager::Load`). `CGameScreen::Init` calls it once (playing: the opponent's field) or twice (spectating);
`CGameScreen::InitSide` @0x1004c8b18 then applies projectile skins (`CWeaponFactory::ApplySkin`,
`CTowerFactory::ApplySkin`) and sets player names into the bloon manager (`+0x3128`, `+0x3110`).

### The step
`CGame::Process` @0x100213f60 -> `CGame::ProcessGame` @0x10021414a -> `CGameSystemPointers::Process` @0x1000c4718
(bloons `vt+0x28`, weapon tasks, towers, `CRoundManager::Process` @0x100155f04, aircraft, `CleanTargets`), then
`CMap::Process` @0x100228250, `CGameProfile::Process` @0x10024aa5e, the empty-region report, the `+0xe48` list, the
particle emitters, the lose-lives timer, the round-end check (`docs/simulator/ida/frame.md` §1 has the order).

Calls out of pure simulation on that path (read in the decompiles named):

| call | where | gameplay state depends on it? |
|---|---|---|
| `SendNetworkEvent(SOpponentCollectedCollectable 31 / SOpponentEcoData 66)` | `CGame::Process`, only `+0xe10 == 0` | no (a message; skipped for type 1) |
| `SendNetworkEvent(SOpponentDeclaredEmptyRegions 58)` + `GetBloonsBetweenDistancesSecondsAgo` | `ProcessGame`, only type 0 with `+0xea8` | no (a message) |
| `SendNetworkEvent(tower message)` every `+0xcc` s | `CTowerManager::Process`, only when `this+0xc8 == 0` (that byte is the `SetIsRemote` flag: unverified) | no |
| `CEventManager::SendEvent` (synchronous): `CBloonPoppedEvent`, `CBloonEscapedEvent`, `CTowerRemovedEvent`, `CTowerModifierApplied`, `CLostGameEvent`, `CRoundEndedEvent` | `PopBloon` @0x10010b13c, `CTowerManager::Process`, `ProcessGame` | yes for some handlers: `CGame::HandleEvent(CBloonEscapedEvent)` @0x1002177d4 takes the lives; `CGrantCashPerPopTask` pays per pop; `CGameScreen::HandleEvent(CRoundEndedEvent)` @0x1004d7914 schedules the next round (local game only, `rounds.md`). Handlers subscribe per event manager (`CGame::Init` subscribes 14 events to `gsp+0xc8`); which screen / UI handlers subscribe to a remote GSP's manager was not read (unverified) |
| `PARTICLES::CParticleEmitter::Process` / `HasAliveParticles` | `ProcessGame` (`CGame+0xe60` list) | no (drawing), but `SpawnParticle` @0x10071a1fc calls libc `rand()` 17 times |
| the `+0xe48` list `vt+0x18` | `ProcessGame` | not read (unverified) |
| `CMap::Process` | `ProcessGame` | not read (props, per `frame.md`; unverified) |
| sprite rotation / spin of projectiles | `CProjectile::Process` @0x10041a702 | no (`projectiles.md` §1) |
| `WeaponStartedFiring` (tower animation) | `CWeapon::BeginFiring` @0x10036d284 | not read whether animation timing feeds back (unverified) |
| `CLogging::PrintError` | `CTowerManager::Process` | no |
| **sprite bounds**: child spacing `s = (GetMaxXY.x - GetMinXY.x) * 0.5` capped at 20 | `PopBloon`, via `CBloon vt+0x1a8` / `vt+0x1a0` = `CCompoundSprite::GetMaxXY` @0x100173be4 / `GetMinXY` @0x1008e32dc | **yes**. `CBloon` is a `CCompoundSprite` (its vtable @0x100bfa820 is the sprite's: `Draw`, `SetXY`, `GetXY`, `SetTexture`, ...); `CCompoundSprite::GetMaxX` @0x1008e32a0 = `scale(+0xc0) * bound(+0x18c or +0x194) + position(vt+0x110)`. The bounds come from the compound-sprite data the texture manager loads, so a field built without the sprite data spaces children differently |
| positions | `CBasePositionableObject::GetXY` / `SetXY` (sprite vtable entries 11, 33) | **yes**: a bloon's position is its sprite node's position |
| libc `rand()` (`xrefs _rand`) | gameplay: `CRandomFireTask::FireSubTasks` @0x10041c3aa/0x10041c3b2 (`towers.md`), `CGameScreen::ActivateTowerMegaBoost` @0x1004d3eaa; non-gameplay on the step path: `CParticleEmitter::SpawnParticle`, `GetFuzzyValue`, `CSnowModifier::Update`, `CPopManager::CreatePop` @0x100137eb7, `C_GameSFXManager::Play` @0x10015e08e, `CParticleEffectStatusEffect::Process` @0x1001fa9ca, `CLightning::ApplyNoise` @0x100349094, and every `CCryptStoreXORStaticRandKey<T>::Set` (e.g. @0x10000e234 int, @0x1001039ac double) | **yes**: one process-wide libc state shared by gameplay draws and by drawing / sound / every encrypted store (cash, lives and round are `CCryptVar<...XORStaticRandKey>`). The engine's own RNGs (tower, round factory, bloon manager) are object fields (`recorder.cpp:8-9`) |
| clocks | none read on the step path: `dt` is the argument (`SGameTime`); `CGameScreen::Process` @0x1004ce6fe makes the fixed step (`frame.md`) | no wall clock inside the step (as far as read) |
| file IO, Steam | none on the step path (as far as read) | - |

Global singletons seen on the paths read: `CLogging::GetSingletonPtr`, `CGlobalVariables::Instance` (screen size,
`CGameScreen::Init`), `NKSKUSettings::GetInstance` (`CGame::CGame`, type 0), `DGAnalytics::Instance`,
`RichPresence::Instance` (`CGameScreen::Init`), the libc `rand` state, and the static XOR keys of
`CCryptStoreXORStaticRandKey<T>` (`::Init` @0x10003fdc4 int, @0x10024feec double, ...). Every other object on the
step path is reached through `CGame+0xe0` (the GSP); the shared GSP members are the texture manager, the network
queue, the rules (unverified) and the shared factories / data lists.

Thread: the step runs inside `-[NSGLView drawView]` -> `CBloonsTD5Game::DrawView` -> `CApp::DrawView` ->
`CGameScreen::Process` (`recorder.cpp:84-87`); the recorder's first-tick check records whether it ran on the AppKit
main thread (`recorder.cpp:1010`).

## 3. What constructing a match needs

`CGameScreen::Init` @0x1004c41a2 (2258 decompiled lines): `CBaseScreen::StartUsingAsset` ×8 (texture / sprite
assets), `CTextureManager::GetSpriteInfoPtr(.., "in_game_hud", "side_hud_bg")` and `CGlobalVariables` screen size for
the layout, then `CreateRemotePlayerGSP` + `InitSide` ×2, then for each slot `new CGame` (`CGame::CGame(gsp, type,
packet)`), `CGame::Init(SGameScreenPacket)`, `CGameScreen::ResetGame`, HUD quads and compound sprites
(`CColouredQuad`, `CTextureManager::LoadCompound`), analytics and rich presence. The local field uses the app's GSP
(`CGameScreen+0x1c8`), which exists from start-up.

- Data: the factories are clones of the app's (`CTowerFactory::Clone` @0x1000a652c, `CWeaponFactory::Clone`
  @0x1000bc8ea, `CBloonFactory::Clone` @0x100084316, `CPowerFactory::Clone` @0x10012d234), so the `.jet` data is
  loaded once at start-up (`CBloonsTD5Game::LoadContent` @0x10001d1d4, not read; unverified) and only copied per
  field. The map (`CGame+0xe28`) and rules come from the screen packet (not read further; unverified).
- `CGame::Init` @0x10021381e: `CManualWeaponManager::Init`, a sprite lookup in the texture manager, two particle
  modifiers, 14 event subscriptions.
- Window / GL: the texture manager (`gsp+8`) is needed by `CGame::Init` and by the sprite objects bloons and towers
  are; whether `CTextureManager` / `LoadCompound` need a GL context to load sprite data (texture upload) was not read
  (unverified; libpng and OpenGL are linked). Steam / network session: `CreateRemotePlayerGSP` and `CGame::CGame`
  with type 1 take no network objects other than the copied `gsp+0x78` queue pointer; the network sends on the step
  path are skipped for type 1 and for a remote tower manager (above).

## 4. State copy

- `CGameProfile::Save` @0x10024ab2c writes `Game.save` through `CJSONWrapper` (the app's `CBaseFileIO`): version,
  mission, level, mode, difficulty, game type, Health, Money, CurrentRound, inventory, and per tower Type, Position,
  PopCount, Target, UpgradePathA/B, MoneySpent, TargetPosition, Ace flight path and distance, Heli position / mode /
  patrol points / target, EnabledWeaponSlots, TempleBonusDamage, BankedMoney, WeaponCooldowns. No bloons, no
  projectiles or tasks, no RNG states, no round-spawn progress. `CGameProfile::Load` @0x1002481a8 reads the same file
  ("Game.save", `rounds.md`) and rebuilds towers (`aircraft.md`: it calls the aircraft setup at 0x100249cb4). It is
  the single-player between-rounds save, not a field snapshot.
- Other `Save` functions (`find ::Save`): map mask, sparse graph, player profile, editor, NK storage, special events,
  XML documents. No `Serialize` / `Snapshot` of a field was searched beyond `::Save` and `::Clone` (the names
  `Serialize` / `Snapshot` were not searched: open).
- `::Clone` exists for the factories (above), `CWeapon::Clone` @0x10036e542, `CProjectile::Clone` @0x100419b26,
  `CBloonStore::Clone` @0x100356316, every weapon task (`CApplyDamageTask`, `CRandomFireTask`, ...) and movement
  (`CTargetMovement`, `CForwardMovement`, ...). Whether these copy live state or only instantiate a definition was not
  read (unverified). There is no `CBloon::Clone`, `CBaseTower::Clone`, or clone / copy constructor of any manager or
  of `CGame` / `CGameProfile` in the name list.
- So a forecast cannot copy a field with the game's code. It needs a second object set (the game's own routine
  `CreateRemotePlayerGSP` builds one) filled field by field from the real one: profile values through the
  `CCryptVar` setters, towers through the tower factory plus upgrades plus per-weapon timers / ammo / targets, bloons
  through the bloon factory plus position, distance, health, statuses, ancestor and hit rings, projectiles and tasks
  through their factories plus movement state, the round manager's waves and sent queue, and the three engine RNG
  states. The field list the recorder already reads (`recorder.cpp:4-12`, `btdb_layout.h`) is the list of what
  must be written.

## 5. The three ways to run the code

### (a) Inside the running game, through the injected dylib
Facts:
- The dylib is injected with `DYLD_INSERT_LIBRARIES` and only swaps `__DATA,__const` vtable pointers
  (`recorder.cpp:1`, `:97`); it already runs code on the game thread after each fixed step (the FixedProcess hook) and
  on the main run loop (input drain).
- `CreateRemotePlayerGSP` is a member of `CGameScreen` reading only `this+0x1c8` (the local GSP); calling it again
  would build a third field set wired to the same shared texture manager, network queue and data.
- Shared mutable state between a forecast field and the real fields: libc `rand()` (gameplay draws in RandomFire and
  MegaBoost; the encrypted stores call it on every set), the network queue pointer, `CLogging`, the texture manager
  (sprite creation for every new bloon / projectile), the shared factories' data. None of these has a lock on the
  paths read. Stepping a forecast on a worker thread while the game thread steps the real fields would run two
  threads through these (unverified whether any is safe); stepping on the game thread between frames serialises it
  but lengthens the frame (each `CGame::Process` call's cost was not measured).
- A forecast field's `rand()` calls advance the process's libc state, so the real fields' later `rand()` draws
  (RandomFire offsets) change; `srand` / reading the libc state would need saving and restoring it around a forecast.
Must be built: a field-state writer for every object kind (section 4), event-manager isolation (the forecast's
`CEventManager` with only the `CGame` handlers), the rand save / restore, the forecast driver (N calls of
`CGame::Process` with a `SGameTime`), teardown (destructors of the managers: `~CGameSystemPointers` @0x1000c3fb4
exists; whether it frees the managers was not read).

### (b) A separate headless host process
Facts:
- `MH_EXECUTE` images cannot be `dlopen`ed by dyld as is (dyld refuses an executable; unverified against the current
  macOS dyld). A loadable copy would need its header re-marked as `MH_DYLIB` with an `LC_ID_DYLIB`, its
  `__PAGEZERO` handled, and re-signing; it would bring `libsteam_api.dylib` (`@loader_path`), `discord_game_sdk.dylib`
  (`@rpath`), AppKit, OpenGL, OpenAL as load-time dependencies, and run its static initialisers (`__mod_init_func`;
  count and contents not read) at load. The code is x86_64, so the host must be an x86_64 process (Rosetta).
- PIE (section 1): the image can be mapped at any slide; the host would call functions at `slide + address`.
- Building a field would mean reproducing start-up: the app's GSP (`CGameSystemPointers` constructor takes 29
  pointers incl. `CPlayerProfileV1`, `C_AdManager`, `CMatchmakingManager`, `CChatSystemManager`,
  `Replays::CReplayManager`, `CTournamentSearch`), the factories loaded from the `.jet` data, the texture manager
  with sprite data (child spacing needs it), then `CreateRemotePlayerGSP` / `new CGame` / `CGame::Init`.
- `fork()` gives copy-on-write state copies of a whole process; a process that has started AppKit / CoreFoundation
  run loops or GL is not safe to use after `fork()` without `exec` (Apple documents this for CoreFoundation;
  unverified for this program). A host that never touches AppKit / GL and only calls the simulation could fork.
Must be built: the dylib conversion (or a custom Mach-O loader that maps segments, binds imports and applies rebases
itself, with stub replacements for AppKit / GL / OpenAL / Steam / Discord imports), the start-up sequence for data
and texture manager without a window, the state writer of section 4 (fed from the ring), the fork driver.

### (c) Emulation of the step functions
Facts:
- The step code is x86_64 with SSE scalar float (`xmm` registers in every decompile read); results are IEEE single /
  double, so an x86_64 emulator (e.g. Unicorn) reproduces them bit for bit if it implements SSE exactly (unverified
  per emulator).
- The emulator needs the image mapped with rebases applied, every import stubbed (`rand`, `operator new` / `delete`,
  `memmove`, libc++ `std::string` and vector helpers, `objc_msgSend` if reached), and the whole field object graph
  present in emulated memory, plus the shared objects (texture manager data, factories) the step dereferences.
- The state comes either from a memory copy of the live game process (the dylib can read it: it already does,
  `recorder.cpp:394`) or from building the objects as in (b).
- Cost: an interpreter runs the step many times slower than native (no measurement here).
Must be built: the loader into the emulator, import stubs, a memory image of the field (a heap copy with pointers
rebased, or a full process memory dump), the driver.

## 6. Per way: unknowns static reading does not settle, and the smallest experiment

All experiments below load or run the game's code and need the owner's explicit go. None was run.

| way | unknowns | smallest experiment |
|---|---|---|
| (a) in-process | whether a third `CreateRemotePlayerGSP` + `CGame(type 1)` + `CGame::Init` builds and steps without touching UI / screen handlers; whether its destructors free cleanly; what the `+0xe48` list, `CMap::Process` and `WeaponStartedFiring` do; thread safety of the texture manager and libc `rand` under a second thread; the cost of one `CGame::Process` | in an offline (sandbox / single-player) match, from the existing FixedProcess hook: call `CreateRemotePlayerGSP(screen)`, `new CGame(gsp, 1, packet)`, `CGame::Init(packet)`, then `CGame::Process(game, step)` 600 times on the game thread with no towers and no bloons, save/restore the libc rand state around it, log crashes, time per step, and the real fields' trace before / after (unchanged = isolation holds) |
| (b) host process | whether dyld loads a re-marked copy at all (header, code signature, `__PAGEZERO`); what the static initialisers do; whether the texture manager / sprite data load without a GL context; the start-up sequence that builds the app GSP and factories without a window | an x86_64 host that maps the image with a minimal loader (no dyld), stubs all imports to a logging trap, and calls one leaf function with no object graph (e.g. `CBloon::GetRBE`-class getter on a hand-made object, or `CRound::GetDuration` @0x10029bd2c); then the static-initialiser list, then `CBloonsTD5Game::LoadContent` to see which imports it reaches |
| (c) emulation | SSE exactness of the chosen emulator; how many imports one `CGame::Process` reaches; the size of the reachable heap; speed | dump one field's reachable heap from the dylib (pointer walk from `CGame`) at one tick, load it plus the image into the emulator, run `CGame::Process` once, compare the field's records with the next real tick's trace record |

Open items from this pass (not read): `CMap::Process`, the `CGame+0xe48` list, `CBloonsTD5Game::LoadContent`,
`CTextureManager::LoadCompound` and whether it needs GL, `CTowerManager::SetIsRemote`, the `__mod_init_func` list,
`~CGameSystemPointers`, the `Clone` bodies, searches for `Serialize` / `Snapshot`, who subscribes to a remote GSP's
event manager.
