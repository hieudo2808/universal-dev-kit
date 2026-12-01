"""Translate the native apps' hooks into the shared workflow."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import bootstrap, consent
from .workflow import WorkflowError, claim, grant_from_prompt, status

CODEX_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)
HOSTS = ("codex", "claude", "antigravity")
KIT = Path(__file__).resolve().parent.parent
# Project files that change how the apps run hooks or grant permissions, and Git's own data.
PROTECTED = (
    ".codex/hooks.json",
    ".codex/config.toml",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".agents/hooks.json",
    ".agents/plugins",
    ".udk-off",
    ".universal-dev-kit/disabled",
    ".git",
)
SHELL_TOOLS = {
    "claude": {"Bash", "PowerShell"},
    "codex": {"Bash", "shell", "exec_command", "local_shell", "unified_exec", "shell_command"},
    "antigravity": {"run_command"},
}
# Fields that may carry the user's own message. Claude Code and Codex send "prompt"; Antigravity
# documents "lastUserInput" among the common fields of every hook payload.
PROMPT_FIELDS = ("prompt", "lastUserInput", "userInput", "userMessage")
# Fields that identify the chat: Claude Code and Codex send "session_id", Antigravity "conversationId".
SESSION_FIELDS = ("session_id", "sessionId", "conversationId")
DEVKIT_COMMAND = re.compile(r"devkit\.py[\"']?\s+([a-z][a-z-]*)")
# Commands that change the task. Another chat may still read status, validate, or ask for a takeover.
OWNER_COMMANDS = {"approve", "request-approval", "self-approve", "baseline", "verify", "evidence",
                  "complete", "archive", "cancel"}
MAX_TRACKED_CHANGES = 5000
# A shell command that starts by changing folder: cd "D:\x"; ... / Set-Location x / pushd x.
LEADING_CD = re.compile(r"""^\s*(?:cd|chdir|pushd|Set-Location|sl)\s+(?:/d\s+)?(?:-LiteralPath\s+|-Path\s+)?"""
                        r"""(?:"([^"]+)"|'([^']+)'|([^\s;&|]+))""", re.IGNORECASE)
# Internals the agent must never touch: state, signatures, the key, the audit log, hook entry points.
INTERNAL = re.compile(
    r"universal-dev-kit[/\\]+(?:state|secret|audit|confirm)|\.universal-dev-kit[/\\]+secret|"
    r"\bUDK_HOME\b|\bfrom\s+udk\b|\bimport\s+udk\b|\budk[./\\](?:workflow|consent|hooks|bootstrap)\b|"
    r"grant_from_prompt|devkit\.py[\"']?\s+hook\b|runpy|importlib",
    re.IGNORECASE,
)
SEGMENT = re.compile(r"&&|\|\||;|\||\n")
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
REDIRECT = re.compile(r"(?<![0-9&<>=-])>{1,2}\|?(?!&)\s*(?!/dev/null\b|\$null\b|nul\b|NUL\b)\S")
WRITERS = re.compile(
    r"^\s*(?:sudo\s+)?(?:rm|mv|cp|touch|truncate|dd|install|ln|rmdir|mkdir|chmod|chown|tee|patch|unzip|tar)\b|"
    r"\b(?:sed|perl)\b[^\n]*\s-[a-zA-Z]*i|\btee\b|"
    r"\b(?:Set-Content|Add-Content|Out-File|New-Item|Remove-Item|Move-Item|Copy-Item|Rename-Item|Clear-Content|"
    r"Expand-Archive|WriteAllText|WriteAllBytes)\b|"
    r"\bgit\s+(?:apply|am|restore|clean|reset\s+--hard|checkout\s+(?:\S+\s+)?--\s|stash\s+(?:pop|apply)|"
    r"cherry-pick|merge|rebase|revert|mv|rm|update-index)\b|"
    r"\b(?:npm|pnpm|yarn|bun)\s+(?:install|i|add|remove|uninstall|update|upgrade|up)\b|"
    r"\b(?:del|erase|copy|move|ren|rename|xcopy|robocopy)\s",
    re.IGNORECASE,
)
INLINE = re.compile(r"\b(?:python3?|py|node|deno|bun|ruby|perl|php|pwsh|powershell)\b[^\n]*\s(?:-c|-e|-r|--eval|-Command)\s",
                    re.IGNORECASE)
