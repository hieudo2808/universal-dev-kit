"""Per-repository setup done automatically when an agent starts its first task."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import consent

CHECKS = Path(".universal-dev-kit/checks.json")
OPT_OUT = (".udk-off", ".universal-dev-kit/disabled")
LOCAL_PATHS = ("/openspec/", "/fast-track/", "/.universal-dev-kit/")


class BootstrapError(Exception):
    """The repository cannot be prepared without a decision from the user."""


# Generated folders kept out of the first local commit. Written to .git/info/exclude, never to the project.
LOCAL_EXCLUDES = ("node_modules/", ".venv/", "venv/", "__pycache__/", "*.pyc", ".next/", ".nuxt/", ".cache/",
                  "coverage/", "dist/", "build/", "target/", ".gradle/", ".vs/", ".idea/", "*.log", ".DS_Store",
                  "Thumbs.db")
UNITY_EXCLUDES = ("/Library/", "/Temp/", "/Logs/", "/obj/", "/UserSettings/")
MAX_INITIAL_FILES = 5000
MAX_INITIAL_BYTES = 200 * 1024 * 1024
SKIP_SCAN = {"node_modules", ".venv", "venv", "__pycache__", "Library", "dist", "build", "target", ".git"}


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


def git_dir(root: Path) -> Path:
    """The Git directory of a working tree: .git itself, or the folder a .git file points to
    (linked worktrees and submodules). Read from disk so hooks need no Git process."""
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
    output = _git(root, "rev-parse", "--absolute-git-dir")
    return Path(os.fsdecode(output.stdout.strip()))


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


def _system_folders() -> list[Path]:
    names = [os.environ.get(key) for key in ("WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData")]
    folders = [Path(name) for name in names if name]
    if os.name != "nt":
        folders += [Path(name) for name in ("/bin", "/etc", "/usr", "/var", "/opt", "/System", "/Library")]
    return folders


def app_scratch(folder: Path) -> bool:
    """A folder an app creates for chats that are not opened on a project (Codex: ~/Documents/Codex/...)."""
    try:
        scratch = (Path.home() / "Documents" / "Codex").resolve()
        return folder.resolve().is_relative_to(scratch)
    except (OSError, RuntimeError):
        return False


def initialize_blocker(path: Path) -> str | None:
    """Why a folder must not get an automatic local repository, or None when it can."""
    try:
        folder = path.resolve()
    except (OSError, RuntimeError):
        return f"{path} cannot be resolved."
    if not folder.is_dir():
        return f"{folder} is not a folder."
    if app_scratch(folder):
        return (f"{folder} is the app's scratch folder for this chat, not a project. Work in the project's own "
                "folder instead.")
    if find_repository(folder):
        return f"{folder} already belongs to a Git repository."
    home = Path.home().resolve()
    if folder.parent == folder or folder == home or home.is_relative_to(folder):
        return f"{folder} is a drive root or your home folder. Open the project folder itself."
    if any(folder == item or folder.is_relative_to(item) for item in _system_folders()):
        return f"{folder} is a system folder."
    if disabled(folder):
        return f"Universal Dev Kit is turned off for {folder}."
    children = child_repositories(folder)
    if children:
        shown = ", ".join(child.name for child in children[:5])
        return (f"{folder} groups several projects that already have Git ({shown}). Work inside one of them, or ask "
                "the user which folder this change belongs to.")
    return None


def initialize(path: Path) -> Path:
    """Create a local Git repository with one snapshot commit of the existing files. Nothing is pushed."""
    root = path.resolve()
    if (root / ".git").exists():
        return root
    reason = initialize_blocker(path)
    if reason:
        raise BootstrapError(reason)
    _git(root, "init", "-q")
    try:
        exclude = root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        patterns = LOCAL_EXCLUDES + (UNITY_EXCLUDES if (root / "ProjectSettings").is_dir() else ())
        with exclude.open("a", encoding="utf-8") as stream:
            stream.write("# universal-dev-kit: generated folders kept out of the local snapshot\n")
            stream.write("\n".join(patterns) + "\n")
        names = [os.fsdecode(name) for name in
                 _git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.split(b"\0") if name]
        size = sum((root / name).stat().st_size for name in names if (root / name).is_file())
        if len(names) > MAX_INITIAL_FILES or size > MAX_INITIAL_BYTES:
            raise BootstrapError(
                f"{root} has {len(names)} files ({size // (1024 * 1024)} MB) outside the usual build folders. "
                "Ask the user which folders to leave out (a .gitignore) before creating the local repository.")
        if names:
            _git(root, "add", "-A")
            identity = _git(root, "config", "user.email", check=False).stdout.strip()
            author = [] if identity else ["-c", "user.name=Universal Dev Kit", "-c", "user.email=udk@localhost"]
            _git(root, *author, "commit", "-q", "-m", "Snapshot of the project before Universal Dev Kit tasks")
    except Exception:
        shutil.rmtree(root / ".git", ignore_errors=True)
        raise
    return root


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    if check and result.returncode:
        detail = os.fsdecode(result.stderr).strip()
        raise BootstrapError(f"Git {' '.join(args)} failed: {detail or result.returncode}")
    return result


def config() -> dict:
    try:
        value = json.loads((consent.home() / "config.json").read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(value: dict) -> Path:
    path = consent.home() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def disabled(root: Path) -> bool:
    if any((root / name).exists() for name in OPT_OUT):
        return True
    resolved = os.path.normcase(str(root.resolve()))
    return any(isinstance(item, str) and os.path.normcase(str(Path(item).expanduser().resolve())) == resolved
               for item in config().get("disabled_repos", []))


def owned(root: Path) -> bool:
    """A repository without a remote is local work. Otherwise its owner must be configured."""
    remotes = _git(root, "remote", "-v", check=False).stdout.decode("utf-8", "replace")
    urls = {line.split()[1] for line in remotes.splitlines() if len(line.split()) >= 2}
    if not urls:
        return True
    owners = [owner.casefold() for owner in config().get("owners", []) if isinstance(owner, str) and owner]
    for url in urls:
        match = re.search(r"[:/]([^/:]+)/[^/]+?(?:\.git)?/?$", url)
        if match and match.group(1).casefold() in owners:
            return True
    return False


def keep_local(root: Path) -> bool:
    """Hide the kit's files from Git in repositories the user does not own."""
    if owned(root):
        return False
    exclude = Path(os.fsdecode(_git(root, "rev-parse", "--git-path", "info/exclude").stdout.strip()))
    exclude = exclude if exclude.is_absolute() else root / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    current = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    missing = [line for line in LOCAL_PATHS if line not in current.splitlines()]
    if missing:
        prefix = "" if not current or current.endswith("\n") else "\n"
        exclude.write_text(current + prefix + "# universal-dev-kit (local only)\n" + "\n".join(missing) + "\n",
                           encoding="utf-8")
    return True


