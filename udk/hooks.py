"""Translate the three native apps' hooks into the shared workflow."""

import hashlib
import re
import subprocess
from pathlib import Path

from .workflow import WorkflowError, status

CODEX_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)
HOSTS = ("codex", "claude", "antigravity")
PROTECTED = (
    ".universal-dev-kit/devkit.py",
    ".universal-dev-kit/udk",
    ".universal-dev-kit/vendor",
    ".universal-dev-kit/templates",
    ".universal-dev-kit/checks.json",
    ".universal-dev-kit/capabilities.json",
    ".universal-dev-kit/install.json",
    ".universal-dev-kit/cache",
    ".universal-dev-kit/sources.lock.json",
    ".universal-dev-kit/THIRD_PARTY_NOTICES.md",
    ".agents/skills/universal-dev-kit",
    ".claude/skills/universal-dev-kit",
    ".codex/hooks.json",
    ".claude/settings.json",
    ".agents/hooks.json",
    ".git",
)


def _context(payload: dict, fallback: Path) -> Path:
    payload = _object(payload)
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        return Path(cwd)
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list):
        for path in workspaces:
            if isinstance(path, str) and path:
                return Path(path)
    return fallback


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _paths(host: str, payload: dict, fallback: Path) -> list[Path]:
    cwd = _context(payload, fallback)
    if host == "codex":
        details = _object(payload.get("tool_input"))
        patches = [details[key] for key in ("command", "patch") if key in details]
        if any(not isinstance(patch, str) for patch in patches):
            return []
        names = [name for patch in patches for name in CODEX_PATH.findall(patch.replace("\r\n", "\n"))]
        if "file_path" in details:
            names.append(details["file_path"])
    elif host == "claude":
        details = _object(payload.get("tool_input"))
        names = [details[key] for key in ("file_path", "notebook_path") if key in details]
    else:
        details = _object(_object(payload.get("toolCall")).get("args"))
        names = [details[key] for key in ("TargetFile", "Path") if key in details]
    if any(not isinstance(name, str) or not name.strip() or "\0" in name for name in names):
        return []
    try:
        base = fallback / cwd
        return [(base / name).resolve() for name in names]
    except (OSError, ValueError, RuntimeError):
        return []


def _deny(host: str, reason: str) -> dict:
    if host == "antigravity":
        return {"decision": "deny", "reason": reason}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _pre_tool_use(host: str, root: Path, payload: dict, state: dict) -> dict:
    allow = {"decision": "allow"} if host == "antigravity" else {}
    paths = _paths(host, payload, root)
    phase = state["phase"]
    spec = (root / state["spec"]).resolve() if state.get("spec") else None
    active = phase in {"clarify", "approved", "verified"}
    if not paths:
        return _deny(host, "The edit hook could not determine its destination. Use an edit tool that reports the target file.")

    for path in paths:
        if not path.is_relative_to(root):
            continue
        evidence = root / ".git/universal-dev-kit/evidence"
        if phase in {"approved", "verified"} and path != evidence and path.is_relative_to(evidence):
            continue
        if any(path.is_relative_to(root / protected) for protected in PROTECTED):
            return _deny(host, "Edit the Dev Kit tooling and project hook configuration from your own terminal.")
        if active and spec:
            if path == spec and not spec.is_dir():
                continue
            if spec.is_dir() and path != spec and path.is_relative_to(spec) and (
                path.suffix.lower() == ".md" or path in (spec / "trace.json", spec / ".openspec.yaml")
            ):
                continue
        if phase in {"idle", "done"}:
            return _deny(host, "Start a task and have its specification approved before editing product files.")
        if phase == "clarify":
            return _deny(host, "The specification is awaiting approval. Continue editing only the active specification.")
        if state.get("kind") in {"research", "review"}:
            return _deny(host, "This is a read-only task. Use the task evidence location for notes and reports.")
    return allow


def _stop(host: str, root: Path, payload: dict, state: dict) -> dict:
    allow = {"decision": "allow"} if host == "antigravity" else {}
    if payload.get("stop_hook_active") or not state.get("needs_verification"):
        return allow
    if host == "antigravity":
        if payload.get("fullyIdle") is not True or payload.get("terminationReason") not in ("model_stop", "NO_TOOL_CALL"):
            return allow
        continuation = payload.get("continuationActive")
        if continuation is True or (continuation is not False and not _legacy_reminder(root, payload, state)):
            return allow
    return {
        "decision": "continue" if host == "antigravity" else "block",
        "reason": (
            "Universal Dev Kit has no current successful verification for this task. "
            "Run python .universal-dev-kit/devkit.py verify, use its actual exit status, "
            "and report any missing manual checks."
        ),
    }


def _legacy_reminder(root: Path, payload: dict, state: dict) -> bool:
    # Older Antigravity payloads lack a continuation flag. Nudge once per conversation and task.
    conversation = payload.get("conversationId")
    if not isinstance(conversation, str) or not conversation:
        return False
    key = hashlib.sha256(f"{conversation}:{state['task']}".encode()).hexdigest()
    try:
        git_path = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--git-path", f"universal-dev-kit/{key}.reminder"],
            encoding="utf-8", stderr=subprocess.DEVNULL,
        ).strip()
        reminder = root / git_path
        reminder.parent.mkdir(parents=True, exist_ok=True)
        reminder.touch(exist_ok=False)
    except (OSError, UnicodeError, subprocess.CalledProcessError):
        return False
    return True


def _prompt(host: str, payload: dict) -> dict:
    if host == "antigravity" and payload.get("invocationNum", 0) != 0:
        return {}
    message = (
        "For project changes, read the Universal Dev Kit skill and run "
        "python .universal-dev-kit/devkit.py status. Start or resume the task and "
        "follow its current phase, including interactive user approval before product edits."
    )
    if host == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": message}}


def handle(host: str, event: str, root: Path, payload: dict) -> dict:
    if not isinstance(payload, dict):
        return _deny(host, "Expected a native edit payload.") if event == "pre-tool-use" else {}
    if event == "prompt":
        return _prompt(host, payload)
    if host == "antigravity" and event == "stop" and payload.get("fullyIdle") is not True:
        return {"decision": "allow"}
    try:
        state = status(root)
    except WorkflowError as exc:
        if event == "pre-tool-use":
            return _deny(host, f"Cannot determine the current workflow state: {exc}")
        return {"decision": "allow"} if host == "antigravity" else {}
    if event == "pre-tool-use":
        return _pre_tool_use(host, root, payload, state)
    return _stop(host, root, payload, state)