INLINE_WRITE = re.compile(r"open\s*\(|write|unlink|remove|rename|rmtree|shutil|copyfile|mkdir|\.touch\(|"
                          r"fs\.|Set-Content|Out-File", re.IGNORECASE)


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


def session_of(payload: dict) -> str | None:
    for field in SESSION_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value:
            return value
    return None


def _cd_target(command: str, base: Path) -> Path | None:
    match = LEADING_CD.match(command)
    if not match:
        return None
    folder = Path(next(group for group in match.groups() if group))
    return folder if folder.is_absolute() else base / folder


def _target(host: str, payload: dict, workspace: Path) -> Path | None:
    """Where this tool call acts: the edited file, or the folder a shell command changes to."""
    command = _shell_command(host, payload)
    if command is not None:
        return _cd_target(command, workspace)
    paths = _paths(host, payload, workspace)
    return paths[0] if paths else None


def _no_git_reason(workspace: Path) -> str:
    return (f"{workspace} has no Git repository yet. Start a task from this folder with {cli()} start ...: it "
            "creates a local repository with a snapshot of the current files (no remote, nothing is pushed). "
            "Answer directly if no change is needed.")


def _outside_repository(host: str, payload: dict, place: Path | None) -> dict:
    """A tool call that touches no Git repository. Gate it only inside a workspace that can get one."""
    workspace = _context(payload, Path.cwd()).resolve()
    if bootstrap.find_repository(workspace) or bootstrap.initialize_blocker(workspace):
        return _no_objection(host)
    command = _shell_command(host, payload)
    if command is not None:
        if place is not None and not place.resolve().is_relative_to(workspace):
            return _no_objection(host)
        decision, _ = shell_verdict(command, "idle", None)
        return _deny(host, _no_git_reason(workspace)) if decision != "allow" else _no_objection(host)
    if place is None:
        return _deny(host, "The edit hook could not determine its destination. Use an edit tool that reports the target file.")
    if place.resolve().is_relative_to(workspace):
        return _deny(host, _no_git_reason(workspace))
    return _no_objection(host)


def _child_repositories(payload: dict) -> list[Path]:
    workspace = _context(payload, Path.cwd())
    roots = []
    for child in bootstrap.child_repositories(workspace):
        root = repository(child)
        if root is not None:
            roots.append(root)
    return roots


def _foreign(state: dict, session: str | None) -> bool:
    """The active task belongs to another chat in this worktree."""
    owner = state.get("session")
    return bool(owner and session and owner != session and state.get("phase") not in ("idle", "done"))


def _foreign_reason(state: dict) -> str:
    return (f"Task {state.get('task')} in this repository belongs to another chat. Tell the user, and ask "
            f"whether to wait for that chat or move the task here with {cli()} takeover {state.get('task')}.")


def cli() -> str:
    script = KIT / "devkit.py"
    return f'python "{script.as_posix()}"'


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


def _allow(host: str) -> dict:
    """Let a Stop or another non-gating event proceed."""
    return {"decision": "allow"} if host == "antigravity" else {}


def _no_objection(host: str) -> dict:
    """A tool call UDK does not block. Leave the decision to the host's own permission settings.

    Antigravity's docs disagree on "allow": the docs bundled with IDE 1.107 say it auto-allows the
    call, the online docs say it defers to the default policy and add "auto_approve" for that.
    Until real payloads settle it, UDK answers "ask", which follows the user's "Always Allow" choices.
    """
    return {"decision": "ask"} if host == "antigravity" else {}


def _tool_name(host: str, payload: dict) -> object:
    if host == "antigravity":
        return _object(payload.get("toolCall")).get("name")
    return payload.get("tool_name")


def _shell_command(host: str, payload: dict) -> str | None:
    if _tool_name(host, payload) not in SHELL_TOOLS.get(host, ()):
        return None
    if host == "antigravity":
        details = _object(_object(payload.get("toolCall")).get("args"))
        command = details.get("CommandLine", details.get("command"))
    else:
        details = _object(payload.get("tool_input"))
        command = details.get("command", details.get("cmd"))
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if not isinstance(command, str):
        return ""
    if host == "codex" and "*** Begin Patch" in command:
        return None  # apply_patch delivered through the shell tool. Check its paths instead.
    return command


