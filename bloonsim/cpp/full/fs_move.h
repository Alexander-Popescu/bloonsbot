// Projectile movements other than Forward (engine.projectiles): the static movement parameters (MoveSpec, compiled by
// bloonsim/fast/static.py _c_projectile "mvs") and the per-projectile movement state (MvState, Python's
// private["mv"] dict). Included by fs.h INSIDE namespace fs (after Filter); the functions live in fs_projectiles.cpp
// (wave 2 package 2) and are declared in fs_decl.h.
//
// private["mv"] is rebuilt from MvState when a projectile is exported (fs_projectiles.cpp proj_priv_to_py) and
// parsed back on import (mv_import); the Dict copy in Projectile::priv keeps only the position of the "mv" key.
// Key orders (engine.projectiles.spawn_projectile):
//   Target            type, dir, target, travelled, acs, term_no_target[, spot, spot_r2]
//   GoToTarget        type, point, armed
//   MotionCurve       type, curves, lens, origin, idx, s, waited, delay
//   RotateAroundTower type, center, angle, turned
//   ReturnToSender    type, origin, returning, start_on_target, speed, return_speed, dir, carried
#pragma once

enum SeekMode : int { SEEK_FIRST = 1, SEEK_LAST = 2, SEEK_CLOSE = 4, SEEK_STRONG = 8 };

struct MoveSpec {
    // Target (CTargetMovement)
    double turn_speed = 0.0, target_range = 0.0, seek_angle = 0.0, cutoff = -1.0;  // raw floats (cutoff: ctor -1)
    bool seek_new_target = false, acs = false, term_no_target = false;
    int seek_mode = SEEK_FIRST;
    // GoToTarget (CGoToTargetMovement)
    double next_target_range = 0.0;
    bool destroy_when_no_target = false;
    // MotionCurve (CMotionCurveMovement): Curves as given (P0..P3 per curve, x y interleaved)
    std::vector<std::array<double, 8>> curves;
    double angle_offset = 0.0, random_delay = 0.0;
    bool scale_by_dir = true;  // ScaleCurvesByDirection and UnknownsConfig.motion_curve_scale == "auto"
    bool terminate_at_end = false;
    // RotateAroundTower
    double initial_angle = 0.0, offset = 0.0;
    bool terminate_on_rev = false;
    // ReturnToSender
    bool start_on_target = false;
    double return_speed = 0.0;  // f32(ReturnSpeed, else Speed)
    // raw float(Movement.Speed) (RotateAroundTower multiplies it unrounded)
    double speed_raw = 0.0;
};

// MotionCurve: the rotated / scaled curves of one projectile (immutable after FireAt; shared by copies)
struct CurveSet {
    std::vector<std::array<double, 8>> pts;
    std::vector<double> lens;
    Val pts_v, lens_v;  // the imported Python values (export); [C4a] None for a native init_curve (mv_to_val builds them)
};

struct MvState {
    // Target
    double tdx = 0, tdy = 0;
    bool has_tt = false;
    i64 tt = 0;
    double ttrav = 0.0;
    bool acs = false, term_no_target = false, has_spot = false;
    double spx = 0, spy = 0, spot_r2 = 0;
    // GoToTarget
    double gpx = 0, gpy = 0;
    bool armed = false;
    // MotionCurve
    std::shared_ptr<const CurveSet> cs;
    double cox = 0, coy = 0, cs_s = 0, cwaited = 0, cdelay = 0;
    i64 cidx = 0;
    // RotateAroundTower
    double rcx = 0, rcy = 0, rangle = 0, rturned = 0;
    // ReturnToSender
    double rox = 0, roy = 0, rspeed = 0, rret = 0, rdx = 0, rdy = 0;
    bool returning = false, start_on_target = false, has_carried = false;
    i64 carried = 0;
    // RBEProjectile (private rbe_max / rbe_cur / rbe_min_trav: rbe_cur is written back to priv when it changes)
    bool rbe = false;
    i64 rbe_max = 0, rbe_cur = 0;
    double rbe_min_trav = 0;
};
