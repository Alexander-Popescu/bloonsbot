"""Prune finished git worktrees and merged branches.

Usage (from any checkout, through the venv runner or plain python3):
  python3 -I tools/venv_run.py <repo> tools/repo_cleanup.py            # dry run (default): report only
  python3 -I tools/venv_run.py <repo> tools/repo_cleanup.py --apply    # do it

Steps:
1. Every worktree except the main checkout and KEEP: if it has modified tracked files or untracked files it is
   skipped and listed with those files; if its lock names a live pid it is skipped; otherwise its git-ignored
   `scratch/` files (<= ARCHIVE_MAX_BYTES each, `scratch/base/` copies of the repo excluded) are copied to
   `<main>/scratch/worktree_archive/<worktree>/` (git-ignored; `git worktree remove` deletes ignored files), the
   worktree is unlocked if locked and removed with `git worktree remove`.
2. Local branches fully merged into main (`git branch --merged main`) are deleted with `git branch -d`, except
   KEEP_BRANCHES and any branch still checked out in a remaining worktree.
3. `git worktree prune`.
"""
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEEP = {"wt/roadmap", "wt/testhyg", "wt/decfix"}  # worktrees in use; paths relative to the main checkout
KEEP_BRANCHES = {"main", "roadmap", "testhyg", "decfix", "seg-b"}
ARCHIVE_MAX_BYTES = 2 * 1024 * 1024


def git(*args, cwd=REPO, check=False):
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {cwd}: {p.stderr.strip()}")
    return p


def worktrees():
    """[{path, branch, locked (reason or None)}] from `git worktree list --porcelain`; the first is the main one."""
    out, cur = [], None
    for line in git("worktree", "list", "--porcelain", check=True).stdout.splitlines():
        if line.startswith("worktree "):
            cur = {"path": line[9:], "branch": None, "locked": None, "prunable": False}
            out.append(cur)
        elif line.startswith("branch ") and cur is not None:
            cur["branch"] = line[7:].removeprefix("refs/heads/")
        elif line.startswith("locked") and cur is not None:
            cur["locked"] = line[6:].strip() or "(no reason)"
        elif line.startswith("prunable") and cur is not None:
            cur["prunable"] = True
    return out


