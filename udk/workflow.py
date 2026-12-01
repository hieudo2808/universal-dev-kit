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
import time
import sys
from uuid import uuid4

from . import bootstrap, consent, policy


CHECKS = policy.CHECKS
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


class NoRepository(WorkflowError):
    """The folder is not inside a Git repository."""


def root_from(path: Path) -> Path:
    if bootstrap.find_repository(path) is None:
        raise NoRepository(f"No Git repository at {Path(path).resolve()}. Run devkit commands from the project "
                           "folder; start creates a local repository there if it has none.")
    return Path(os.fsdecode(_git(path, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()


def _state_path(root: Path) -> Path:
    # The state is per worktree, so it lives in the worktree's own Git directory.
    try:
        return bootstrap.git_dir(root.resolve()) / STATE
    except bootstrap.BootstrapError as error:
        raise WorkflowError(str(error)) from error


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
    root = root.resolve()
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
            if ignore_progress and name in ("tasks.md", "change.md"):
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


def _digest(path: Path, state: dict, content: bytes | None) -> str | None:
    spec = _spec_digest(path)
    if spec is None:
        return None
    digest = hashlib.sha256()
    _add(digest, spec.encode("ascii"))
    _add(digest, json.dumps([state["task"], state["spec"], state.get("task_instance")]).encode("utf-8"))
    settings = policy.dimensions(state)
    if "components" not in state and settings["profile"] == "default":
        settings.pop("components")  # Preserve approval for existing default-profile tasks.
    if state.get("fast_track"):
        settings["fast_track"] = True
    _add(digest, json.dumps(settings, sort_keys=True).encode("utf-8"))
    _add(digest, b"missing checks" if content is None else b"checks\0" + content)
    return digest.hexdigest()


def _inspect(root: Path, state: dict, content: bytes | None) -> dict:
    issues = []
    settings = policy.dimensions(state)
    try:
        checks = policy.verification_config(content, state)
    except policy.PolicyError as error:
        checks = None
        issues.append(str(error))
    spec_state = {**settings, "legacy_spec_allowed": "components" not in state,
                  "fast_track": bool(state.get("fast_track"))}
    spec = policy.specification(_spec_path(root, state["spec"]), config=checks, state=spec_state)
    baseline = policy.BASELINE_CHECKS.get(settings["kind"])
    if baseline and checks and _baseline_signature(state, checks) != state.get("baseline_check", {}).get("signature"):
        issues.append(f"Capture the '{baseline[0]}' result with 'baseline' before approval.")
    spec["issues"].extend(issues)
    return {**settings, **spec, "checks": checks}


def _require_valid(root: Path, state: dict, content: bytes | None) -> dict:
    assessed = _inspect(root, state, content)
    if assessed["issues"]:
        raise WorkflowError("Specification or check policy incomplete:\n- " + "\n- ".join(assessed["issues"]))
    return assessed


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


def _snapshot(root: Path, exclude: str | None = None, *, config=CURRENT_CONFIG,
              exclude_checks: bool = True, details: dict | None = None) -> dict[str, str | None]:
    root = root.resolve()
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD", missing_head=True).strip()
    ignored = [os.fsencode(exclude)] if exclude else []
    if exclude and exclude_checks:
        ignored.append(os.fsencode(CHECKS.as_posix()))
    specs = [".", *(f":(top,exclude,literal){os.fsdecode(name)}" for name in ignored)]
    flags = ["--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=none"]
    digest = hashlib.sha256()
    if exclude is None:
        _add(digest, head)
    elif head:
        # A commit that changes only the nominated spec does not change the approval baseline.
        tree = _git(root, "ls-tree", "-r", "-z", head.decode("ascii")).split(b"\0")[:-1]
        for entry in tree:
            name = entry.split(b"\t", 1)[1]
            if all(name != path and not name.startswith(path + b"/") for path in ignored):
                _add(digest, entry)
    # Git records the staged blobs. Hash the actual contents of modified and untracked worktree files.
    staged = _git(root, "diff", "--cached", "--raw", "--no-abbrev", "-z", *flags, "--", *specs)
    _add(digest, staged)
    if details is not None:
        entries = iter(staged.split(b"\0")[:-1])
        for entry, name in zip(entries, entries):
            details[os.fsdecode(name)] = entry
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
            content = b"gitlink\0" + _git(path, "rev-parse", "--verify", "HEAD").strip()
        else:
            content = _file_digest(path) if path.is_file() or path.is_symlink() else b"deleted"
        _add(digest, content)
        if details is not None:
            name = os.fsdecode(name)
            details[name] = details.get(name, b"") + b"\0" + content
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
    actual = _digest(spec, state, _config(root))
    approved = state.get("approved")
    result = state.get("verification")
    settings = policy.dimensions(state)
    response = {**settings, "phase": "clarify", "task": state["task"], "spec": state["spec"],
                "message": "Awaiting approval of the specification.", "verification": None,
                "pending_manual": [], "needs_verification": False, "pending_evidence": [],
                "legacy_spec": spec.is_file(),
                "fast_track": bool(state.get("fast_track")), "baseline_check": state.get("baseline_check"),
                "approval_source": None, "pending_request": _public_pending(state),
                "session": state.get("session")}
    if result is not None:
        response["verification"] = {"commit": result["commit"], "snapshot": result["snapshot"], "current": False,
                                    "id": result.get("id"), "spec": result.get("spec"),
                                    "checks": result.get("checks", {}),
                                    "log_directory": result.get("log_directory")}
    signed = actual is not None and actual == approved and consent.valid(state.get("approval"), digest=actual)
    if not signed:
        if actual is None:
            response["message"] = "Write the specification before requesting approval."
        elif approved is not None and actual == approved:
            response["message"] = "The approval record is missing or was not signed by this user. Request approval again."
        elif approved is not None:
            response["message"] = "The specification or check policy changed. Review it and approve it again."
        return response
    response["approval_source"] = state["approval"].get("source")

    response.update(phase="approved", message=state.get("verification_error", "Approved. Run verification."))
    if result is None:
        response["needs_verification"] = bool(state.get("verification_error")) or (
            _baseline(root, state)["snapshot"] != state["baseline"]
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
    assessed = _inspect(root, state, _config(root))
    missing = _evidence_issues(root, state, assessed)
    response["pending_evidence"] = missing
    response["evidence"] = state.get("evidence", {})
    completion = state.get("complete")
    if (not missing and isinstance(completion, dict) and completion.get("receipt") == result.get("id")
            and completion.get("manual") == sorted(result["manual"])):
        accepted = set(completion["manual"])
        mapped = {name: sorted(accepted.intersection(req["manual"]))
                  for name, req in assessed["requirements"].items() if req["manual"]}
        response.update(phase="done", message="Task complete with current verification.", pending_manual=[],
                        accepted_manual=completion["manual"], accepted_manual_by_requirement=mapped)
    return response


def tamper_events(root: Path) -> list[dict]:
    """Blocked attempts to touch UDK internals since the active task started."""
    state = _read_state(_state_path(root))
    if not state:
        return []
    audit = _state_path(root).parent / "audit.jsonl"
    events = []
    try:
        lines = audit.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            events.append({"command": "unreadable audit entry", "at": 0})
            continue
        if isinstance(event, dict) and event.get("tamper") and event.get("at", 0) >= state.get("started_at", 0):
            events.append(event)
    return events


def status(root: Path, *, light: bool = False) -> dict:
    """Describe the task using the current spec and worktree, without writing state.

    ``light`` answers the phase without running Git to check verification freshness: an approved
    task with a completion record is reported as done, otherwise as approved. Hooks that run before
    every tool call use it; anything that decides on verification uses the full form.
    """
    state = _read_state(_state_path(root))
    if not light or state is None:
        return _describe(root, state)
    spec = _spec_path(root, state["spec"])
    actual = _digest(spec, state, _config(root))
    settings = policy.dimensions(state)
    phase = "clarify"
    if actual is not None and actual == state.get("approved") and consent.valid(state.get("approval"), digest=actual):
        phase = "done" if isinstance(state.get("complete"), dict) else "approved"
    return {**settings, "phase": phase, "task": state["task"], "spec": state["spec"],
            "session": state.get("session"), "pending_request": _public_pending(state)}


def validate(root: Path) -> dict:
    """Report draft validation issues and the links between its tasks and requirements."""
    state = _require_state(_state_path(root))
    assessed = _inspect(root, state, _config(root))
    return {**_describe(root, state), "valid": not assessed["issues"], "issues": assessed["issues"],
            "requirements": assessed["requirements"], "tasks": assessed["tasks"]}


def _baseline(root: Path, state: dict) -> dict:
    return _snapshot(root, exclude=state["spec"])


def start(root: Path, task: str, spec: str, *, kind=None, risk=None, profile=None,
          components=(), fast_track=None) -> dict:
    """Record the worktree before implementation. The spec can be written afterward."""
    if not TASK_ID.fullmatch(task):
        raise WorkflowError("Task ID must start with a letter or digit and use only letters, digits, hyphens, or underscores.")
    path = _state_path(root)
    relative = _spec_path(root, spec).relative_to(root.resolve()).as_posix()
    requested = {key: value for key, value in (("kind", kind), ("risk", risk), ("profile", profile))
                 if value is not None}
    if components:
        requested["components"] = list(components)
    try:
        settings = policy.dimensions(requested)
    except policy.PolicyError as error:
        raise WorkflowError(str(error)) from error
    if fast_track and (settings["risk"] != "low" or settings["kind"] not in ("feature", "bugfix", "refactor")):
        raise WorkflowError("Fast Track is only available for low risk feature, bugfix, and refactor tasks.")
    with _lock(path):
        state = _read_state(path)
        if state is not None:
            current = _describe(root, state)
            if state["task"] == task and state["spec"] == relative:
                for key, value in requested.items():
                    if current[key] != value:
                        raise WorkflowError(f"Active task {task} uses {key} {current[key]}, requested {value}.")
                if fast_track is not None and bool(state.get("fast_track")) != fast_track:
                    raise WorkflowError(f"Active task {task} fast-track setting does not match the request.")
                return current
            if current["phase"] != "done":
                raise WorkflowError(f"Task {state['task']} is still active in this worktree.")
        dirty = {}
        baseline = _snapshot(root, exclude=relative, details=dirty)
        fingerprints = {name: _worktree_file(root.resolve() / name) for name in dirty}
        state = {"schema": 1, "task": task, "spec": relative, "task_instance": uuid4().hex, **settings,
                 "baseline": baseline["snapshot"], "baseline_commit": baseline["commit"],
                 "baseline_files": fingerprints,
                 "fast_track": bool(fast_track), "started_at": time.time()}
        _write_state(path, state)
        return _describe(root, state)


def _approval_digest(root: Path, state: dict) -> str:
    spec = _spec_path(root, state["spec"])
    content = _config(root)
    actual = _digest(spec, state, content)
    if actual is None:
        raise WorkflowError("The specification is missing or empty.")
    _require_valid(root, state, content)
    if actual != _digest(spec, state, _config(root)):
        raise WorkflowError("The specification or check policy changed during validation. Review it again.")
    return actual


def pending_approval(root: Path, task: str, *, with_context: bool = False) -> str | tuple[str, str, str]:
    state = _require_state(_state_path(root))
    if state["task"] != task:
        raise WorkflowError(f"Active task is {state['task']}, not {task}.")
    digest = _approval_digest(root, state)
    _require_approval_baseline(root, state)
    return (digest, state["task"], state["spec"]) if with_context else digest


def _require_approval_baseline(root: Path, state: dict) -> None:
    if state.get("approved") is None and _baseline(root, state)["snapshot"] != state["baseline"]:
        raise WorkflowError("The worktree changed outside the specification and checks policy before approval. Restore the baseline first.")


def approve(root: Path, task: str, *, expected: str | None = None, source: str | None = None,
            detail: str | None = None, grant: dict | None = None) -> dict:
    """Approve the exact spec, task dimensions and verification configuration.

    ``source`` records who approved: ``chat`` (the host's prompt hook saw the user's
    reply), ``terminal`` (an interactive confirmation), or ``self`` (an agent's
    Fast Track self-approval, limited in scope at verification time). A ``chat``
    approval also needs the pending request from ``request_approval`` and the signed
    grant that ``grant_from_prompt`` issues after reading the user's reply.
    """
    if source not in consent.SOURCES:
        raise WorkflowError("Approval needs a source: chat, terminal, or self.")
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        if source == "self" and not _self_approvable(state):
            raise WorkflowError("Only low-risk Fast Track feature, bugfix, and refactor tasks can be self-approved. "
                                "Use request-approval and wait for the user's reply.")
        if expected is not None and _digest(_spec_path(root, state["spec"]), state, _config(root)) != expected:
            raise WorkflowError("The specification or check policy changed during confirmation. Review it and try again.")
        actual = _approval_digest(root, state)
        if expected is not None and actual != expected:
            raise WorkflowError("The specification or check policy changed during confirmation. Review it and try again.")
        if source == "chat":
            pending = state.get("pending")
            if (not isinstance(pending, dict) or pending.get("kind") != "approve" or
                    pending.get("token") != actual or
                    not consent.valid(grant, kind=GRANT, token=actual, at=pending.get("at"))):
                raise WorkflowError("A chat approval must come from the user's reply, recorded by the prompt hook. "
                                    "Run request-approval and wait for the user.")
        prior = state.get("approved")
        current = state.get("approval") if isinstance(state.get("approval"), dict) else {}
        upgrade = current.get("source") == "self" and source != "self"
        if prior == actual and consent.valid(current, digest=actual) and not upgrade:
            return _describe(root, state)
        _require_approval_baseline(root, state)
        state["approved"] = actual
        state["approval"] = consent.sign({"digest": actual, "source": source, "detail": detail or "",
                                          "at": consent.now()})
        for key in ("verification", "evidence", "complete", "verification_error", "pending"):
            state.pop(key, None)
        _write_state(path, state)
        return _describe(root, state)


GRANT = "prompt-grant"


def _self_approvable(state: dict) -> bool:
    return (bool(state.get("fast_track")) and state.get("risk") == "low" and
            state.get("kind", "feature") in ("feature", "bugfix", "refactor"))


def _public_pending(state: dict) -> dict | None:
    pending = state.get("pending")
    if not isinstance(pending, dict):
        return None
    return {key: pending.get(key) for key in ("kind", "code", "label")}


def request_approval(root: Path, task: str) -> dict:
    """Record the exact package the user is about to approve in chat."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        digest = _approval_digest(root, state)
        _require_approval_baseline(root, state)
        current = state.get("approval") if isinstance(state.get("approval"), dict) else {}
        if (state.get("approved") == digest and consent.valid(current, digest=digest) and
                current.get("source") != "self"):
            return _describe(root, state)
        state["pending"] = {"kind": "approve", "token": digest, "code": consent.code(digest),
                            "label": f"approval of {state['spec']} and its verification policy",
                            "at": consent.now(), "session": state.get("session")}
        _write_state(path, state)
        return _describe(root, state)


def request_confirmation(root: Path, token: str, label: str, *, any_session: bool = False) -> dict:
    """Ask the user to confirm an exact record (manual checks, human review) in chat.

    The reply must come from the chat that owns the task, except for a takeover, which the user
    confirms from the chat that wants the task.
    """
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        state["pending"] = {"kind": "confirm", "token": token, "code": consent.code(token),
                            "label": label, "at": consent.now(),
                            "session": None if any_session else state.get("session")}
        _write_state(path, state)
        return _describe(root, state)


def confirmed(root: Path, token: str) -> bool:
    state = _read_state(_state_path(root)) or {}
    return any(consent.valid(record, token=token) for record in state.get("confirmations", []))


def _drop_pending(path: Path) -> None:
    with _lock(path):
        state = _require_state(path)
        state.pop("pending", None)
        _write_state(path, state)


def claim(root: Path, session: str | None) -> str | None:
    """Bind the active task to the chat that first runs a devkit command for it. Return the owner."""
    path = _state_path(root)
    if not session or not path.exists():
        return None
    with _lock(path):
        state = _read_state(path)
        if state is None:
            return None
        if not state.get("session") and _describe(root, state)["phase"] != "done":
            state["session"] = session
            _write_state(path, state)
        return state.get("session")


def release(root: Path, task: str) -> dict:
    """Unbind the task so the next chat that runs a devkit command for it takes it over."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        state.pop("session", None)
        state.pop("pending", None)
        _write_state(path, state)
        return _describe(root, state)


def grant_from_prompt(root: Path, prompt: object, host: str, session: str | None = None) -> dict | None:
    """Apply the user's message to a pending request. Called only by the prompt hook.

    Only a message made entirely of approval words grants it. Any other message leaves the request
    pending, so a question or a comment never approves and never silently cancels. A request from
    another chat is left alone.
    """
    path = _state_path(root)
    state = _read_state(path)
    if not state or not isinstance(state.get("pending"), dict):
        return None
    pending = state["pending"]
    owner = pending.get("session")
    if owner and session and owner != session:
        return None
    agreed = consent.affirmative(prompt, pending.get("code"))
    result = {"granted": False, "label": pending.get("label"), "code": pending.get("code"),
              "kind": pending.get("kind")}
    detail = f"{host}:{hashlib.sha256(str(prompt).encode('utf-8')).hexdigest()[:16]}"
    if not agreed:
        return result
    if pending.get("kind") == "approve":
        grant = consent.sign({"kind": GRANT, "token": pending.get("token"), "at": pending.get("at"),
                              "detail": detail})
        try:
            approve(root, state["task"], expected=pending.get("token"), source="chat", detail=detail, grant=grant)
        except WorkflowError as error:
            _drop_pending(path)
            return {**result, "error": str(error)}
        return {**result, "granted": True}
    with _lock(path):
        state = _require_state(path)
        state.pop("pending", None)
        records = [record for record in state.get("confirmations", []) if isinstance(record, dict)][-20:]
        records.append(consent.sign({"token": pending.get("token"), "source": "chat", "detail": detail,
                                     "at": consent.now()}))
        state["confirmations"] = records
        _write_state(path, state)
    return {**result, "granted": True}


def cancel(root: Path, task: str) -> dict:
    """Clear the current worktree task, preserving all project files."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        if state["task"] != task:
            raise WorkflowError(f"Active task is {state['task']}, not {task}.")
        path.unlink()
    return _describe(root, None)


def _run_checks(root: Path, commands: dict, timeout: int, log_directory: Path, output,
                *, expected_exit: int = 0) -> dict:
    log_directory.mkdir(parents=True)
    checks = {}
    for name, command in commands.items():
        print(f"Running verification command {name}: {command[0]}", file=output, flush=True)
        executable = shutil.which(command[0]) if os.name == "nt" else None
        log = log_directory / f"{len(checks) + 1}.log"
        try:
            with log.open("wb") as stream:
                result = subprocess.run([executable or command[0], *command[1:]], cwd=root, check=False,
                                        timeout=timeout, stdout=stream, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired as error:
            raise WorkflowError(f"Verification command {name} timed out after {timeout} seconds. Log: {log}") from error
        except OSError as error:
            raise WorkflowError(f"Could not start verification command {name}: {error}. Log: {log}") from error
        finally:
            if log.is_file():
                with log.open(encoding="utf-8", errors="replace") as stream:
                    encoding = getattr(output, "encoding", None) or "utf-8"
                    for line in stream:
                        output.write(line.encode(encoding, errors="replace").decode(encoding))
                output.flush()
        if result.returncode != expected_exit:
            raise WorkflowError(f"Verification command {name} exited with status {result.returncode}; "
                                f"expected {expected_exit}. Log: {log}")
        checks[name] = {"status": "passed", "exit_code": result.returncode, "log": str(log)}
    return checks


def _baseline_signature(state: dict, checks: dict) -> str:
    name, expected = policy.BASELINE_CHECKS[policy.dimensions(state)["kind"]]
    payload = [state["baseline"], name, expected, checks["commands"][name], checks["timeout"]]
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()


def capture_baseline(root: Path, *, log_output=None) -> dict:
    """Run the approved policy's reproduction or regression command at the starting product state."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        requirement = policy.BASELINE_CHECKS.get(policy.dimensions(state)["kind"])
        if requirement is None:
            raise WorkflowError("Only bugfix and refactor tasks require a baseline check.")
        before = _baseline(root, state)
        if before["snapshot"] != state["baseline"]:
            raise WorkflowError("Restore the starting product baseline before capturing the check.")
        config = _config(root)
        try:
            checks = policy.verification_config(config, state)
        except policy.PolicyError as error:
            raise WorkflowError(str(error)) from error
        spec = _spec_path(root, state["spec"])
        raw_spec = _spec_digest(spec, ignore_progress=False)
        name, expected_exit = requirement
        location = path.parent / "checks" / uuid4().hex
        results = _run_checks(root, {name: checks["commands"][name]}, checks["timeout"], location,
                              sys.stdout if log_output is None else log_output, expected_exit=expected_exit)
        if before != _baseline(root, state) or _config(root) != config or _spec_digest(spec, ignore_progress=False) != raw_spec:
            raise WorkflowError("The worktree, specification, or checks changed during baseline capture.")
        state["baseline_check"] = {"signature": _baseline_signature(state, checks), "check": name, **results[name]}
        _write_state(path, state)
        return _describe(root, state)


def verify(root: Path, *, log_output=None) -> dict:
    """Run every approved check and save evidence for the exact source and plan it checked."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        spec = _spec_path(root, state["spec"])
        config = _config(root)
        approved = state.get("approved")
        if approved is None or _digest(spec, state, config) != approved:
            raise WorkflowError("Approve the current specification and check policy before running verification.")
        for key in ("verification", "evidence", "complete", "verification_error"):
            state.pop(key, None)
        _write_state(path, state)
        try:
            assessed = _require_valid(root, state, config)
            if unchecked := [key for key, checked in assessed["tasks"].items() if not checked]:
                raise WorkflowError(f"Complete the unchecked tasks before verifying: {', '.join(unchecked)}.")
            if assessed["kind"] in ("research", "review") and _baseline(root, state)["snapshot"] != state["baseline"]:
                raise WorkflowError(f"The product changed during this read-only {assessed['kind']} task.")
            if (state.get("approval") or {}).get("source") == "self":
                _require_fast_track_scope(root, state, config)
            checked = assessed["checks"]
            id_ = uuid4().hex
            log_directory = path.parent / "checks" / id_
            started_files = {}
            before = _snapshot(root, config=config, details=started_files)
            raw_spec = _spec_digest(spec, ignore_progress=False)
            if _digest(spec, state, _config(root)) != approved:
                raise WorkflowError("The specification or checks changed before verification started. Approve them again.")
            checks = _run_checks(root, checked["commands"], checked["timeout"], log_directory,
                                 sys.stdout if log_output is None else log_output)
            finished_files = {}
            after = _snapshot(root, details=finished_files)
            if after != before or _spec_digest(spec, ignore_progress=False) != raw_spec:
                changed = sorted(name for name in started_files.keys() | finished_files.keys()
                                 if started_files.get(name) != finished_files.get(name))
                if _config(root) != config:
                    changed.append(CHECKS.as_posix())
                if _spec_digest(spec, ignore_progress=False) != raw_spec:
                    changed.append(state["spec"])
                if before["commit"] != after["commit"]:
                    changed.append("HEAD")
                detail = ", ".join(dict.fromkeys(changed))
                raise WorkflowError("The worktree, specification, or checks changed during verification."
                                    + (f" Changed: {detail}." if detail else "") + " Run verify again.")
        except WorkflowError as error:
            state["verification_error"] = str(error)
            _write_state(path, state)
            raise
        state["verification"] = {**after, "id": id_, "spec": raw_spec, "manual": checked["manual"],
                                 "checks": checks, "log_directory": str(log_directory)}
        _write_state(path, state)
        return _describe(root, state)


FAST_TRACK_LINES = 30
SENSITIVE_PATHS = (
    r"(^|/)migrations?/", r"(^|/)(auth|security|secrets?|credentials?)(/|[._-])", r"(^|/)\.env",
    r"^\.github/workflows/", r"(^|/)(package-lock\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|Cargo\.lock)$",
    r"(^|/)(openapi|swagger)[^/]*\.(ya?ml|json)$", r"\.(proto|graphql|sql)$",
)


def fast_track_changes(root: Path, state: dict) -> dict:
    """Count product lines changed since the task started, outside the spec and checks."""
    spec = state["spec"]
    excluded = [f":(top,exclude,literal){spec}", f":(top,exclude,literal){CHECKS.as_posix()}"]
    baseline = state.get("baseline_commit")
    numstat = ["diff", "--numstat", "-z", "--no-renames", "--no-ext-diff", "--no-textconv"]
    raw = _git(root, *numstat, baseline, "--", ".", *excluded) if baseline else (
        _git(root, *numstat, "--cached", "--", ".", *excluded) + _git(root, *numstat, "--", ".", *excluded))
    files: dict[str, int | None] = {}
    for entry in raw.split(b"\0"):
        if not entry.strip():
            continue
        added, removed, name = entry.split(b"\t", 2)
        count = None if added == b"-" or removed == b"-" else int(added) + int(removed)
        files[os.fsdecode(name)] = count
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--", ".", *excluded)
    for name in untracked.split(b"\0"):
        if not name:
            continue
        path = root / os.fsdecode(name)
        try:
            content = path.read_bytes()
            files[os.fsdecode(name)] = None if b"\0" in content else len(content.splitlines())
        except OSError:
            files[os.fsdecode(name)] = None
    starting = state.get("baseline_files", {})
    files = {name: count for name, count in files.items()
             if starting.get(name) is None or starting.get(name) != _worktree_file(root / name)}
    return files


def _require_fast_track_scope(root: Path, state: dict, config: bytes | None) -> None:
    try:
        settings = json.loads(config or b"{}").get("fast_track", {})
    except ValueError:
        settings = {}
    settings = settings if isinstance(settings, dict) else {}
    limit = settings.get("max_lines", FAST_TRACK_LINES)
    limit = limit if type(limit) is int and limit > 0 else FAST_TRACK_LINES
    patterns = [*SENSITIVE_PATHS, *(item for item in settings.get("sensitive", []) if isinstance(item, str))]
    files = fast_track_changes(root, state)
    problems = []
    total = sum(count or 0 for count in files.values())
    if any(count is None for count in files.values()):
        problems.append("binary or unreadable files changed")
    if total > limit:
        problems.append(f"{total} changed lines exceed the self-approval limit of {limit}")
    sensitive = sorted(name for name in files if any(re.search(pattern, name.replace("\\", "/"), re.IGNORECASE)
                                                     for pattern in patterns))
    if sensitive:
        problems.append(f"sensitive paths changed: {', '.join(sensitive)}")
    if problems:
        raise WorkflowError("This change is outside the Fast Track self-approval scope (" + "; ".join(problems) +
                            "). Run request-approval and wait for the user's reply in chat.")


def _changed_implementation(root: Path, state: dict) -> set[str]:
    baseline = state.get("baseline_commit")
    git_args = ["diff", "--name-only", "--no-ext-diff", "--no-textconv", "--no-renames",
                "--ignore-submodules=none", "-z"]
    if baseline:
        paths = _git(root, *git_args, baseline, "--", ".")
    else:
        paths = _git(root, *git_args, "--cached", "--", ".") + _git(root, *git_args, "--", ".")
        if _git(root, "rev-parse", "--verify", "--quiet", "HEAD", missing_head=True).strip():
            paths += _git(root, "ls-files", "-z", "--")
    paths += _git(root, "ls-files", "--others", "--exclude-standard", "-z", "--")
    return {os.fsdecode(name) for name in paths.split(b"\0") if name} | state.get("baseline_files", {}).keys()


def _evidence_path(root: Path, name: str) -> Path:
    if name.startswith("@evidence/"):
        local = _state_path(root).parent / "evidence"
        if local.resolve() != local:
            raise WorkflowError("The worktree evidence directory cannot be a symbolic link.")
        return _spec_path(local, name.removeprefix("@evidence/"))
    return _spec_path(root, name)


def _worktree_file(path: Path) -> str:
    if path.is_dir() and not path.is_symlink() and (path / ".git").exists():
        return "gitlink:" + _git(path, "rev-parse", "--verify", "HEAD").strip().decode("ascii")
    return _file_digest(path).hex() if path.is_file() or path.is_symlink() else "deleted"


def _implementation_fingerprint(root: Path, name: str) -> str:
    return _worktree_file(_evidence_path(root, name))


def _review_record(root: Path, name: str, state: dict) -> tuple[dict, str]:
    path = _evidence_path(root, name)
    if not path.is_file():
        raise WorkflowError(f"Review evidence is missing: {name}.")
    try:
        content = path.read_bytes()
    except OSError as error:
        raise WorkflowError(f"Could not read review evidence {name}: {error}.") from error
    expected = state.get("verification") or {}
    try:
        record = policy.review_record(
            content,
            source_revision=expected.get("snapshot"),
            spec_digest=expected.get("spec"),
        )
    except policy.PolicyError as error:
        raise WorkflowError(f"Invalid review evidence {name}: {error}") from error
    return record, hashlib.sha256(content).hexdigest()


def _evidence_issues(root: Path, state: dict, assessed: dict) -> list[str]:
    issues = list(assessed["issues"])
    if issues:
        return issues
    evidence = state.get("evidence", {})
    obligations = dict(assessed["requirements"])
    if assessed["checks"]["review"]:
        obligations[policy.TASK_REVIEW] = {"review": True, "checks": []}
    for name, requirement in obligations.items():
        proof = evidence.get(name, {})
        if name != policy.TASK_REVIEW:
            files = proof.get("implementation", {})
            try:
                current = all(fingerprint == _implementation_fingerprint(root, file)
                              for file, fingerprint in files.items())
            except (OSError, WorkflowError):
                current = False
            if not files or not current:
                issues.append(f"Record current implementation evidence for {name}.")
            if missing := set(requirement["checks"]) - set(proof.get("checks", [])):
                issues.append(f"Link successful checks for {name}: {', '.join(sorted(missing))}.")
        if requirement["review"]:
            review = proof.get("review")
            if not review:
                issues.append(f"Record current independent review evidence for {name}.")
                continue
            try:
                record, fingerprint = _review_record(root, review["path"], state)
            except WorkflowError as error:
                issues.append(str(error))
                continue
            if review.get("fingerprint") != fingerprint or review.get("record") != record:
                issues.append(f"Record current independent review evidence for {name}.")
            elif record["verdict"] == "FAIL":
                issues.append(f"Review verdict FAIL for {name}.")
            elif assessed["risk"] == "high" and review.get("provenance") != "human-confirmed":
                issues.append(f"Get verified reviewer provenance via human review confirmation for {name}.")
    return issues


def _prepare_evidence(root: Path, state: dict, requirement: str, *, implementation=(), checks=(),
                      review=None, reviewer=None, manual=(), review_source=None) -> tuple[str, dict]:
    current = _describe(root, state)
    if current["phase"] not in ("verified", "done"):
        raise WorkflowError("Current verification is required before recording evidence.")
    assessed = _require_valid(root, state, _config(root))
    obligation = assessed["requirements"].get(requirement)
    if requirement == policy.TASK_REVIEW and assessed["checks"]["review"]:
        obligation = {"checks": [], "manual": [], "review": True}
    if obligation is None:
        raise WorkflowError(f"Unknown requirement: {requirement}.")
    if not (implementation or checks or review or manual):
        raise WorkflowError("Provide implementation paths, check IDs, manual checks, or a review artifact.")
    if requirement == policy.TASK_REVIEW and implementation:
        raise WorkflowError("Link implementation evidence to a specific requirement.")
    if set(checks) - set(obligation["checks"]):
        raise WorkflowError(f"Link only approved verification IDs for {requirement}.")
    if set(checks) - state["verification"]["checks"].keys():
        raise WorkflowError("Some verification IDs have no successful result in the current receipt.")
    if set(manual) - set(obligation["manual"]):
        raise WorkflowError(f"Link only approved manual check names for {requirement}.")
    if bool(review) != bool(reviewer) or bool(review) != bool(review_source):
        raise WorkflowError("Record the review artifact, reviewer identity, and review source together.")
    if review and (not obligation["review"] or review_source not in ("human", "session") or not reviewer.strip()):
        raise WorkflowError(f"Review evidence for {requirement} needs an approved review and a human or session identity.")
    if review and review_source == "session" and reviewer.strip().casefold() in ("self", "same", "implementer", "agent"):
        raise WorkflowError("Record the identity of an independent reviewer session.")
    changed = _changed_implementation(root, state) if implementation else set()
    spec_path = _spec_path(root, state["spec"])
    files = {}
    read_only = assessed["kind"] in ("research", "review")
    starting = state.get("baseline_files", {})
    for name in implementation:
        path = _evidence_path(root, name)
        if name.startswith("@evidence/"):
            if not read_only or not path.is_file():
                raise WorkflowError(f"Only existing research and review reports can be linked from @evidence: {name}.")
        elif path.is_relative_to(spec_path) or (read_only and not path.is_file()):
            raise WorkflowError(f"Use a changed implementation path or an existing research or review artifact: {name}.")
        fingerprint = _worktree_file(path)
        if not read_only:
            relative = path.relative_to(root.resolve()).as_posix()
            if relative not in changed or starting.get(relative) == fingerprint:
                raise WorkflowError(f"Use a changed implementation path: {name}.")
        files[name] = fingerprint
    prior = state.get("evidence", {}).get(requirement, {})
    record = dict(prior)
    record["implementation"] = {**prior.get("implementation", {}), **files}
    record["checks"] = sorted(set(prior.get("checks", ())) | set(checks))
    record["manual"] = sorted(set(prior.get("manual", ())) | set(manual))
    if review:
        review_data, fingerprint = _review_record(root, review, state)
        if review_data["reviewer_identity"] != reviewer.strip():
            raise WorkflowError("Declared reviewer identity does not match the structured review record.")
        if review_data["reviewer_provenance"]["source"] != review_source:
            raise WorkflowError("Declared review source does not match the structured review record.")
        record["review"] = {
            "path": review,
            "reviewer": reviewer.strip(),
            "source": review_source,
            "provenance": "declared",
            "record": review_data,
            "fingerprint": fingerprint,
        }
    token_data = [state["verification"]["id"], requirement, record]
    token = hashlib.sha256(json.dumps(token_data, sort_keys=True).encode("utf-8")).hexdigest()
    return token, record


def pending_evidence(root: Path, requirement: str, *, with_context: bool = False, **fields) -> str | tuple[str, str, str]:
    state = _require_state(_state_path(root))
    token, _ = _prepare_evidence(root, state, requirement, **fields)
    return (token, state["task"], state["spec"]) if with_context else token


def record_evidence(root: Path, requirement: str, *, expected: str | None = None,
                    human_confirmed: bool = False, **fields) -> dict:
    """Link implementation and review artifacts to a named requirement and the current receipt."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        token, record = _prepare_evidence(root, state, requirement, **fields)
        if expected is not None and expected != token:
            raise WorkflowError("The verification or evidence changed during confirmation. Review it again.")
        if fields.get("review_source") == "human" and fields.get("review"):
            if not human_confirmed or expected is None:
                raise WorkflowError("Human review requires interactive confirmation of this record.")
            record["review"]["provenance"] = "human-confirmed"
        records = state.setdefault("evidence", {})
        if records.get(requirement) != record:
            records[requirement] = record
            state.pop("complete", None)
            _write_state(path, state)
        return _describe(root, state)


def _completion_token(root: Path, state: dict, attestations: tuple[str, ...]) -> str:
    current = _describe(root, state)
    if current["phase"] not in ("verified", "done"):
        raise WorkflowError("Current verification is required before completing the task.")
    if current["pending_evidence"]:
        raise WorkflowError("Verification evidence is incomplete:\n- " + "\n- ".join(current["pending_evidence"]))
    expected = set(state["verification"]["manual"])
    provided = set(attestations)
    if current["phase"] != "done" or provided:
        if provided - expected:
            raise WorkflowError(f"Unknown manual checks: {', '.join(sorted(provided - expected))}.")
        if expected - provided:
            raise WorkflowError(f"Manual checks still awaiting confirmation: {', '.join(sorted(expected - provided))}.")
    payload = [state["verification"]["id"], state.get("evidence"), sorted(provided)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def pending_completion(root: Path, attestations: tuple[str, ...] = (),
                       *, with_context: bool = False) -> str | tuple[str, str, str]:
    state = _require_state(_state_path(root))
    token = _completion_token(root, state, attestations)
    return (token, state["task"], state["spec"]) if with_context else token


def complete(root: Path, attestations: tuple[str, ...] = (), *, expected: str | None = None) -> dict:
    """Record completion only with current approvals, mapped checks, and manual acceptance."""
    path = _state_path(root)
    with _lock(path):
        state = _require_state(path)
        token = _completion_token(root, state, attestations)
        if expected is not None and token != expected:
            raise WorkflowError("The verification or evidence changed during confirmation. Confirm completion again.")
        current = _describe(root, state)
        if current["phase"] == "done":
            return current
        state["complete"] = {"receipt": state["verification"]["id"], "manual": sorted(set(attestations))}
        _write_state(path, state)
        return _describe(root, state)
