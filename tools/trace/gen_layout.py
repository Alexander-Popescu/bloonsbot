"""Static verification of every address / field offset the trace tooling uses, and generation of the layout files.

Reads the BTDB-Steam 6.24 binary copy (read-only) with ``xcrun nm`` / ``xcrun objdump`` / ``xcrun dwarfdump`` and
checks, for every hook address and every field offset, the instruction or symbol that proves it (the "evidence"
table below). If every check passes it writes:

* ``tools/trace/btdb_layout.h``  - constants for ``recorder.cpp`` (hook slots, offsets, crypt key tables, UUID,
  the vtables of every class derived from ``CProjectile``);
* ``tools/trace/btdb_layout.json`` - the same data for ``lldb_checks.py`` and ``bloonsim.trace``.

Usage (via the project runner, see docs/ground_truth/RUNBOOK.md):
  PYTHONHASHSEED=0 python3 tools/venv_run.py <worktree> tools/trace/gen_layout.py [--binary PATH] [--check-only]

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
    # ui-tree-dylib: the UI widget tree (CBasePositionableObject and its subclasses; tools/trace/ui_walk.h)
    ("ui.po_shown", 0x10073E46B, r"cmp\s+byte ptr \[rdi \+ 0x18\], 0x0", "CBasePositionableObject::Draw returns when +0x18 (shown) == 0"),
    ("ui.po_shown_concat", 0x1008E26B3, r"cmp\s+byte ptr \[rbx \+ 0x18\], 0x0", "GetVisibleConcat: shown = +0x18 and every parent's"),
    ("ui.po_parent", 0x1008E26A1, r"mov\s+rdi, qword ptr \[rdi \+ 0x20\]", "GetVisibleConcat: +0x20 parent*"),
    ("ui.po_parent_store", 0x10073E969, r"mov\s+qword ptr \[rbx \+ 0x20\], r14", "_AddChild: child+0x20 = the new parent"),
    ("ui.po_children", 0x10073E4A6, r"mov\s+r14, qword ptr \[rdi \+ 0x28\]", "BaseDrawChildren: +0x28 child list head .next = the first child's node"),
    ("ui.po_node", 0x10073E4B3, r"lea\s+rdi, \[r14 - 0x8\]", "BaseDrawChildren: child = node - 0x8 (the sibling hook at child+0x8)"),
    ("ui.po_node_next", 0x10073E4C3, r"mov\s+r14, qword ptr \[r14\]", "BaseDrawChildren: node +0x0 = next node (the head = end)"),
    ("ui.po_node_link", 0x10073E979, r"lea\s+rax, \[rbx \+ 0x8\]", "_AddChild: the child's node = child+0x8, linked before the head +0x28 (at the end)"),
    ("ui.po_w", 0x100079F98, r"movss\s+xmm0, dword ptr \[rdi \+ 0x3c\]", "GetW: +0x3c unscaled width (* scale x)"),
    ("ui.po_h", 0x100079FAC, r"movss\s+xmm0, dword ptr \[rdi \+ 0x40\]", "GetH: +0x40 unscaled height (* scale y)"),
    ("ui.po_half", 0x1000F3488, r"mulps\s+xmm0, xmmword ptr \[rip \+ 0xa1a5e1\]", "SetW: +0x44/+0x48 = (W, H) * (0.5, 0.5) (ui_half)"),
    ("ui.po_anchor_x", 0x100831276, r"movss\s+xmm0, dword ptr \[rbx \+ 0x4c\]", "SetVerts alignment x 5: the custom anchor +0x4c"),
    ("ui.po_anchor_y", 0x10083135F, r"movss\s+xmm0, dword ptr \[rbx \+ 0x50\]", "SetVerts alignment y 5: the custom anchor +0x50"),
    ("ui.po_align_half_x", 0x100831236, r"movss\s+xmm0, dword ptr \[rbx \+ 0x44\]", "SetVerts alignment x 1: centre offset +W/2"),
    ("ui.po_align_neg_x", 0x10083123D, r"movss\s+xmm0, dword ptr \[rbx \+ 0x44\]", "SetVerts alignment x 2: centre offset -W/2 (xorps sign next)"),
    ("ui.po_align_half_y", 0x10083134A, r"movss\s+xmm0, dword ptr \[rbx \+ 0x48\]", "SetVerts alignment y 3: centre offset +H/2"),
    ("ui.po_align_neg_y", 0x100831351, r"movss\s+xmm0, dword ptr \[rbx \+ 0x48\]", "SetVerts alignment y 4: centre offset -H/2 (xorps sign next)"),
    ("ui.po_world", 0x10073E514, r"lea\s+rax, \[rdi \+ 0x54\]", "GetTransform: +0x54 CMatrix (world after UpdateTransform)"),
    ("ui.po_world_mul", 0x10073E6A4,r"call\s+0x1008d4cd2", "UpdateTransform: world = parent+0x54 * this+0x54 (CMatrix::operator*)"),
    ("ui.po_dirty", 0x10073E55C, r"mov\s+byte ptr \[rdi \+ 0x94\], 0x1", "FlagDirty: +0x94 transform dirty"),
    ("ui.po_align_x", 0x1000F34B4, r"mov\s+dword ptr \[rdi \+ 0x98\], esi", "SetAlignmentXY: +0x98 SPRITE_ALIGNMENT x"),
    ("ui.po_align_y", 0x1000F34BA, r"mov\s+dword ptr \[rdi \+ 0x9c\], edx", "SetAlignmentXY: +0x9c SPRITE_ALIGNMENT y"),
    ("ui.po_pos", 0x100079EA0, r"movlps\s+qword ptr \[rdi \+ 0xb0\], xmm0", "SetXY: +0xb0/+0xb4 local position"),
    ("ui.po_angle", 0x100079F28, r"movss\s+dword ptr \[rdi \+ 0xbc\], xmm0", "SetAngle: +0xbc angle (degrees)"),
    ("ui.po_scale", 0x100079EF8, r"movss\s+dword ptr \[rdi \+ 0xc0\], xmm0", "SetScale: +0xc0/+0xc4 scale"),
    ("ui.po_local_reset", 0x10073E5F7, r"call\s+0x1008d41fe", "UpdateLocalTransform: CMatrix::Reset(pos +0xb0, angle +0xbc) then Scale(+0xc0)"),
    ("ui.po_size", 0x1008E170E, r"mov\s+edi, 0xc8", "CCompoundSprite ctor: operator new(0xc8) + CBasePositionableObject() = sizeof"),
    ("ui.mat_cos", 0x1008D428C, r"movss\s+dword ptr \[rbx\], xmm1", "CMatrix::Reset: m0 = cos"),
    ("ui.mat_sin", 0x1008D4290, r"movss\s+dword ptr \[rbx \+ 0x4\], xmm0", "CMatrix::Reset: m1 = sin (m4 = -sin, m5 = cos next)"),
    ("ui.mat_tx", 0x1008D4232, r"movss\s+dword ptr \[rdi \+ 0x30\], xmm1", "CMatrix::Reset: m12 = x (m13 = y)"),
    ("ui.mat_scale_y", 0x1008D539E, r"mulss\s+xmm0, dword ptr \[rdi \+ 4\*rax \+ 0x10\]", "CMatrix::Scale: column 1 *= sy (column 0 *= sx)"),
    ("ui.btn_disabled", 0x10072889D, r"mov\s+dword ptr \[rbx \+ 0x78\], ecx", "CBaseButton::SetDisabled: +0x78 bit 0 = disabled"),
    ("ui.btn_name", 0x100727B47, r"lea\s+r15, \[rbx \+ 0x80\]", "CBaseButton ctor: +0x80 std::string = the name argument (copy-constructed at 0x100727bd5)"),
    ("ui.btn_input", 0x100727BC9, r"call\s+0x100850bf4", "CBaseButton ctor: CInput::RegisterCallback(this): a button is an IInput"),
    ("ui.btn_pressed", 0x1008E9144, r"mov\s+byte ptr \[rbx \+ 0xe0\], 0x1", "CSpriteButton::SetPressed: CBaseButton +0xe0 = 1"),
    ("ui.btn_released", 0x1008E91B6, r"mov\s+byte ptr \[rbx \+ 0xe0\], 0x0", "CSpriteButton::SetReleased: +0xe0 = 0"),
    ("ui.btn_state2", 0x1008E905C, r"mov\s+byte ptr \[rbx \+ 0xe1\], 0x1", "CSpriteButton::Input: +0xe1 second press state"),
    ("ui.spritebutton_sprite", 0x1008E8E5F, r"lea\s+rdi, \[rbx \+ 0x108\]", "CSpriteButton ctor: the CSprite base at +0x108 (CBaseButton at +0)"),
    ("ui.setupbutton_parent", 0x10074D95F, r"mov\s+edi, 0x108", "CBaseScreen::SetupButton parents button+0x108 (the CSprite part) into the tree"),
    ("ui.txt_text", 0x10093C924, r"lea\s+r14, \[rbx \+ 0xf8\]", "CTextObject::SetText: +0xf8 std::string text"),
    ("ui.scr_draw_slot", 0x10074D399, r"jmp\s+qword ptr \[rax \+ 0x98\]", "CBaseScreen::_Draw -> vtbl+0x98 Draw"),
    ("ui.scr_state", 0x10074D38C, r"cmp\s+dword ptr \[rdi \+ 0x138\], 0x2", "CBaseScreen::_Draw: drawn only in state +0x138 == 2"),
    ("ui.scr_nodraw", 0x10074D2ED, r"test\s+byte ptr \[r12 \+ 0x110\], -0x80", "_DrawVector: +0x110 bit 0x80 = not drawn"),
    ("ui.scr_fade", 0x10074D2DB, r"ucomiss\s+xmm0, dword ptr \[r14 \+ 0x13c\]", "_DrawVector: child +0x13c f32"),
    ("ui.mainmenu_root", 0x1005AEA80, r"add\s+rdi, 0x7c8", "CMainMenuScreen::Draw draws the embedded root CMainMenuScreen+0x7c8 (one example of a screen root)"),
    ("ui.towerbtn_flag", 0x10032FB57, r"mov\s+qword ptr \[r14 \+ 0x140\], rax", "CTowerButton::Change: +0x140 = the tower type flag (0 = empty slot)"),
    ("ui.towerbtn_info", 0x10032FB45, r"mov\s+qword ptr \[rdi \+ 0x148\], rdx", "CTowerButton::Change: +0x148 = STowerInfo*"),
    ("ui.towerbtn_icon", 0x10032FB63, r"test\s+byte ptr \[rdx \+ 0x8\], 0x1", "CTowerButton::Change: STowerInfo+0x8 std::string = the icon sprite (texture shop_towers)"),
    ("ui.towerbtn_default", 0x10032FBA6, r"lea\s+rdx, \[r14 \+ 0x150\]", "CTowerButton::Change: no tower -> the +0x150 std::string sprite (texture lobby_screen)"),
    ("ui.towerbtn_button", 0x10032F4E8, r"mov\s+qword ptr \[rbx \+ 0x138\], r12", "CTowerButton ctor: +0x138 = its inner (compound) button; CTowerButton itself is a CBasePositionableObject"),
    ("ui.bloonbtn_set", 0x1003388B8, r"mov\s+qword ptr \[rbx \+ 0x240\], rax", "CBloonButton ctor: +0x240 = SBloonSetInfo* (the r8 argument)"),
    ("ui.bloonset_type", 0x1003388F6, r"lea\s+r15, \[rax \+ 0x10\]", "CBloonButton ctor: SBloonSetInfo+0x10 CCryptVar<uint> = the bloon type (FlagToString)"),
    ("ui.shop_flag", 0x100310A3F, r"mov\s+qword ptr \[rbx \+ 0x148\], rax", "CTowerSelectionButtons ctor: +0x148 = the tower flag (first argument)"),
    ("ui.shop_type", 0x100310636, r"lea\s+rax, \[rbx \+ 0x158\]", "CTowerSelectionButtons ctor: +0x158 std::string = the first string argument (copy at 0x100310a4a)"),
    ("ui.shop_icon", 0x100310641, r"lea\s+rax, \[rbx \+ 0x170\]", "CTowerSelectionButtons ctor: +0x170 std::string = the second string argument (copy at 0x100310a61)"),
    ("ui.shop_type_arg", 0x1006C263F, r"call\s+0x100029c08", "CreateTowerScroller (Tablet): StringToFlag(the profile's tower name) -> the flag; the same string is the ctor's first string"),
    ("ui.shop_icon_arg", 0x1006C2690, r"call\s+0x100920540", "CreateTowerScroller (Tablet): GetSpriteInfoPtr(.., [rbp-0x60]) = the icon; [rbp-0x60] is the ctor's second string"),
    ("ui.shop_ctor_call", 0x1006C274F, r"call\s+0x100310b4a", "CreateTowerScroller (Tablet) builds each shop card as a CTowerSelectionButtons"),
    ("ui.toggle_on", 0x1004B2B48, r"mov\s+rax, qword ptr \[rdi \+ 0x240\]", "CToggleButton::IsOn: (+0x240 sprite)+0x18"),
    ("ui.toggle_lock", 0x1004B2B38, r"mov\s+rax, qword ptr \[rdi \+ 0x248\]", "CToggleButton::IsLocked: (+0x248 sprite)+0x18"),
    ("ui.boost_cost", 0x1003493EA, r"lea\s+rdi, \[rbx \+ 0x260\]", "CIncomeBoostButton ctor: +0x260 CCryptVar<uint> = the cost argument"),
    ("ui.boost_boost", 0x100349401, r"lea\s+rdi, \[rbx \+ 0x270\]", "CIncomeBoostButton ctor: +0x270 CCryptVar<uint> = the boost argument"),
    ("ui.power_type", 0x1004639C2, r"mov\s+qword ptr \[rbx \+ 0x370\], rsi", "CPowerButton ctor: +0x370 u64 = the power type (the rcx argument)"),
    ("ui.power_type_use", 0x100466673, r"mov\s+rsi, qword ptr \[rdi \+ 0x370\]", "CPowerButton::GetPowerCategory: CPowerFactory::GetPowerInfo(+0x370)"),
    # ability-icon: CAbilityButton (a CSpriteButton whose own sprite is the box frame tower_thumbs_box)
    ("ui.ability_icon", 0x10033BC3C, r"mov\s+qword ptr \[rbx \+ 0x258\], r13", "CAbilityButton ctor (CTextureManager*): +0x258 = new CSprite(GetSpriteInfoPtr(texture, the icon-name argument r9))"),
    ("ui.ability_icon2", 0x10033BEE5, r"mov\s+qword ptr \[rbx \+ 0x258\], r13", "CAbilityButton ctor (SSpriteInfo*): +0x258 = new CSprite(the third SSpriteInfo argument)"),
    ("ui.ability_cool_icon", 0x10033BCBF, r"mov\s+qword ptr \[rbx \+ 0x260\], r15", "CAbilityButton ctor: +0x260 = CAbilityCooldownIcon (child of the +0x258 icon, hidden)"),
    ("ui.ability_count", 0x10033C378, r"mov\s+dword ptr \[rbx \+ 0x270\], r14d", "CAbilityButton::Process: +0x270 u32 = CalculateAvailableWeapons() (weapons in the +0x278 set whose +0x60 state == 2)"),
    ("ui.ability_cool_shown", 0x10033C3B1, r"sete\s+cl", "CAbilityButton::Process: cooldown icon (+0x260)->shown = (+0x270 == 0)"),
    ("ui.ability_press", 0x100576E6D, r"cmp\s+dword ptr \[\w+ \+ 0x270\], 0x0", "CTowerSelectionScreen::ButtonPressed: an Ability press fires only when +0x270 != 0"),
    ("ui.panel_tower", 0x1006C8684, r"mov\s+qword ptr \[rbx \+ 0x4f8\], rax", "CTowerUpgradeScreen_Tablet::Init: +0x4f8 = the selected CBaseTower* (IScreenData+0x8)"),
    ("ui.panel_tower_sel", 0x1006CA3D3, r"mov\s+qword ptr \[r14 \+ 0x4f8\], r15", "CTowerUpgradeScreen_Tablet::Input: another tower picked -> +0x4f8, then CBaseTower::SetSelected"),
    ("ui.panel_tower_removed", 0x1006CD940, r"cmp\s+rax, qword ptr \[rdi \+ 0x4f8\]", "CTowerUpgradeScreen_Tablet::HandleEvent(CTowerRemovedEvent): closes when the removed tower is +0x4f8"),
    ("ui.view_true_height", 0x1008B8F96, r"subsd\s+xmm3, xmm1", "-[NSGLView convertPoint:fromView:]: y = trueHeight - y - inputOffset.y (x = x - inputOffset.x)"),
    ("ui.view_input_scale", 0x1008B9061, r"divsd\s+xmm0, xmm2", "-[NSGLView mouseDown:]: CInput point = convertPoint / inputScale"),
    # ui-walk-fix: how -[NSGLView reshape] derives the input mapping (the recorder's fallback when the ivars cannot be
    # read directly: UiGeom.valid = kGeomReshape); the ivars themselves are found by name (class_getInstanceVariable)
    ("ui.geom_reshape_true_height", 0x1008B8940, r"mov\s+dword ptr \[rbx \+ r14\], eax", "-[NSGLView reshape]: trueHeight = (int) [view convertRectToBacking:[view bounds]].size.height"),
    ("ui.geom_reshape_retina_half", 0x1008B8958, r"shr\s+dword ptr \[rbx \+ r14\]", "reshape: with shouldUseMojaveRetinaFix trueHeight (and trueWidth) are halved"),
    ("ui.geom_reshape_scale", 0x1008B89B6, r"movss\s+dword ptr \[rbx \+ rax\], xmm1", "reshape: inputScale = trueHeight / targetRes.y"),
    ("ui.geom_reshape_offset", 0x1008B89CC, r"movss\s+dword ptr \[rbx \+ rax\], xmm0", "reshape: inputOffset.x = ((trueWidth / targetRes.x) / inputScale - 1) * 0.5 * inputScale * targetRes.x"),
    ("ui.geom_target_res", 0x1008B84EC, r"movss\s+dword ptr \[rbx \+ rax\], xmm0", "-[NSGLView awakeFromNib]: targetRes = the initial (trueWidth, trueHeight)"),
    # ui-tree-2: screen z order (UiScreen.fade = the z value)
    ("ui.scr_z_load", 0x10074C9E5, r"movss\s+dword ptr \[r14 \+ 0x13c\], xmm0", "CBaseScreen::Load: +0x13c = the float argument (popups -10, matchmaking -1)"),
    ("ui.scr_z_compare", 0x10074BE50, r"ucomiss\s+xmm0, dword ptr \[rsi \+ 0x13c\]", "CompareScreenZValue: a.z > b.z (seta): children sorted by z descending"),
    ("ui.scr_z_sort", 0x10074C6A9, r"lea\s+rax, \[rip - 0x86c\]", "CBaseScreen::SyncScreens sorts the child list with CompareScreenZValue"),
    ("ui.scr_z_draw", 0x10074D2DB, r"ucomiss\s+xmm0, dword ptr \[r14 \+ 0x13c\]", "_DrawVector: the parent draws before its first child with z < 0 (else after all)"),
    # ui-tree-2: sprites (name + colour), greyed states
    ("ui.sprite_info", 0x1008E643A, r"mov\s+qword ptr \[rbx \+ 0xf8\], rsi", "CSprite::SetTexture: +0xf8 = the SSpriteInfo*"),
    ("ui.sprite_name", 0x10091C57C, r"lea\s+rdi, \[rbx \+ 0xb8\]", "CTextureManager::AddSpriteInfoStruct: SSpriteInfo+0xb8 std::string = the sprite name"),
    ("ui.sprite_nverts", 0x1008E648C, r"mov\s+dword ptr \[rbx \+ 0xcc\], r14d", "CSprite::SetTexture: +0xcc = vertex count"),
    ("ui.sprite_verts", 0x1008E64C6, r"mov\s+qword ptr \[rbx \+ 0xd0\], rax", "CSprite::SetTexture: +0xd0 = the vertex array (count * 0x14)"),
    ("ui.sprite_vstride", 0x1008E64F0, r"add\s+rax, 0x14", "CSprite::SetTexture: vertex stride 0x14 (colour at +0x8 set to white)"),
    ("ui.sprite_colour", 0x1008E679D, r"mov\s+dword ptr \[rax \+ 0x8\], ecx", "CSprite::SetColour: vertex 0 +0x8 = the CRGBA"),
    ("ui.rgba_pack", 0x1008D655A, r"shl\s+r8d, 0x18", "CRGBA::CRGBA(r, g, b, a): a << 24 | b << 16 | g << 8 | r"),
    ("ui.shop_avail", 0x1005765A0, r"mov\s+dword ptr \[r13 \+ 0x1a0\], eax", "CTowerSelectionScreen::UpdateTowerAvailability: card +0x1a0 = CheckTowerAvailability (0 = available)"),
    ("ui.shop_greyed", 0x1005767DE, r"mov\s+dword ptr \[r12 \+ r15\], 0x6572675f", "UpdateTowerAvailability: an unavailable card's icon = <icon>_greyed"),
    ("ui.bloonbtn_lock", 0x1003394DC, r"mov\s+rax, qword ptr \[rdi \+ 0x250\]", "CBloonButton::Lock: shows the +0x250 lock sprite"),
    ("ui.bloonbtn_unlock", 0x100339524, r"mov\s+rax, qword ptr \[rdi \+ 0x250\]", "CBloonButton::Unlock: hides the +0x250 lock sprite"),
    ("ui.towerbtn_disabled", 0x10032F1E1, r"mov\s+byte ptr \[rdi \+ 0x194\], sil", "CTowerButton::SetDisabled: +0x194 = disabled"),
    # ui-tree-2: the placement ghost's validity
    ("ui.place_ghost", 0x100539D39, r"mov\s+qword ptr \[rbx \+ 0x238\], rax", "CTowerPlacementScreen::Init: +0x238 = the ghost CBaseTower* (make_tower)"),
    ("ui.place_ghost_use", 0x10053B9B9, r"mov\s+r13, qword ptr \[rbx \+ 0x238\]", "CTowerPlacementScreen::Input: can_place(.., +0x238 ghost, ..)"),
    ("ui.place_update", 0x10053A122, r"call\s+0x10053dccb", "tower_placement::move_tower: update_tower_can_place(ghost, can_place(..))"),
    ("ui.place_rgba_ok", 0x10053DCEA, r"mov\s+r8d, 0x40", "update_tower_can_place(true): CRGBA(0, 0, 0, 0x40)"),
    ("ui.place_rgba_bad", 0x10053DD09, r"mov\s+esi, 0xff", "update_tower_can_place(false): CRGBA(0xff, 0, 0, 0x40)"),
    ("ui.tower_range_rgba", 0x1002B2240, r"mov\s+dword ptr \[rdi \+ 0x164\], eax", "CBaseTower::SetRangeIndicatorColour: +0x164 = the CRGBA"),
    ("ui.tower_range_rgba_init", 0x1002B1134, r"mov\s+r8d, 0x80", "CBaseTower ctor: +0x164 = CRGBA(0xff, 0xff, 0xff, 0x80) (never moved)"),
    ("ui.place_cash", 0x10053BCD2, r"setae\s+r15b", "tower_placement::can_place: cash >= price"),
    ("ui.place_map", 0x10053BCE4, r"call\s+0x1002273ce", "tower_placement::can_place: and CMap::CanPlaceTower(tower) (mask / track / edge / towers)"),
    # ui-tree-2: the lobby's current module (the stage)
    ("ui.lobby_module", 0x100558659, r"mov\s+qword ptr \[rbx \+ 0x2b0\], r14", "CLobbyScreen::Process: +0x2b0 = the current CLobbyModule*"),
    ("ui.lobby_state", 0x10055866C, r"mov\s+esi, dword ptr \[r14 \+ 0xc\]", "CLobbyScreen::Process: SetLobbyState(module +0xc)"),
    ("ui.lobby_phase", 0x1005585BB, r"cmp\s+dword ptr \[rax \+ 0x8\], 0x2", "CLobbyScreen::Process: module +0x8 == 2 (taking input)"),
    ("ui.lobby_next", 0x100558600, r"cmp\s+dword ptr \[rax \+ 0x10\], -0x1", "CLobbyScreen::Process: module +0x10 next state (-1 none)"),
    # ui-tree-2: Steam overlay (CSteamInterface::OnGameOverlay is empty; the recorder hooks the callback's Run slot)
    ("ui.overlay_run", 0x100936A25, r"mov\s+rdi, qword ptr \[rdi \+ 0x10\]", "CCallback<CSteamInterface, GameOverlayActivated_t>::Run(param): calls the bound member with param"),
    # ui-walk-text: CExplodedTextObject (a CTextObject: typeinfo si -> CTextObject, ui_rtti_explodedtext_base) draws its
    # own +0xf8 string as one CTextObject per glyph. RefreshVertices: holder = new CBasePositionableObject (0xc8) at
    # +0x1a8, SetParent(holder, this); for every code point of +0xf8 that is not whitespace a new CTextObject (0x1a8)
    # with that one glyph (SetText vtbl+0x1f0), SetParent(glyph, holder), pushed to the vector<CTextObject*> +0x1b0.
    # CExplodedPoppingObject::AddExplodedText wraps each glyph of +0x1b0 in a new CPoppingObject (AddItem: the popper's
    # parent = the glyph's parent = the holder, then SetParent(glyph, popper)). So the whole text is the record's own
    # CTextObject text; its subtree (holder + a popper and a glyph per letter) is not walked (kFFolded).
    ("ui.exploded_src", 0x1007FF6C2, r"lea\s+r14, \[rbx \+ 0xf8\]", "CExplodedTextObject::RefreshVertices: the glyphs come from its own CTextObject +0xf8 string"),
    ("ui.exploded_count", 0x1007FF6DD, r"call\s+0x100938523", "RefreshVertices: count_text_details(+0xf8): the glyph count"),
    ("ui.exploded_space", 0x1007FF7EB, r"call\s+0x100822c3f", "RefreshVertices: StringHelper::IsWhitespace: a space makes no glyph"),
    ("ui.exploded_holder_new", 0x1007FF658, r"mov\s+edi, 0xc8", "RefreshVertices: the holder = operator new(0xc8) CBasePositionableObject"),
    ("ui.exploded_holder_store", 0x1007FF66D, r"mov\s+qword ptr \[rbx \+ 0x1a8\], r14", "RefreshVertices: +0x1a8 = the holder"),
    ("ui.exploded_holder_parent", 0x1007FF67A, r"call\s+0x10073e8e2", "RefreshVertices: SetParent(holder, this)"),
    ("ui.exploded_glyph_new", 0x1007FF8D2, r"mov\s+edi, 0x1a8", "RefreshVertices: a glyph = operator new(0x1a8)"),
    ("ui.exploded_glyph_ctor", 0x1007FF8E2, r"call\s+0x100939b50", "RefreshVertices: CTextObject::CTextObject() (one per glyph)"),
    ("ui.exploded_glyph_text", 0x1007FF922, r"call\s+qword ptr \[rax \+ 0x1f0\]", "RefreshVertices: glyph->SetText(the one code point)"),
    ("ui.exploded_glyph_holder", 0x1007FF9F0, r"mov\s+rsi, qword ptr \[rbx \+ 0x1a8\]", "RefreshVertices: the glyph's parent = the holder +0x1a8"),
    ("ui.exploded_glyph_parent", 0x1007FF9FA, r"call\s+0x10073e8e2", "RefreshVertices: SetParent(glyph, holder)"),
    ("ui.exploded_glyph_push", 0x1007FFA12, r"mov\s+qword ptr \[r13\], r14", "RefreshVertices: glyph pushed to the vector<CTextObject*> +0x1b0"),
    ("ui.exploded_pop_glyphs", 0x100580136, r"mov\s+r15, qword ptr \[rbx \+ 0x1b0\]", "CExplodedPoppingObject::AddExplodedText: for each glyph of +0x1b0"),
    ("ui.exploded_pop_add", 0x10058014C, r"call\s+0x100580022", "AddExplodedText: AddItem(glyph)"),
    ("ui.exploded_pop_parent", 0x1005800CB, r"mov\s+rsi, qword ptr \[r15 \+ 0x20\]", "AddItem: the new CPoppingObject's parent = the glyph's parent (the holder)"),
    ("ui.exploded_pop_wrap", 0x1005800EC, r"call\s+0x10073e8e2", "AddItem: SetParent(glyph, the CPoppingObject)"),
    ("ui.rippling_is_exploded", 0x10046742A, r"lea\s+rax, \[rip \+ 0x7ec1c7\]", "CRipplingTextObject ctor: the CExplodedTextObject vtable first (a derived exploded text)"),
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
    # ---- btv-headless (feature `harvest`, docs/live/BTV_HEADLESS_2026-10-29.md) ----
    # the app's Replays::CReplayManager: CBloonsTD5Game::LoadContent (this = r12 -> [rbp-0x30]) constructs the only one
    # and passes it to the app's CGameSystemPointers, which it stores at CBloonsTD5Game+0x298
    ("harvest.app_this", 0x10001D1E8, r"mov\s+r12, rdi", "CBloonsTD5Game::LoadContent: r12 = this (the app, NSGLView m_pAppClass) ..."),
    ("harvest.app_this_keep", 0x10001D592, r"mov\s+qword ptr \[rbp - 0x30\], r12", "... kept at [rbp-0x30]"),
    ("harvest.mgr_new", 0x10001D978, r"mov\s+edi, 0x120", "LoadContent: operator new(0x120) ..."),
    ("harvest.mgr_keep", 0x10001D982, r"mov\s+r14, rax", "... r14 ="),
    ("harvest.mgr_ctor", 0x10001D990, r"call\s+0x100312010", "... Replays::CReplayManager::CReplayManager(CBaseFileIO*) (its only construction)"),
    ("harvest.mgr_arg", 0x10001D9C5, r"mov\s+qword ptr \[rsp \+ 0xb0\], r14", "LoadContent: the manager = stack argument +0xb0 of the gsp ctor ([rbp+0xc0] there)"),
    ("harvest.gsp_this", 0x10001DAD9, r"mov\s+rdi, qword ptr \[rbp - 0x2f0\]", "LoadContent: rdi = the new CGameSystemPointers ..."),
    ("harvest.gsp_ctor", 0x10001DAFC, r"call\s+0x1000c3faa", "... CGameSystemPointers::CGameSystemPointers(..., CReplayManager*, CTournamentSearch*)"),
    ("harvest.gsp_ctor_jmp", 0x1000C3FAF, r"jmp\s+0x1000c3b7e", "the C1 gsp ctor tail-jumps to the C2 ctor 0x1000c3b7e"),
    ("harvest.app_reload", 0x10001DB01, r"mov\s+r14, qword ptr \[rbp - 0x30\]", "LoadContent: r14 = this ..."),
    ("harvest.gsp_reload", 0x10001DB05, r"mov\s+rax, qword ptr \[rbp - 0x2f0\]", "... rax = the gsp ..."),
    ("harvest.app_gsp_store", 0x10001DB0C, r"mov\s+qword ptr \[r14 \+ 0x298\], rax", "... CBloonsTD5Game+0x298 = the app's CGameSystemPointers* (APP_GSP)"),
    ("harvest.gsp_mgr_arg", 0x1000C3DBA, r"mov\s+rcx, qword ptr \[rbp \+ 0xc0\]", "gsp ctor: rcx = the Replays::CReplayManager* argument ..."),
    ("harvest.gsp_mgr_store", 0x1000C3DC1, r"mov\s+qword ptr \[rbx \+ 0x278\], rcx", "... gsp+0x278 (GSP_REPLAY_MANAGER)"),
    ("harvest.gsp_profile_arg", 0x1000C3B93, r"mov\s+qword ptr \[rbp - 0x30\], rdx", "gsp ctor: the CPlayerProfileV1* argument (rdx) ..."),
    ("harvest.gsp_profile_load", 0x1000C3D15, r"mov\s+rcx, qword ptr \[rbp - 0x30\]", "... reloaded ..."),
    ("harvest.gsp_profile_store", 0x1000C3D19, r"mov\s+qword ptr \[rbx \+ 0x1c8\], rcx", "... gsp+0x1c8 (GSP_PLAYER_PROFILE)"),
    # the game's frame runs on the main thread: prepareOpenGL adds a main-run-loop CFRunLoopTimer (timerFired ->
    # setNeedsDisplay:), drawRect: -> drawView -> the app's DrawView; the harvest drain is a timer on the same run loop
    ("harvest.frame_timer", 0x1008B87D6, r"0x1008b874e", "-[NSGLView prepareOpenGL]: CFRunLoopTimerCreate(.., timerFired) on the current (main) run loop"),
    ("harvest.frame_timer_sel", 0x1008B8755, r"mov\s+rsi, qword ptr \[rip \+ 0x3a94a4\]", "timerFired: selector ref 0x100c61c00 (setNeedsDisplay:, STRING_TABLES)"),
    ("harvest.drawrect_sel", 0x1008B8B2A, r"mov\s+rsi, qword ptr \[rip \+ 0x3a9027\]", "drawRect: (animating) selector ref 0x100c61b58 (drawView)"),
    # what the replay select screen does (the UI call sequence the harvest reproduces)
    ("harvest.ui_search_gsp", 0x1003857A6, r"mov\s+rax, qword ptr \[r15 \+ 0x1c8\]", "CReplaySelectScreen::SearchReplays: the screen's gsp ..."),
    ("harvest.ui_search_mgr", 0x1003857AD, r"mov\s+rdi, qword ptr \[rax \+ 0x278\]", "... +0x278 = this of CReplayManager::SearchReplays"),
    ("harvest.ui_search_cb", 0x1003857C2, r"0x100387a2c", "... callback = bind(&ReplaySearchResults, screen)"),
    ("harvest.ui_search_limit", 0x1003857E6, r"0x100c624c4", "... limit = Replays::Settings::uReplayLimit ..."),
    ("harvest.ui_search_offset", 0x1003857F5, r"xor\s+r8d, r8d", "... offset 0 ..."),
    ("harvest.ui_search_hint", 0x1003857F8, r"mov\s+r9, rbx", "... hint = its string argument ..."),
    ("harvest.ui_search_call", 0x1003857FB, r"call\s+0x100312082", "... CReplayManager::SearchReplays(filter, cb, limit, offset, hint)"),
    ("harvest.ui_hint_cat", 0x1003848D6, r"mov\s+ecx, dword ptr \[rbx \+ 0x48c\]", "ChangeSubState: the category (+0x48c) ..."),
    ("harvest.ui_hint_conv", 0x1003848F6, r"lea\s+rsi, \[rbx \+ 0x208\]", "... the screen's CFlagStringConvertor (+0x208) ..."),
    ("harvest.ui_hint_catno", 0x100384901, r"mov\s+edx, 0x1", "... category 1 ..."),
    ("harvest.ui_hint_call", 0x100384906, r"call\s+0x100094b0c", "... FlagToString(1, category) = the hint (\"category_live\" ...)"),
    ("harvest.ui_hint_filter", 0x10038490B, r"lea\s+rsi, \[rbx \+ 0x498\]", "... SearchReplays(screen+0x498 = its CSearchFilter, hint)"),
    ("harvest.ui_cat_table_id", 0x10037F4FC, r"mov\s+esi, 0x1", "ctor: LoadCategory(1, {NULL, category_live, category_trending, category_popular, category_followed, ...}, 8, direct)"),
    ("harvest.ui_cat_table", 0x10037F50C, r"call\s+0x100037104", "... CFlagStringConvertor::LoadCategory"),
    ("harvest.ui_cat_live", 0x10037F464, r"0x100b5edba", "... \"category_live\" (index 1)"),
    ("harvest.ui_cat_trending", 0x10037F47A, r"0x100b5edc8", "... \"category_trending\""),
    ("harvest.ui_cat_popular", 0x10037F490, r"0x100b5edda", "... \"category_popular\""),
    ("harvest.ui_cat_followed", 0x10037F4A6, r"0x100b5edeb", "... \"category_followed\""),
    ("harvest.ui_search_src", 0x100383671, r"lea\s+rsi, \[rbx \+ 0x570\]", "SelectCategory (not UserSearch): the search text +0x570 ..."),
    ("harvest.ui_search_dst", 0x100383678, r"lea\s+rdi, \[rbx \+ 0x4f8\]", "... into the filter's +0x60 (0x498 + 0x60)"),
    ("harvest.ui_open_gsp", 0x100388414, r"mov\s+rax, qword ptr \[rbx \+ 0x1c8\]", "OpenReplay: the screen's gsp ..."),
    ("harvest.ui_open_mgr", 0x10038841B, r"mov\s+r15, qword ptr \[rax \+ 0x278\]", "... +0x278 = this of RequestReplayData ..."),
    ("harvest.ui_open_id", 0x100388422, r"mov\s+r12, qword ptr \[r14\]", "... the CReplay (its +0 matchID is the first argument) ..."),
    ("harvest.ui_open_arg", 0x1003884B9, r"mov\s+rsi, r12", "... rsi = &CReplay::matchID"),
    ("harvest.ui_cancel", 0x10038398A, r"call\s+0x1002a51f0", "CReplaySelectScreen::Uninit: CancelRequests (the manager's pending ids: answers to them are dropped)"),
    ("harvest.cancel_clear", 0x1002A51FB, r"mov\s+qword ptr \[rdi \+ 0xf0\], rax", "CancelRequests: request-id vector end = begin"),
    # UpdateFilter(category, filter): the screen's CSearchFilter (r14 = screen, filter at +0x498)
    ("harvest.uf_compat", 0x100387286, r"0x100d72010", "UpdateFilter: versions = Settings::compatibleMatchmakingVersions ..."),
    ("harvest.uf_compat_fallback", 0x1003872C5, r"call\s+0x10082dc66", "... empty: {LegacyNet::GetMatchmakingVersionString()}"),
    ("harvest.uf_versions", 0x1003873DB, r"lea\s+rdi, \[r14 \+ 0x498\]", "... assigned to filter+0x0"),
    ("harvest.uf_state", 0x100387402, r"lea\s+rdi, \[r14 \+ 0x4c8\]", "UpdateFilter: filter+0x30 state ="),
    ("harvest.uf_state_finished", 0x100387409, r"0x100b5a7a8", "... \"finished\""),
    ("harvest.uf_mode", 0x100387419, r"lea\s+rdi, \[r14 \+ 0x4e0\]", "UpdateFilter: filter+0x48 mode ="),
    ("harvest.uf_mode_empty", 0x100387420, r"0x100b988c0", "... \"\""),
    ("harvest.uf_age_src", 0x100387433, r"0x100c624e0", "UpdateFilter: Settings::uMaxAgeDefaultMS ..."),
    ("harvest.uf_age", 0x10038743D, r"mov\s+qword ptr \[r14 \+ 0x528\], rax", "... filter+0x90"),
    ("harvest.uf_live_src", 0x100387444, r"0x100c624e8", "UpdateFilter: Settings::uMinLiveDurationMS ..."),
    ("harvest.uf_live", 0x10038744E, r"mov\s+qword ptr \[r14 \+ 0x530\], rax", "... filter+0x98"),
    ("harvest.uf_replay_src", 0x100387455, r"0x100c624f0", "UpdateFilter: Settings::uMinReplayDurationMS ..."),
    ("harvest.uf_replay", 0x10038745F, r"mov\s+qword ptr \[r14 \+ 0x538\], rax", "... filter+0xa0"),
    ("harvest.uf_sort", 0x100387466, r"lea\s+rdi, \[r14 \+ 0x550\]", "UpdateFilter: filter+0xb8 sort ="),
    ("harvest.uf_sort_created", 0x10038746D, r"0x100b5f1ed", "... \"createdAt\""),
    ("harvest.uf_desc", 0x10038747D, r"mov\s+byte ptr \[r14 \+ 0x568\], 0x1", "UpdateFilter: filter+0xd0 = 1 (desc)"),
    ("harvest.uf_prestige", 0x10038749B, r"mov\s+qword ptr \[r14 \+ 0x540\], -0x1", "UpdateFilter: filter+0xa8 = -1 (no prestige bound)"),
    ("harvest.uf_exists", 0x1003874A6, r"lea\s+r15, \[r14 \+ 0x4b0\]", "UpdateFilter: filter+0x18 (cleared, then) ..."),
    ("harvest.uf_exists_host", 0x1003874BC, r"0x100b74239", "... \"metadata.players.host.name\" ..."),
    ("harvest.uf_exists_guest", 0x1003875F0, r"0x100b74254", "... \"metadata.players.guest.name\""),
    ("harvest.uf_players", 0x100387485, r"lea\s+rbx, \[r14 \+ 0x510\]", "UpdateFilter: filter+0x78 players (cleared)"),
    ("harvest.uf_open_id", 0x10038771D, r"mov\s+byte ptr \[r14 \+ 0x548\], 0x1", "UpdateFilter: filter+0xb0 = 1"),
    ("harvest.uf_cat_dec", 0x10038772C, r"dec\s+eax", "UpdateFilter: switch (category - 1) through the jump table 0x100387a10 (CONSTANTS) ..."),
    ("harvest.uf_cat_table", 0x10038773A, r"0x100387a10", "... table base"),
    ("harvest.uf_live_state", 0x10038774A, r"0x100b74270", "case Live: state = \"running\" ..."),
    ("harvest.uf_live_age", 0x10038775A, r"0x100c624c8", "... max age = uMaxAgeLiveMS"),
    ("harvest.uf_trending_sort", 0x1003877CB, r"0x100b7156d", "case Trending: sort = \"metadata.likes\", state = \"\" ..."),
    ("harvest.uf_trending_age", 0x1003877EB, r"0x100c624d0", "... uMaxAgeTrendingMS"),
    ("harvest.uf_popular_sort", 0x100387766, r"0x100b7156d", "case Popular: sort = \"metadata.likes\", state = \"\" ..."),
    ("harvest.uf_popular_age", 0x100387786, r"0x100c624d8", "... uMaxAgePopularMS"),
    ("harvest.uf_followed_profile", 0x100387818, r"mov\s+r13, qword ptr \[rax \+ 0x1c8\]", "case Followed: gsp+0x1c8 (CPlayerProfileV1) ..."),
    ("harvest.uf_followed_list", 0x10038781F, r"mov\s+r15, qword ptr \[r13 \+ 0x1018\]", "... +0x1018 vector<std::string> -> players"),
    ("harvest.uf_filter_prestige", 0x1003878FF, r"cmp\s+eax, 0x2", "UpdateFilter: filter == Prestige ..."),
    ("harvest.uf_prestige_src", 0x10038794B, r"0x100c624f8", "... filter+0xa8 = iMinPrestige"),
    ("harvest.uf_filter_long", 0x100387904, r"cmp\s+eax, 0x4", "filter == Long ..."),
    ("harvest.uf_long_live", 0x10038792A, r"0x100c62500", "... +0x98 = uMinLongLiveDurationMS ..."),
    ("harvest.uf_long_replay", 0x10038793B, r"0x100c62508", "... +0xa0 = uMinLongReplayDurationMS"),
    ("harvest.uf_filter_assault", 0x100387909, r"cmp\s+eax, 0x3", "filter == Assault ..."),
    ("harvest.uf_assault", 0x10038790E, r"0x100b496dc", "... mode = \"Assault\""),
    # CReplayManager::SearchReplays (r13 = the filter, rbx = hint): what it reads, and the message it sends
    ("harvest.filter_versions", 0x1003126C0, r"mov\s+rbx, qword ptr \[r13\]", "SearchReplays: filter+0x0 vector (versions) ..."),
    ("harvest.filter_versions_q", 0x1003127EC, r"0x100b7091c", "... \"metadata.matchmaking_version: (\""),
    ("harvest.filter_exists", 0x10031297B, r"mov\s+rbx, qword ptr \[r13 \+ 0x18\]", "filter+0x18 vector ..."),
    ("harvest.filter_exists_q", 0x100312AA0, r"0x100b6cc62", "... \"_exists_: (\""),
    ("harvest.filter_state", 0x100312D9D, r"lea\s+rdx, \[r13 \+ 0x30\]", "filter+0x30 string ..."),
    ("harvest.filter_state_q", 0x100312DA1, r"0x100b7098b", "... \"state:\""),
    ("harvest.filter_mode", 0x100312EF1, r"lea\s+rdx, \[r13 \+ 0x48\]", "filter+0x48 string ..."),
    ("harvest.filter_mode_q", 0x100312EF5, r"0x100b70992", "... \"metadata.match_game_mode_string:\""),
    ("harvest.filter_search", 0x1003132F6, r"lea\s+r12, \[r13 \+ 0x60\]", "filter+0x60 string ..."),
    ("harvest.filter_search_q", 0x10031331E, r"0x100b709be", "... \"metadata.players.host.name: \\\"\" (guest name, matchID too)"),
    ("harvest.filter_players", 0x10031302B, r"mov\s+rbx, qword ptr \[r13 \+ 0x78\]", "filter+0x78 vector ..."),
    ("harvest.filter_players_q", 0x100313156, r"0x100b709b3", "... \"players: (\""),
    ("harvest.filter_age", 0x1003121C8, r"mov\s+r12, qword ptr \[r13 \+ 0x90\]", "filter+0x90 max age (0: uMaxAgeDefaultMS) ..."),
    ("harvest.filter_age_q", 0x1003123E7, r"0x100b6cbf3", "... \"createdAt:>%llu\""),
    ("harvest.filter_live", 0x100313784, r"cmp\s+qword ptr \[r13 \+ 0x98\], 0x0", "filter+0x98 (running: duration bound)"),
    ("harvest.filter_replay", 0x1003138BD, r"cmp\s+qword ptr \[r13 \+ 0xa0\], 0x0", "filter+0xa0 (finished: duration bound)"),
    ("harvest.filter_prestige", 0x100312C2F, r"cmp\s+qword ptr \[r13 \+ 0xa8\], 0x0", "filter+0xa8 (< 0: no prestige clause)"),
    ("harvest.filter_open_id", 0x10031360F, r"cmp\s+byte ptr \[r13 \+ 0xb0\], 0x0", "filter+0xb0 bool (open_id clause)"),
    ("harvest.filter_sort", 0x10031227A, r"movzx\s+eax, byte ptr \[r13 \+ 0xb8\]", "filter+0xb8 string (sort field) ..."),
    ("harvest.filter_desc", 0x1003122C7, r"cmp\s+byte ptr \[r13 \+ 0xd0\], 0x0", "... filter+0xd0 bool: desc / asc"),
    ("harvest.msg_hint", 0x100312232, r"mov\s+rsi, rbx", "SearchReplays: message+0 (\"hint\") = the hint argument ..."),
    ("harvest.msg_limit", 0x100312266, r"mov\s+qword ptr \[rbp - 0x2a8\], rax", "... message+0x48 (\"limit\") = the limit argument ..."),
    ("harvest.msg_offset", 0x100312273, r"mov\s+qword ptr \[rbp - 0x2a0\], rax", "... message+0x50 (\"offset\") = the offset argument"),
    ("harvest.msg_ser_limit", 0x100861D3A, r"mov\s+rax, qword ptr \[r14 \+ 0x48\]", "NKJSON::Serialise(NKMessageUtilitySearch): +0x48 = \"limit\" ..."),
    ("harvest.msg_ser_offset", 0x100861DA4, r"mov\s+rax, qword ptr \[r14 \+ 0x50\]", "... +0x50 = \"offset\""),
    ("harvest.msg_send", 0x1003140D4, r"call\s+0x1008a88da", "SearchReplays: NKModuleUtility::Search(message, bind(SearchReplaysResponse, id, cb))"),
    ("harvest.mgr_req_id", 0x1003120BD, r"mov\s+r8d, dword ptr \[rdi \+ 0x100\]", "SearchReplays: request id = ++manager+0x100, pushed onto +0xe8"),
    ("harvest.resp_pending", 0x1003148ED, r"mov\s+rax, qword ptr \[rdi \+ 0xe8\]", "SearchReplaysResponse: an id not pending (cancelled) is dropped"),
    ("harvest.resp_dispatch", 0x100314B34, r"call\s+qword ptr \[rax \+ 0x30\]", "SearchReplaysResponse: callback(vector<shared_ptr<CReplay>>) via std::function vtable +0x30"),
    ("harvest.resp_error", 0x100314C9D, r"call\s+qword ptr \[rax \+ 0x30\]", "SearchReplaysResponse (NKError): callback(empty vector)"),
    ("harvest.data_req_id", 0x10031583F, r"mov\s+r8d, dword ptr \[rdi \+ 0x100\]", "RequestReplayData: request id = ++manager+0x100"),
    ("harvest.data_pending", 0x100315F06, r"mov\s+rdi, qword ptr \[rdi \+ 0xe8\]", "RequestReplayDataResponse: pending-id check"),
    # CReplay / SMatchMetadata fields the entry lines print
    ("harvest.replay_state_key", 0x100317E60, r"0x100b60d21", "ParseReplayJSON: key \"state\" ..."),
    ("harvest.replay_state", 0x100317E73, r"add\s+r14, 0x18", "... into CReplay+0x18"),
    ("harvest.replay_updated", 0x100317FAF, r"add\s+r14, 0x268", "ParseReplayJSON: \"updatedAt\" into CReplay+0x268 (u64)"),
    ("harvest.replay_viewers_key", 0x100317FE8, r"0x100b70f28", "ParseReplayJSON: key \"viewers\" ..."),
    ("harvest.replay_viewers", 0x100317FFB, r"add\s+r14, 0x270", "... into CReplay+0x270 ..."),
    ("harvest.replay_viewers_read", 0x100318013, r"call\s+0x10080678e", "... by Read<unsigned int>"),
    ("harvest.meta_mode_ptr", 0x10017902E, r"lea\s+rax, \[rdi \+ 0x18\]", "SMatchMetadata(json): this+0x18 ..."),
    ("harvest.meta_mode_slot", 0x100179032, r"mov\s+qword ptr \[rbp - 0x40\], rax", "... kept at [rbp-0x40] ..."),
    ("harvest.meta_mode_reload", 0x10017918F, r"mov\s+r14, qword ptr \[rbp - 0x40\]", "... r14 ..."),
    ("harvest.meta_mode_key", 0x10017921D, r"0x100b6024b", "... key \"match_game_mode_string\" ..."),
    ("harvest.meta_mode_dst", 0x10017923B, r"mov\s+rsi, r14", "... read into this+0x18"),
    ("harvest.meta_views_key", 0x10017938D, r"0x100b602af", "SMatchMetadata: key \"views\" ..."),
    ("harvest.meta_views", 0x1001793A0, r"lea\s+rsi, \[r13 \+ 0x110\]", "... this+0x110 (u64)"),
    ("harvest.meta_likes_key", 0x1001793CC, r"0x100b5a6e0", "SMatchMetadata: key \"likes\" ..."),
    ("harvest.meta_likes", 0x1001793DF, r"lea\s+rsi, \[r13 \+ 0x118\]", "... this+0x118 (u64)"),
    ("harvest.meta_duration_key", 0x100179789, r"0x100b60344", "SMatchMetadata: key \"duration\" (ms) ..."),
    ("harvest.meta_duration", 0x10017979C, r"lea\s+rsi, \[r13 \+ 0x158\]", "... this+0x158 ..."),
    ("harvest.meta_duration_read", 0x1001797AE, r"call\s+0x100029ac4", "... by ReadIfExists<unsigned long long>"),
    # ---- btv-hide (BTDB_HIDE, docs/live/BTV_HEADLESS_2026-10-29.md "Hidden window") ----
    # where the Battles TV answers are delivered: the one IHttpRequestManager (a CCurlHttpRequestManager at CApp+0xa0,
    # also the NK layer's s_HttpRequestMgr) runs curl on its own thread but calls the request callbacks only from
    # Process(), whose one call site is CApp::DrawView, i.e. inside the frame (drawRect: -> drawView)
    ("hide.http_create", 0x1007489AF, r"call\s+0x10088a2b3", "CApp::LoadContent: CreateHttpRequestManager() ..."),
    ("hide.http_store", 0x1007489B7, r"mov\s+qword ptr \[rbx \+ 0xa0\], rax", "... at CApp+0xa0 (APP_HTTP)"),
    ("hide.http_nk_arg", 0x10001F048, r"mov\s+rdi, qword ptr \[rbx \+ 0xa0\]", "CBloonsTD5Game::LoadContent: CApp+0xa0 ..."),
    ("hide.http_nk_set", 0x10001F04F, r"call\s+0x10084a108", "... nk_set_http_interface(it)"),
    ("hide.http_nk_store", 0x10084A10C, r"0x100d73288", "nk_set_http_interface: STUFF_TO_REFACTOR::s_HttpRequestMgr = it"),
    ("hide.http_send", 0x10084C189, r"0x100d73288", "NKEndpoints::sendMessage sends through s_HttpRequestMgr"),
    ("hide.list_send", 0x100716677, r"call\s+0x10084c010", "NKRequestFactory::GenerateRequest (NKModule::Request: the list) -> sendMessage"),
    ("hide.file_send", 0x1008459A3, r"call\s+0x10084c010", "BA_FileWebRequest::Start (NKFileClient::Download: the fetch) -> sendMessage"),
    ("hide.curl_thread", 0x10088BECA, r"call\s+0x10088c435", "CCurlHttpRequestManager::ConsumerThread: curl_multi_perform on its own thread (no callback)"),
    ("hide.process_complete", 0x10088B541, r"call\s+qword ptr \[rax \+ 0x10\]", "CCurlHttpRequestManager::Process: a finished request (state 4) -> IHttpCallback::HttpComplete"),
    ("hide.process_failed", 0x10088B587, r"call\s+qword ptr \[rax \+ 0x18\]", "... a failed one (state 5) -> HttpFailed"),
    ("hide.list_functor", 0x100827297, r"0x100c52d68", "NKModule::Request: the request's IHttpCallback is an HttpCallbackFunctor ..."),
    ("hide.list_functor_fn", 0x100827BF5, r"jmp\s+0x1008256fe", "... whose function is NKModule::ProcessResponse"),
    ("hide.list_search_cb", 0x1008A8908, r"0x1008a8ad8", "NKModuleUtility::Search: the response -> NKModuleUtility::SearchResponse ..."),
    ("hide.list_manager_cb", 0x100314089, r"0x1003148d0", "... -> CReplayManager::SearchReplaysResponse (bound in SearchReplays) -> the callback"),
    ("hide.file_complete", 0x100846062, r"call\s+0x100832e7a", "BA_FileWebRequest::HttpComplete -> NKFileClientImpl::ProcessBHTree (the download continues inside Process)"),
    ("hide.frame_capp", 0x100021B99, r"call\s+0x1007482f0", "CBloonsTD5Game::DrawView -> CApp::DrawView"),
    ("hide.frame_count", 0x1007482F9, r"inc\s+dword ptr \[rdi \+ 0xfc\]", "CApp::DrawView: ++CApp+0xfc every frame (APP_FRAMES)"),
    ("hide.frame_http_load", 0x100748304, r"mov\s+rdi, qword ptr \[rbx \+ 0xa0\]", "CApp::DrawView: the HTTP manager ..."),
    ("hide.frame_http_process", 0x10074830E, r"call\s+qword ptr \[rax \+ 0x20\]", "... ->Process() (vtbl+0x20), once per frame"),
    ("hide.drawview_app", 0x1008B8ABC, r"call\s+qword ptr \[rax \+ 0x30\]", "-[NSGLView drawView]: CApp::StartFrame, the app's DrawView (vtbl+0x30), CApp::EndFrame"),
    ("hide.startframe_barrier", 0x10074834E, r"call\s+0x1007fe980", "CApp::StartFrame: boost::barrier::wait() (a whole frame is not ours to run)"),
    ("hide.drawrect_animating", 0x1008B8B11, r"cmp\s+byte ptr \[rdi \+ rax\], 0x0", "-[NSGLView drawRect:]: drawView only while NSGLView.animating"),
    # trace-detector (docs/live/DETECTOR_STATIC_2026-11-01.md): the mouse -> CInput path and the manual aim (B3)
    ("input.mousedown_slot", 0x1008B9088, r"call\s+qword ptr \[rax \+ 0x10\]", "-[NSGLView mouseDown:] -> CInput vtbl+0x10 SetFirstTouch(0, x, y, 0xff, pointer type 1, 1.0)"),
    ("input.mousedown_pointer", 0x1008B9083, r"mov\s+ecx, 0x1", "mouseDown: ePointerType 1 = mouse"),
    ("input.mousedragged_slot", 0x1008B930E, r"mov\s+rax, qword ptr \[rax \+ 0x18\]", "-[NSGLView mouseDragged:] -> CInput vtbl+0x18 SetContinuedTouch (tail jump)"),
    ("input.mousemoved_slot", 0x1008B93BA, r"call\s+qword ptr \[rax \+ 0x18\]", "-[NSGLView mouseMoved:] -> the same CInput vtbl+0x18 SetContinuedTouch: a hover move is a continued touch"),
    ("input.rightmousedown_empty", 0x1008B914D, r"pop\s+rbp", "-[NSGLView rightMouseDown:] does nothing (push rbp; mov rbp, rsp; pop rbp; ret)"),
    ("input.first_state", 0x100850D03, r"or\s+eax, 0x3", "CInput::SetFirstTouch: state = pressed 1 | held 2 (the hover bit 4 cleared by the and -8 before)"),
    ("input.first_pos", 0x100850D15, r"movupd\s+xmmword ptr \[rbx \+ r15 \+ 0x10\], xmm0", "SetFirstTouch: the point is written to position types 0 and 1 (+0x10, +0x18)"),
    ("input.cont_hover_flag", 0x100850E5D, r"or\s+ecx, 0x4", "CInput::SetContinuedTouch: pointer type 1 and not held (state bit 2 clear) -> state |= 4 (hover)"),
    ("input.cont_hover_type", 0x100850E62, r"mov\s+r12d, 0x2", "SetContinuedTouch: the hover point goes to position type 2 (+0x20); a held touch writes type 1 (+0x18)"),
    ("input.cont_pos", 0x100850E84, r"movss\s+dword ptr \[r13 \+ 8\*r12 \+ 0x10\], xmm0", "SetContinuedTouch: position type r12 at +0x10 + 8 r12"),
    ("input.eof_release_hover", 0x100851484, r"mov\s+dword ptr \[rcx\], 0x4", "CInput::EndOfFrame: a released mouse touch (pointer type 1) stays in hover state 4"),
    ("tm.input_point", 0x10016E258, r"call\s+0x100850a92", "CTowerManager::Input: point = GetPosition(0, type 1)"),
    ("tm.input_hover_state", 0x10016E286, r"call\s+0x100850a7e", "CTowerManager::Input: IsTouch(0, state 4 = hover)?"),
    ("tm.input_hover_point", 0x10016E29A, r"call\s+0x100850a92", "... then point = GetPosition(0, type 2), the hover point (it overwrites the manual-target point)"),
    ("tm.input_manual_mode", 0x10016E306, r"cmp\s+dword ptr \[rsi \+ 0x244\], 0x80", "CTowerManager::Input: every tower in target mode 0x80 (ManualPassive) ..."),
    ("tm.input_manual_set", 0x10016E33E, r"call\s+0x1002b2430", "... gets SetManualTargetPosition(point, false) unless the point is on the tower itself; no selection check"),
    ("am.input_hover_point", 0x100101F0C, r"call\s+0x100850a92", "CAircraftManager::Input: the same rule: IsTouch(0, 4) -> GetPosition(0, 2) for FollowPlayer aircraft"),
    ("mts.input_set", 0x1004E4D43, r"call\s+0x1002b2430", "CManualTargetScreen::Input (ManualActive 0x40, the Mortar): the reticle point is set when the touch is neither held nor hovering, then the screen unloads"),
    ("tower.manual_net_send", 0x1002B448A, r"call\s+0x10005d43f", "CBaseTower::NetworkTick: the manual point is sent as a network event when +0x108 is dirty"),
    # trace-detector: the client's own hack detector (B1)
    ("hack.cryptvar_cmp", 0x1000105FD, r"cmp\s+ebx, eax", "CCryptVar<int>::Get: the two XOR-keyed copies (+0x0 key +0x4, +0x8 key +0xc) must agree ..."),
    ("hack.cryptvar_call", 0x100010617, r"call\s+0x10074e5c5", "... else CryptVar_HackDetected(name)"),
    ("hack.cryptvar_limit", 0x10074E5D2, r"cmp\s+dword ptr \[rip \+ 0x5f7817\], 0x2", "CryptVar_HackDetected: at most 3 events per process (nMemoryHackTriggers)"),
    ("hack.cryptvar_bit", 0x10074E5FF, r"mov\s+dword ptr \[rbp - 0x1c\], 0x8", "CryptVar_HackDetected: CEvent_HackDetected bit 8"),
    ("hack.event_or", 0x10002C471, r"or\s+r12d, r15d", "CBloonsTD5Game::HandleEvent(CEvent_HackDetected): *_hackPointer |= the event's bits"),
    ("hack.first_time", 0x10002C887, r"lea\s+rdx, \[rip \+ 0xbbe4d2\]", "... a bit not seen before raises CEvent_FirstTimeHackerDetected (vtable 0x100bead50)"),
    ("hack.surrender_online", 0x1004DB0FA, r"cmp\s+byte ptr \[rdi \+ 0x6c4\], 0x0", "CGameScreen::HandleEvent(CEvent_FirstTimeHackerDetected): in an online match (+0x6c4) ..."),
    ("hack.surrender_event", 0x1004DB139, r"lea\s+rax, \[rip \+ 0x755100\]", "... -> CLostGameEvent: the automatic surrender"),
    ("hack.treat_cached", 0x10002CE4C, r"cmp\s+byte ptr \[rip \+ 0xc3f389\], 0x1", "CBloonsTD5Game::GetTreatPlayerAsHacker: cached per frame (gs_bRefreshHacker, cleared in DrawView)"),
    ("hack.treat_bank", 0x10002CEC5, r"call\s+0x100523996", "GetTreatPlayerAsHacker_Internal: CBankData::GetValueGetExists('NK_ACCDATA', '0x0A'): the server's value (< 0 amnesty, > 0 hacker)"),
    ("hack.treat_local", 0x10002CF08, r"cmp\s+dword ptr \[rax\], 0x0", "... without a server value: *_hackPointer != 0"),
    ("hack.spotcheck_cap", 0x100035564, r"cmp\s+rax, 0x5571c795", "CBloonsTD5Game::DataSpotCheck: profile CCryptVar<u64> values above fixed caps -> 'InvalidData1' / 'InvalidData2', bit 0x100"),
    ("hack.spotcheck_endgame", 0x1001DE2B9, r"call\s+0x1000354ba", "CEndGameScreen::Init -> DataSpotCheck(int&) (CWinScreen::Init too): end of match only"),
    ("hack.upgrade_cash", 0x10066A01E, r"ucomisd\s+xmm0, xmm1", "CTowerUpgradeScreen_Phone::ButtonPressed: cash unchanged after RemoveMoney -> hack bit 0x100"),
    ("hack.upgrade_cap", 0x10066AA15, r"cmp\s+r14d, 0x493e1", "CTowerUpgradeScreen_Phone::ButtonPressed: a value of 300001 or more -> hack ('tu_p')"),
    ("hack.money_task_cap", 0x1005976C6, r"ucomiss\s+xmm0, dword ptr \[rip \+ 0x58d023\]", "CMoneyChangeTask::FireAt: an amount above 300000 -> hack ('ic')"),
    ("hack.addhealth_cap", 0x100247FB9, r"cmp\s+esi, 0x3e9", "CGameProfile::AddHealth: 1001 or more lives at once -> hack ('AddHealth')"),
    ("hack.bank_event", 0x10002AC75, r"call\s+0x10024fb2c", "CBloonsTD5Game::HandleEvent(CBankDataAvailable): the server's bank data can raise CEvent_HackDetected itself"),
    ("hack.matchmaking_flag", 0x1002927D8, r"lea\s+rax, \[rip \+ 0xadf521\]", "CLiNKMatchmakingScreen::LookForQuickMatch: *_hackPointer goes into the CMatchmakingBlueprint (the hacker pool is client-reported)"),
    ("hack.save", 0x10026A983, r"lea\s+rax, \[rip \+ 0xb07376\]", "CPlayerProfileV1::Save: 'DetectedHacks' = *_hackPointer in the profile JSON"),
    ("hack.version_bit", 0x10002CF97, r"test\s+r12b, 0x20", "CBloonsTD5Game::UpdateVersionString: bit 0x20 of the flags changes the shown version string"),
    ("hack.amnesty_clear", 0x1005BD455, r"call\s+0x1000eca68", "CMainMenuScreen::ProcessHackerAmnesty -> ClearDetectedHacks(mask) from the server's amnesty event"),
    # trace-detector: the data file hash (B2) and the analytics that carry it (B4)
    ("hash.open_file", 0x10001CAFF, r"call\s+0x100843756", "CBloonsTD5Game::CalculateDataHash: OpenFile('Assets/data.jet') ..."),
    ("hash.md5_update", 0x10001CB53, r"call\s+0x1007fab7a", "... MD5Update over the whole file in 1 KiB reads ..."),
    ("hash.salt", 0x10001CBD7, r"movabs\s+rsi, 0x11797c280815fb56", "... then the hex digest + 0xbaadf00d + 0x11797c280815fb56 is hashed again (GetDataHash)"),
    ("hash.partial_set", 0x10001D5A8, r"call\s+0x1000ec9f4", "CBloonsTD5Game::LoadContent: SetDataHashPartial(HexStringToValue(part of the hash)) -> _g_DataHashPartial"),
    ("hash.partial_matchmaking", 0x10007EC08, r"call\s+0x1000eca26", "MatchmakingBuckets::CExpansionSchedule::GetBucketsAtTime reads GetDataHashPartial"),
    ("hash.partial_leaderboard", 0x1006D3D2D, r"call\s+0x1000eca26", "NLeaderboard::SubmitScore reads GetDataHashPartial (sent with the score)"),
    ("hash.analytics_key", 0x10001D5E6, r"call\s+0x10080a3e8", "LoadContent: DGAnalytics::SetKey('Build', the data hash partial) on every analytics event"),
    ("anal.detected_hack", 0x10002C4CA, r"call\s+0x100912c38", "HandleEvent(CEvent_HackDetected): DGAnalyticsData('DetectedHack') with 'Hacks' = the bitmask and 'varname'"),
    ("anal.start_session_flags", 0x1005C35D2, r"lea\s+rax, \[rip \+ 0x7ae727\]", "CMainMenuScreen::SendStartSessionEvent: *_hackPointer in the 'startSession' analytics event"),
    ("anal.sent_wave", 0x1004DD54E, r"call\s+0x100912c38", "CGameScreen::SendSentWaveAnalytic: 'receivedBloonWave' (type, count, camo, regen, current_round, send_offset, opponent_id, ...)"),
    ("anal.round_time_check", 0x1004DC3D2, r"call\s+0x100912c38", "CGameScreen::HandleGameNetTick: 'roundTimeCheck' (game_duration, myRound, myGameTime, opponentRound, opponentGameTime) at the configured rounds"),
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
    # btv-headless (harvest.*)
    0x100B5EDBA: "category_live",
    0x100B5EDC8: "category_trending",
    0x100B5EDDA: "category_popular",
    0x100B5EDEB: "category_followed",
    0x100B5A7A8: "finished",
    0x100B988C0: "",
    0x100B74239: "metadata.players.host.name",
    0x100B74254: "metadata.players.guest.name",
    0x100B74270: "running",
    0x100B7156D: "metadata.likes",
    0x100B496DC: "Assault",
    0x100B7091C: "metadata.matchmaking_version: (",
    0x100B6CC62: "_exists_: (",
    0x100B7098B: "state:",
    0x100B70992: "metadata.match_game_mode_string:",
    0x100B709BE: "metadata.players.host.name: \"",
    0x100B709B3: "players: (",
    0x100B6CBF3: "createdAt:>%llu",
    0x100B60D21: "state",
    0x100B70F28: "viewers",
    0x100B6024B: "match_game_mode_string",
    0x100B602AF: "views",
    0x100B5A6E0: "likes",
    0x100B60344: "duration",
    0x100B5E231: "limit",
    0x100B9C8F0: "offset",
    0x100B9C8EB: "hint",
    # trace-detector: the detector's names and keys (docs/live/DETECTOR_STATIC_2026-11-01.md)
    0x100B4CD29: "DetectedHack",
    0x100B4CD36: "Hacks",
    0x100B4CDEE: "varname",
    0x100B4CD19: "NK_ACCDATA",
    0x100B4CD24: "0x0A",
    0x100B4C3FF: "Assets/data.jet",
    0x100B4DD8C: "InvalidData1",
    0x100B4DD99: "InvalidData2",
    0x100B63C7C: "InvalidData3",
    0x100B69787: "AddHealth",
    0x100B8869A: "tu_p",
    0x100B6ABC2: "DetectedHacks",
    0x100B4C499: "Build",
    0x100B7CFB2: "roundTimeCheck",
    0x100B7CED5: "gameTimeCheck",
    0x100B7D0BD: "receivedBloonWave",
    0x100B7FD9B: "towerPlaced",
}

# Pointer tables of strings: name -> (address, expected strings in index order)
STRING_TABLES: dict[str, tuple[int, tuple[str, ...]]] = {
    "eGameModesStrings": (0x100C0AD30, ("Assault", "Defense", "Arena", "CardBattle", "Training", "Sandbox")),
    # btv-headless: Objective-C selector references (each a pointer to the selector name) the frame path uses
    "sel_setNeedsDisplay": (0x100C61C00, ("setNeedsDisplay:",)),
    "sel_drawView": (0x100C61B58, ("drawView",)),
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
    # ui-tree-2: the Steam overlay callback (vtable 0x100c5dbf8 address point +0 = Run(void*)); the hook stores
    # GameOverlayActivated_t::m_bActive (byte 0) for UiGeom.overlay, then calls the original. Restored by go_dormant.
    ("CCallback_GameOverlayActivated::Run", 0x100C5DC08, 0x100936A1E,
     "CCallback<CSteamInterface, GameOverlayActivated_t, false>::Run(void*)"),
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
    # btv-headless: the client's Battles TV settings (Replays::Settings::ReadFromSKU fills them from the server's)
    "Replays::Settings::bSettingsInitialised": 0x100D71FD1,
    "Replays::Settings::bFrontendEnabled": 0x100D71FD2,
    "Replays::Settings::compatibleMatchmakingVersions": 0x100D72010,
    "Replays::Settings::uReplayLimit": 0x100C624C4,
    "Replays::Settings::uMaxAgeLiveMS": 0x100C624C8,
    "Replays::Settings::uMaxAgeTrendingMS": 0x100C624D0,
    "Replays::Settings::uMaxAgePopularMS": 0x100C624D8,
    "Replays::Settings::uMaxAgeDefaultMS": 0x100C624E0,
    "Replays::Settings::uMinLiveDurationMS": 0x100C624E8,
    "Replays::Settings::uMinReplayDurationMS": 0x100C624F0,
    "Replays::Settings::iMinPrestige": 0x100C624F8,
    "Replays::Settings::uMinLongLiveDurationMS": 0x100C62500,
    "Replays::Settings::uMinLongReplayDurationMS": 0x100C62508,
    # btv-hide: the HTTP manager whose Process() the hidden-window pump calls (hide.*)
    "vtable for CCurlHttpRequestManager": 0x100C560E8,
    "vtable for HttpCallbackFunctor": 0x100C52D58,
    "STUFF_TO_REFACTOR::s_HttpRequestMgr": 0x100D73288,
    # ui-tree-dylib: the classes the UI walker looks for (RTTI base-class descriptors since ui-walk-fix:
    # tools/trace/ui_walk.h classify_rtti)
    "typeinfo for CBasePositionableObject": 0x100C4DC48,
    "typeinfo for CBaseButton": 0x100C4CF60,
    "typeinfo for CTextObject": 0x100C5E338,
    "typeinfo for IInput": 0x100C4CF50,
    "typeinfo for CBaseScreen": 0x100C4EDD0,
    "vtable for CBasePositionableObject": 0x100C4DA40,
    "typeinfo for CTowerButton": 0x100C14E60,
    "typeinfo for CBloonButton": 0x100C15B08,
    "typeinfo for CTowerSelectionButtons": 0x100C139A8,
    "typeinfo for CToggleButton": 0x100C2EEE8,
    "typeinfo for CIncomeBoostButton": 0x100C17908,
    "typeinfo for CPowerButton": 0x100C28080,
    "typeinfo for CAbilityButton": 0x100C16158,
    "typeinfo for CTowerUpgradeScreen_Tablet": 0x100C48C68,
    # ui-tree-2
    "typeinfo for CSprite": 0x100C5A058,
    "typeinfo for CPopupScreenBase": 0x100C39FF0,
    "typeinfo for CTowerPlacementScreen": 0x100C33A78,
    "typeinfo for CLobbyScreen": 0x100C34C08,
    # ui-walk-text: the per-glyph text (its subtree is folded into its own record)
    "typeinfo for CExplodedTextObject": 0x100C53818,
}

# Game functions the recorder CALLS (btv-headless): emitted as CALL_<ident>; the symbol must sit at the address.
CALLS: dict[str, tuple[int, str]] = {
    "CReplayManager_SearchReplays": (
        0x100312082,
        "Replays::CReplayManager::SearchReplays(Replays::CSearchFilter const&, std::__1::function<void "
        "(std::__1::vector<std::__1::shared_ptr<Replays::CReplay>, std::__1::allocator<std::__1::shared_ptr<"
        "Replays::CReplay>>>)> const&, unsigned int, unsigned int, std::__1::basic_string<char, "
        "std::__1::char_traits<char>, std::__1::allocator<char>> const&)"),
    "CReplayManager_RequestReplayData": (
        0x100315814,
        "Replays::CReplayManager::RequestReplayData(std::__1::basic_string<char, std::__1::char_traits<char>, "
        "std::__1::allocator<char>> const&, std::__1::function<void (std::__1::vector<unsigned char, "
        "std::__1::allocator<unsigned char>>, NKError const*)> const&)"),
    "GetMatchmakingVersionString": (0x10082DC66, "LegacyNet::GetMatchmakingVersionString()"),
    # btv-hide: the network pump of a hidden window (only while the game's own frame has stalled; hide.*)
    "CCurlHttpRequestManager_Process": (0x10088B49E, "CCurlHttpRequestManager::Process()"),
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
    # btv-headless: the Battles TV request path (CALLS holds the two the recorder calls)
    "CBloonsTD5Game::LoadContent()": 0x10001D1D4,
    "Replays::CReplayManager::CReplayManager(CBaseFileIO*)": 0x100311EF4,  # (C2; LoadContent calls the C1 0x100312010)
    "Replays::CReplayManager::SearchReplaysResponse(int, std::__1::function<void (std::__1::vector<std::__1::"
    "shared_ptr<Replays::CReplay>, std::__1::allocator<std::__1::shared_ptr<Replays::CReplay>>>)>, NKError const*, "
    "NKResponseUtilitySearch)": 0x1003148D0,
    "Replays::CReplayManager::RequestReplayDataResponse(int, std::__1::function<void (std::__1::vector<unsigned char, "
    "std::__1::allocator<unsigned char>>, NKError const*)>, bool, std::__1::basic_string<char, std::__1::char_traits<"
    "char>, std::__1::allocator<char>> const&, std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::"
    "allocator<char>> const&, NKError const*, std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::"
    "allocator<char>>)": 0x100315EE2,
    "Replays::CReplaySelectScreen::SearchReplays(Replays::CSearchFilter const&, std::__1::basic_string<char, "
    "std::__1::char_traits<char>, std::__1::allocator<char>> const&)": 0x100385504,
    "Replays::CReplaySelectScreen::UpdateFilter(Replays::eReplayCategory, Replays::eReplayFilter)": 0x100387248,
    "Replays::CReplaySelectScreen::SelectCategory(Replays::eReplayCategory, bool)": 0x1003835DA,
    "Replays::CReplaySelectScreen::SelectFilter(Replays::eReplayFilter, bool)": 0x1003836BE,
    "Replays::CReplaySelectScreen::ChangeSubState(Replays::CReplaySelectScreen::eSubState)": 0x100384774,
    "Replays::CReplaySelectScreen::Uninit()": 0x100383942,
    "NKModuleUtility::Search(NKMessageUtilitySearch const&, boost::function2<void, NKError const*, "
    "NKResponseUtilitySearch>)": 0x1008A88DA,
    "-[NSGLView prepareOpenGL]": 0x1008B8768,
    "timerFired(__CFRunLoopTimer*, void*)": 0x1008B874E,
    "-[NSGLView drawRect:]": 0x1008B8AF8,
    "void JSON_PropertyReader::Read<std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>>"
    "(std::__1::basic_string<char, std::__1::char_traits<char>, std::__1::allocator<char>>&, std::__1::basic_string<char, "
    "std::__1::char_traits<char>, std::__1::allocator<char>>)": 0x100016F70,
    # btv-hide: the HTTP answer path (hide.*)
    "CreateHttpRequestManager()": 0x10088A2B3,
    "nk_set_http_interface(IHttpRequestManager*)": 0x10084A108,
    "CCurlHttpRequestManager::ConsumerThread()": 0x10088B816,
    "HttpCallbackFunctor::HttpComplete(SHttpRequest const&)": 0x1007C1CAC,
    "NKModule::ProcessResponse(SHttpRequest const&)": 0x1008256FE,
    "BA_FileWebRequest::HttpComplete(SHttpRequest const&)": 0x100845DD8,
    "CApp::StartFrame()": 0x10074833E,
    "CApp::EndFrame()": 0x100748410,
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
    # btv-hide: the HTTP manager's Process (CApp::DrawView's vcall +0x20) and the callbacks it invokes (+0x10 / +0x18)
    ("CCurlHttpRequestManager vtbl+0x20 = Process", 0x100C560E8 + 0x10 + 0x20, 0x10088B49E),
    ("HttpCallbackFunctor vtbl+0x10 = HttpComplete", 0x100C52D58 + 0x10 + 0x10, 0x1007C1CAC),
    ("HttpCallbackFunctor vtbl+0x18 = HttpFailed", 0x100C52D58 + 0x10 + 0x18, 0x1007C1CD6),
    # trace-detector: the CInput slots the NSGLView mouse handlers call (mouseDown: +0x10, mouseDragged: and
    # mouseMoved: +0x18, mouseUp: +0x20)
    ("CInput vtbl+0x10 = SetFirstTouch", 0x100C55D30 + 0x10 + 0x10, 0x100850C9E),
    ("CInput vtbl+0x18 = SetContinuedTouch", 0x100C55D30 + 0x10 + 0x18, 0x100850DD2),
    ("CInput vtbl+0x20 = SetReleasedTouch", 0x100C55D30 + 0x10 + 0x20, 0x100850EB8),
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
    # btv-headless: UpdateFilter's category jump table (base 0x100387a10, entry = target - base; harvest.uf_*)
    "uf_case_live": (0x100387A10, "<i", 0x10038774A - 0x100387A10),
    "uf_case_trending": (0x100387A14, "<i", 0x1003877CB - 0x100387A10),
    "uf_case_popular": (0x100387A18, "<i", 0x100387766 - 0x100387A10),
    "uf_case_followed": (0x100387A1C, "<i", 0x100387801 - 0x100387A10),
    # btv-hide: -[NSGLView prepareOpenGL]'s frame timer interval (2 ms; drawRect: then runs at the display's rate)
    "frame_timer_interval": (0x100B43720, "<d", 0.002),
    # trace-detector: the money-change cap of CMoneyChangeTask / CIncomeChangeTask::FireAt (hack 'ic')
    "hack_money_change_cap": (0x100B246F0, "<f", 300000.0),
    # ui-tree-dylib: half extents (ui.po_half), SetVerts' alignment jump tables (x base 0x1008313a0, y 0x1008313b8;
    # entry = target - base): x 0 centre, 1 +W/2, 2 -W/2, 5 custom; y 0 centre, 3 +H/2, 4 -H/2, 5 custom
    "ui_half": (0x100B0DA70, "<f", 0.5),
    "ui_align_x0_centre": (0x1008313A0, "<i", 0x1008311BA - 0x1008313A0),
    "ui_align_x1_plus_half": (0x1008313A4, "<i", 0x100831236 - 0x1008313A0),
    "ui_align_x2_minus_half": (0x1008313A8, "<i", 0x10083123D - 0x1008313A0),
    "ui_align_x5_custom": (0x1008313B4, "<i", 0x100831276 - 0x1008313A0),
    "ui_align_y0_centre": (0x1008313B8, "<i", 0x1008312A3 - 0x1008313B8),
    "ui_align_y3_plus_half": (0x1008313C4, "<i", 0x10083134A - 0x1008313B8),
    "ui_align_y4_minus_half": (0x1008313C8, "<i", 0x100831351 - 0x1008313B8),
    "ui_align_y5_custom": (0x1008313CC, "<i", 0x10083135F - 0x1008313B8),
    # ui-walk-fix: -[NSGLView reshape]'s constants (ui.geom_reshape_offset: (x / s + -1.0) * 0.5)
    "ui_reshape_minus_one": (0x100B0DA80, "<f", -1.0),
    "ui_reshape_half": (0x100B0DAA8, "<f", 0.5),
    # ui-walk-fix: the RTTI the walker's classify_rtti reads (ui_walk.h). typeinfo for CSpriteButton (0x100c5a548) is a
    # __vmi_class_type_info {flags +0x10, count +0x14 = 2, {CBaseButton, 0x2: public, +0}, {CSprite, 0x10802: public,
    # +0x108}}; CCompoundSpriteButton (0x100c59d40, the base of CFlashingButton) {CBaseButton +0, CCompoundSprite +0x108}
    "ui_rtti_spritebutton_count": (0x100C5A55C, "<I", 2),
    "ui_rtti_spritebutton_base0": (0x100C5A560, "<Q", 0x100C4CF60),
    "ui_rtti_spritebutton_base0_flags": (0x100C5A568, "<q", 0x2),
    "ui_rtti_spritebutton_base1": (0x100C5A570, "<Q", 0x100C5A058),
    "ui_rtti_spritebutton_base1_flags": (0x100C5A578, "<q", 0x10802),
    "ui_rtti_compoundbutton_count": (0x100C59D54, "<I", 2),
    "ui_rtti_compoundbutton_base1_flags": (0x100C59D70, "<q", 0x10802),
    # ui-walk-text: typeinfo for CExplodedTextObject is a __si_class_type_info whose base (+0x10) is CTextObject;
    # CRipplingTextObject's (0x100c283b0) is CExplodedTextObject
    "ui_rtti_explodedtext_base": (0x100C53828, "<Q", 0x100C5E338),
    "ui_rtti_rippling_base": (0x100C283C0, "<Q", 0x100C53818),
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
            "RF": 0x148, "PROFILE": 0x1D0, "RULES": 0x1D8, "MAP": 0x1E0,
            "PLAYER_PROFILE": 0x1C8, "REPLAY_MANAGER": 0x278},  # btv-headless: harvest.gsp_*_store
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
    # GSP: harvest.app_gsp_store (the app's CGameSystemPointers*); btv-hide: HTTP = hide.http_store (the
    # IHttpRequestManager*), FRAMES = hide.frame_count (u32, ++ per CApp::DrawView)
    "APP": {"SCREEN_MANAGER": 0x38, "GSP": 0x298, "HTTP": 0xA0, "FRAMES": 0xFC},
    "SCREEN": {"CHILDREN": 0xE0, "CHILDREN_NEXT": 0xE8, "N_CHILDREN": 0xF0, "NAME": 0x118},
    "LNODE": {"NEXT": 0x8, "VALUE": 0x10},
    # v8: the room fields (meta.room_*): name std::string +0x68, crc u64 +0x80, icon std::string +0x88
    "SMETA": {"IN_PACKET": 0xAF8, "PLAYERS": 0x160, "PLAYER_STRIDE": 0x68, "PLAYER_NAME": 0x0, "N_PLAYERS": 2,
              "ROOM_NAME": 0x68, "ROOM_CRC": 0x80, "ROOM_ICON": 0x88, "MAP": 0x0,
              "MODE": 0x18, "VIEWS": 0x110, "LIKES": 0x118, "DURATION": 0x158},  # btv-headless: harvest.meta_*
    # replay dump (replay.*): Replays::CReplay matchID std::string +0, SMatchMetadata +0x30, createdAt u64 +0x260,
    # the replay file vector<u8> begin +0x290 / end +0x298; the DownloadedReplay std::function's __func holds the
    # bound shared_ptr<CReplay> at +0x20
    "REPLAY": {"MATCH_ID": 0x0, "META": 0x30, "CREATED_AT": 0x260, "DATA": 0x290, "DATA_END": 0x298,
               "STATE": 0x18, "UPDATED_AT": 0x268, "VIEWERS": 0x270},  # btv-headless: harvest.replay_*
    "RFUNC": {"REPLAY": 0x20},
    # btv-headless: Replays::CSearchFilter (harvest.filter_* / harvest.uf_*: screen+0x498 .. +0x570) and the followed
    # players of CPlayerProfileV1 (harvest.uf_followed_list)
    "SFILTER": {"VERSIONS": 0x0, "EXISTS": 0x18, "STATE": 0x30, "MODE": 0x48, "SEARCH": 0x60, "PLAYERS": 0x78,
                "MAX_AGE": 0x90, "MIN_LIVE": 0x98, "MIN_REPLAY": 0xA0, "PRESTIGE": 0xA8, "OPEN_ID": 0xB0,
                "SORT": 0xB8, "DESC": 0xD0, "SIZE": 0xD8},
    "PPROF": {"FOLLOWED": 0x1018},
    # ui-tree-dylib (ui.*): CBasePositionableObject (PO_*), CBaseButton (BTN_*, relative to the CBaseButton subobject),
    # CTextObject (TXT_*), CBaseScreen draw state (SCR_*)
    "UI": {"PO_VISIBLE": 0x18, "PO_PARENT": 0x20, "PO_CHILDREN": 0x28, "PO_NODE": 0x8, "PO_W": 0x3C, "PO_H": 0x40,
           "PO_ANCHOR": 0x4C, "PO_WORLD": 0x54, "PO_DIRTY": 0x94, "PO_ALIGN_X": 0x98, "PO_ALIGN_Y": 0x9C,
           "PO_POS": 0xB0, "PO_ANGLE": 0xBC, "PO_SCALE": 0xC0, "PO_SIZE": 0xC8, "BTN_FLAGS": 0x78, "BTN_NAME": 0x80,
           "BTN_PRESSED": 0xE0, "BTN_STATE2": 0xE1, "TXT_TEXT": 0xF8, "SCR_FLAGS": 0x110, "SCR_STATE": 0x138,
           "SCR_FADE": 0x13C, "SCR_DRAWN_STATE": 2, "SCR_FLAG_NODRAW": 0x80,
           # CTowerButton (relative to itself: it is a CBasePositionableObject) and CBloonButton (relative to its
           # CBaseButton subobject = the object start)
           "TWB_FLAG": 0x140, "TWB_INFO": 0x148, "TWB_DEFAULT": 0x150, "TWB_BUTTON": 0x138, "TINFO_ICON": 0x8,
           "BLB_SET": 0x240, "BSET_TYPE": 0x10, "SHP_FLAG": 0x148, "SHP_TYPE": 0x158, "SHP_ICON": 0x170,
           "TGL_ON": 0x240, "TGL_LOCK": 0x248, "IBB_COST": 0x260, "IBB_BOOST": 0x270,
           # CPowerButton +0x370 power type (relative to the object start = its CBaseButton); the tower panel screen's
           # selected tower (relative to the CTowerUpgradeScreen_Tablet object), read through TOWER_ID / TOWER_TYPE
           "PWR_TYPE": 0x370, "PANEL_TOWER": 0x4F8,
           # ability-icon: CAbilityButton (relative to the object start): +0x258 the icon CSprite*, +0x260 the
           # CAbilityCooldownIcon* (shown = cooling), +0x270 u32 the ready weapons count (0 = none ready)
           "ABL_ICON": 0x258, "ABL_COOL": 0x260, "ABL_COUNT": 0x270,
           # ui-tree-2: CSprite (relative to its CSprite subobject), SSpriteInfo, greyed states, the placement ghost
           # (CTowerPlacementScreen +0x238, CBaseTower +0x164 CRGBA: r low byte), the lobby module (CLobbyScreen +0x2b0)
           "SPR_NVERTS": 0xCC, "SPR_VERTS": 0xD0, "SPR_VSTRIDE": 0x14, "SPR_VCOLOUR": 0x8, "SPR_INFO": 0xF8,
           "SINFO_NAME": 0xB8, "SHP_AVAIL": 0x1A0, "BLB_LOCK": 0x250, "TWB_DISABLED": 0x194,
           "PLC_GHOST": 0x238, "TWR_RANGE_RGBA": 0x164, "RGBA_PLACE_OK": 0x40000000, "RGBA_PLACE_BAD": 0x400000FF,
           "RGBA_NEVER_MOVED": 0x80FFFFFF,
           "LOBBY_MODULE": 0x2B0, "LMOD_PHASE": 0x8, "LMOD_STATE": 0xC, "LMOD_NEXT": 0x10},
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
    for ident, (va, sym) in CALLS.items():
        if b.by_name.get(sym) != va:
            errors.append(f"call {ident}: symbol {sym!r} at {b.by_name.get(sym)}, expected {va:#x}")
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
            + len(STRING_TABLES) + len(CALLS) + 1)


def emit(b: Binary, pvt: list[tuple[int, str]]) -> None:
    js = {
        "binary_uuid": EXPECTED_UUID,
        "game_version": "6.24 (Steam/macOS, x86_64)",
        "image_base": 0x100000000,
        "layout": LAYOUT,
        "vtable_hooks": [{"name": n, "entry": e, "function": f} for n, e, f, _ in VTABLE_HOOKS],
        "data": DATA_SYMBOLS,
        "functions": FUNCTIONS,
        "calls": {k: {"address": v[0], "symbol": v[1]} for k, v in CALLS.items()},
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
    for ident, (va, sym) in CALLS.items():
        L.append(f"static const uint64_t CALL_{ident} = {va:#x}ULL;  // {sym[:100]}")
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
