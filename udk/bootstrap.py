"""Repository discovery, user-level config, and local Git exclude helpers."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

OPT_OUT = (".udk-off", ".universal-dev-kit/disabled")
NODE_RUNNERS = ("pnpm", "npm", "yarn", "bun")
SKIP_SCAN = {"node_modules", ".venv", "venv", "__pycache__", "Library", "dist", "build", "target", ".git"}


class BootstrapError(Exception):
    """Repository resolution or local exclude configuration failed."""


def _home() -> Path:
    configured = os.environ.get("UDK_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".universal-dev-kit"


def find_repository(path: Path) -> Path | None:
    """The working tree that contains ``path``, found by walking up to a .git entry (no Git process)."""
    try:
        current = path.resolve()
    except (OSError, RuntimeError):
        return None
    while not current.exists() and current.parent != current:
        current = current.parent
    if current.is_file():
        current = current.parent
    for folder in (current, *current.parents):
        if (folder / ".git").exists():
            return folder
    return None


def root_from(path: Path | None = None) -> Path:
    """Resolve the Git repository root for ``path`` (defaults to cwd)."""
    target = (path or Path.cwd()).resolve()
    found = find_repository(target)
    if found is None:
        raise BootstrapError(f"No Git repository found at {target}.")
    return found.resolve()


def git_dir(root: Path) -> Path:
    """The Git directory of a working tree: .git itself, or the folder a .git file points to."""
    marker = root / ".git"
    if marker.is_dir():
        return marker
    try:
        text = marker.read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    if text.startswith("gitdir:"):
        target = Path(text[len("gitdir:"):].strip())
        return (target if target.is_absolute() else root / target).resolve()
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "--absolute-git-dir"],
                            capture_output=True, check=False)
    if result.returncode:
        raise BootstrapError(f"Could not resolve git dir for {root}.")
    return Path(os.fsdecode(result.stdout.strip()))


def child_repositories(path: Path, depth: int = 2, limit: int = 20) -> list[Path]:
    """Git repositories directly inside ``path`` (a workspace that groups several projects)."""
    found: list[Path] = []
    level = [path]
    for _ in range(depth):
        following = []
        for folder in level:
            try:
                entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
            except OSError:
                continue
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False) or entry.name in SKIP_SCAN or entry.name.startswith("."):
                    continue
                child = Path(entry.path)
                if (child / ".git").exists():
                    found.append(child)
                    if len(found) >= limit:
                        return found
                else:
                    following.append(child)
        level = following
    return found


def app_scratch(folder: Path) -> bool:
    """A folder an app creates for chats that are not opened on a project (Codex: ~/Documents/Codex/...)."""
    try:
        scratch = (Path.home() / "Documents" / "Codex").resolve()
        return folder.resolve().is_relative_to(scratch)
    except (OSError, RuntimeError):
        return False


def config() -> dict:
    try:
        value = json.loads((_home() / "config.json").read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(value: dict) -> Path:
    path = _home() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def disabled(root: Path) -> bool:
    if any((root / name).exists() for name in OPT_OUT):
        return True
    resolved = os.path.normcase(str(root.resolve()))
    return any(isinstance(item, str) and os.path.normcase(str(Path(item).expanduser().resolve())) == resolved
               for item in config().get("disabled_repos", []))


def node_runner(root: Path, package: dict) -> str | None:
    """The user's configured runner, then packageManager, then lockfile, else None."""
    chosen = config().get("node_runner")
    if chosen in NODE_RUNNERS:
        return chosen
    declared = package.get("packageManager")
    if isinstance(declared, str) and declared.split("@")[0] in NODE_RUNNERS:
        return declared.split("@")[0]
    for lock, tool in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun"),
                       ("package-lock.json", "npm")):
        if (root / lock).exists():
            return tool
    return None


def ensure_local_exclude(root: Path, patterns: list[str]) -> bool:
    """Add patterns to .git/info/exclude locally (never modifies .gitignore)."""
    if not patterns or not (root / ".git").exists():
        return False
    try:
        exclude = git_dir(root) / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        existing = set(current.splitlines())
        normalized = []
        for pat in patterns:
            line = pat.replace("\\", "/")
            while line.startswith("./"):
                line = line[2:]
            if line.endswith("/**"):
                line = "/" + line[:-3].rstrip("/") + "/"
            elif not line.startswith("/") and "/" in line:
                line = "/" + line
            if line and line not in existing and line not in normalized:
                normalized.append(line)
        if not normalized:
            return False
        prefix = "" if not current or current.endswith("\n") else "\n"
        exclude.write_text(current + prefix + "# universal-dev-kit (probe_paths)\n" + "\n".join(normalized) + "\n",
                           encoding="utf-8")
        return True
    except (BootstrapError, OSError):
        return False