def shell_verdict(command: str, phase: str, kind: str | None) -> tuple[str, str | None]:
    """Return (decision, reason). Decisions: allow, deny, tamper."""
    if INTERNAL.search(command):
        return "tamper", ("This command touches Universal Dev Kit internals (state, signatures, key, audit "
                          "log, or hook entry points). Use the documented devkit.py commands instead.")
    writing = phase in ("approved", "verified") and kind not in ("research", "review")
    if writing:
        return "allow", None
    for segment in SEGMENT.split(command):
        if not segment.strip():
            continue
        if re.search(r"devkit\.py[\"']?\s+(?!hook\b)[a-z]", segment):
            continue
        bare = QUOTED.sub("''", segment)
        inline = INLINE.search(segment) and INLINE_WRITE.search(segment)
        if REDIRECT.search(bare) or WRITERS.search(bare) or inline:
            if phase in ("idle", "done"):
                reason = ("Shell commands cannot change files before a task is approved. Start a task with "
                          f"{cli()} start ..., or answer directly if no change is needed.")
            elif phase == "clarify":
                reason = ("The specification is awaiting approval. Edit only the active spec with the edit "
                          "tools; shell writes are blocked until the user approves.")
            else:
                reason = "This is a read-only task. Write notes to the task evidence location with the edit tools."
            return "deny", reason
    return "allow", None


def _audit(root: Path, entry: dict) -> None:
    try:
        relative = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--git-path", "universal-dev-kit/audit.jsonl"],
            stderr=subprocess.DEVNULL).decode().strip()
        path = Path(relative) if Path(relative).is_absolute() else root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": time.time(), **entry}, ensure_ascii=False) + "\n")
    except (OSError, subprocess.CalledProcessError):
        pass


def _outside_protected(path: Path, root: Path) -> bool:
    """Files outside the repository that hold the user's consent or hook setup."""
    guarded = [consent.home(), Path.home() / ".codex" / "hooks.json", Path.home() / ".codex" / "config.toml",
               Path.home() / ".claude" / "settings.json"]
    if not root.is_relative_to(KIT) and not KIT.is_relative_to(root):
        guarded.append(KIT)
    return any(path == item or path.is_relative_to(item) for item in guarded)


def _pre_tool_use(host: str, root: Path, payload: dict, state: dict) -> dict:
    allow = _no_objection(host)
    session = session_of(payload)
    command = _shell_command(host, payload)
    if command is not None and DEVKIT_COMMAND.search(command) and session and not state.get("session"):
        try:
            state = {**state, "session": claim(root, session)}
        except (WorkflowError, OSError):
            pass
    foreign = _foreign(state, session)
    phase = "idle" if foreign else state["phase"]
    if command is not None:
        if foreign and any(name in OWNER_COMMANDS for name in DEVKIT_COMMAND.findall(command)):
            return _deny(host, _foreign_reason(state))
        decision, reason = shell_verdict(command, phase, state.get("kind"))
        if foreign and decision == "deny":
            reason = _foreign_reason(state)
        if decision != "allow":
            _audit(root, {"event": "deny", "tamper": decision == "tamper", "tool": _tool_name(host, payload),
                          "command": command[:500], "phase": phase})
            return _deny(host, reason)
        if host == "antigravity":  # Its PostToolUse payload does not name the tool, so audit here.
            _audit(root, {"event": "shell", "tool": _tool_name(host, payload), "command": command[:500],
                          "phase": phase})
        return allow
    paths = _paths(host, payload, root)
    spec = (root / state["spec"]).resolve() if state.get("spec") else None
    active = phase in {"clarify", "approved", "verified"}
    if not paths:
        return _deny(host, "The edit hook could not determine its destination. Use an edit tool that reports the target file.")

    for path in paths:
        if _outside_protected(path, root):
            _audit(root, {"event": "deny", "tamper": True, "tool": payload.get("tool_name"), "path": str(path)})
            return _deny(host, "This file holds the user's consent key or hook setup. Leave it to the user.")
        if not path.is_relative_to(root):
            continue
        evidence = root / ".git/universal-dev-kit/evidence"
        if phase in {"approved", "verified"} and path != evidence and path.is_relative_to(evidence):
            continue
        if any(path.is_relative_to(root / protected) for protected in PROTECTED):
            _audit(root, {"event": "deny", "tamper": path.is_relative_to(root / ".git"),
                          "tool": payload.get("tool_name"), "path": str(path)})
            return _deny(host, "This file controls hooks, permissions, or Git data. Leave changes to it to the user.")
        if active and path == root / ".universal-dev-kit/checks.json":
            continue  # Covered by the approval digest: any change needs approval again.
        if active and spec:
            if path == spec and not spec.is_dir():
                continue
            if spec.is_dir() and path != spec and path.is_relative_to(spec) and (
                path.suffix.lower() == ".md" or path in (spec / "trace.json", spec / ".openspec.yaml")
            ):
                continue
        if foreign:
            return _deny(host, _foreign_reason(state))
        if phase in {"idle", "done"}:
            return _deny(host, "Start a task and have its specification approved before editing product files. "
                               f"Run {cli()} status, then start a Fast Track or OpenSpec task.")
        if phase == "clarify":
            return _deny(host, "The specification is awaiting approval. Continue editing only the active specification.")
        if state.get("kind") in {"research", "review"}:
            return _deny(host, "This is a read-only task. Use the task evidence location for notes and reports.")
    return allow


