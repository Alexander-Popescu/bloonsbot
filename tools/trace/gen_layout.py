"""Static verification of every address / field offset the trace tooling uses, and generation of the layout files.

Reads the BTDB-Steam 6.24 binary copy (read-only) with ``xcrun nm`` / ``xcrun objdump`` / ``xcrun dwarfdump`` and
checks, for every hook address and every field offset, the instruction or symbol that proves it (the "evidence"
table below). If every check passes it writes:

* ``tools/trace/btdb_layout.h``  - constants for ``recorder.cpp`` (hook slots, offsets, crypt key tables, UUID,
  the vtables of every class derived from ``CProjectile``);
* ``tools/trace/btdb_layout.json`` - the same data for ``lldb_checks.py`` and ``bloonsim.trace``.

Usage (via the project runner, see docs/ground_truth/RUNBOOK.md):
  python3 -I tools/venv_run.py <worktree> tools/trace/gen_layout.py [--binary PATH] [--check-only]

Exit code 0 = every check passed. ``tests/trace/test_layout_static.py`` runs ``--check-only`` when the binary
copy is present.
"""

from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def repo_game_data(rel: str) -> str:
    """``<repo root>/game_data/<rel>`` for the first directory above this file holding ``pyproject.toml`` where it
    exists (worktrees under ``<main checkout>/wt/`` use the main checkout's git-ignored copy), else the nearest
    root's."""
    roots, d = [], HERE
    while True:
        if os.path.isfile(os.path.join(d, "pyproject.toml")):
            roots.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    roots = roots or [os.path.abspath(os.path.join(HERE, "..", ".."))]
    for r in roots:
        if os.path.exists(os.path.join(r, "game_data", rel)):
            return os.path.join(r, "game_data", rel)
    return os.path.join(roots[0], "game_data", rel)


DEFAULT_BINARY = repo_game_data("bin/BTDB-Steam")
EXPECTED_UUID = "6F1F6F1D-B5F9-3757-842F-A9EBAF662F59"

