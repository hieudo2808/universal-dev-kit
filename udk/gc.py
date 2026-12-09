"""Bounded state storage and automatic garbage collection for Universal Dev Kit."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from . import bootstrap

TURN_TTL_SECONDS = 24 * 3600
SESSION_TTL_SECONDS = 7 * 24 * 3600
SWEEP_INTERVAL_SECONDS = 3600
MAX_DIAGNOSTICS_LINES = 200
MAX_CHECK_OUTPUT_BYTES = 32 * 1024

LEGACY_REPO_DIRS = ("tasks", "holds", "checks", "evidence", "starters")
LEGACY_REPO_FILES = ("state.json", "state.lock", "history.jsonl", "audit.jsonl", "notes.jsonl")
LEGACY_HOME_DIRS = ("chats", "touched", "coordination", "turns")
LEGACY_HOME_FILES = ("secret",)


def home() -> Path:
    configured = os.environ.get("UDK_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".universal-dev-kit"


def repo_dir(root: Path) -> Path:
    """Per-worktree UDK internal state inside the worktree's own Git directory."""
    return bootstrap.git_dir(root.resolve()) / "universal-dev-kit"


def _prune_old_files(folder: Path, ttl_seconds: float, now: float) -> int:
    if not folder.is_dir():
        return 0
    removed = 0
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    for item in entries:
        try:
            age = now - item.stat().st_mtime
            if age > ttl_seconds:
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def _remove_path(path: Path) -> int:
    if not path.exists() and not path.is_symlink():
        return 0
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
        return 1
    except OSError:
        return 0


def trim_diagnostics(base: Path | None = None, *, max_lines: int = MAX_DIAGNOSTICS_LINES) -> bool:
    """Keep diagnostics.jsonl bounded as a ring buffer."""
    path = (base or home()) / "diagnostics.jsonl"
    if not path.is_file():
        return False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    if len(lines) <= max_lines:
        return False
    try:
        path.write_text("\n".join(lines[-max_lines:]) + "\n", encoding="utf-8")
        return True
    except OSError:
        return False


def _should_sweep(stamp: Path, now: float) -> bool:
    try:
        if now - stamp.stat().st_mtime < SWEEP_INTERVAL_SECONDS:
            return False
    except OSError:
        pass
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(int(now)), encoding="utf-8")
    except OSError:
        return False
    return True


def _purge_legacy_repo(rdir: Path) -> int:
    """Immediately delete obsolete v1 artifacts (never created by v2)."""
    removed = 0
    for name in (*LEGACY_REPO_DIRS, *LEGACY_REPO_FILES):
        removed += _remove_path(rdir / name)
    for item in rdir.glob("*.reminder"):
        removed += _remove_path(item)
    return removed


def _purge_legacy_home(base: Path) -> int:
    removed = 0
    for name in (*LEGACY_HOME_DIRS, *LEGACY_HOME_FILES):
        removed += _remove_path(base / name)
    return removed


def sweep(root: Path | None = None, *, force: bool = False, now: float | None = None) -> dict:
    """Prune expired turns/sessions, immediately purge obsolete v1 leftovers, and trim diagnostics."""
    now = time.time() if now is None else now
    base = home()
    removed = {"home": 0, "repo": 0, "diagnostics_trimmed": False}

    if force or _should_sweep(base / ".last-gc", now):
        removed["home"] += _prune_old_files(base / "sessions", SESSION_TTL_SECONDS, now)
        removed["home"] += _purge_legacy_home(base)
        removed["diagnostics_trimmed"] = trim_diagnostics(base)

    if root is not None and (root / ".git").exists():
        try:
            rdir = repo_dir(root)
        except (bootstrap.BootstrapError, OSError):
            rdir = None
        if rdir is not None and rdir.is_dir() and (force or _should_sweep(rdir / ".last-gc", now)):
            removed["repo"] += _prune_old_files(rdir / "turns", TURN_TTL_SECONDS, now)
            removed["repo"] += _purge_legacy_repo(rdir)

    return removed


def clean(root: Path | None = None, *, include_home: bool = True) -> dict:
    """Immediately delete all transient UDK state, check caches, and legacy v1 artifacts."""
    removed = {"repo": 0, "home": 0, "repo_path": str(root) if root else None, "home_path": str(home())}

    if root is not None and (root / ".git").exists():
        try:
            rdir = repo_dir(root)
        except (bootstrap.BootstrapError, OSError):
            rdir = None
        if rdir is not None and rdir.is_dir():
            for name in ("turns", "last-check.json", ".last-gc"):
                removed["repo"] += _remove_path(rdir / name)
            removed["repo"] += _purge_legacy_repo(rdir)

    if include_home:
        base = home()
        if base.is_dir():
            for name in ("sessions", ".last-gc", "diagnostics.jsonl", "diagnostics-shown.json"):
                removed["home"] += _remove_path(base / name)
            removed["home"] += _purge_legacy_home(base)

    return removed