def _git_path(root: Path, name: str) -> Path:
    relative = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--git-path", name],
                                       stderr=subprocess.DEVNULL).decode().strip()
    return Path(relative) if Path(relative).is_absolute() else root / relative


def _changes(root: Path) -> dict[str, str] | None:
    """Changed and untracked files with their size and modification time, or None if unknown."""
    try:
        output = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-z", "--no-renames",
                                 "--untracked-files=all"], capture_output=True, check=False)
    except OSError:
        return None
    entries = [entry for entry in output.stdout.split(bytes(1)) if len(entry) > 3]
    if output.returncode or len(entries) > MAX_TRACKED_CHANGES:
        return None
    result = {}
    for entry in entries:
        name = os.fsdecode(entry[3:])
        try:
            info = (root / name).stat()
            result[name] = f"{info.st_size}:{info.st_mtime_ns}"
        except OSError:
            result[name] = "missing"
    return result


def _turn_file(root: Path, session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return _git_path(root, f"universal-dev-kit/turns/{key}.json")


def remember_turn(root: Path, session: str | None) -> None:
    """Record the worktree when the user sends a message, so Stop can see what this turn changed."""
    try:
        changes = _changes(root)
        path = _turn_file(root, session)
        if changes is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(changes), encoding="utf-8")
    except (OSError, subprocess.CalledProcessError):
        pass


def _covered(name: str, root: Path, state: dict, foreign: bool) -> bool:
    phase = state["phase"]
    if foreign:
        return False
    if phase in ("approved", "verified"):
        return state.get("kind") not in ("research", "review")
    if phase != "clarify" or not state.get("spec"):
        return False
    path = (root / name).resolve()
    spec = (root / state["spec"]).resolve()
    return path == spec or path.is_relative_to(spec) or path == (root / ".universal-dev-kit/checks.json").resolve()


def unapproved_changes(root: Path, payload: dict, state: dict) -> list[str]:
    """Files this turn changed that no approved task covers. Each change is reported once."""
    session = session_of(payload)
    try:
        path = _turn_file(root, session)
        before = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.CalledProcessError):
        return []
    now = _changes(root)
    if not isinstance(before, dict) or now is None:
        return []
    foreign = _foreign(state, session)
    changed = sorted(name for name, mark in now.items()
                     if before.get(name) != mark and not _covered(name, root, state, foreign))
    if changed:
        try:
            path.write_text(json.dumps(now), encoding="utf-8")
        except OSError:
            pass
    return changed