# ------------------------------------------------------------------------------------------------------------------
# Evidence: (name, address, regex that must match the instruction text at that address, meaning).
# The offsets below are exactly the ones recorder.cpp / lldb_checks.py read.
# ------------------------------------------------------------------------------------------------------------------
EVIDENCE: list[tuple[str, int, str, str]] = [
    # tick loop (CGameScreen::Process) and the per-tick virtual call we hook
    ("gs.games", 0x1004CE89B, r"mov\s+rdi, qword ptr \[rbx \+ 8\*r13 \+ 0x1040\]", "CGameScreen+0x1040: CGame*[2]"),
    ("gs.game_process_call", 0x1004CE8A6, r"call\s+0x100213f60", "CGame::Process per slot per tick"),
    ("gs.controllers", 0x1004CE8AB, r"mov\s+rdi, qword ptr \[rbx \+ 8\*r13 \+ 0x1060\]", "CGameScreen+0x1060: controller*[2]"),
    ("gs.fixedprocess_call", 0x1004CE8BE, r"call\s+qword ptr \[rax \+ 0x18\]", "controller vtbl+0x18 FixedProcess, per tick"),
    ("gs.fixedprocess_call_spectate", 0x1004CBC51, r"call\s+qword ptr \[rax \+ 0x18\]", "same call in ProcessSpectating"),
    ("gs.local_slot", 0x1004CE715, r"cmp\s+dword ptr \[rdi \+ 0x1070\], -0x1", "CGameScreen+0x1070 local slot (-1 spectator)"),
    ("gs.step", 0x1004CE83E, r"movss\s+xmm0, dword ptr \[rbx \+ 0x1120\]", "CGameScreen+0x1120 fixed step"),
    ("gs.speed", 0x1004CE7DF, r"movss\s+xmm1, dword ptr \[rbx \+ 0x1128\]", "CGameScreen+0x1128 speed multiplier"),
    ("gs.procmul", 0x1004CE7EB, r"mulss\s+xmm1, dword ptr \[rbx \+ 0x112c\]", "CGameScreen+0x112c process multiplier"),
    ("gs.round_timers", 0x1004CC558, r"mov\s+r15, qword ptr \[rbx \+ 0x1148\]", "CGameScreen+0x1148 round-start timers {thr, elapsed, round}"),
    ("gs.online_flag", 0x1004CE99E, r"cmp\s+byte ptr \[rbx \+ 0x6c4\], 0x0", "CGameScreen+0x6c4 network-game flag"),
    ("gs.skip_connection", 0x1004CE993, r"0x100d71d08 <_g_bSkipGameConnection>", "_g_bSkipGameConnection"),
    ("gs.vcall_process", 0x10074D0DB, r"mov\s+rax, qword ptr \[rax \+ 0x88\]", "CBaseScreen::_Process -> vtbl+0x88 (Process)"),
    # controller / game
    ("ctrl.game", 0x1002232FB, r"mov\s+rax, qword ptr \[rdi \+ 0x8\]", "controller+0x8 CGame*"),
    ("ctrl.income_timer", 0x100223321, r"addss\s+xmm0, dword ptr \[rdi \+ 0x10\]", "CPlayerGameController+0x10 income timer"),
    ("ctrl.net_income_timer", 0x10021C33B, r"addsd\s+xmm0, qword ptr \[rdi \+ 0x268\]", "CNetworkGameController+0x268 mirror income timer (double)"),
    ("game.over", 0x1002232FF, r"cmp\s+byte ptr \[rax \+ 0xe15\], 0x0", "CGame+0xe15/+0xe16 game-over flags"),
    ("game.gsp", 0x10022332B, r"mov\s+r15, qword ptr \[rax \+ 0xe0\]", "CGame+0xe0 CGameSystemPointers*"),
    ("game.rules", 0x1002177B6, r"mov\s+rax, qword ptr \[rdi \+ 0xe30\]", "CGame+0xe30 CGameRules*"),
    ("game.map", 0x1002177CB, r"mov\s+rax, qword ptr \[rax \+ 0x1e0\]", "gsp+0x1e0 CMap*"),
    # CGameSystemPointers (constructor stores)
    ("gsp.bm", 0x1000C3C6C, r"mov\s+qword ptr \[rbx \+ 0xe0\], r8", "gsp+0xe0 CBloonManager*"),
    ("gsp.wtm", 0x1000C3C73, r"mov\s+qword ptr \[rbx \+ 0xe8\], r9", "gsp+0xe8 CWeaponTaskManager*"),
    ("gsp.tm", 0x1000C3C7A, r"mov\s+qword ptr \[rbx \+ 0xf0\], r12", "gsp+0xf0 CTowerManager*"),
    ("gsp.rm", 0x1000C3C81, r"mov\s+qword ptr \[rbx \+ 0xf8\], rdx", "gsp+0xf8 CRoundManager*"),
    ("gsp.tf", 0x1000C3CA4, r"mov\s+qword ptr \[rbx \+ 0x120\], rdi", "gsp+0x120 CTowerFactory*"),
    ("gsp.profile", 0x100223343, r"mov\s+rbx, qword ptr \[r15 \+ 0x1d0\]", "gsp+0x1d0 CGameProfile*"),
    ("gs.gsp", 0x1004CBB7D, r"mov\s+rax, qword ptr \[rbx \+ 0x1050\]", "CGameScreen+0x1050: CGameSystemPointers*[2]"),
    ("gs.ghost", 0x1004CE722, r"cmp\s+byte ptr \[rbx \+ 0x1074\], 0x0", "CGameScreen+0x1074 ghost game"),
    ("gs.acc", 0x1004CE7F3, r"addss\s+xmm1, dword ptr \[rbx \+ 0x1124\]", "CGameScreen+0x1124 accumulator"),
    ("game.simtype", 0x1002123E0, r"mov\s+dword ptr \[rbx \+ 0xe10\], r15d", "CGame+0xe10 eSimulationType"),
    ("map.rect", 0x100227959, r"movups\s+xmmword ptr \[r15 \+ 0x68\], xmm0", "CMap+0x68 RectStruct"),
    ("bm.rng", 0x10010D39B, r"add\s+eax, dword ptr \[rdi \+ 0x3150\]", "CBloonManager+0x3150 adjustment seed/RNG"),
    ("binfo.rbe", 0x10017299B, r"mov\s+eax, dword ptr \[rax \+ 0x34\]", "SBloonInfo+0x34 RBE"),
    ("binfo.radius", 0x1001729D1, r"movss\s+xmm0, dword ptr \[rax \+ 0x38\]", "SBloonInfo+0x38 Radius"),
    ("tower.shots", 0x1002B2827, r"inc\s+dword ptr \[rbx \+ 0x31c\]", "CBaseTower+0x31c shots fired"),
    ("tower.hand", 0x1002B1317, r"mov\s+byte ptr \[rbx \+ 0x33e\], al", "CBaseTower+0x33e hand"),
    ("weapon.enabled", 0x1002B27C7, r"mov\s+byte ptr \[r12 \+ 0x48\], al", "CWeapon+0x48 slot enabled copy"),
    ("task.gsp", 0x10041A715, r"mov\s+rcx, qword ptr \[rdi \+ 0x170\]", "CWeaponTask+0x170 CGameSystemPointers*"),
    ("proj.lifetime", 0x10041A89B, r"lea\s+rsi, \[rbx \+ 0x2c0\]", "CProjectile+0x2c0 LimitedDuration"),
    ("rm.spawning", 0x100155F37, r"cmp\s+byte ptr \[rdi \+ 0x41\], 0x0", "CRoundManager+0x41 processing enabled"),
    ("rf.round", 0x10015709B, r"mov\s+dword ptr \[r15 \+ 0xa0\], eax", "CRoundFactory+0xa0 round"),
    ("wave.swaveinfo", 0x10034AAC9, r"movups\s+xmmword ptr \[rdi \+ 0x8\], xmm0", "CBloonWave+0x8..+0x1f = SWaveInfo {type, camo, regen, count, Interval, duration, sent}"),
    ("swaveinfo.camo", 0x1001567EE, r"mov\s+byte ptr \[r12 \+ 0x4\], r13b", "SWaveInfo+0x4 camo (+0x5 regen)"),
    ("swaveinfo.count", 0x100156808, r"mov\s+dword ptr \[r12 \+ 0x8\], eax", "SWaveInfo+0x8 quantity"),
    ("conv.root", 0x100084935, r"mov\s+rcx, qword ptr \[rdi \+ 0x10\]", "CFlagStringConvertor+0x8 map begin / +0x10 root"),
    ("conv.node_value", 0x1000849DD, r"add\s+rax, 0x28", "category node value at +0x28 (key +0x20)"),
    ("conv.names", 0x100094B62, r"mov\s+rdx, qword ptr \[rax \+ 0x8\]", "category +0x8 vector<std::string> names"),
    ("gsp.rules", 0x100223337, r"add\s+rdi, qword ptr \[r15 \+ 0x1d8\]", "gsp+0x1d8 CGameRules*"),
    ("gsp.rf", 0x100157094, r"mov\s+r15, qword ptr \[rcx \+ 0x148\]", "gsp+0x148 CRoundFactory*"),
    # profile
    ("profile.cash", 0x10024ED17, r"add\s+rdi, 0xe0", "CGameProfile+0xe0 cash CCryptVar<double>"),
    ("profile.income", 0x10024ED59, r"add\s+rdi, 0x118", "CGameProfile+0x118 base income CCryptVar<double>"),
    ("profile.income_mult", 0x10024EF1A, r"add\s+rdi, 0x138", "CGameProfile+0x138 income multiplier CCryptVar<float>"),
    ("profile.lives", 0x10024804E, r"add\s+r14, 0xbc", "CGameProfile+0xbc lives CCryptVar<int>"),
    ("profile.clock", 0x10024AACA, r"addsd\s+xmm0, qword ptr \[rbx \+ 0x28\]", "CGameProfile+0x28 match clock (double)"),
    ("profile.started", 0x10024AABF, r"cmp\s+byte ptr \[rbx \+ 0x38\], 0x0", "CGameProfile+0x38 clock running"),
    ("profile.trackers", 0x1004DEDBA, r"mov\s+r12, qword ptr \[rdi \+ 0x228\]", "CGameProfile+0x228 map<u64, PowerUseTracker>"),
    ("profile.global_cd", 0x10024AAD4, r"lea\s+r15, \[rbx \+ 0x240\]", "CGameProfile+0x240 global power cooldown"),
    ("tracker.elapsed", 0x100246AA7, r"add\s+rdi, 0x40", "PowerUseTracker+0x40 elapsed CCryptVar<float>"),
    ("tracker.uses", 0x10024699C, r"lea\s+r14, \[rbx \+ 0x70\]", "PowerUseTracker+0x70 uses CCryptVar<long long>"),
    ("tracker.node", 0x10024AA86, r"lea\s+rdi, \[r12 \+ 0x28\]", "tracker map node value at +0x28 (key at +0x20)"),
    # bloon manager / bloons
    ("bm.bloons", 0x10010BA39, r"mov\s+r15, qword ptr \[rbx \+ 0x8\]", "CBloonManager+0x8/+0x10 vector<CBloon*>"),
    ("bm.cell_w", 0x10010C224, r"movss\s+dword ptr \[r14 \+ 0x30b8\], xmm0", "CBloonManager+0x30b8 grid cell width"),
    ("bm.cell_h", 0x10010C247, r"movss\s+dword ptr \[r14 \+ 0x30bc\], xmm0", "CBloonManager+0x30bc grid cell height"),
    ("bloon.id", 0x10017255D, r"mov\s+dword ptr \[rbx \+ 0x1d8\], eax", "CBloon+0x1d8 id (CBloon::iIDPool)"),
    ("bloon.info", 0x100172984, r"mov\s+rax, qword ptr \[rdi \+ 0x280\]", "CBloon+0x280 SBloonInfo* (type at +0x30)"),
    ("bloon.type", 0x10017298B, r"mov\s+eax, dword ptr \[rax \+ 0x30\]", "SBloonInfo+0x30 type flag"),
    ("pos.xy", 0x1000F338C, r"movss\s+dword ptr \[rdi \+ 0xb0\], xmm0", "CBasePositionableObject+0xb0/+0xb4 x,y"),
    ("bloon.health", 0x100173714, r"movss\s+xmm2, dword ptr \[rbx \+ 0x300\]", "CBloon+0x300 health (float)"),
    ("bloon.maxhealth", 0x1001729B4, r"cvttss2si\s+rax, dword ptr \[rdi \+ 0x304\]", "CBloon+0x304 max health"),
    ("bloon.immunity", 0x1001736A8, r"test\s+dword ptr \[rdi \+ 0x2a0\], esi", "CBloon+0x2a0 immunity mask"),
    ("bloon.popped", 0x100173736, r"mov\s+byte ptr \[rbx \+ 0x2fc\], 0x1", "CBloon+0x2fc popped flag"),
    ("bloon.statuses", 0x100172A61, r"mov\s+r13, qword ptr \[rbx \+ 0x318\]", "CBloon+0x318 map<u64, CStatusEffect*>"),
    ("bloon.distance", 0x100173278, r"addss\s+xmm0, dword ptr \[rbx \+ 0x340\]", "CBloon+0x340 path distance"),
    ("bloon.path", 0x1001731FF, r"cmp\s+qword ptr \[rdi \+ 0x338\], 0x0", "CBloon+0x338 CPath*"),
    ("bloon.removed", 0x10010B15B, r"mov\s+bl, byte ptr \[rsi \+ 0x390\]", "CBloon+0x390 removed flag"),
    ("status.timers", 0x1001F329C, r"movsd\s+qword ptr \[rdi \+ 0x14\], xmm0", "CStatusEffect+0x14 duration, +0x18 remaining"),
    ("status.expired", 0x1001F331F, r"mov\s+byte ptr \[rbx \+ 0x58\], 0x0", "CStatusEffect+0x58 expired"),
    ("status.layers", 0x1001F332B, r"mov\s+dword ptr \[rbx \+ 0x68\], r14d", "CStatusEffect+0x68 layers (NumPersists)"),
    # towers / weapons
    ("tm.towers", 0x10016DE9B, r"mov\s+r15, qword ptr \[rbx \+ 0x8\]", "CTowerManager+0x8/+0x10 vector<CBaseTower*>"),
    ("tower.id", 0x1002B132B, r"mov\s+dword ptr \[rbx \+ 0x110\], eax", "CBaseTower+0x110 id (s_uiIDPool)"),
    ("tower.type", 0x10016E742, r"mov\s+rsi, qword ptr \[rsi \+ 0x118\]", "CBaseTower+0x118 type flag (u64)"),
    ("tower.ul0", 0x10016E771, r"lea\s+rdi, \[r14 \+ 0x190\]", "CBaseTower+0x190 upgrade level path 0 (BT_UL0, crypt uint)"),
    ("tower.ul1", 0x10016E77F, r"lea\s+r12, \[r14 \+ 0x1a0\]", "CBaseTower+0x1a0 upgrade level path 1 (BT_UL1)"),
    ("tower.spent", 0x10016E835, r"lea\s+r15, \[r14 \+ 0x1b4\]", "CBaseTower+0x1b4 amount spent (BT_ASOT)"),
    ("tower.target_mode", 0x1002B123B, r"mov\s+dword ptr \[rbx \+ 0x244\], 0x200", "CBaseTower+0x244 targeting mode"),
    ("tower.removed", 0x10016DEDE, r"cmp\s+byte ptr \[r12 \+ 0x184\], 0x0", "CBaseTower+0x184 removed"),
    ("tower.slots", 0x1002B28C8, r"mov\s+rax, qword ptr \[rbx \+ 0x228\]", "CBaseTower+0x228/+0x230 vector<CWeaponSlot*>"),
    ("tower.children", 0x10016E8C0, r"mov\s+r15, qword ptr \[r14 \+ 0x130\]", "CBaseTower+0x128/+0x130 sub-objects"),
    ("tower.rng_ctor", 0x1002B12A3, r"mov\s+qword ptr \[rbx \+ 0x32c\], rcx", "CBaseTower+0x330 RNG (=1 at construction)"),
    ("slot.weapon", 0x1002BE59E, r"mov\s+rax, qword ptr \[rdi \+ 0x8\]", "CWeaponSlot+0x8 CWeapon*"),
    ("slot.enabled", 0x1002B27AE, r"mov\s+al, byte ptr \[rcx \+ 0x10\]", "CWeaponSlot+0x10 enabled"),
    ("weapon.tower", 0x10036D094, r"mov\s+rax, qword ptr \[r14 \+ 0x58\]", "CWeapon+0x58 CBaseTower*"),
    ("weapon.state", 0x10036D064, r"mov\s+eax, dword ptr \[r14 \+ 0x60\]", "CWeapon+0x60 state (0 wind-up, 1 cooldown, 2 idle)"),
    ("weapon.timer", 0x10036D0CE, r"addss\s+xmm0, dword ptr \[r14 \+ 0x68\]", "CWeapon+0x68 timer"),
    ("weapon.target", 0x10036D042, r"mov\s+rsi, qword ptr \[r14 \+ 0xc8\]", "CWeapon+0xc8 target CBloon*"),
    ("weapon.firedelay", 0x10036D0F1, r"lea\s+rsi, \[r14 \+ 0x190\]", "CWeapon+0x190 FireDelayTime (CalculateFireDelay, wind-up)"),
    ("weapon.firedelay_mod", 0x10036D106, r"call\s+qword ptr \[rax \+ 0x30\]", "modifier vtbl+0x30 = CalculateFireDelay"),
    ("weapon.cooldown", 0x10036D134, r"lea\s+rsi, \[r14 \+ 0x194\]", "CWeapon+0x194 CooldownTime (CalculateCooldown)"),
    ("weapon.ammo_cap", 0x10036D2E0, r"lea\s+rdi, \[rbx \+ 0xfc\]", "CWeapon+0xfc ammo capacity CCryptVar<int> (<0 = unlimited)"),
    ("weapon.ammo_left", 0x10036D2F0, r"cmp\s+dword ptr \[rbx \+ 0x10c\], 0x0", "CWeapon+0x10c ammo left"),
    ("weapon.max_shots", 0x10036DBBC, r"lea\s+rbx, \[r14 \+ 0x130\]", "CWeapon+0x130 MaxShots CCryptVar<uint> (0 = unlimited)"),
    ("weapon.shots", 0x10036DBCF, r"mov\s+r15d, dword ptr \[r14 \+ 0x140\]", "CWeapon+0x140 shots this round"),
    ("weapon.manual", 0x10036D008, r"mov\s+cl, byte ptr \[r14 \+ 0xf7\]", "CWeapon+0xf7 ManuallyFired"),
    ("weapon.range", 0x10042E27B, r"add\s+rsi, 0x18c", "CWeapon+0x18c TargetRange"),
    # bank (weapon record, version 5): MaxMoney +0x16c (plain uint), InterestMultiplier +0x170 (float), banked balance
    # +0x174 CCryptVar<unsigned int> "W_M" (enc0 +0x174 / key +0x178, enc1 +0x17c / key +0x180)
    ("weapon.max_money_key", 0x1000AD667, r"0x100b581ba", "CWeaponFactory::Create: \"MaxMoney\" key string"),
    ("weapon.max_money", 0x1000AD67A, r"lea\s+rsi, \[r12 \+ 0x16c\]", "CWeaponFactory::Create: ReadIfExists<unsigned int>(\"MaxMoney\") -> CWeapon+0x16c (ctor zeroes +0x164..+0x173 @0x10036c71b)"),
    ("weapon.balance_ctor", 0x10036C714, r"lea\s+rdi, \[rbx \+ 0x174\]", "CWeapon ctor: +0x174 = CCryptVar<unsigned int>(0, \"W_M\")"),
    ("weapon.balance_ctor_name", 0x10036C729, r"0x100b73893", "CWeapon ctor: the +0x174 CCryptVar's name \"W_M\""),
    ("weapon.balance_add", 0x10036E1EB, r"lea\s+r14, \[rdi \+ 0x174\]", "CWeapon::AddFunds: +0x174 banked balance CCryptVar<uint> += n"),
    ("weapon.balance_cap", 0x10036E205, r"cmp\s+eax, dword ptr \[rbx \+ 0x16c\]", "CWeapon::AddFunds: balance > MaxMoney (+0x16c, unsigned) -> MaxMoney"),
    ("weapon.balance_enc1", 0x10036E21F, r"add\s+rbx, 0x17c", "CWeapon::AddFunds: second store of the +0x174 CCryptVar at +0x17c"),
    ("weapon.balance_pay", 0x10036E24E, r"lea\s+r14, \[rdi \+ 0x174\]", "CWeapon::GivePlayerBankedMoney: CGiveMoneyEvent(+0x174) when non-zero, then +0x174 = 0"),
    ("weapon.balance_interest", 0x10036C9D3, r"lea\s+r14, \[rdi \+ 0x174\]", "CWeapon::HandleEvent(CRoundStartedEvent): +0x174 = trunc(f32(+0x174) * +0x170), capped at +0x16c"),
    ("bloonstore.cap_default", 0x100355791, r"mov\s+dword ptr \[rbx \+ 0x1f8\], 0xa", "CBloonStore ctor: BloonStoreCap default 10"),
    ("bloonstore.cap_read", 0x1000BBC92, r"add\s+rbx, 0x1f8", "CWeaponFactory::ApplyUpgrade reads BloonStoreCap into +0x1f8"),
    # tasks / projectiles
    ("wtm.tasks", 0x100170F51, r"mov\s+r15, qword ptr \[rdi \+ 0x8\]", "CWeaponTaskManager+0x8/+0x10 vector<CWeaponTask*>"),
    ("task.dead", 0x100170F6C, r"cmp\s+byte ptr \[r13 \+ 0xf0\], 0x0", "CWeaponTask+0xf0 dead"),
    ("task.weapon", 0x100170F76, r"mov\s+rdi, qword ptr \[r13 \+ 0xd8\]", "CWeaponTask+0xd8 CWeapon*"),
    ("proj.id", 0x10041926C, r"mov\s+dword ptr \[rbx \+ 0x208\], eax", "CProjectile+0x208 id"),
    ("proj.pierce", 0x10041A949, r"lea\s+r15, \[rdi \+ 0x278\]", "CProjectile+0x278 pierce CCryptVar<int>"),
    ("proj.prev", 0x10041A760, r"movss\s+dword ptr \[rbx \+ 0x2cc\], xmm0", "CProjectile+0x2cc/+0x2d0 previous position"),
    ("proj.target", 0x10041A71C, r"mov\s+rax, qword ptr \[rdi \+ 0x2e8\]", "CProjectile+0x2e8 target CBloon*"),
    ("proj.hits", 0x100418532, r"mov\s+rcx, qword ptr \[rdi \+ 0x218\]", "CProjectile+0x210/+0x218 vector<u32> MOAB hit list"),
    ("proj.collision", 0x10041AAA1, r"cmp\s+dword ptr \[r14 \+ 0x288\], 0x1", "CProjectile+0x288 CollisionType"),
    ("proj.elapsed", 0x10041A884, r"addss\s+xmm0, dword ptr \[rbx \+ 0x2c4\]", "CProjectile+0x2c4 lifetime elapsed"),
    # rounds / waves
    ("rm.round", 0x10015704F, r"add\s+rdi, 0x28", "CRoundManager+0x28 round CCryptVar<int>"),
    ("rm.window", 0x100157182, r"movss\s+dword ptr \[rbx \+ 0x3c\], xmm0", "CRoundManager+0x3c spawn window"),
    ("rm.active", 0x10015719D, r"mov\s+byte ptr \[rbx \+ 0x40\], 0x1", "CRoundManager+0x40 round active"),
    ("rm.rbe", 0x10015719A, r"mov\s+dword ptr \[rbx \+ 0x38\], eax", "CRoundManager+0x38 round RBE"),
    ("rm.sent_queue", 0x100157323, r"sub\s+rcx, qword ptr \[rbx \+ 0x48\]", "CRoundManager+0x48/+0x50 sent-wave queue"),
    ("rm.queue2", 0x100155FD8, r"mov\s+rax, qword ptr \[rbx \+ 0x60\]", "CRoundManager+0x60/+0x68 second wave queue"),
    ("wave.id", 0x10034AACF, r"mov\s+dword ptr \[rdi \+ 0x20\], eax", "CBloonWave+0x20 wave id; +0x8.. SWaveInfo copy"),
    ("wave.interval", 0x10034AB17, r"movss\s+dword ptr \[rbx \+ 0x24\], xmm1", "CBloonWave+0x24 interval (duration/count)"),
    ("wave.timer", 0x10034ABAE, r"addss\s+xmm0, dword ptr \[rdi \+ 0x28\]", "CBloonWave+0x28 timer"),
    ("rf.rng", 0x1000945F0, r"mov\s+dword ptr \[rdi \+ 0xa4\], eax", "CRoundFactory+0xa4 round RNG"),
    ("tf.convertor", 0x100029DC1, r"lea\s+rsi, \[rdi \+ 0x80\]", "CTowerFactory+0x80 CFlagStringConvertor (category 0 = tower names)"),
    ("gsp.pf", 0x1000C3CC8, r"mov\s+qword ptr \[rbx \+ 0x140\], rax", "gsp+0x140 CPowerFactory* (ctor stack arg [rbp+0x60])"),
    ("pf.convertor", 0x10024E496, r"sub\s+rdi, -0x80", "CPowerFactory+0x80 CFlagStringConvertor (category 0 = power names, StringToFlag in CGameProfile::StartGame)"),
    # lldb check sites
    ("chk.popbloon_spacing", 0x10010B330, r"movss\s+xmm0, dword ptr \[r14 \+ 0x340\]", "PopBloon: xmm2 = child spacing, r14 = parent"),
    ("chk.ray_moab_const", 0x10042E32D, r"movss\s+xmm0, dword ptr \[rip \+ 0x6e0157\]", "RayIntersect radius const (MOAB)"),
    ("chk.ray_other_const", 0x10042E356, r"movss\s+xmm0, dword ptr \[rip \+ 0x6e0d8a\]", "RayIntersect radius const (others)"),
    ("chk.ray_call", 0x10042E3F7, r"call\s+0x10042e65e", "RayIntersect FireAt -> Intersects(p0, p1, c, r)"),
    ("chk.ray_radius", 0x10042E3BB, r"addss\s+xmm3, dword ptr \[rbp - 0x44\]", "RayIntersect: xmm3 = sprite height + const = radius; r15 = bloon"),
    ("chk.grid_read", 0x10010C250, r"movss\s+xmm1, dword ptr \[r14 \+ 0x30b8\]", "RebuildGrid: r14 = CBloonManager, both cell sizes stored"),
    ("chk.bloonstore_cap", 0x10035620C, r"cmp\s+r15d, dword ptr \[rbx \+ 0x1f8\]", "CBloonStore::CanFire: stored load (Ceramic 3, others 1) < cap"),
    ("tm.gsp", 0x10016E737, r"mov\s+rax, qword ptr \[rdi \+ 0x20\]", "CTowerManager+0x20 gsp (UpgradeTower entry; next insn reads gsp+0x120)"),
    ("tm.gsp_tf", 0x10016E73B, r"mov\s+rdi, qword ptr \[rax \+ 0x120\]", "gsp+0x120 CTowerFactory via CTowerManager+0x20"),
    ("chk.upgrade_exit", 0x10016E94D, r"mov\s+eax, r13d", "UpgradeTower common exit: r14 = tower, r13b = success"),
    # match setup (setup record): map, field side, rule names, game mode / type / difficulty, loadouts
    ("game.packet_copy", 0x10021382C, r"add\s+rdi, 0xe8", "CGame::Init: SGameScreenPacket::operator= into CGame+0xe8"),
    ("game.packet_reset", 0x100214962, r"lea\s+r14, \[rbx \+ 0xe8\]", "CGame::ResetGame: CGame+0xe8 packet -> LoadRules, LoadSetup, LoadMap, LoadGameProfile"),
    ("game.map_name", 0x100214981, r"lea\s+rsi, \[rbx \+ 0x438\]", "CGame::ResetGame: CGame+0x438 (packet+0x350) std::string = map name argument of CGame::LoadMap"),
    ("game.loadmap_call", 0x100214990, r"call\s+0x100215a92", "CGame::ResetGame calls CGame::LoadMap(name, packet, false) (its only caller)"),
    ("loadmap.side", 0x100215B00, r"mov\s+r8d, dword ptr \[r14 \+ 0x8\]", "CGame::LoadMap: packet+0x8 (int) = CMap::eSide argument"),
    ("loadmap.name", 0x100215B21, r"mov\s+rsi, rbx", "CGame::LoadMap: its name argument -> CMap::Load"),
    ("loadmap.cmap_load", 0x100215B27, r"call\s+0x100227926", "CGame::LoadMap -> CMap::Load(name, flag, rect, side, bool)"),
    ("cmap.side_test", 0x100227993, r"test\s+ebx, ebx", "CMap::Load: ebx = eSide; 0 -> \"left\", else \"right\""),
    ("cmap.side_left", 0x100227995, r"0x100b62c6a", "CMap::Load: \"left\" (cmove when eSide == 0)"),
    ("cmap.side_right", 0x10022799C, r"0x100b62c6f", "CMap::Load: \"right\""),
    ("cmap.leveldefs", 0x1002279B3, r"0x100b6799c", "CMap::Load: \"Assets/JSON/LevelDefinitions/\" + name (LevelDefinitions directory name)"),
    ("packet.rule_names", 0x100214D22, r"mov\s+rax, qword ptr \[r14 \+ 0x320\]", "CGame::LoadRules: packet+0x320 vector<std::string> rule (mode file) names -> CGameRuleFactory::GetInfo"),
    ("packet.rule_names_copy", 0x100213B26, r"lea\s+rdi, \[rbx \+ 0x320\]", "SGameScreenPacket::operator= copies the vector<std::string> at +0x320"),
    ("packet.mode_arg", 0x100215E99, r"mov\s+r9d, dword ptr \[r15 \+ 0x54\]", "CGame::LoadGameProfile: packet+0x54 eGameModes -> CGameProfile::StartGame"),
    ("profile.mode_reg", 0x10024E114, r"mov\s+r14d, r9d", "CGameProfile::StartGame: r14d = eGameModes argument"),
    ("profile.game_mode", 0x10024E140, r"mov\s+dword ptr \[rbx \+ 0x94\], r14d", "CGameProfile+0x94 eGameModes"),
    ("profile.game_type", 0x10024E147, r"mov\s+dword ptr \[rbx \+ 0x90\], r12d", "CGameProfile+0x90 eGameType (packet+0x5c)"),
    ("profile.difficulty", 0x10024E14E, r"mov\s+dword ptr \[rbx \+ 0x98\], r15d", "CGameProfile+0x98 eGameDifficulty (packet+0x50)"),
    ("profile.towers", 0x10024E1D3, r"lea\s+r14, \[rbx \+ 0x188\]", "CGameProfile::StartGame: CGameProfile+0x188 vector<std::string> = SGameSetup+0x70"),
    ("setup.towers", 0x10024E1ED, r"lea\s+rax, \[r15 \+ 0x70\]", "CGameProfile::StartGame: SGameSetup+0x70 (tower loadout names)"),
    ("setup.towers_flag", 0x1002154BC, r"mov\s+rax, qword ptr \[rcx \+ 0x70\]", "CGame::LoadSetup: SGameSetup+0x70 names -> CTowerFactory StringToFlag (tower TypeNames)"),
    ("setup.towers_conv", 0x1002154DB, r"sub\s+rdi, -0x80", "CGame::LoadSetup: rdi = CTowerFactory (gsp+0x120) + 0x80 convertor"),
    ("profile.powers", 0x10024E222, r"lea\s+r14, \[rax \+ 0x1a0\]", "CGameProfile::StartGame: CGameProfile+0x1a0 vector<std::string> = SGameSetup+0x88"),
    ("setup.powers", 0x10024E238, r"lea\s+rax, \[r15 \+ 0x88\]", "CGameProfile::StartGame: SGameSetup+0x88 (power loadout names)"),
    ("setup.powers_flag", 0x10024E457, r"mov\s+rdx, qword ptr \[r14 \+ 0x88\]", "CGameProfile::StartGame: SGameSetup+0x88 names -> CPowerFactory StringToFlag -> power trackers"),
    ("modes.table", 0x100246FDD, r"0x100c0ad30 <eGameModesStrings>", "ToString(eGameModes): name table"),
    # manual target point / facing (tower record, version 3)
    ("tower.manual_x", 0x1002B2469, r"movss\s+dword ptr \[rbx \+ 0x264\], xmm0", "CBaseTower::SetManualTargetPosition: +0x264 target x (float)"),
    ("tower.manual_y", 0x1002B2471, r"extractps\s+dword ptr \[rbx \+ 0x268\], xmm0, 0x1", "CBaseTower::SetManualTargetPosition: +0x268 target y (float)"),
    ("tower.manual_dirty", 0x1002B2462, r"mov\s+byte ptr \[rbx \+ 0x108\], 0x1", "SetManualTargetPosition: +0x108 = 1 when the point changed"),
    ("tower.manual_dirty_clear", 0x1002B448F, r"mov\s+byte ptr \[rbx \+ 0x108\], 0x0", "CBaseTower::NetworkTick clears +0x108 after sending the point"),
    ("tower.manual_set_angle", 0x1002B2502, r"call\s+qword ptr \[rax \+ 0xc8\]", "SetManualTargetPosition: vtbl+0xc8 SetAngle(atan2(target - tower) deg + 90)"),
    ("pos.angle", 0x100079F28, r"movss\s+dword ptr \[rdi \+ 0xbc\], xmm0", "CBasePositionableObject::SetAngle: +0xbc angle (degrees)"),
    ("tower.launch_angle", 0x1002B25C2, r"movss\s+xmm1, dword ptr \[rdi \+ 0xbc\]", "CBaseTower::GetLaunchPosition: angle +0xbc (deg * pi / 180)"),
    ("tower.launch_off_x", 0x1002B25BA, r"movss\s+xmm0, dword ptr \[rdi \+ 0x2d8\]", "GetLaunchPosition: +0x2d8 launch offset x"),
    ("tower.launch_off_y", 0x1002B25E2, r"movss\s+xmm2, dword ptr \[rdi \+ 0x2dc\]", "GetLaunchPosition: +0x2dc launch offset y"),
    ("tower.launch_rot", 0x1002B25DA, r"addss\s+xmm1, dword ptr \[rdi \+ 0x2e0\]", "GetLaunchPosition: +0x2e0 launch angle offset (rad): tower + |off| * (cos, sin)(angle + rot)"),
    # cursor (player record, version 3): CInput touch 0
    ("task.gsp_input", 0x1003B68B1, r"mov\s+rax, qword ptr \[rdi \+ 0x170\]", "CCollectableTask::CheckForCollection: task+0x170 gsp"),
    ("gsp.input", 0x1003B68B8, r"mov\s+r14, qword ptr \[rax \+ 0x18\]", "gsp+0x18 CInput* (-> CInput::IsTouch / GetPosition)"),
    ("input.collect_type", 0x1003B68E0, r"mov\s+edx, 0x1", "CheckForCollection: cursor = GetPosition(0, type 1)"),
    ("input.hover_type", 0x10016E253, r"mov\s+edx, 0x1", "CTowerManager::Input: GetPosition(0, type 1) -> hover / SetManualTargetPosition"),
    ("input.stride", 0x100850A84, r"imul\s+rax, rax, 0x58", "CInput touch entries are 0x58 bytes"),
    ("input.state", 0x100850A88, r"test\s+dword ptr \[rdi \+ rax \+ 0xc\], edx", "CInput::IsTouch: touch i state mask at +0xc + 0x58 i"),
    ("input.position", 0x100850AA9, r"movsd\s+xmm0, qword ptr \[rdi \+ 8\*rcx \+ 0x10\]", "CInput::GetPosition: touch i type t CVec2 at +0x10 + 0x58 i + 8 t"),
    # aircraft (aircraft record, version 4): CAircraftManager (gsp+0x108, a CTowerManager) and CAircraft fields
    ("gsp.aircraft_arg", 0x1000C3C02, r"mov\s+rcx, qword ptr \[rbp \+ 0x28\]", "CGameSystemPointers ctor: rcx = 4th stack argument = CAircraftManager* (after tm, rm, CPathManager*)"),
    ("gsp.aircraft", 0x1000C3C8F, r"mov\s+qword ptr \[rbx \+ 0x108\], rcx", "gsp+0x108 CAircraftManager*"),
    ("gsp.aircraft_use", 0x10021D37C, r"mov\s+rdi, qword ptr \[rax \+ 0x108\]", "CNetworkGameController::HandleEvent<27>: gsp+0x108 -> CTowerManager::GetTowerByID(aircraft id)"),
    ("am.list", 0x100101F44, r"mov\s+r12, qword ptr \[rbx \+ 0x8\]", "CAircraftManager::Input: +0x8/+0x10 vector<CAircraft*> (CTowerManager base, processing order)"),
    ("am.list_end", 0x100101F48, r"mov\s+r13, qword ptr \[rbx \+ 0x10\]", "CAircraftManager::Input: vector end"),
    ("am.clear_user", 0x100101DD6, r"mov\s+rdi, qword ptr \[rsi \+ 0x428\]", "CAircraftManager::Clear: each aircraft's +0x428 user tower -> RemoveAircraft"),
    ("tower.aircraft_vec", 0x1002B40FC, r"mov\s+rax, qword ptr \[rdi \+ 0x128\]", "CBaseTower::RemoveAircraft: +0x128/+0x130 searched for the CAircraft*"),
    ("tower.aircraft_vec_type", 0x1002B40EC, r"vector<CAircraft\*", "CBaseTower::AddAircraft: +0x128 is std::vector<CAircraft*>"),
    ("air.user_tower", 0x10029DC3C, r"mov\s+qword ptr \[r14 \+ 0x428\], rbx", "CAircraft::SetUserTower: +0x428 user (parent) tower"),
    ("air.mode", 0x10029DD8C, r"mov\s+dword ptr \[rdi \+ 0x340\], esi", "CAircraft::SetFlightMode: +0x340 flight mode (1 path, 2 patrol, 4 follow player, 8 lock, 0x10 redeploy, 0x20 pursuit)"),
    ("air.mode_input", 0x100101F55, r"cmp\s+dword ptr \[r14 \+ 0x340\], 0x4", "CAircraftManager::Input: only FollowPlayer (4) aircraft take the cursor"),
    ("air.input_set", 0x100101FCF, r"call\s+0x10029fe76", "CAircraftManager::Input -> SetMovementTarget(cursor GetPosition(0, 1), false)"),
    ("air.prev_mode", 0x10029E865, r"mov\s+eax, dword ptr \[rbx \+ 0x344\]", "UpdateMotion (redeploy done): +0x340 = +0x344 previous mode"),
    ("air.target_x", 0x10029FEA7, r"movss\s+dword ptr \[rdi \+ 0x380\], xmm0", "CAircraft::SetMovementTarget: +0x380 movement target x"),
    ("air.target_y", 0x10029FEAF, r"extractps\s+dword ptr \[rdi \+ 0x384\], xmm0, 0x1", "SetMovementTarget: +0x384 movement target y"),
    ("air.target_dirty", 0x10029FEA0, r"mov\s+byte ptr \[rdi \+ 0x33f\], 0x1", "SetMovementTarget(.., false): +0x33f = 1 when the target changed"),
    ("air.target_net", 0x10029FECF, r"cmp\s+byte ptr \[rbx \+ 0x33f\], 0x0", "CAircraft::NetworkTick: +0x33f set -> SOpponentMovementPositionChanged (event 27)"),
    ("air.target_net_value", 0x10029FEFC, r"movsd\s+xmm0, qword ptr \[rbx \+ 0x380\]", "NetworkTick: event 27 carries +0x380 - user tower position"),
    ("air.target_mirror", 0x10021D3B1, r"mov\s+rdi, qword ptr \[rax \+ 0x428\]", "HandleEvent<27> (mirror): target = user tower position + offset -> SetMovementTarget(.., true)"),
    ("air.target_use", 0x10029E324, r"movsd\s+xmm1, qword ptr \[rbx \+ 0x380\]", "UpdateMotion FollowPlayer / LockInPlace: v = +0x380 - position"),
    ("air.has_path", 0x10029E5EF, r"cmp\s+qword ptr \[rbx \+ 0x358\], 0x0", "UpdateMotion FollowPath: +0x358 CPath* (none -> sit on the user tower)"),
    ("air.on_path", 0x10029E5FD, r"cmp\s+byte ptr \[rbx \+ 0x364\], 0x0", "UpdateMotion: +0x364 on the path (else UpdateMotionOffPath)"),
    ("air.path_index", 0x10029F053, r"mov\s+dword ptr \[rbx \+ 0x360\], r15d", "CAircraft::SwitchToPath: +0x360 path index"),
    ("air.dist", 0x10029F178, r"movss\s+dword ptr \[rdi \+ 0x368\], xmm1", "UpdateMotionOnPath: +0x368 path distance += speed / radius * dt"),
    ("air.radius", 0x10029F15D, r"divss\s+xmm1, dword ptr \[rdi \+ 0x430\]", "UpdateMotionOnPath: +0x430 AircraftRadius"),
    ("air.vel", 0x10029F228, r"movsd\s+qword ptr \[rbx \+ 0x36c\], xmm0", "UpdateMotionOnPath: +0x36c path direction (normalised)"),
    ("air.centre", 0x10029F286, r"movsd\s+xmm0, qword ptr \[rbx \+ 0x374\]", "UpdateMotionOnPath: position = +0x374 centre + radius * path point"),
    ("air.speed", 0x10029EB48, r"movss\s+xmm0, dword ptr \[rbx \+ 0x434\]", "UpdateMotion generic move: +0x434 AircraftSpeed"),
    ("air.patrol_idx", 0x10029E573, r"mov\s+eax, dword ptr \[rbx \+ 0x3c0\]", "UpdateMotion Patrol: +0x3c0 patrol point index"),
    ("air.patrol_a", 0x10029E596, r"movss\s+xmm2, dword ptr \[rbx \+ 0x3b0\]", "UpdateMotion Patrol: +0x3b0 point 0"),
    ("air.patrol_b", 0x10029E627, r"movss\s+xmm2, dword ptr \[rbx \+ 0x3b8\]", "UpdateMotion Patrol: +0x3b8 point 1"),
    ("air.pursuit", 0x10029E783, r"mov\s+qword ptr \[rbx \+ 0x408\], rax", "UpdateMotion Pursuit: +0x408 CBloon* = GetStrongestBloon()"),
    ("air.pursuit_clear", 0x10029E2BF, r"mov\s+qword ptr \[rbx \+ 0x408\], 0x0", "CAircraft::Process: a popped pursuit target is dropped"),
    ("air.use_target_path", 0x10029E420, r"cmp\s+byte ptr \[rbx \+ 0x438\], 0x0", "UpdateMotion FollowPath: +0x438 UseTargetPath (curve flight)"),
    ("air.curve_idx", 0x10029E44A, r"mov\s+eax, dword ptr \[rbx \+ 0x43c\]", "UpdateMotion curve flight: +0x43c curve index"),
    ("air.curve_target", 0x10029E69C, r"mov\s+qword ptr \[rbx \+ 0x458\], rax", "UpdateMotion: +0x458 curve target CBloon* = FindTargetFromParentMode()"),
    ("air.join_t", 0x10029F42A, r"movss\s+xmm0, dword ptr \[rbx \+ 0x478\]", "UpdateMotionOffPath: +0x478/+0x47c off-path join point"),
    ("air.join_d", 0x10029F475, r"movss\s+xmm0, dword ptr \[rbx \+ 0x480\]", "UpdateMotionOffPath: +0x480/+0x484 join tangent"),
    ("air.rotates", 0x10029FA75, r"cmp\s+byte ptr \[rdi \+ 0x261\], 0x0", "UpdateRotationToTarget: +0x261 RotatesToTarget"),
    ("air.set_angle", 0x10029E568, r"call\s+qword ptr \[rax \+ 0xc8\]", "UpdateMotion curve flight: vtbl+0xc8 SetAngle (+0xbc rotation)"),
    ("pos.setxy", 0x100079EA0, r"movlps\s+qword ptr \[rdi \+ 0xb0\], xmm0", "CBasePositionableObject::SetXY (vtbl+0x58): +0xb0 position"),
    ("pos.getxy", 0x1000F34C8, r"lea\s+rax, \[rdi \+ 0xb0\]", "CBasePositionableObject::GetXY (vtbl+0x108): &+0xb0"),
    # round-ended flag (frame record, version 6): CGame+0xe17
    ("game.round_end", 0x100214828, r"cmp\s+byte ptr \[rbx \+ 0xe17\], 0x0", "CGame::ProcessGame round-end check: skipped while CGame+0xe17 (round ended) is set"),
    ("game.round_end_set", 0x10021795B, r"mov\s+byte ptr \[rdi \+ 0xe17\], 0x1", "CGame::HandleEvent(CRoundEndedEvent*): CGame+0xe17 = 1"),
    ("game.round_end_clear", 0x1002178AF, r"mov\s+byte ptr \[rdi \+ 0xe17\], 0x0", "CGame::HandleEvent(CRoundStartedEvent*): CGame+0xe17 = 0"),
    # net-tick arrival (nettick record, version 6): CGameNetTickMessage (event 38) -> CNetworkGameController::HandleEvent
    # -> its INetworkEventDelegate (CGameScreen+0x2d8) vtbl+0x48 = the non-virtual thunk of CGameScreen::HandleGameNetTick
    ("net.delegate_spectate", 0x1004C9222, r"lea\s+r14, \[rax \+ 0x2d8\]", "CGameScreen::ResetGame (spectating): both mirrors' CNetworkGameController get delegate CGameScreen+0x2d8"),
    ("net.delegate_player", 0x1004C94A0, r"lea\s+rdx, \[rbx \+ 0x2d8\]", "CGameScreen::ResetGame (player): the opponent slot's CNetworkGameController(slot, CGameScreen+0x2d8)"),
    ("net.ctor_slot", 0x10021B460, r"mov\s+dword ptr \[r14 \+ 0x250\], r15d", "CNetworkGameController ctor: +0x250 = slot argument"),
    ("net.ctor_delegate", 0x10021B46E, r"mov\s+qword ptr \[r14 \+ 0x260\], rbx", "CNetworkGameController ctor: +0x260 = INetworkEventDelegate*"),
    ("net.event_delegate", 0x10021DBC3, r"mov\s+rdi, qword ptr \[rdi \+ 0x260\]", "CNetworkGameController::HandleEvent(CGameNetworkEvent<38>*): delegate +0x260 (null: return)"),
    ("net.event_slot", 0x10021DBCF, r"mov\s+eax, dword ptr \[rax \+ 0x250\]", "HandleEvent<38>: first argument = slot +0x250"),
    ("net.event_msg", 0x10021DBD5, r"mov\s+rdx, qword ptr \[rsi \+ 0x10\]", "HandleEvent<38>: the event's payload +0x10"),
    ("net.event_msg_off", 0x10021DBD9, r"add\s+rdx, 0x10", "HandleEvent<38>: second argument = payload + 0x10 (CGameNetTickMessage const&)"),
    ("net.event_vcall", 0x10021DBE0, r"mov\s+rcx, qword ptr \[rcx \+ 0x48\]", "HandleEvent<38>: delegate vtbl+0x48 = HandleGameNetTick"),
    ("net.event_tailcall", 0x10021DBE7, r"jmp\s+rcx", "HandleEvent<38>: tail call delegate->HandleGameNetTick(slot, msg)"),
    ("net.ghost_forward", 0x10029AEA7, r"jmp\s+0x10021dbbc", "CGhostGameController::HandleEvent<38> = the CNetworkGameController handler"),
    ("net.thunk_adjust", 0x1004DC8FC, r"add\s+rdi, -0x2d8", "non-virtual thunk to HandleGameNetTick: this = delegate - 0x2d8 = CGameScreen*"),
    ("net.thunk_jump", 0x1004DC904, r"jmp\s+0x1004dc122", "the thunk tail-jumps to CGameScreen::HandleGameNetTick @0x1004dc122"),
    ("net.slot_gsp", 0x1004DC142, r"mov\s+rax, qword ptr \[rdi \+ 8\*r14 \+ 0x1050\]", "HandleGameNetTick: gsp of the slot argument (CGameScreen+0x1050)"),
    ("net.slot_profile", 0x1004DC14A, r"mov\s+r15, qword ptr \[rax \+ 0x1d0\]", "HandleGameNetTick: that slot's CGameProfile (gsp+0x1d0)"),
    ("net.cash", 0x1004DC1CC, r"movsd\s+xmm0, qword ptr \[r14 \+ 0x70\]", "HandleGameNetTick: msg+0x70 cash"),
    ("net.set_money", 0x1004DC1D5, r"call\s+0x10024ed00", "HandleGameNetTick: CGameProfile::SetMoney(msg cash) on the slot's profile"),
    ("net.income", 0x1004DC1DA, r"movsd\s+xmm0, qword ptr \[r14 \+ 0x78\]", "HandleGameNetTick: msg+0x78 base income"),
    ("net.set_income", 0x1004DC1E3, r"call\s+0x10024ed42", "HandleGameNetTick: CGameProfile::SetIncome(msg income)"),
    ("net.ping", 0x1004DC1E8, r"mov\s+eax, dword ptr \[r14 \+ 0x64\]", "HandleGameNetTick: msg+0x64 ping (u32, ms)"),
    ("net.ping_scale", 0x1004DC1F4, r"divss\s+xmm0, dword ptr \[rip \+ 0x634f98\]", "HandleGameNetTick: float(ping) / 1000.0f (constant nettick_ping_scale @0x100b11194)"),
    ("net.ping_store", 0x1004DC1FC, r"movss\s+dword ptr \[r15 \+ 0x34\], xmm0", "HandleGameNetTick: slot profile +0x34 = ping in seconds"),
    ("net.game_time", 0x1004DC266, r"movsd\s+xmm0, qword ptr \[r14 \+ 0x58\]", "HandleGameNetTick: msg+0x58 sender's game clock (vs our clock minus both pings)"),
    ("net.procmul", 0x1004DC335, r"movss\s+dword ptr \[rbx \+ 0x112c\], xmm0", "HandleGameNetTick writes CGameScreen+0x112c process multiplier (player match)"),
    ("net.send_clock", 0x100223194, r"movsd\s+xmm0, qword ptr \[r14 \+ 0x28\]", "CPlayerGameController::NetworkTick: arg 0 = own CGameProfile+0x28 match clock"),
    ("net.send_ping_call", 0x10022319F, r"call\s+0x1000eca95", "NetworkTick: GetPlayerPing()"),
    ("net.send_ping", 0x1002231A4, r"mulsd\s+xmm0, qword ptr \[rip \+ 0x8f5e9c\]", "NetworkTick: arg 1 = (int)(GetPlayerPing() * 1000.0) (constant nettick_ping_send_scale @0x100b19048)"),
    ("net.msg_time", 0x100223440, r"movsd\s+qword ptr \[rbx \+ 0x58\], xmm0", "CGameNetTickMessage ctor: +0x58 = arg 0 (sender clock)"),
    ("net.msg_ping", 0x100223445, r"mov\s+dword ptr \[rbx \+ 0x64\], r15d", "CGameNetTickMessage ctor: +0x64 = arg 1 (ping ms)"),
    ("net.msg_cash", 0x10022345C, r"movsd\s+qword ptr \[rbx \+ 0x70\], xmm0", "CGameNetTickMessage ctor: +0x70 = arg 4 (cash)"),
    ("net.msg_income", 0x100223466, r"movsd\s+qword ptr \[rbx \+ 0x78\], xmm0", "CGameNetTickMessage ctor: +0x78 = arg 5 (base income)"),
    # screen state (btv-memscreen, /btdb_screen segment): CScreenManager::Tick is NOT virtual (it is in no vtable: the
    # CScreenManager vtable holds CBaseScreen's slots + AdStarted/AdEnded only), so the hook is its only caller's
    # virtual: -[NSGLView drawView] calls m_pAppClass->vtbl+0x30 = CBloonsTD5Game::DrawView (the app is a
    # CBloonsTD5Game: no class derives from it), which calls CApp::DrawView, which calls CScreenManager::Tick on
    # CApp+0x38. The recorder swaps that vtable entry (VTABLE_HOOKS) and, after the original returns, reads the tree.
    ("app.drawview_vcall", 0x1008B8ABC, r"call\s+qword ptr \[rax \+ 0x30\]", "-[NSGLView drawView]: m_pAppClass vtbl+0x30 = DrawView, once per frame between CApp::StartFrame and CApp::EndFrame"),
    ("app.drawview_app", 0x1008B8AB5, r"mov\s+rdi, qword ptr \[rbx \+ r14\]", "-[NSGLView drawView]: rdi = the view's m_pAppClass ivar (the CApp*)"),
    ("app.vptr", 0x10001B9D7, r"0x100be94d0 <vtable for CBloonsTD5Game\+0x10>", "CBloonsTD5Game ctor: vptr = vtable for CBloonsTD5Game + 0x10 (address point; +0x30 = entry 0x100be9500)"),
    ("app.drawview_base", 0x100021B99, r"call\s+0x1007482f0", "CBloonsTD5Game::DrawView calls CApp::DrawView(this) (non-virtual)"),
    ("app.screen_manager_read", 0x100748311, r"mov\s+rdi, qword ptr \[rbx \+ 0x38\]", "CApp::DrawView: CApp+0x38 CScreenManager* (this of Tick)"),
    ("app.tick_call", 0x10074831C, r"call\s+0x100930aa6", "CApp::DrawView calls CScreenManager::Tick (its only caller in the binary)"),
    ("app.screen_manager_size", 0x100748AE9, r"mov\s+edi, 0x170", "CApp::LoadContent: operator new(0x170) for the CScreenManager"),
    ("app.screen_manager_ctor", 0x100748AFC, r"call\s+0x1009309e0", "CApp::LoadContent: CScreenManager::CScreenManager(IBasePointers*) on it"),
    ("app.screen_manager_store", 0x100748B01, r"mov\s+qword ptr \[rbx \+ 0x38\], r12", "CApp::LoadContent: CApp+0x38 = the new CScreenManager (null before LoadContent)"),
    ("sm.ctor_c1", 0x1009309E5, r"jmp\s+0x100930916", "CScreenManager C1 ctor (called by LoadContent) = the C2 ctor 0x100930916"),
    ("sm.ctor_base", 0x100930942, r"call\s+0x10074be5c", "CScreenManager ctor: CBaseScreen::CBaseScreen(name) (the manager is a CBaseScreen)"),
    ("sm.ctor_vptr", 0x100930967, r"0x100c5d538 <vtable for CScreenManager\+0x10>", "CScreenManager ctor: vptr = vtable for CScreenManager + 0x10"),
    ("sm.tick_children", 0x100930AD7, r"call\s+0x10074ce50", "CScreenManager::Tick -> CBaseScreen::_ProcessVector (processes the child screens; CGameScreen::Process runs inside)"),
    ("sm.top_count", 0x100930BD7, r"cmp\s+qword ptr \[rsi \+ 0xf0\], 0x0", "CScreenManager::GetTopScreenName: child list size +0xf0 == 0 -> empty name"),
    ("sm.top_last", 0x100930BE1, r"mov\s+rax, qword ptr \[rsi \+ 0xe0\]", "GetTopScreenName: list end node +0xe0 .prev = the last child's node (top screen = last child)"),
    ("sm.top_value", 0x100930BE8, r"mov\s+rax, qword ptr \[rax \+ 0x10\]", "GetTopScreenName: list node +0x10 = CBaseScreen*"),
    ("sm.top_name", 0x100930BEC, r"test\s+byte ptr \[rax \+ 0x118\], 0x1", "GetTopScreenName returns a copy of the top screen's CBaseScreen+0x118 std::string"),
    ("screen.list_begin", 0x100930C70, r"mov\s+r13, qword ptr \[r15 \+ 0xe8\]", "GetScreenListDisplayString: first child node = list end node +0xe8 .next"),
    ("screen.list_end", 0x100930C77, r"add\s+r15, 0xe0", "GetScreenListDisplayString: end = &screen+0xe0 (the end node)"),
    ("screen.list_value", 0x100930C9E, r"mov\s+rdx, qword ptr \[r13 \+ 0x10\]", "GetScreenListDisplayString: node +0x10 = child CBaseScreen* (its +0x118 name is printed)"),
    ("screen.list_recurse", 0x100930D97, r"call\s+0x100930c3c", "GetScreenListDisplayString recurses into each child (the screens form a tree)"),
    ("screen.list_next", 0x100930DDF, r"mov\s+r13, qword ptr \[r13 \+ 0x8\]", "GetScreenListDisplayString: node +0x8 = next"),
    ("screen.ctor_list_prev", 0x10074BE86, r"mov\s+qword ptr \[rbx \+ 0xe0\], r14", "CBaseScreen ctor: child std::list end node +0xe0 .prev = itself (empty list)"),
    ("screen.ctor_list_next", 0x10074BE8D, r"mov\s+qword ptr \[rbx \+ 0xe8\], r14", "CBaseScreen ctor: end node +0xe8 .next = itself"),
    ("screen.ctor_name", 0x10074BE94, r"lea\s+rdi, \[rbx \+ 0x118\]", "CBaseScreen ctor: +0x118 std::string = the name argument"),
    # players record (btv-memscreen): SMatchMetadata travels inside SGameScreenPacket (+0xaf8), which CGame::Init copies
    # to CGame+0xe8 (game.packet_copy), so the names are at CGame+0xe8+0xaf8+0x160+0x68*i (std::string). Not inside
    # CGameScreen: CGameScreen::EnterSpectateGame is static (rdi = the string, rdx = the SMatchMetadata by reference).
    ("spectate.meta_arg", 0x1004C13B8, r"mov\s+r13, rdx", "CGameScreen::EnterSpectateGame (static): r13 = its SMatchMetadata argument (by invisible reference)"),
    ("spectate.packet_new", 0x1004C15B8, r"mov\s+edi, 0xd28", "EnterSpectateGame: operator new(0xd28) = sizeof(SGameScreenPacket) (CGame+0xe8 + 0xd28 = CGame+0xe10 simtype)"),
    ("spectate.packet_ctor", 0x1004C15C8, r"call\s+0x1002192a0", "EnterSpectateGame: SGameScreenPacket::SGameScreenPacket() on it (r14)"),
    ("spectate.packet_slot", 0x1004C1867, r"mov\s+qword ptr \[rbp - 0x98\], r14", "EnterSpectateGame: the packet pointer kept at [rbp-0x98]"),
    ("spectate.packet_reload", 0x1004C1F73, r"mov\s+r15, qword ptr \[rbp - 0x98\]", "EnterSpectateGame: r15 = the packet"),
    ("spectate.packet_map", 0x1004C1F7A, r"lea\s+rdi, \[r15 \+ 0x350\]", "EnterSpectateGame: packet+0x350 map name (PACKET_MAP_NAME) on the same r15"),
    ("spectate.meta_dst", 0x1004C20BD, r"lea\s+rdi, \[r15 \+ 0xaf8\]", "EnterSpectateGame: packet+0xaf8 ="),
    ("spectate.meta_src", 0x1004C20C4, r"mov\s+rsi, r13", "EnterSpectateGame: ... its SMatchMetadata argument"),
    ("spectate.meta_assign", 0x1004C20C7, r"call\s+0x1004c2768", "EnterSpectateGame: SMatchMetadata::operator= (before CBaseScreen::Load hands the packet on)"),
    ("packet.meta_off", 0x100213CC7, r"mov\s+eax, 0xaf8", "SGameScreenPacket::operator= (CGame::Init's copy into CGame+0xe8): +0xaf8 ="),
    ("packet.meta_assign", 0x100213CD6, r"call\s+0x1004c2768", "SGameScreenPacket::operator=: SMatchMetadata::operator=(other+0xaf8)"),
    ("meta.players", 0x10017913D, r"lea\s+r14, \[rdi \+ 0x160\]", "SMatchMetadata(json) ctor: players[2] at +0x160 (each starts with a std::string)"),
    ("meta.players_stride", 0x100179181, r"add\s+r14, 0x68", "SMatchMetadata ctor: player stride 0x68"),
    ("meta.players_count", 0x100179185, r"cmp\s+r12, 0x2", "SMatchMetadata ctor: two players"),
    ("meta.player_index", 0x100179A47, r"imul\s+r14, rbx, 0x68", "SMatchMetadata ctor: players[i] = +0x160 + 0x68 i (parsed SPlayerMetadata moved in)"),
    ("meta.player_base", 0x100179A4B, r"lea\s+rbx, \[r15 \+ r14\]", "SMatchMetadata ctor: r15 = this+0x160 ([rbp-0x38])"),
    ("meta.player_store", 0x100179A71, r"movups\s+xmmword ptr \[rbx\], xmm0", "SMatchMetadata ctor: players[i]+0 = the SPlayerMetadata's first field (name)"),
    ("meta.copy_players", 0x1004C28A1, r"mov\s+r13d, 0x160", "SMatchMetadata::operator=: players at +0x160 ..."),
    ("meta.copy_stride", 0x1004C2959, r"add\s+r12, 0x68", "SMatchMetadata::operator=: ... stride 0x68 ..."),
    ("meta.copy_count", 0x1004C295D, r"cmp\s+r12, 0xd0", "SMatchMetadata::operator=: ... two players"),
    ("player.name_key", 0x100178686, r"0x100b506fb", "SPlayerMetadata(json) ctor: key \"name\""),
    ("player.name_dst", 0x1001786AE, r"mov\s+rsi, rbx", "SPlayerMetadata ctor: destination = this+0"),
    ("player.name_read", 0x1001786B1, r"call\s+0x100016f70", "SPlayerMetadata ctor: JSON_PropertyReader::Read<std::string>(this+0, \"name\")"),
    # v8 players record: the arena room of the match, three optional keys of SMatchMetadata(json) @0x100179014
    # (JSON_PropertyReader::ReadIfExists: absent keys leave the fields empty / 0); r13 = this (0x10017902b)
    ("meta.room_name_ptr", 0x10017904C, r"lea\s+rax, \[rdi \+ 0x68\]", "SMatchMetadata(json) ctor: this+0x68 (std::string) ..."),
    ("meta.room_name_slot", 0x100179050, r"mov\s+qword ptr \[rbp - 0xe8\], rax", "... kept at [rbp-0xe8]"),
    ("meta.room_icon_ptr", 0x100179067, r"lea\s+rax, \[rdi \+ 0x88\]", "SMatchMetadata ctor: this+0x88 (std::string) ..."),
    ("meta.room_icon_slot", 0x10017906E, r"mov\s+qword ptr \[rbp - 0xe0\], rax", "... kept at [rbp-0xe0]"),
    ("meta.room_crc_key", 0x100179258, r"0x100b60262", "SMatchMetadata ctor: key \"match_room_crc\""),
    ("meta.room_crc_dst", 0x10017926B, r"lea\s+rsi, \[r13 \+ 0x80\]", "... read into this+0x80 ..."),
    ("meta.room_crc_read", 0x10017927D, r"call\s+0x100029ac4", "... by JSON_PropertyReader::ReadIfExists<unsigned long long> (u64)"),
    ("meta.room_name_key", 0x100179297, r"0x100b60271", "SMatchMetadata ctor: key \"match_room_name\" ..."),
    ("meta.room_name_dst", 0x1001792B5, r"mov\s+rsi, qword ptr \[rbp - 0xe8\]", "... read into this+0x68 ..."),
    ("meta.room_name_read", 0x1001792BC, r"call\s+0x10008dad0", "... by ReadIfExists<std::string>"),
    ("meta.room_icon_key", 0x1001792D6, r"0x100b60281", "SMatchMetadata ctor: key \"match_room_icon\" ..."),
    ("meta.room_icon_dst", 0x1001792F4, r"mov\s+rsi, qword ptr \[rbp - 0xe0\]", "... read into this+0x88 ..."),
    ("meta.room_icon_read", 0x1001792FB, r"call\s+0x10008dad0", "... by ReadIfExists<std::string>"),
    ("meta.copy_room_name", 0x1004C27D1, r"lea\s+rdi, \[rbx \+ 0x68\]", "SMatchMetadata::operator= copies +0x68 (string) ..."),
    ("meta.copy_room_crc", 0x1004C27E5, r"mov\s+qword ptr \[rbx \+ 0x80\], rax", "... +0x80 (u64) ..."),
    ("meta.copy_room_icon", 0x1004C27EC, r"mov\s+esi, 0x88", "... and +0x88 (string) into the packet copy"),
    # replay dump (feature `replay`): SMatchMetadata+0 = the map name (SMatchMetadata(json) @0x100179014, r13 = this)
    ("meta.map_key", 0x1001791E2, r"0x100b49bae", "SMatchMetadata(json) ctor: key \"map\" ..."),
    ("meta.map_dst", 0x100179200, r"mov\s+rsi, r13", "... read into this+0 ..."),
    ("meta.map_read", 0x100179203, r"call\s+0x10008dad0", "... by ReadIfExists<std::string>"),
    # replay dump: the Battles TV replay file. CReplaySelectScreen::OpenReplay(shared_ptr<CReplay>) @0x100388340 asks
    # CReplayManager::RequestReplayData(CReplay+0 = matchID) for the file with a std::function<void(vector<u8>,
    # NKError const*)> = boost::bind(&DownloadedReplay, this, _1, _2, replay). Its __func (operator new(0x30)) has
    # vtable 0x100c1b1b0 (address point; VTABLE_HOOKS entry +0x30 = operator()), the bound shared_ptr<CReplay> at
    # +0x20 (+0x28 its control block). RequestReplayDataResponse calls it through vtable +0x30 with the downloaded
    # bytes; DownloadedReplay copies them verbatim into CReplay+0x290 and calls EnterPendingReplay -> DigestReplay,
    # which parses exactly +0x290..+0x298. DigestReplay itself is not virtual (three direct calls), so the recorder
    # swaps the __func's operator() vtable entry (a data pointer, like every other hook) instead of patching code.
    ("replay.func_new", 0x100388472, r"mov\s+edi, 0x30", "OpenReplay: operator new(0x30) for the std::function's __func ..."),
    ("replay.func_vtable", 0x10038847C, r"0x100c1b1b0", "... vtable = the __func<bind_t<mf3<DownloadedReplay>>> address point 0x100c1b1b0 ..."),
    ("replay.func_vtable_store", 0x100388483, r"mov\s+qword ptr \[rax\], rcx", "... stored at __func+0"),
    ("replay.func_replay_store", 0x100388495, r"mov\s+qword ptr \[rax \+ 0x20\], r14", "OpenReplay: __func+0x20 = the bound shared_ptr<CReplay> object pointer ..."),
    ("replay.func_ctrl_store", 0x100388499, r"mov\s+qword ptr \[rax \+ 0x28\], rbx", "... +0x28 its control block"),
    ("replay.func_request", 0x1003884BF, r"call\s+0x100315814", "OpenReplay: RequestReplayData(CReplay+0 matchID, the std::function)"),
    ("replay.dispatch", 0x100316215, r"call\s+qword ptr \[rax \+ 0x30\]", "RequestReplayDataResponse: std::function::operator() = __func vtable +0x30 (rsi = the vector<u8>&&, rdx = NKError const*&&)"),
    ("replay.op_vec", 0x10038B566, r"mov\s+qword ptr \[rcx\], rsi", "__func::operator(): rsi = the vector<u8>&& argument ..."),
    ("replay.op_list", 0x10038B56D, r"add\s+rdi, 0x18", "... the bound list4 at __func+0x18 (value<CReplaySelectScreen*> +0, value<shared_ptr<CReplay>> +0x8)"),
    ("replay.list_vec", 0x10038B5BD, r"mov\s+rcx, qword ptr \[rdx\]", "list4::operator(): arg 1 = the vector<u8>* ..."),
    ("replay.list_vec_move", 0x10038B5C0, r"movups\s+xmm0, xmmword ptr \[rcx\]", "... {begin +0, end +8} moved into DownloadedReplay's by-value vector"),
    ("replay.list_replay", 0x10038B5E8, r"movups\s+xmm0, xmmword ptr \[rdi \+ 0x8\]", "list4::operator(): the shared_ptr<CReplay> at list+0x8 = __func+0x20 is DownloadedReplay's 4th argument"),
    ("replay.list_call", 0x10038B605, r"call\s+0x10038b676", "list4::operator() -> mf3::operator() (-> DownloadedReplay through the bound member pointer)"),
    ("replay.dl_replay", 0x100388771, r"mov\s+rcx, qword ptr \[r15\]", "DownloadedReplay: rcx = the CReplay (null: error popup) ..."),
    ("replay.dl_begin", 0x10038877D, r"mov\s+rax, qword ptr \[rsi\]", "... the vector argument's begin ..."),
    ("replay.dl_end", 0x100388780, r"mov\s+rdx, qword ptr \[rsi \+ 0x8\]", "... and end (begin == end: error popup, no replay)"),
    ("replay.dl_data", 0x10038878D, r"lea\s+rdi, \[rcx \+ 0x290\]", "DownloadedReplay: CReplay+0x290 (vector<u8>) ="),
    ("replay.dl_assign", 0x1003887A2, r"call\s+0x10003faac", "... assign(begin, end): the downloaded bytes verbatim"),
    ("replay.dl_enter", 0x1003887F7, r"call\s+0x1003897e2", "DownloadedReplay -> EnterPendingReplay(the CReplay)"),
    ("replay.enter_digest", 0x1003898C0, r"call\s+0x1000ef82a", "EnterPendingReplay -> CSpectateClient::DigestReplay"),
    ("replay.digest_begin", 0x1000EF867, r"mov\s+r14, qword ptr \[rbx \+ 0x290\]", "DigestReplay parses CReplay+0x290 (begin) ..."),
    ("replay.digest_end", 0x1000EF86E, r"mov\s+rbx, qword ptr \[rbx \+ 0x298\]", "... to +0x298 (end)"),
    # CReplay fields, Replays::CReplayManager::ParseReplayJSON @0x100317dca (r14 / rdi = the new CReplay)
    ("replay.match_id_base", 0x100317E18, r"mov\s+r14, qword ptr \[rax\]", "ParseReplayJSON: r14 = the CReplay ..."),
    ("replay.match_id_key", 0x100317E1B, r"0x100b5a703", "... key \"matchID\" ..."),
    ("replay.match_id_dst", 0x100317E3C, r"mov\s+rsi, r14", "... read into CReplay+0 ..."),
    ("replay.match_id_read", 0x100317E3F, r"call\s+0x100016f70", "... by Read<std::string>"),
    ("replay.meta_key", 0x100317EB3, r"0x100b70ddc", "ParseReplayJSON: key \"metadata\" (a JSON object) ..."),
    ("replay.meta_ctor", 0x100317F16, r"call\s+0x10017a354", "... SMatchMetadata(json) (0x10017a354 tail-jumps to the 0x100179014 ctor the meta.* rows read) ..."),
    ("replay.meta_ctor_jmp", 0x10017A359, r"jmp\s+0x100179014", "SMatchMetadata(map) -> SMatchMetadata(json) @0x100179014"),
    ("replay.meta_dst", 0x100317F22, r"add\s+rdi, 0x30", "ParseReplayJSON: CReplay+0x30 ="),
    ("replay.meta_move", 0x100317F30, r"call\s+0x100318630", "... SMatchMetadata::operator=(&&) of it"),
    ("replay.created_key", 0x100317F50, r"0x100b5f1ed", "ParseReplayJSON: key \"createdAt\" ..."),
    ("replay.created_dst", 0x100317F63, r"add\s+r14, 0x260", "... read into CReplay+0x260 ..."),
    ("replay.created_read", 0x100317F7B, r"call\s+0x10005db18", "... by Read<unsigned long long> (u64)"),
]