def pid_alive(reason):
    m = re.search(r"pid (\d+)", reason or "")
    if not m:
        return False
    try:
        os.kill(int(m.group(1)), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def archive_scratch(wt_path, name, apply):
    """Copy the worktree's scratch/ files (size-capped) into the main checkout's scratch/worktree_archive/."""
    src = os.path.join(wt_path, "scratch")
    if not os.path.isdir(src):
        return 0, 0
    dst_root = os.path.join(REPO, "scratch", "worktree_archive", name.replace("/", "__"))
    n_copied = n_skipped = 0
    for root, dirs, files in os.walk(src):
        rel_root = os.path.relpath(root, src)
        if rel_root == "." and "base" in dirs:
            dirs.remove("base")
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            fp = os.path.join(root, f)
            if os.path.islink(fp) or os.path.getsize(fp) > ARCHIVE_MAX_BYTES:
                n_skipped += 1
                continue
            n_copied += 1
            if apply:
                dp = os.path.join(dst_root, rel_root, f)
                os.makedirs(os.path.dirname(dp), exist_ok=True)
                shutil.copy2(fp, dp)
    return n_copied, n_skipped


def main(argv):
    global REPO
    apply = "--apply" in argv
    mode = "APPLY" if apply else "DRY RUN"
    wts = worktrees()
    main_wt, others = wts[0], wts[1:]
    REPO = main_wt["path"]  # the main checkout, even when this file is run from a linked worktree
    print(f"== repo_cleanup ({mode}) in {REPO}")
    removed, skipped, failed, kept = [], [], [], []
    for w in others:
        name = os.path.relpath(w["path"], REPO)
        if name in KEEP:
            kept.append(name)
            continue
        if w["prunable"] or not os.path.isdir(w["path"]):
            skipped.append((name, ["missing directory (left to `git worktree prune`)"]))
            continue
        tracked = git("status", "--porcelain", "--untracked-files=no", cwd=w["path"]).stdout.splitlines()
        if tracked:
            skipped.append((name, ["dirty: " + l for l in tracked]))
            continue
        untracked = [l for l in git("status", "--porcelain", cwd=w["path"]).stdout.splitlines() if l.startswith("??")]
        if untracked:  # `git worktree remove` refuses these; keep them visible instead of forcing
            skipped.append((name, ["untracked: " + l[3:] for l in untracked]))
            continue
        if w["locked"] and pid_alive(w["locked"]):
            skipped.append((name, [f"locked by a live process: {w['locked']}"]))
            continue
        n_arch, n_big = archive_scratch(w["path"], name, apply)
        note = f"branch {w['branch']}" + (f", locked ({w['locked']})" if w["locked"] else "")
        if n_arch or n_big:
            note += f", scratch archived {n_arch} files ({n_big} over {ARCHIVE_MAX_BYTES >> 20} MB not kept)"
        if apply:
            if w["locked"]:
                git("worktree", "unlock", w["path"])
            p = git("worktree", "remove", w["path"])
            if p.returncode != 0:
                failed.append((name, p.stderr.strip()))
                continue
        removed.append((name, note))

    print(f"\n-- worktrees kept (in use): {len(kept)}")
    for n in kept:
        print("   ", n)
    print(f"\n-- worktrees {'removed' if apply else 'to remove'}: {len(removed)}")
    for n, note in removed:
        print(f"    {n}  [{note}]")
    print(f"\n-- worktrees skipped: {len(skipped)}")
    for n, why in skipped:
        print(f"    {n}")
        for line in why[:20]:
            print(f"        {line}")
        if len(why) > 20:
            print(f"        ... +{len(why) - 20}")
    if failed:
        print(f"\n-- worktree removals that failed: {len(failed)}")
        for n, err in failed:
            print(f"    {n}: {err}")

    # branches: those still checked out somewhere (after removal) cannot and should not be deleted
    removed_names = {n for n, _ in removed}
    checked_out = {w["branch"] for w in wts
                   if w["branch"] and (w is main_wt or os.path.relpath(w["path"], REPO) not in removed_names)}
    merged = [l.strip().lstrip("*+ ").strip() for l in git("branch", "--merged", "main", check=True).stdout.splitlines()]
    merged = [b for b in merged if b and not b.startswith("(")]
    to_delete = [b for b in merged if b not in KEEP_BRANCHES and b not in checked_out]
    held = [b for b in merged if b not in KEEP_BRANCHES and b in checked_out]
    deleted, bfailed = [], []
    for b in to_delete:
        if apply:
            p = git("branch", "-d", b)
            if p.returncode != 0:
                bfailed.append((b, p.stderr.strip()))
                continue
        deleted.append(b)
    print(f"\n-- merged branches {'deleted' if apply else 'to delete'}: {len(deleted)}")
    for b in deleted:
        print("   ", b)
    print(f"\n-- merged branches kept: {sorted(set(merged) & KEEP_BRANCHES)} (protected)"
          + (f", {held} (checked out in a remaining worktree)" if held else ""))
    if bfailed:
        print(f"\n-- branch deletions that failed: {len(bfailed)}")
        for b, err in bfailed:
            print(f"    {b}: {err}")
    unmerged = [l.strip().lstrip("*+ ").strip() for l in git("branch", "--no-merged", "main").stdout.splitlines()]
    print(f"\n-- branches not merged into main (untouched): {[b for b in unmerged if b]}")

    if apply:
        p = git("worktree", "prune", "-v")
        print("\n-- git worktree prune:", (p.stdout + p.stderr).strip() or "nothing to prune")
    else:
        p = git("worktree", "prune", "-n", "-v")
        print("\n-- git worktree prune (dry run):", (p.stdout + p.stderr).strip() or "nothing to prune")
        print("\nDry run only; rerun with --apply.")


if __name__ == "__main__":
    main(sys.argv[1:])