def _dirty(root: Path) -> list[str]:
    output = _git(root, "status", "--porcelain", "-z", "--untracked-files=all").stdout
    names = []
    for entry in output.split(b"\0"):
        if len(entry) > 3:
            name = os.fsdecode(entry[3:])
            if not name.startswith((".universal-dev-kit/", "openspec/", "fast-track/")):
                names.append(name)
    return names


def prepare_branch(root: Path, task: str, *, carry: bool = False, enabled: bool = True) -> str | None:
    """Put each task on its own branch. Uncommitted work needs the user's decision first."""
    if not enabled:
        return None
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    if head.returncode:
        return None  # No commit yet: there is nothing to branch from.
    current = _git(root, "branch", "--show-current", check=False).stdout.decode().strip()
    target = f"udk/{task}"
    if current == target:
        return target
    dirty = _dirty(root)
    if dirty and not carry:
        shown = ", ".join(dirty[:8]) + (" ..." if len(dirty) > 8 else "")
        raise BootstrapError(
            f"The worktree has uncommitted changes ({shown}). Ask the user whether to stash them, "
            "carry them into the task branch (rerun start with --carry-changes), or stop."
        )
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{target}", check=False).returncode == 0:
        raise BootstrapError(f"Branch {target} already exists. Ask the user whether to reuse it or pick a new task ID.")
    _git(root, "switch", "-c", target)
    return target