# NUL-terminated strings the evidence above refers to (address -> text)
STRINGS: dict[int, str] = {
    0x100B6799C: "Assets/JSON/LevelDefinitions/",
    0x100B62C6A: "left",
    0x100B62C6F: "right",
    0x100B581BA: "MaxMoney",
    0x100B73893: "W_M",
    0x100B506FB: "name",  # player.name_key (SPlayerMetadata)
    0x100B60262: "match_room_crc",  # meta.room_crc_key (v8 players record)
    0x100B60271: "match_room_name",  # meta.room_name_key
    0x100B60281: "match_room_icon",  # meta.room_icon_key
    0x100B49BAE: "map",  # meta.map_key (replay dump)
    0x100B5A703: "matchID",  # replay.match_id_key
    0x100B70DDC: "metadata",  # replay.meta_key
    0x100B5F1ED: "createdAt",  # replay.created_key
}

# Pointer tables of strings: name -> (address, expected strings in index order)
STRING_TABLES: dict[str, tuple[int, tuple[str, ...]]] = {
    "eGameModesStrings": (0x100C0AD30, ("Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox")),
}

# Hooked vtable slots: (name, address of the vtable entry, expected function address, function symbol)
VTABLE_HOOKS: list[tuple[str, int, int, str]] = [
    ("CGameScreen::Process", 0x100C2F6C8, 0x1004CE6FE, "CGameScreen::Process(SGameTime const&)"),
    ("CPlayerGameController::FixedProcess", 0x100C077F0, 0x1002232F0, "CPlayerGameController::FixedProcess(SGameTime const&)"),
    ("CNetworkGameController::FixedProcess", 0x100C05F30, 0x10021C32A, "CNetworkGameController::FixedProcess(SGameTime const&)"),
    ("CCommandQueueGameController::FixedProcess", 0x100C07870, 0x100224EA0, "CCommandQueueGameController::FixedProcess(SGameTime const&)"),
    ("CGhostGameController::FixedProcess", 0x100C0BE98, 0x10029A86C, "CGhostGameController::FixedProcess(SGameTime const&)"),
    ("CGameController::FixedProcess", 0x100C05EE0, 0x10021B0A0, "CGameController::FixedProcess(SGameTime const&)"),
    # v6 net-tick hook: the INetworkEventDelegate secondary vtable of CGameScreen (address point 0x100c2fcf8, offset to
    # top -0x2d8) +0x48; the only dispatch to it is CNetworkGameController::HandleEvent<38> (net.event_*)
    ("CGameScreen::HandleGameNetTick_thunk", 0x100C2FD40, 0x1004DC8F8,
     "non-virtual thunk to CGameScreen::HandleGameNetTick(int, LegacyNet::CGameNetTickMessage const&)"),
    # btv-memscreen screen hook: vtable for CBloonsTD5Game (0x100be94c0) address point +0x30 = DrawView, the only
    # dispatch is -[NSGLView drawView] (app.drawview_vcall); no direct call to 0x100021b2e exists. Installed at load
    # (menus run before any match), restored by go_dormant like every other hook.
    ("CBloonsTD5Game::DrawView", 0x100BE9500, 0x100021B2E, "CBloonsTD5Game::DrawView()"),
    # replay dump (feature `replay`): the operator() slot (address point 0x100c1b1b0 + 0x30) of the std::function that
    # delivers a downloaded Battles TV replay to CReplaySelectScreen::DownloadedReplay (replay.* evidence). Installed
    # at load when the feature is on, restored by go_dormant like every other hook.
    ("CReplaySelectScreen::DownloadedReplay_func", 0x100C1B1E0, 0x10038B556,
     "std::__1::__function::__func<boost::_bi::bind_t<void, boost::_mfi::mf3<void, Replays::CReplaySelectScreen, "
     "std::__1::vector<unsigned char, std::__1::allocator<unsigned char>>, NKError const*, "
     "std::__1::shared_ptr<Replays::CReplay>>, boost::_bi::list4<boost::_bi::value<Replays::CReplaySelectScreen*>, "
     "boost::arg<1>, boost::arg<2>, boost::_bi::value<std::__1::shared_ptr<Replays::CReplay>>>>, "
     "std::__1::allocator<boost::_bi::bind_t<void, boost::_mfi::mf3<void, Replays::CReplaySelectScreen, "
     "std::__1::vector<unsigned char, std::__1::allocator<unsigned char>>, NKError const*, "
     "std::__1::shared_ptr<Replays::CReplay>>, boost::_bi::list4<boost::_bi::value<Replays::CReplaySelectScreen*>, "
     "boost::arg<1>, boost::arg<2>, boost::_bi::value<std::__1::shared_ptr<Replays::CReplay>>>>>, "
     "void (std::__1::vector<unsigned char, std::__1::allocator<unsigned char>>, NKError const*)>::operator()("
     "std::__1::vector<unsigned char, std::__1::allocator<unsigned char>>&&, NKError const*&&)"),
]