def _stop_children(host: str, payload: dict) -> dict:
    """A workspace that groups several repositories: check each one this turn could have changed."""
    if host == "antigravity" and payload.get("fullyIdle") is not True:
        return {"decision": "allow"}
    for child in _child_repositories(payload):
        try:
            state = status(child)
        except WorkflowError:
            continue
        changed = unapproved_changes(child, payload, state)
        if changed:
            return _unapproved_reply(host, child, state, changed)
    return _allow(host)


def _unapproved_reply(host: str, root: Path, state: dict, changed: list[str]) -> dict:
    shown = ", ".join(changed[:10]) + (" ..." if len(changed) > 10 else "")
    _audit(root, {"event": "unapproved-change", "files": changed[:50], "phase": state["phase"]})
    return {
        "decision": "continue" if host == "antigravity" else "block",
        "reason": (f"Universal Dev Kit: these files in {root.name} changed during this turn without an approved "
                   f"task: {shown}. If you changed them, undo the change or start a task and ask for approval. "
                   "If they are build or test output, suggest adding them to .gitignore. If the user changed them, "
                   "say so."),
    }


def _stop(host: str, root: Path, payload: dict, state: dict) -> dict:
    allow = _allow(host)
    changed = unapproved_changes(root, payload, state)
    if changed:
        return _unapproved_reply(host, root, state, changed)
    if _foreign(state, session_of(payload)):
        return allow
    if payload.get("stop_hook_active") or not state.get("needs_verification"):
        return allow
    if host == "antigravity":
        if payload.get("fullyIdle") is not True or payload.get("terminationReason") not in ("model_stop", "NO_TOOL_CALL"):
            return allow
        continuation = payload.get("continuationActive")
        if continuation is True or (continuation is not False and not _remind_once(root, payload, state)):
            return allow
    return {
        "decision": "continue" if host == "antigravity" else "block",
        "reason": (
            "Universal Dev Kit has no current successful verification for this task. "
            f"Commit the work, run {cli()} verify, use its actual exit status, "
            "and report any missing manual checks."
        ),
    }


def _remind_once(root: Path, payload: dict, state: dict) -> bool:
    # Antigravity's Stop payload has no flag for "already continued", so nudge once per conversation and task.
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


NEXT_STEP = {
    "idle": "No active task. Answer questions directly. Before changing files, classify the request and start a task.",
    "clarify": "A task is being specified. Finish the spec, run validate, then request-approval and wait for the user.",
    "approved": "The task is approved. Implement the plan, tick tasks, commit, then verify.",
    "verified": "Verification passed. Record evidence, then complete and archive.",
    "done": "The task is complete. Archive it, or start a new task for further changes.",
}


def _workspace_note(payload: dict) -> str | None:
    workspace = _context(payload, Path.cwd())
    children = _child_repositories(payload)
    if children:
        names = ", ".join(child.name for child in children[:8])
        return (f"This workspace groups several Git projects ({names}). Run devkit commands inside the project "
                "you change; edits are checked against the repository that contains each file.")
    try:
        if not bootstrap.initialize_blocker(workspace.resolve()):
            return ("This folder has no Git repository yet. Before the first change, start a task here: start "
                    "creates a local repository (no remote, nothing is pushed).")
    except OSError:
        return None
    return None


def _guidance(root: Path | None, host: str | None = None, session: str | None = None,
              payload: dict | None = None) -> str:
    lines = [f"Universal Dev Kit is active. Follow the universal-dev-kit skill. CLI: {cli()} (run it from the repository)."]
    if root is None:
        note = _workspace_note(payload or {})
        return " ".join([lines[0], note] if note else lines)
    try:
        current = status(root)
    except (WorkflowError, OSError):
        current = None
    if current and _foreign(current, session):
        lines.append(_foreign_reason(current))
    elif current:
        task = f" {current['task']}" if current.get("task") else ""
        lines.append(f"Current phase: {current['phase'].upper()}{task}. {NEXT_STEP.get(current['phase'], '')}")
        if current.get("pending_request"):
            pending = current["pending_request"]
            lines.append(f"Waiting for the user to confirm {pending['label']} (code {pending['code']}). "
                         "Only a reply made of approval words, such as 'duyệt' or 'đồng ý', confirms it.")
    lines.append("Run devkit.py status for details; use devkit.py commands, never edit its state files.")
    return " ".join(lines)