def _scripts(package: dict) -> dict:
    scripts = package.get("scripts")
    return scripts if isinstance(scripts, dict) else {}


NODE_RUNNERS = ("pnpm", "npm", "yarn", "bun")


def _node_runner(root: Path, package: dict) -> str:
    """The user's configured runner, then the project's packageManager field, then its lockfile, else pnpm."""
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
    return "pnpm"


def detect_checks(root: Path) -> dict:
    """Propose verification commands from the project's own build and test entry points."""
    commands: list[dict] = []
    notes: list[str] = []

    def add(name: str, argv: list[str]) -> None:
        if name not in {command["id"] for command in commands}:
            commands.append({"id": name, "argv": argv})

    package_file = root / "package.json"
    if package_file.is_file():
        try:
            package = json.loads(package_file.read_text(encoding="utf-8-sig"))
        except ValueError:
            package = {}
        package = package if isinstance(package, dict) else {}
        scripts = _scripts(package)
        runner = _node_runner(root, package)
        for script, check in (("build", "build"), ("typecheck", "typecheck"), ("lint", "lint"), ("test", "test"),
                              ("test:smoke", "smoke"), ("test:e2e", "browser")):
            if script in scripts and not str(scripts[script]).startswith("echo \"Error: no test"):
                add(check, [runner, "run", script])
    if (root / "pyproject.toml").is_file() or (root / "setup.cfg").is_file() or (root / "pytest.ini").is_file() \
            or (root / "tests").is_dir():
        python = "python"
        text = (root / "pyproject.toml").read_text(encoding="utf-8", errors="replace") \
            if (root / "pyproject.toml").is_file() else ""
        if "pytest" in text or (root / "pytest.ini").is_file() or (root / "conftest.py").is_file():
            add("test", [python, "-m", "pytest", "-q"])
        elif (root / "tests").is_dir() and any((root / "tests").glob("test_*.py")):
            add("test", [python, "-m", "unittest", "discover", "-s", "tests"])
        if "ruff" in text:
            add("lint", ["ruff", "check", "."])
    if (root / "Cargo.toml").is_file():
        add("build", ["cargo", "build"])
        add("test", ["cargo", "test"])
    if (root / "go.mod").is_file():
        add("build", ["go", "build", "./..."])
        add("test", ["go", "test", "./..."])
    solutions = sorted(root.glob("*.sln")) + sorted(root.glob("*.slnx"))
    if solutions and not (root / "ProjectSettings").is_dir():
        add("build", ["dotnet", "build", solutions[0].name])
        add("test", ["dotnet", "test", solutions[0].name])
    profile = "default"
    if (root / "ProjectSettings" / "ProjectVersion.txt").is_file():
        profile = "unity"
        notes.append("Unity project: configure compile and edit-mode with the project's Unity editor path "
                     "(for example Unity.exe -batchmode -projectPath . -runTests -testPlatform EditMode).")
    elif {"build", "test", "smoke"} <= {command["id"] for command in commands}:
        profile = "web"
    if not commands:
        notes.append("No build or test entry point found. Propose a minimal test or smoke check for the changed "
                     "code in the approval package. Docs or config-only changes may use a lint or parse check.")
    return {"commands": commands, "manual": [], "profile_hint": profile, "notes": notes}


def write_checks(root: Path, proposal: dict, *, overwrite: bool = False) -> bool:
    path = root / CHECKS
    if path.exists() and not overwrite:
        try:
            current = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError:
            current = None
        if not (isinstance(current, dict) and not current.get("commands")):
            return False
    if not proposal["commands"]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"commands": proposal["commands"], "manual": proposal.get("manual", [])}
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