# Data symbols the tooling reads (name -> address); verified against nm.
DATA_SYMBOLS: dict[str, int] = {
    "CCryptStoreXORStaticRandKey<int>::s_Key": 0x100C61F90,
    "CCryptStoreXORStaticRandKey<float>::s_Key": 0x100C61FE0,
    "CCryptStoreXORStaticRandKey<unsigned long long>::s_Key": 0x100C62030,
    "CCryptStoreXORStaticRandKey<unsigned int>::s_Key": 0x100C620C0,
    "CCryptStoreXORStaticRandKey<long long>::s_Key": 0x100C62130,
    "CCryptStoreXORStaticRandKey<double>::s_Key": 0x100C622C0,
    "CGlobalVariables::pInstance": 0x100D73208,
    "_g_bSkipGameConnection": 0x100D71D08,
    "typeinfo for CProjectile": 0x100C233F8,
    "vtable for CGameScreen": 0x100C2F630,
    "vtable for CAircraft": 0x100C0CA58,
    "typeinfo for CAircraft": 0x100C0CCE8,
    "vtable for CAircraftManager": 0x100BF5230,
    "typeinfo for CGameScreen": 0x100C2FFF0,
    # btv-memscreen
    "vtable for CBloonsTD5Game": 0x100BE94C0,
    "typeinfo for CBloonsTD5Game": 0x100BEA010,
    "vtable for CApp": 0x100C4E7A8,
    "vtable for CScreenManager": 0x100C5D528,
    "typeinfo for CScreenManager": 0x100C5D660,
    "_OBJC_IVAR_$_NSGLView.m_pAppClass": 0x100C61DE8,
}

