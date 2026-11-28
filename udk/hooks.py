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
    ".universal-dev-kit/install.json",
    ".universal-dev-kit/sources.lock.json",
    ".universal-dev-kit/THIRD_PARTY_NOTICES.md",
    ".agents/skills/universal-dev-kit",
    ".claude/skills/universal-dev-kit",
    ".codex/hooks.json",
    ".claude/settings.json",
    ".agents/hooks.json",
)


def _context(payload: dict, fallback: Path) -> Path:
    workspaces = payload.get("workspacePaths") or []
    return Path(payload.get("cwd") or (workspaces[0] if workspaces else fallback))


def _paths(host: str, payload: dict, fallback: Path) -> list[Path]:
    cwd = _context(payload, fallback)
    if host == "codex":
        patch = (payload.get("tool_input") or {}).get("command") or ""
        names = CODEX_PATH.findall(patch)
    elif host == "claude":
        details = payload.get("tool_input") or {}
        names = [details.get("file_path") or details.get("notebook_path")]
    else:
        names = [(payload.get("toolCall") or {}).get("args", {}).get("TargetFile")]
    return [(cwd / name).resolve() for name in names if name]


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
    if not paths and phase in {"idle", "clarify", "done"}:
        return _deny(host, "Start or approve the task before editing product files.")

    for path in paths:
        if not path.is_relative_to(root):
            continue
        if any(path.is_relative_to(root / protected) for protected in PROTECTED):
            return _deny(host, "Edit the Dev Kit tooling and project hook configuration from your own terminal.")
        if active and spec and path.is_relative_to(spec) and path.suffix.lower() == ".md":
            continue
        if phase in {"idle", "done"}:
            return _deny(host, "Start a task and have its specification approved before editing product files.")
        if phase == "clarify":
            return _deny(host, "The specification is awaiting approval. Continue editing only the active specification.")
    return allow


def _stop(host: str, root: Path, payload: dict, state: dict) -> dict:
    allow = {"decision": "allow"} if host == "antigravity" else {}
    if payload.get("stop_hook_active") or not state.get("needs_verification"):
        return allow
    if host == "antigravity":
        if payload.get("fullyIdle") is not True or payload.get("terminationReason") != "model_stop":
            return allow
        # The native event has no stop_hook_active flag. Limit feedback to one per task/session.
        key = hashlib.sha256(f"{payload.get('conversationId')}:{state['task']}".encode()).hexdigest()
        git_path = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--git-path", f"universal-dev-kit/{key}.reminder"],
            text=True,
        ).strip()
        reminder = root / git_path
        reminder.parent.mkdir(parents=True, exist_ok=True)
        try:
            reminder.touch(exist_ok=False)
        except FileExistsError:
            return allow
    return {
        "decision": "continue" if host == "antigravity" else "block",
        "reason": (
            "Universal Dev Kit has no current successful verification for this task. "
            "Run python .universal-dev-kit/devkit.py verify, use its actual exit status, "
            "and report any missing manual checks."
        ),
    }


def handle(host: str, event: str, root: Path, payload: dict) -> dict:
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