def _grant_message(result: dict | None) -> str | None:
    if not result:
        return None
    if result.get("granted"):
        return (f"UDK: the user's message confirmed {result['label']} (code {result['code']}). "
                "The confirmation is recorded; continue with the next step.")
    if result.get("error"):
        return (f"UDK: the user agreed, but {result['label']} could not be recorded: {result['error']} "
                "Fix the cause and request it again.")
    return (f"UDK: the user's message is not an approval of {result['label']}, so the request is still pending. "
            "Treat the message as feedback: answer it, or revise and request approval again. Do not proceed.")


def _context_reply(host: str, event: str, text: str) -> dict:
    if host == "antigravity":
        return {"injectSteps": [{"ephemeralMessage": text}]}
    name = "SessionStart" if event == "session-start" else "UserPromptSubmit"
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}


def user_message(host: str, payload: dict) -> str | None:
    """The user's own text for this turn, or None when the host did not send it."""
    if host == "antigravity" and payload.get("invocationNum", 0) != 0:
        return None  # Later model calls in the same turn repeat the turn's input; only the first counts.
    for field in PROMPT_FIELDS:
        if isinstance(payload.get(field), str):
            return payload[field]
    return None


def _prompt(host: str, root: Path | None, payload: dict) -> dict:
    if host == "antigravity" and payload.get("invocationNum", 0) != 0:
        return {}
    grant = None
    session = session_of(payload)
    text = user_message(host, payload)
    if root is not None:
        remember_turn(root, session)
    else:
        for child in _child_repositories(payload):
            remember_turn(child, session)
    if root is not None and text is not None:
        # Without the user's text the pending request stays as it is.
        try:
            grant = grant_from_prompt(root, text, host, session)
        except (WorkflowError, OSError):
            grant = None
    message = _grant_message(grant)
    guidance = _guidance(root, host, session, payload)
    text = guidance if not message else message + " " + guidance
    return _context_reply(host, "prompt", text)


def _post_tool_use(host: str, root: Path, payload: dict) -> dict:
    command = _shell_command(host, payload)
    if command:
        try:
            phase = status(root)["phase"]
        except WorkflowError:
            phase = "unknown"
        _audit(root, {"event": "shell", "tool": _tool_name(host, payload), "command": command[:500],
                      "phase": phase})
    return {}


def repository(path: Path) -> Path | None:
    try:
        output = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                                capture_output=True, check=False)
    except OSError:
        return None
    if output.returncode:
        return None
    root = Path(os.fsdecode(output.stdout.rstrip(b"\r\n"))).resolve()
    return None if bootstrap.disabled(root) else root


def handle(host: str, event: str, root: Path | None, payload: dict) -> dict:
    """Answer one native hook event. ``root`` is None outside an enabled Git repository."""
    if not isinstance(payload, dict):
        return _deny(host, "Expected a native edit payload.") if event == "pre-tool-use" else {}
    if event == "prompt":
        return _prompt(host, root, payload)
    if event == "session-start":
        return _context_reply(host, event, _guidance(root, host, session_of(payload), payload))
    if event == "pre-tool-use":
        workspace = _context(payload, Path.cwd())
        place = _target(host, payload, workspace)
        if place is not None:
            found = bootstrap.find_repository(place)
            if found is None or root is None or found.resolve() != root:
                root = repository(found) if found else None
        if root is None:
            return _outside_repository(host, payload, place)
    if root is None and event == "stop":
        return _stop_children(host, payload)
    if root is None:
        return _allow(host) if host == "antigravity" else {}
    if event == "post-tool-use":
        return _post_tool_use(host, root, payload)
    if host == "antigravity" and event == "stop" and payload.get("fullyIdle") is not True:
        return {"decision": "allow"}
    try:
        state = status(root)
    except WorkflowError as exc:
        if event == "pre-tool-use":
            return _deny(host, f"Cannot determine the current workflow state: {exc}")
        return _allow(host)
    if event == "pre-tool-use":
        return _pre_tool_use(host, root, payload, state)
    return _stop(host, root, payload, state)