# Functions used as lldb breakpoints (name -> address); verified against nm.
FUNCTIONS: dict[str, int] = {
    "CGame::Process(SGameTime const&)": 0x100213F60,
    "CGameScreen::Process(SGameTime const&)": 0x1004CE6FE,
    "CGameScreen::StartGame()": 0x1004CBE60,
    "CGameProfile::Process(SGameTime const&)": 0x10024AA5E,
    "PowerUseTracker::IsReady()": 0x100246A9E,
    "PowerUseTracker::GetCooldownDuration() const": 0x100246B8C,
    "CTowerManager::UpgradeTower(CBaseTower*, unsigned int, bool, bool, bool)": 0x10016E70E,
    "CBloonManager::RebuildGrid()": 0x10010C1F0,
    "CBloonManager::PopBloon(CBloon*, std::__1::vector<CBloon*, std::__1::allocator<CBloon*>>&)": 0x10010B13C,
    "CBloonManager::GetBloonsInRange(std::__1::vector<CBloon*, std::__1::allocator<CBloon*>>&, CVec2, float)": 0x100108AF6,
    "CAreaOfEffectTask::FireAt(CBloon*, CVec2, CVec2)": 0x10039BAB0,
    "CProjectile::OnCollision(CBloon*)": 0x10041A932,
    "CRayIntersectionTask::FireAt(CBloon*, CVec2, CVec2)": 0x10042E22E,
    "CRayIntersectionTask::Intersects(CVec2, CVec2, CVec2, float)": 0x10042E65E,
    "CBloonStore::CanFire()": 0x100356196,
    "CWeapon::Process(SGameTime const&)": 0x10036CFD8,
    "CWeapon::AddFunds(unsigned int)": 0x10036E1D8,
    "CWeapon::GivePlayerBankedMoney()": 0x10036E23C,
    "CWeapon::HandleEvent(CRoundStartedEvent*, bool&)": 0x10036C9B4,
    "CGame::Init(SGameScreenPacket*)": 0x10021381E,
    "CGame::ResetGame()": 0x100214944,
    "CGame::LoadRules(SGameScreenPacket*)": 0x100214CDA,
    "CGame::LoadSetup(SGameScreenPacket*, bool)": 0x100215094,
    "CGame::LoadMap(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> const&, "
    "SGameScreenPacket*, bool)": 0x100215A92,
    "CGame::LoadGameProfile(SGameScreenPacket*)": 0x100215DC8,
    "CMap::Load(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> const&, "
    "CMap::eLoadFlag, RectStruct const&, CMap::eSide, bool)": 0x100227926,
    "CGameProfile::StartGame(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> "
    "const&, std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> const&, eGameType, "
    "eGameDifficulty, eGameModes, SGameSetup const&)": 0x10024E100,
    "SGameScreenPacket::operator=(SGameScreenPacket const&)": 0x100213A9C,
    "ToString(eGameModes)": 0x100246FC2,
    "CBaseTower::SetManualTargetPosition(CVec2, bool)": 0x1002B2430,
    "CBaseTower::GetLaunchPosition() const": 0x1002B25AC,
    "CBaseTower::NetworkTick()": 0x1002B4410,
    "CBasePositionableObject::SetAngle(float)": 0x100079F24,
    "CCollectableTask::CheckForCollection()": 0x1003B68A6,
    "CInput::IsTouch(unsigned int, eTouchState)": 0x100850A7E,
    "CInput::GetPosition(unsigned int, eTouchType)": 0x100850A92,
    "CAircraftManager::Input(SGameTime const&)": 0x100101EBC,
    "CAircraftManager::Clear()": 0x100101DBC,
    "CAircraft::SetUserTower(CBaseTower*)": 0x10029DC1E,
    "CAircraft::SetFlightMode(unsigned int, bool)": 0x10029DD86,
    "CAircraft::Process(SGameTime const&)": 0x10029E278,
    "CAircraft::UpdateMotion(float)": 0x10029E2DC,
    "CAircraft::SwitchToPath(int, bool)": 0x10029F014,
    "CAircraft::UpdateMotionOnPath(float)": 0x10029F142,
    "CAircraft::UpdateMotionOffPath(float)": 0x10029F35C,
    "CAircraft::UpdateRotationToTarget(float)": 0x10029FA6A,
    "CAircraft::SetMovementTarget(CVec2, bool)": 0x10029FE76,
    "CAircraft::NetworkTick()": 0x10029FEBC,
    "CBaseTower::AddAircraft(CAircraft*)": 0x1002B3FDC,
    "CBaseTower::RemoveAircraft(CAircraft*)": 0x1002B40F2,
    "CNetworkGameController::HandleEvent(CGameNetworkEvent<(eNetworkEventType)27>*)": 0x10021D366,
    "CBasePositionableObject::SetXY(CVec2)": 0x100079E9C,
    "CBasePositionableObject::GetXY() const": 0x1000F34C4,
    # v6: round-ended flag and net-tick arrival
    "CGame::ProcessGame(SGameTime const&)": 0x10021414A,
    "CGame::HandleEvent(CRoundEndedEvent*, bool&)": 0x10021793C,
    "CGame::HandleEvent(CRoundStartedEvent*, bool&)": 0x1002178A2,
    "CGameScreen::HandleGameNetTick(int, LegacyNet::CGameNetTickMessage const&)": 0x1004DC122,
    "CGameScreen::ResetGame()": 0x1004C8EA2,
    "CNetworkGameController::CNetworkGameController(int, INetworkEventDelegate*)": 0x10021B172,
    "CNetworkGameController::HandleEvent(CGameNetworkEvent<(eNetworkEventType)38>*)": 0x10021DBBC,
    "CGhostGameController::HandleEvent(CGameNetworkEvent<(eNetworkEventType)38>*)": 0x10029AEA2,
    "CPlayerGameController::NetworkTick()": 0x100223066,
    "LegacyNet::CGameNetTickMessage::CGameNetTickMessage(double, unsigned int, float, unsigned int, double, double)":
        0x10022340C,
    "GetPlayerPing()": 0x1000ECA95,
    "CGameProfile::SetMoney(double)": 0x10024ED00,
    "CGameProfile::SetIncome(double)": 0x10024ED42,
    # btv-memscreen: screen tree and match metadata
    "-[NSGLView drawView]": 0x1008B8A96,
    "CBloonsTD5Game::DrawView()": 0x100021B2E,
    "CApp::DrawView()": 0x1007482F0,
    "CApp::LoadContent(bool)": 0x100748872,
    "CScreenManager::CScreenManager(IBasePointers*)": 0x100930916,
    "CScreenManager::Tick(SGameTime const&)": 0x100930AA6,
    "CScreenManager::GetTopScreenName()": 0x100930BCE,
    "CScreenManager::GetScreenListDisplayString(CBaseScreen*, std::__1::basic_string<char, std::__1::char_traits<char>, "
    "std::__1::allocator<char>>)": 0x100930C3C,
    "CBaseScreen::CBaseScreen(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> "
    "const&)": 0x10074BE5C,
    "CBaseScreen::_ProcessVector(SGameTime const&)": 0x10074CE50,
    "CGameScreen::EnterSpectateGame(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>> "
    "const&, std::__1::shared_ptr<std::__1::array<Replays::CSpectateClient, 2ul>>, SMatchMetadata, "
    "std::__1::shared_ptr<Tournament::STournamentPublicData>, CGameSystemPointers*)": 0x1004C139A,
    "SGameScreenPacket::SGameScreenPacket()": 0x1002192A0,
    # replay dump
    "Replays::CSpectateClient::DigestReplay(std::__1::shared_ptr<std::__1::array<Replays::CSpectateClient, 2ul>>, "
    "std::__1::shared_ptr<Replays::CReplay>)": 0x1000EF82A,
    "Replays::CReplaySelectScreen::OpenReplay(std::__1::shared_ptr<Replays::CReplay>)": 0x100388340,
    "Replays::CReplaySelectScreen::DownloadedReplay(std::__1::vector<unsigned char, std::__1::allocator<unsigned "
    "char>>, NKError const*, std::__1::shared_ptr<Replays::CReplay>)": 0x100388738,
    "Replays::CReplaySelectScreen::EnterPendingReplay(std::__1::shared_ptr<Replays::CReplay>, "
    "std::__1::shared_ptr<Tournament::STournamentPublicData>)": 0x1003897E2,
    "SMatchMetadata::operator=(SMatchMetadata const&)": 0x1004C2768,
    "void JSON_PropertyReader::Read<std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>>"
    "(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>&, std::__1::basic_string<char, "
    "std::__1::char_traits<char>, std::__1::allocator<char>>)": 0x100016F70,
}

