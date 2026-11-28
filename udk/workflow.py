"""The worktree-local task and verification state shared by all agent hosts."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import tempfile


CHECKS = Path(".universal-dev-kit/checks.json")
STATE = "universal-dev-kit/state.json"
CURRENT_CONFIG = object()
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
TASK_CHECKBOX = re.compile(rb"^([ \t]*(?:[-+*]|[0-9]+[.)])[ \t]+)\[[ xX]\]", re.MULTILINE)


class WorkflowError(Exception):
    """A workflow transition could not be made safely."""


def _git(root: Path, *args: str, missing_head: bool = False) -> bytes:
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except OSError as error:
        raise WorkflowError(f"Could not run Git: {error}") from error
    if result.returncode == 0 or (missing_head and result.returncode == 1):
        return result.stdout
    detail = os.fsdecode(result.stderr).strip()
    raise WorkflowError(f"Git {' '.join(args)} failed: {detail or result.returncode}")


def root_from(path: Path) -> Path:
    return Path(os.fsdecode(_git(path, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()


def _state_path(root: Path) -> Path:
    path = _git(root, "rev-parse", "--git-path", STATE).rstrip(b"\r\n")
    return root / os.fsdecode(path)


def _read_state(path: Path) -> dict | None:
    try:
        state = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise WorkflowError(f"Invalid workflow state at {path}.") from error
    if (not isinstance(state, dict) or state.get("schema") != 1 or
            not all(isinstance(state.get(key), str) for key in ("task", "spec", "baseline"))):
        raise WorkflowError(f"Invalid workflow state at {path}.")
    return state


@contextmanager
def _lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise WorkflowError("Another workflow command is updating this worktree.") from error
        yield


def _write_state(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as temp:
        draft = Path(temp.name)
        try:
            json.dump(state, temp)
            temp.close()
            draft.replace(path)
        finally:
            draft.unlink(missing_ok=True)


def _spec_path(root: Path, spec: str) -> Path:
    relative = Path(spec.replace("\\", "/"))
    if (not relative.parts or relative.is_absolute() or PureWindowsPath(spec).drive or
            ".." in relative.parts or any(part.lower() == ".git" for part in relative.parts) or
            any(any(char in part for char in ':<>"|?*\0') or part.endswith((" ", "."))
                for part in relative.parts)):
        raise WorkflowError("The specification must be a repository-relative file or directory.")
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root):
        raise WorkflowError("The specification cannot traverse a symbolic link or leave the repository.")
    checks = root / CHECKS
    if checks.is_relative_to(path) or path.is_relative_to(checks):
        raise WorkflowError("The specification cannot include the verification configuration.")
    return path


def _add(digest, value: bytes) -> None:
    digest.update(len(value).to_bytes(8, "big"))
    digest.update(value)


def _spec_digest(path: Path, ignore_progress: bool = True) -> str | None:
    if not path.exists():
        return None
    if path.is_symlink():
        raise WorkflowError(f"The specification cannot use symbolic links: {path}.")
    if path.is_file():
        content = path.read_bytes()
        return hashlib.sha256(content).hexdigest() if content.strip() else None
    if not path.is_dir():
        raise WorkflowError(f"The specification is not a file or directory: {path}.")

    digest = hashlib.sha256()
    meaningful_content = False
    for member in sorted(path.rglob("*")):
        if member.is_symlink() or member.resolve() != member:
            raise WorkflowError(f"The specification cannot use symbolic links: {member}.")
        if member.is_file():
            name = member.relative_to(path).as_posix()
            content = member.read_bytes()
            if ignore_progress and name == "tasks.md":
                # Ticking an OpenSpec task records progress, while task text remains approved.
                content = TASK_CHECKBOX.sub(rb"\1[ ]", content)
            _add(digest, name.encode("utf-8"))
            _add(digest, content)
            meaningful_content |= bool(content.strip())
    return digest.hexdigest() if meaningful_content else None


def _config(root: Path) -> bytes | None:
    try:
        return (root / CHECKS).read_bytes()
    except FileNotFoundError:
        return None


def _read_checks(content: bytes | None) -> tuple[list[list[str]], list[str], int]:
    if content is None:
        raise WorkflowError(f"Missing verification config: {CHECKS.as_posix()}.")
    try:
        raw = json.loads(content)
    except ValueError as error:
        raise WorkflowError(f"Invalid JSON in {CHECKS.as_posix()}.") from error
    if not isinstance(raw, dict):
        raise WorkflowError(f"Expected a JSON object in {CHECKS.as_posix()}.")
    commands = raw.get("commands")
    if not isinstance(commands, list) or not commands:
        raise WorkflowError(f"Configure at least one verification command in {CHECKS.as_posix()}.")
    for command in commands:
        if (not isinstance(command, list) or not command or
                any(not isinstance(arg, str) or "\0" in arg for arg in command) or not command[0].strip()):
            raise WorkflowError("Every verification command must be a nonempty array of argument strings.")
    manual = raw.get("manual", [])
    if (not isinstance(manual, list) or
            any(not isinstance(name, str) or not name.strip() or name != name.strip() for name in manual) or
            len(set(manual)) != len(manual)):
        raise WorkflowError("Manual checks must be a list of unique, nonempty names.")
    timeout = raw.get("timeout_seconds", 900)
    if type(timeout) is not int or timeout < 1:
        raise WorkflowError("timeout_seconds must be a positive whole number.")
    return commands, manual, timeout


def _file_digest(path: Path) -> bytes:
    if path.is_symlink():
        return b"link\0" + os.fsencode(os.readlink(path))
    if not path.is_file():
        raise WorkflowError(f"Cannot fingerprint a non-file Git path: {path}.")
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return b"file\0" + digest.digest()


def _snapshot(root: Path, exclude: str | None = None, *, config=CURRENT_CONFIG) -> dict[str, str | None]:
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", missing_head=True).strip()
    specs = [".", f":(top,exclude,literal){exclude}"] if exclude else ["."]
    flags = ["--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none"]
    digest = hashlib.sha256()
    if exclude is None:
        _add(digest, head)
    elif head:
        # A commit that changes only the nominated spec does not change the approval baseline.
        path = os.fsencode(exclude)
        tree = _git(root, "ls-tree", "-r", "-z", head.decode("ascii")).split(b"\0")[:-1]
        for entry in tree:
            name = entry.split(b"\t", 1)[1]
            if name != path and not name.startswith(path + b"/"):
                _add(digest, entry)
    # Git records the staged blobs. Hash the actual contents of modified and untracked worktree files.
    _add(digest, _git(root, "diff", "--cached", "--raw", "--no-abbrev", "-z", *flags, "--", *specs))
    status = _git(root, "status", "--porcelain=v2", "-z", "--ignore-submodules=none", "--", *specs)
    if re.search(rb"(?:^|\0)[12] .. S.(?:M[.U]|[.]U) ", status):
        raise WorkflowError("Verify or clean the contents of dirty submodules separately before proceeding.")
    names = _git(root, "diff", "--name-only", "-z", *flags, "--", *specs).split(b"\0")[:-1]
    names += _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", *specs).split(b"\0")[:-1]
    for name in sorted(set(names)):
        path = root / os.fsdecode(name)
        _add(digest, name)
        if path.is_dir() and not path.is_symlink() and (path / ".git").exists():
            # A clean gitlink can be checked out at a different commit from the index.
            _add(digest, b"gitlink\0" + _git(path, "rev-parse", "--verify", "HEAD").strip())
        else:
            _add(digest, _file_digest(path) if path.is_file() or path.is_symlink() else b"deleted")
    if exclude is None:
        content = _config(root) if config is CURRENT_CONFIG else config
        _add(digest, b"no checks" if content is None else b"checks\0" + content)
    return {"commit": head.decode("ascii") if head else None, "snapshot": digest.hexdigest()}


def _require_state(path: Path) -> dict:
    state = _read_state(path)
    if state is None:
        raise WorkflowError("No active task. Start a task first.")
    return state


def _describe(root: Path, state: dict | None) -> dict:
    if state is None:
        return {"phase": "idle", "task": None, "spec": None, "message": "No active task.",
                "verification": None, "pending_manual": [], "needs_verification": False}

    spec = _spec_path(root, state["spec"])
    actual = _spec_digest(spec)
    approved = state.get("approved")
    result = state.get("verification")
    response = {"phase": "clarify", "task": state["task"], "spec": state["spec"],
                "message": "Awaiting approval of the specification.", "verification": None,
                "pending_manual": [], "needs_verification": False}
    if result is not None:
        response["verification"] = {"commit": result["commit"], "snapshot": result["snapshot"], "current": False}
    if actual is None or actual != approved:
        if actual is None:
            response["message"] = "Write the specification before requesting approval."
        elif approved is not None:
            response["message"] = "The specification changed. Review it and approve it again."
        return response

    response.update(phase="approved", message=state.get("verification_error", "Approved. Run verification."))
    if result is None:
        response["needs_verification"] = bool(state.get("verification_error")) or (
            _snapshot(root, exclude=state["spec"])["snapshot"] != state["baseline"]
        )
        return response
    current = _snapshot(root)
    if result["snapshot"] != current["snapshot"] or result["spec"] != _spec_digest(spec, ignore_progress=False):
        response["message"] = "The verification result is stale. Run verification again."
        response["needs_verification"] = True
        return response
    response["verification"]["current"] = True
    response.update(phase="verified", message="Verification passed. Complete the handoff when ready.",
                    pending_manual=result["manual"])
    if state.get("complete"):
        response.update(phase="done", message="Task complete with current verification.", pending_manual=[])
    return response


def status(root: Path) -> dict:
    """Describe the task using the current spec and worktree, without writing state."""
    return _describe(root, _read_state(_state_path(root)))


def start(root: Path, task: str, spec: str) -> dict:
    """Record the worktree before implementation. The spec can be written afterward."""
    if not TASK_ID.fullmatch(task):
        raise WorkflowError("Task ID must start with a letter or digit and use only letters, digits, hyphens, or underscores.")
    path = _state_path(root)
    relative = _spec_path(root, spec).relative_to(root).as_posix()
    with _lock(path):
        state = _read_state(path)
        if state is not None:
            current = _describe(root, state)
            if state["task"] == task and state["spec"] == relative:
                return current
            if current["phase"] != "done":
                raise WorkflowError(f"Task {state['task']} is still active in this worktree.")
        state = {"schema": 1, "task": task, "spec": relative,
                 "baseline": _snapshot(root, exclude=relative)["snapshot"]}
        _write_state(path, state)
        return _describe(root, state)


def pending_approval(root: Path, task: str) -> str:
    state = _require_state(_state_path(root))
    if state["task"] != task:
        raise WorkflowError(f"Active task is {state['task']}, not {task}.")
    digest = _spec_digest(_spec_path(root, state["spec"]))
    if digest is None:
        raise WorkflowError("The specification is missing or empty.")
    return digest


def approve(root: Path, task: str, *, expected: str | None = None) -> dict:
    """Approve the active specification bytes on behalf of the terminal caller."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        actual = _spec_digest(_spec_path(root, state["spec"]))
        if actual is None:
            raise WorkflowError("The specification is missing or empty.")
        if expected is not None and actual != expected:
            raise WorkflowError("The specification changed during confirmation. Review it and try again.")
        prior = state.get("approved")
        if prior == actual:
            return _describe(root, state)
        if prior is None and _snapshot(root, exclude=state["spec"])["snapshot"] != state["baseline"]:
            raise WorkflowError("The worktree changed outside the specification before approval. Restore the baseline first.")
        state["approved"] = actual
        for key in ("verification", "complete", "verification_error"):
            state.pop(key, None)
        _write_state(path, state)
        return _describe(root, state)