# Virtual slots the evidence relies on: (name, vtable entry address, expected function address)
VTABLE_SLOTS: list[tuple[str, int, int]] = [
    ("CBaseTower vtbl+0xc8 = CBasePositionableObject::SetAngle", 0x100C0D388 + 0x10 + 0xC8, 0x100079F24),
    ("CAircraft vtbl+0xc8 = CBasePositionableObject::SetAngle", 0x100C0CA58 + 0x10 + 0xC8, 0x100079F24),
    ("CAircraft vtbl+0x58 = CBasePositionableObject::SetXY", 0x100C0CA58 + 0x10 + 0x58, 0x100079E9C),
    ("CAircraft vtbl+0x108 = CBasePositionableObject::GetXY", 0x100C0CA58 + 0x10 + 0x108, 0x1000F34C4),
    ("CGameScreen +0x2d8 INetworkEventDelegate vtable: typeinfo for CGameScreen", 0x100C2FCF0, 0x100C2FFF0),
    # btv-memscreen
    ("CBloonsTD5Game vtable: typeinfo for CBloonsTD5Game", 0x100BE94C8, 0x100BEA010),
    ("CApp vtbl+0x30 = CApp::DrawView (the slot CBloonsTD5Game overrides)", 0x100C4E7A8 + 0x10 + 0x30, 0x1007482F0),
    ("CScreenManager vtable: typeinfo for CScreenManager", 0x100C5D530, 0x100C5D660),
    # replay dump: the hooked __func vtable is the DownloadedReplay one (its typeinfo), operator() at address point +0x30
    ("DownloadedReplay __func vtable: typeinfo for that __func", 0x100C1B1A8, 0x100C1B208),
]

CONSTANTS: dict[str, tuple[int, str, float]] = {
    # name: (address, struct fmt, expected)
    "ray_radius_add_moab": (0x100B0E48C, "<f", -20.0),
    "ray_radius_add_other": (0x100B0F0E8, "<f", -3.0),
    "child_spacing_cap": (0x100B0DFCC, "<f", 20.0),
    "child_spacing_half": (0x100B0DAA8, "<f", 0.5),
    # SetManualTargetPosition: angle(deg) = (a = atan2(dy, dx), + 2 pi if a < 0) * 180 / pi + 90 (tower.manual_set_angle);
    # GetLaunchPosition converts back with * pi / 180
    "angle_two_pi": (0x100B1119C, "<f", 6.2831854820251465),
    "angle_pi": (0x100B1205C, "<f", 3.1415927410125732),
    "angle_180": (0x100B12058, "<f", 180.0),
    "angle_add_90": (0x100B0F0CC, "<f", 90.0),
    # v6 net tick: the receiver's ping = float(msg+0x64) / 1000.0f s (net.ping_scale); the sender writes
    # (int)(GetPlayerPing() * 1000.0) (net.send_ping); the delegate vtable's offset to top = -0x2d8 (CGameScreen+0x2d8)
    "nettick_ping_scale": (0x100B11194, "<f", 1000.0),
    "nettick_ping_send_scale": (0x100B19048, "<d", 1000.0),
    "gs_net_delegate_offset_to_top": (0x100C2FCE8, "<q", -0x2D8),
}

# The JSON/C++ layout (all offsets in bytes). Keys are referenced by recorder.cpp (as BTDB_<GROUP>_<KEY>) and by
# lldb_checks.py / bloonsim.trace.
LAYOUT: dict[str, dict[str, int]] = {
    "GS": {"GAMES": 0x1040, "GSP": 0x1050, "CONTROLLERS": 0x1060, "LOCAL_SLOT": 0x1070, "GHOST": 0x1074,
           "STEP": 0x1120, "ACC": 0x1124, "SPEED": 0x1128, "PROCMUL": 0x112C, "TIMERS": 0x1148,
           "ONLINE": 0x6C4, "NET_DELEGATE": 0x2D8},
    "CTRL": {"GAME": 0x8, "INCOME_TIMER": 0x10, "NET_INCOME_TIMER": 0x268},
    "GAME": {"GSP": 0xE0, "PACKET": 0xE8, "SIMTYPE": 0xE10, "OVER1": 0xE15, "OVER2": 0xE16, "ROUND_END": 0xE17,
             "RULES": 0xE30},
    # LegacyNet::CGameNetTickMessage (v6 nettick record): +0x58 sender clock (double), +0x64 ping ms (u32)
    "NETTICK": {"GAME_TIME": 0x58, "PING": 0x64},
    # SGameScreenPacket (the copy at CGame+0xe8): CGame+0xe8+0x350 = CGame+0x438 map name
    "PACKET": {"SIDE": 0x8, "GAME_MODE": 0x54, "RULE_NAMES": 0x320, "MAP_NAME": 0x350},
    "GSP": {"INPUT": 0x18, "BM": 0xE0, "WTM": 0xE8, "TM": 0xF0, "RM": 0xF8, "AIRCRAFT": 0x108, "TF": 0x120, "PF": 0x140,
            "RF": 0x148, "PROFILE": 0x1D0, "RULES": 0x1D8, "MAP": 0x1E0},
    # CAircraftManager (a CTowerManager): +0x8/+0x10 vector<CAircraft*>
    "AM": {"LIST": 0x8},
    # CAircraft (a CBaseTower: id, type, position, angle, rng, shots, slots, removed at the CBaseTower offsets)
    "AIR": {"ROTATES": 0x261, "TARGET_DIRTY": 0x33F, "MODE": 0x340, "PREV_MODE": 0x344, "HAS_PATH": 0x358,
            "PATH_INDEX": 0x360, "ON_PATH": 0x364, "DIST": 0x368, "VEL": 0x36C, "CENTRE": 0x374, "TARGET": 0x380,
            "PATROL": 0x3B0, "PATROL_IDX": 0x3C0, "PURSUIT": 0x408, "USER_TOWER": 0x428, "RADIUS": 0x430,
            "SPEED": 0x434, "USE_TARGET_PATH": 0x438, "CURVE_IDX": 0x43C, "CURVE_TARGET": 0x458, "JOIN_T": 0x478,
            "JOIN_D": 0x480},
    "MAP": {"RECT": 0x68},
    "PROFILE": {"CLOCK": 0x28, "STARTED": 0x38, "GAME_TYPE": 0x90, "GAME_MODE": 0x94, "DIFFICULTY": 0x98,
                "LIVES": 0xBC, "CASH": 0xE0, "INCOME": 0x118, "INCOME_MULT": 0x138, "TOWERS": 0x188, "POWERS": 0x1A0,
                "TRACKERS": 0x228, "GLOBAL_CD": 0x240},
    "TRACKER": {"NODE_KEY": 0x20, "NODE_VALUE": 0x28, "ELAPSED": 0x40, "USES": 0x70},
    "BM": {"BLOONS": 0x8, "CELL_W": 0x30B8, "CELL_H": 0x30BC, "RNG": 0x3150},
    "BLOON": {"POS": 0xB0, "ID": 0x1D8, "INFO": 0x280, "IMMUNITY": 0x2A0, "FLAGS": 0x2F8, "HEALTH": 0x300,
              "MAX_HEALTH": 0x304, "STATUSES": 0x318, "PATH": 0x338, "DISTANCE": 0x340, "REMOVED": 0x390},
    "BINFO": {"TYPE": 0x30, "RBE": 0x34, "RADIUS": 0x38},
    "STATUS": {"DURATION": 0x14, "REMAINING": 0x18, "EXPIRED": 0x58, "LAYERS": 0x68},
    "TM": {"TOWERS": 0x8, "GSP": 0x20},
    "TOWER": {"POS": 0xB0, "ID": 0x110, "TYPE": 0x118, "CHILDREN": 0x128, "REMOVED": 0x184, "UL0": 0x190,
              "UL1": 0x1A0, "SPENT": 0x1B4, "SLOTS": 0x228, "TARGET_MODE": 0x244, "SHOTS": 0x31C, "RNG": 0x330,
              "HAND": 0x33E, "ANGLE": 0xBC, "MANUAL_DIRTY": 0x108, "MANUAL_TARGET": 0x264, "LAUNCH_OFFSET": 0x2D8,
              "LAUNCH_ROT": 0x2E0},  # CHILDREN +0x128 = vector<CAircraft*> (tower.aircraft_vec_type)
    # CInput (gsp+0x18): touch i at +0x8 + 0x58 i; state mask at entry +0x4, CVec2 of type t at entry +0x8 + 8 t
    "INPUT": {"STATE": 0xC, "POS": 0x10, "STRIDE": 0x58},
    "SLOT": {"WEAPON": 0x8, "ENABLED": 0x10},
    "WEAPON": {"ENABLED": 0x48, "TOWER": 0x58, "STATE": 0x60, "TIMER": 0x68, "TARGET": 0xC8, "MANUAL": 0xF7,
               "AMMO_CAP": 0xFC, "AMMO_LEFT": 0x10C, "MAX_SHOTS": 0x130, "SHOTS": 0x140, "RANGE": 0x18C,
               "FIRE_DELAY": 0x190, "COOLDOWN": 0x194, "STORE_CAP": 0x1F8, "MAX_MONEY": 0x16C, "BALANCE": 0x174},
    "WTM": {"TASKS": 0x8},
    "TASK": {"WEAPON": 0xD8, "DEAD": 0xF0, "GSP": 0x170},
    "PROJ": {"POS": 0xB0, "ID": 0x208, "HITS": 0x210, "PIERCE": 0x278, "COLLISION": 0x288, "LIFETIME": 0x2C0,
             "ELAPSED": 0x2C4, "PREV": 0x2CC, "TARGET": 0x2E8},
    "RM": {"ROUND": 0x28, "RBE": 0x38, "WINDOW": 0x3C, "ACTIVE": 0x40, "SPAWNING": 0x41, "SENT": 0x48,
           "QUEUE2": 0x60},
    "WAVE": {"BLOON": 0x8, "CAMO": 0xC, "REGEN": 0xD, "COUNT": 0x10, "RAW_INTERVAL": 0x14, "DURATION": 0x18,
             "SENT": 0x1C, "ID": 0x20, "INTERVAL": 0x24, "TIMER": 0x28},
    "RF": {"ROUND": 0xA0, "RNG": 0xA4},
    "TF": {"CONVERTOR": 0x80},
    "PF": {"CONVERTOR": 0x80},
    "CONV": {"CATEGORIES": 0x8, "NODE_KEY": 0x20, "NODE_VALUE": 0x28, "CAT_MODE": 0x0, "CAT_NAMES": 0x8},
    # btv-memscreen: CApp+0x38 CScreenManager* (app.*); CBaseScreen child std::list end node at +0xe0 (.prev +0xe0 =
    # last = top, .next +0xe8 = first), size +0xf0, name std::string +0x118 (sm.*, screen.*); list node {prev, next
    # +0x8, value +0x10}; SMatchMetadata copy at SGameScreenPacket+0xaf8, players[2] at +0x160 stride 0x68, name +0
    "APP": {"SCREEN_MANAGER": 0x38},
    "SCREEN": {"CHILDREN": 0xE0, "CHILDREN_NEXT": 0xE8, "N_CHILDREN": 0xF0, "NAME": 0x118},
    "LNODE": {"NEXT": 0x8, "VALUE": 0x10},
    # v8: the room fields (meta.room_*): name std::string +0x68, crc u64 +0x80, icon std::string +0x88
    "SMETA": {"IN_PACKET": 0xAF8, "PLAYERS": 0x160, "PLAYER_STRIDE": 0x68, "PLAYER_NAME": 0x0, "N_PLAYERS": 2,
              "ROOM_NAME": 0x68, "ROOM_CRC": 0x80, "ROOM_ICON": 0x88, "MAP": 0x0},
    # replay dump (replay.*): Replays::CReplay matchID std::string +0, SMatchMetadata +0x30, createdAt u64 +0x260,
    # the replay file vector<u8> begin +0x290 / end +0x298; the DownloadedReplay std::function's __func holds the
    # bound shared_ptr<CReplay> at +0x20
    "REPLAY": {"MATCH_ID": 0x0, "META": 0x30, "CREATED_AT": 0x260, "DATA": 0x290, "DATA_END": 0x298},
    "RFUNC": {"REPLAY": 0x20},
}