def cancel(root: Path, task: str) -> dict:
    """Clear the current worktree task, preserving all project files."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        path.unlink()
    return _describe(root, None)


def _run_checks(root: Path, commands: list[list[str]], timeout: int) -> None:
    for index, command in enumerate(commands, start=1):
        print(f"Running verification command {index}: {json.dumps(command, ensure_ascii=True)}", flush=True)
        executable = shutil.which(command[0]) if os.name == "nt" else None
        try:
            result = subprocess.run([executable or command[0], *command[1:]], cwd=root, check=False,
                                    timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise WorkflowError(f"Verification command {index} timed out after {timeout} seconds.") from error
        except OSError as error:
            raise WorkflowError(f"Could not start verification command {index}: {error}") from error
        if result.returncode != 0:
            raise WorkflowError(f"Verification command {index} exited with status {result.returncode}.")


def verify(root: Path) -> dict:
    """Run the configured checks and save evidence for the exact state they checked."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        spec = _spec_path(root, state["spec"])
        approved = state.get("approved")
        if approved is None or _spec_digest(spec) != approved:
            raise WorkflowError("Approve the current specification before running verification.")
        for key in ("verification", "complete", "verification_error"):
            state.pop(key, None)
        _write_state(path, state)
        try:
            config = _config(root)
            commands, manual, timeout = _read_checks(config)
            before = _snapshot(root, config=config)
            raw_spec = _spec_digest(spec, ignore_progress=False)
            if _spec_digest(spec) != approved:
                raise WorkflowError("The specification changed before verification started. Approve it again.")
            _run_checks(root, commands, timeout)
            after = _snapshot(root)
            if after != before or _spec_digest(spec, ignore_progress=False) != raw_spec:
                raise WorkflowError("The worktree, specification, or checks changed during verification. Run verify again.")
        except WorkflowError as error:
            state["verification_error"] = str(error)
            _write_state(path, state)
            raise
        state["verification"] = {**after, "spec": raw_spec, "manual": manual}
        _write_state(path, state)
        return _describe(root, state)


def complete(root: Path, attestations: tuple[str, ...] = ()) -> dict:
    """Record completion only when automatic results and manual checks are current."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        current = _describe(root, state)
        if current["phase"] == "done":
            return current
        if current["phase"] != "verified":
            raise WorkflowError("Current verification is required before completing the task.")
        expected = set(current["pending_manual"])
        provided = set(attestations)
        if provided - expected:
            raise WorkflowError(f"Unknown manual checks: {', '.join(sorted(provided - expected))}.")
        if expected - provided:
            raise WorkflowError(f"Manual checks still awaiting confirmation: {', '.join(sorted(expected - provided))}.")
        state["complete"] = True
        _write_state(path, state)
        current.update(phase="done", message="Task complete with current verification.", pending_manual=[])
        return current