# ------------------------------------------------------------------------------------------------------------------
def run(args: list[str]) -> str:
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{args[0:2]} failed: {r.stderr[:500]}")
    return r.stdout


class Binary:
    def __init__(self, path: str) -> None:
        self.path = path
        self.data = open(path, "rb").read()
        self.segs = self._segments()
        self.syms: list[tuple[int, str, str]] = []
        for line in run(["xcrun", "nm", "-n", "-C", "--defined-only", path]).splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3:
                try:
                    self.syms.append((int(parts[0], 16), parts[1], parts[2]))
                except ValueError:
                    pass
        self.by_name: dict[str, int] = {}
        for a, _, n in self.syms:
            self.by_name.setdefault(n, a)
        self.addrs = [a for a, _, _ in self.syms]

    def _segments(self) -> list[tuple[int, int, int]]:
        out = run(["xcrun", "otool", "-l", self.path])
        segs, cur = [], {}
        for line in out.splitlines():
            t = line.split()
            if len(t) == 2 and t[0] in ("vmaddr", "filesize", "fileoff"):
                cur[t[0]] = t[1]
            if line.strip().startswith("cmd "):
                if {"vmaddr", "filesize", "fileoff"} <= set(cur):
                    segs.append((int(cur["vmaddr"], 16), int(cur["filesize"], 0), int(cur["fileoff"], 0)))
                cur = {}
        if {"vmaddr", "filesize", "fileoff"} <= set(cur):
            segs.append((int(cur["vmaddr"], 16), int(cur["filesize"], 0), int(cur["fileoff"], 0)))
        return segs

    def off(self, va: int) -> int:
        for vm, fs, fo in self.segs:
            if vm <= va < vm + fs:
                return va - vm + fo
        raise ValueError(f"address {va:#x} not in a file-backed segment")

    def read(self, va: int, n: int) -> bytes:
        o = self.off(va)
        return self.data[o:o + n]

    def u64(self, va: int) -> int:
        return struct.unpack("<Q", self.read(va, 8))[0]

    def cstr(self, va: int, limit: int = 256) -> str:
        return self.read(va, limit).split(b"\0", 1)[0].decode("utf-8", "replace")

    def sym_size(self, va: int) -> int:
        i = bisect.bisect_right(self.addrs, va) - 1
        j = i + 1
        while j < len(self.addrs) and self.addrs[j] == va:
            j += 1
        return (self.addrs[j] - va) if j < len(self.addrs) else 0

    def insn(self, va: int) -> str:
        out = run(["xcrun", "objdump", "-d", "-C", "--no-show-raw-insn", "--x86-asm-syntax=intel",
                   f"--start-address={va:#x}", f"--stop-address={va + 16:#x}", self.path])
        for line in out.splitlines():
            m = re.match(r"^\s*([0-9a-f]+):\s*(.*)$", line)
            if m and int(m.group(1), 16) == va:
                return m.group(2).strip()
        return ""

    def uuid(self) -> str:
        out = run(["xcrun", "dwarfdump", "--uuid", self.path])
        m = re.search(r"UUID: ([0-9A-F-]+)", out)
        return m.group(1) if m else ""


def projectile_vtables(b: Binary) -> list[tuple[int, str]]:
    """Address points (vtable symbol + 0x10) of every class whose typeinfo derives from CProjectile."""
    ti_addr = {n[len("typeinfo for "):]: a for a, _, n in b.syms if n.startswith("typeinfo for ")}
    addr_ti = {a: n for n, a in ti_addr.items()}
    bases: dict[str, list[str]] = {}
    for name, a in ti_addr.items():
        size = b.sym_size(a)
        bl: list[str] = []
        try:
            if size >= 0x18:
                p = b.u64(a + 0x10)
                if p in addr_ti:  # __si_class_type_info: base at +0x10
                    bl = [addr_ti[p]]
                else:  # __vmi_class_type_info: flags u32 +0x10, count u32 +0x14, bases[] at +0x18 (16 bytes each)
                    cnt = struct.unpack("<I", b.read(a + 0x14, 4))[0]
                    if 0 < cnt < 16 and size >= 0x18 + 16 * cnt:
                        for k in range(cnt):
                            q = b.u64(a + 0x18 + 16 * k)
                            if q in addr_ti:
                                bl.append(addr_ti[q])
        except ValueError:
            pass
        bases[name] = bl

    memo: dict[str, bool] = {}

    def derives(n: str, depth: int = 0) -> bool:
        if n == "CProjectile":
            return True
        if n in memo or depth > 20:
            return memo.get(n, False)
        memo[n] = any(derives(x, depth + 1) for x in bases.get(n, []))
        return memo[n]

    out = []
    for a, _, n in b.syms:
        if n.startswith("vtable for "):
            cls = n[len("vtable for "):]
            if derives(cls):
                out.append((a + 0x10, cls))
    return sorted(out)


def verify(b: Binary) -> list[str]:
    errors: list[str] = []
    uuid = b.uuid()
    if uuid != EXPECTED_UUID:
        errors.append(f"UUID {uuid} != expected {EXPECTED_UUID} (different game build)")
    for name, va, rx, meaning in EVIDENCE:
        text = b.insn(va)
        if not re.search(rx, text):
            errors.append(f"{name} @{va:#x}: expected /{rx}/ ({meaning}), found {text!r}")
    for name, entry, fn, sym in VTABLE_HOOKS:
        got = b.u64(entry)
        if got != fn:
            errors.append(f"vtable hook {name}: entry {entry:#x} holds {got:#x}, expected {fn:#x}")
        if b.by_name.get(sym) != fn:
            errors.append(f"vtable hook {name}: symbol {sym!r} is at {b.by_name.get(sym)}, expected {fn:#x}")
    for name, entry, fn in VTABLE_SLOTS:
        got = b.u64(entry)
        if got != fn:
            errors.append(f"vtable slot {name}: entry {entry:#x} holds {got:#x}, expected {fn:#x}")
    for sym, va in {**DATA_SYMBOLS, **FUNCTIONS}.items():
        if b.by_name.get(sym) != va:
            errors.append(f"symbol {sym!r} at {b.by_name.get(sym)}, expected {va:#x}")
    for name, (va, fmt, want) in CONSTANTS.items():
        got = struct.unpack(fmt, b.read(va, struct.calcsize(fmt)))[0]
        if got != want:
            errors.append(f"constant {name} @{va:#x} = {got}, expected {want}")
    for va, want in STRINGS.items():
        got = b.cstr(va)
        if got != want:
            errors.append(f"string @{va:#x} = {got!r}, expected {want!r}")
    for name, (va, want) in STRING_TABLES.items():
        try:
            got = tuple(b.cstr(b.u64(va + 8 * i)) for i in range(len(want)))
        except ValueError as e:
            got = (str(e),)
        if got != want:
            errors.append(f"string table {name} @{va:#x} = {got}, expected {want}")
    return errors


def n_checks() -> int:
    return (len(EVIDENCE) + len(VTABLE_HOOKS) + len(VTABLE_SLOTS) + len(DATA_SYMBOLS) + len(FUNCTIONS) + len(CONSTANTS) + len(STRINGS)
            + len(STRING_TABLES) + 1)


def emit(b: Binary, pvt: list[tuple[int, str]]) -> None:
    js = {
        "binary_uuid": EXPECTED_UUID,
        "game_version": "6.24 (Steam/macOS, x86_64)",
        "image_base": 0x100000000,
        "layout": LAYOUT,
        "vtable_hooks": [{"name": n, "entry": e, "function": f} for n, e, f, _ in VTABLE_HOOKS],
        "data": DATA_SYMBOLS,
        "functions": FUNCTIONS,
        "constants": {k: v[2] for k, v in CONSTANTS.items()},
        "strings": {f"{a:#x}": s for a, s in STRINGS.items()},
        "string_tables": {k: {"address": f"{a:#x}", "values": list(v)} for k, (a, v) in STRING_TABLES.items()},
        "projectile_vtables": {f"{a:#x}": c for a, c in pvt},
        "evidence": [{"name": n, "address": f"{a:#x}", "pattern": p, "meaning": m} for n, a, p, m in EVIDENCE],
    }
    with open(os.path.join(HERE, "btdb_layout.json"), "w", encoding="utf-8") as f:
        json.dump(js, f, indent=1, sort_keys=True)
        f.write("\n")

    L = []
    L.append("// GENERATED by tools/trace/gen_layout.py from the BTDB-Steam 6.24 binary copy. Do not edit.")
    L.append("// Every value below was checked statically against the disassembly (see EVIDENCE in gen_layout.py).")
    L.append("#pragma once")
    L.append("#include <cstdint>")
    L.append("namespace btdb {")
    u = EXPECTED_UUID.replace("-", "")
    L.append("static const uint8_t kUUID[16] = {" + ", ".join(f"0x{u[i:i + 2]}" for i in range(0, 32, 2)) + "};")
    L.append("static const uint64_t kImageBase = 0x100000000ULL;")
    for grp, d in LAYOUT.items():
        for k, v in d.items():
            L.append(f"static const uint32_t {grp}_{k} = {v:#x};")
    for n, e, f, _ in VTABLE_HOOKS:
        ident = re.sub(r"\W", "_", n)
        L.append(f"static const uint64_t VT_{ident} = {e:#x}ULL;  // holds {f:#x}")
        L.append(f"static const uint64_t FN_{ident} = {f:#x}ULL;")
    for sym, va in DATA_SYMBOLS.items():
        ident = re.sub(r"\W+", "_", sym).strip("_")
        L.append(f"static const uint64_t D_{ident} = {va:#x}ULL;")
    L.append("static const uint64_t kProjectileVtables[] = {")
    for a, c in pvt:
        L.append(f"    {a:#x}ULL,  // {c}")
    L.append("};")
    L.append(f"static const unsigned kNumProjectileVtables = {len(pvt)};")
    L.append("}  // namespace btdb")
    with open(os.path.join(HERE, "btdb_layout.h"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--binary", default=DEFAULT_BINARY)
    ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args()
    if not os.path.exists(a.binary):
        print(f"binary not found: {a.binary}")
        return 2
    b = Binary(a.binary)
    errors = verify(b)
    pvt = projectile_vtables(b)
    if not any(c == "CProjectile" for _, c in pvt):
        errors.append("projectile vtable scan did not find CProjectile itself")
    for e in errors:
        print("FAIL", e)
    n = n_checks()
    print(f"{n - len(errors)}/{n} static checks passed; {len(pvt)} projectile classes:",
          ", ".join(c for _, c in pvt))
    if errors:
        return 1
    if not a.check_only:
        emit(b, pvt)
        print("wrote btdb_layout.h and btdb_layout.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
