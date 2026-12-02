"""Translate the native apps' hooks into the shared workflow."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import bootstrap, consent, workflow
from .workflow import WorkflowError, grant_from_prompt, status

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
# Workflow files UDK itself writes (specs, archives, the proposed checks). Never product changes.
WORKFLOW_FILES = ("openspec/", "fast-track/", ".universal-dev-kit/checks.json")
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
DEVKIT_COMMAND = re.compile(r"devkit\.py[\"']?\s+([a-z][a-z-]*)((?:\s+[^;&|\n]*)?)")
TASK_OPTION = re.compile(r"--task[=\s]+[\"']?([A-Za-z0-9][A-Za-z0-9_-]*)")
PROJECT_OPTION = re.compile(r"--project[=\s]+(?:\"([^\"]+)\"|'([^']+)'|(\S+))")
POSITIONAL_TASK = {"start", "approve", "request-approval", "self-approve", "cancel"}
WORKFLOW_COMMANDS = {"status", "validate", "approve", "request-approval", "self-approve", "baseline", "verify",
                     "complete", "archive", "cancel"}
COORDINATE_SECONDS = 1800  # A file another task touched this recently is worth a word before editing.
RETRY_SECONDS = 600  # A second attempt within this window goes ahead.
MAX_TRACKED = 5000
SHOWN = 10

def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _context(payload: dict, fallback: Path) -> Path:
    """The workspace the chat runs in."""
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


def session_of(payload: dict) -> str | None:
    for field in SESSION_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value:
            return value
    return None


def cli() -> str:
    return f'python "{(KIT / "devkit.py").as_posix()}"'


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


def _paths(host: str, payload: dict, base: Path) -> list[Path]:
    """Target files of an edit tool, or [] when the payload does not say."""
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
        return [(base / name).resolve() for name in names]
    except (OSError, ValueError, RuntimeError):
        return []


# ---------------------------------------------------------------------------------------------
# Replies


def _deny(host: str, reason: str) -> dict:
    if host == "antigravity":
        return {"decision": "deny", "reason": reason}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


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


def _context_reply(host: str, event: str, text: str) -> dict:
    if host == "antigravity":
        return {"injectSteps": [{"ephemeralMessage": text}]}
    name = {"session-start": "SessionStart", "prompt": "UserPromptSubmit",
            "step": "PostToolBatch" if host == "claude" else "PostToolUse"}[event]
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}


# ---------------------------------------------------------------------------------------------
# Repositories and workspaces


def repository(path: Path) -> Path | None:
    """The enabled Git working tree that contains ``path``. No Git process is started."""
    found = bootstrap.find_repository(path)
    if found is None:
        return None
    root = found.resolve()
    return None if bootstrap.disabled(root) else root


def _workspace_places(payload: dict, root: Path | None) -> list[Path]:
    """The workspace repository, the repositories a grouping workspace contains, or a workspace
    folder that has no Git yet."""
    if root is not None:
        return [root]
    workspace = _context(payload, Path.cwd())
    children = [child for child in (repository(item) for item in bootstrap.child_repositories(workspace)) if child]
    if children:
        return children
    try:
        folder = workspace.resolve()
        return [] if bootstrap.initialize_blocker(folder) else [folder]
    except OSError:
        return []


def _touched_file(session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return consent.home() / "touched" / f"{key}.json"


def _touched(session: str | None) -> list[Path]:
    try:
        return [Path(item) for item in json.loads(_touched_file(session).read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def _watched(payload: dict, root: Path | None) -> list[Path]:
    """Folders whose changes this turn are checked: the workspace places plus every repository
    the chat touched this turn through an edit tool or a shell working folder."""
    places = _workspace_places(payload, root)
    session = session_of(payload)
    for item in [*_touched(session), *_chat_repositories(session)]:
        if item not in places:
            places.append(item)
    return places


def _working_folder(host: str, payload: dict) -> Path | None:
    """The folder a shell command runs in, when the host reports it (Codex workdir, Antigravity Cwd)."""
    if host == "codex":
        folder = _object(payload.get("tool_input")).get("workdir")
    elif host == "antigravity":
        folder = _object(_object(payload.get("toolCall")).get("args")).get("Cwd")
    else:
        folder = None
    return Path(folder) if isinstance(folder, str) and folder else None


def _touch(host: str, root: Path | None, payload: dict) -> None:
    """Before a tool runs: start watching a repository it acts in that the workspace does not cover."""
    command = _shell_command(host, payload)
    if command is not None:
        folder = _working_folder(host, payload)
        targets = [folder] if folder else []
    else:
        targets = _paths(host, payload, _context(payload, Path.cwd()))
    session = session_of(payload)
    known = _watched(payload, root)
    added = []
    for target in targets:
        place = repository(target)
        if place is None or place in known or place in added:
            continue
        remember_turn(place, session)  # Baseline now, before the tool changes anything.
        added.append(place)
    if added:
        try:
            path = _touched_file(session)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps([str(item) for item in _touched(session) + added]), encoding="utf-8")
        except OSError:
            pass


def _git_file(root: Path, name: str) -> Path:
    return bootstrap.git_dir(root) / "universal-dev-kit" / name


def _tasks(place: Path) -> list[dict]:
    if not (place / ".git").exists():
        return []
    try:
        return workflow.open_tasks(place)
    except (WorkflowError, OSError):
        return []


def _chat_file(session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return consent.home() / "chats" / f"{key}.json"


def _named(session: str | None) -> dict[str, list[str]]:
    """Per repository, the tasks this chat named in devkit commands, oldest first."""
    try:
        value = json.loads(_chat_file(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    named = {}
    for folder, tasks in value.items():
        tasks = [tasks] if isinstance(tasks, str) else tasks  # One task per repository before.
        if isinstance(tasks, list):
            named[folder] = [task for task in tasks if isinstance(task, str)]
    return named


def _remember_task(place: Path, session: str | None, task: str) -> None:
    """Record that this chat named ``task`` in a devkit command in this repository."""
    path = _chat_file(session)
    value = _named(session)
    key = str(place.resolve())
    value[key] = [*(item for item in value.get(key, []) if item != task), task][-10:]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
    except OSError:
        pass


def _task_open(place: Path, task: str) -> bool:
    try:
        return (place / ".git").exists() and (workflow._base(place) / "tasks" / f"{task}.json").is_file()
    except (WorkflowError, OSError):
        return False


def _chat_repositories(session: str | None) -> list[Path]:
    """Repositories where this chat's remembered task is still open, wherever the app says the chat is."""
    if not session:
        return []
    found = []
    for folder, tasks in _named(session).items():
        place = Path(folder)
        if any(_task_open(place, task) for task in tasks):
            found.append(place)
    return found


def _own_task(place: Path, session: str | None, tasks: list[dict] | None = None) -> dict | None:
    """The task this chat works on in ``place``: of the tasks it named in devkit commands, the latest
    that is still open and not done (else the latest still open). A chat that named none has no
    task, except in an app that sends no chat ID, where the only open task is used. It guides the
    chat and routes its approvals; it never blocks another chat."""
    tasks = _tasks(place) if tasks is None else tasks
    if not session:
        unfinished = [item for item in tasks if item["phase"] != "done"]
        return unfinished[0] if len(unfinished) == 1 else None
    by_name = {item["task"]: item for item in tasks}
    named = [by_name[name] for name in reversed(_named(session).get(str(place.resolve()), [])) if name in by_name]
    return next((item for item in named if item["phase"] != "done"), named[0] if named else None)


def _state(place: Path, session: str | None = None) -> dict:
    """The light state of this chat's task in a repository; a folder without Git has no task."""
    own = _own_task(place, session)
    if own is None:
        return {"phase": "idle"}
    try:
        return status(place, light=True, task=own["task"])
    except (WorkflowError, OSError):
        return {"phase": "idle"}


def _others(place: Path, session: str | None) -> list[dict]:
    own = _own_task(place, session)
    return [item for item in _tasks(place) if item["phase"] != "done" and (own is None or item["task"] != own["task"])]


# ---------------------------------------------------------------------------------------------
# Snapshots of the worktree


def _mark(path: Path) -> str:
    try:
        info = path.stat()
        return f"{info.st_size}:{info.st_mtime_ns}"
    except OSError:
        return "missing"


def _git_snapshot(root: Path) -> dict | None:
    """HEAD and the changed or untracked files (size and modification time) in one Git call."""
    try:
        output = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v2", "-z", "--branch",
                                 "--no-renames", "--untracked-files=all"], capture_output=True, check=False)
    except OSError:
        return None
    if output.returncode:
        return None
    head, files = None, {}
    for entry in output.stdout.split(b"\0"):
        if not entry:
            continue
        text = os.fsdecode(entry)
        if text.startswith("# branch.oid "):
            head = text[len("# branch.oid "):]
        elif text[:2] in ("1 ", "u ", "? "):
            name = text[2:] if text[0] == "?" else text.split(" ", 8 if text[0] == "1" else 10)[-1]
            files[name] = _mark(root / name)
            if len(files) > MAX_TRACKED:
                return None
    return {"mode": "git", "head": head, "files": files}


def _folder_snapshot(folder: Path) -> dict | None:
    """Every file in a folder without Git, skipping generated folders."""
    files = {}
    for directory, folders, names in os.walk(folder):
        folders[:] = [name for name in folders if name not in bootstrap.SKIP_SCAN and not name.startswith(".")]
        for name in names:
            path = Path(directory, name)
            files[path.relative_to(folder).as_posix()] = _mark(path)
            if len(files) > MAX_TRACKED:
                return None
    return {"mode": "folder", "files": files}


def _snapshot(place: Path) -> dict | None:
    return _git_snapshot(place) if (place / ".git").exists() else _folder_snapshot(place)


def _turn_file(place: Path, session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    if (place / ".git").exists():
        return _git_file(place, f"turns/{key}.json")
    folder = hashlib.sha256(str(place).encode("utf-8")).hexdigest()[:16]
    return consent.home() / "turns" / f"{folder}-{key}.json"


def remember_turn(place: Path, session: str | None) -> None:
    """Record the worktree when the user sends a message: the baseline for this turn."""
    try:
        path = _turn_file(place, session)
        snapshot = _snapshot(place)
        if snapshot is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"baseline": snapshot, "reported": {}, "stopped": None}), encoding="utf-8")
    except OSError:
        pass


def _covered(name: str, place: Path, state: dict) -> bool:
    """Covered by this chat's own task."""
    if name.startswith(WORKFLOW_FILES):
        return True
    phase = state.get("phase")
    if phase not in ("clarify", "approved", "verified"):
        return False
    if phase in ("approved", "verified"):
        return state.get("kind") not in ("research", "review")
    spec = state.get("spec")
    if not spec:
        return False
    path, spec_path = (place / name).resolve(), (place / spec).resolve()
    return path == spec_path or path.is_relative_to(spec_path)


def _committed(place: Path, before: str | None, after: str | None) -> list[str]:
    """Files changed by commits made during the turn (HEAD moved)."""
    if not before or not after or before == after or "(" in before or "(" in after:
        return []
    output = subprocess.run(["git", "-C", str(place), "diff", "--name-only", "-z", "--no-renames", before, after],
                            capture_output=True, check=False)
    return [os.fsdecode(name) for name in output.stdout.split(b"\0") if name] if not output.returncode else []


def _changed(place: Path, record: dict, now: dict) -> dict[str, str]:
    """Files that differ from the turn's baseline, with their current mark."""
    baseline = record.get("baseline") or {}
    before = baseline.get("files", {})
    changed = {name: mark for name, mark in now["files"].items() if before.get(name) != mark}
    if baseline.get("mode") == "folder" and now["mode"] == "folder":
        changed.update({name: "missing" for name in before if name not in now["files"]})
    if now["mode"] == "git" and baseline.get("mode") == "git":
        for name in _committed(place, baseline.get("head"), now.get("head")):
            changed.setdefault(name, f"commit:{now.get('head')}")
    return changed


def _check(place: Path, payload: dict, *, stop: bool) -> tuple[list[str], dict]:
    """Unapproved changes since the turn began. Each step reports a change once; Stop reports the
    whole set once. Returns (files to report, state)."""
    session = session_of(payload)
    path = _turn_file(place, session)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], {}
    now = _snapshot(place)
    if not isinstance(record, dict) or now is None:
        return [], {}
    state = _state(place, session)
    others = workflow.held_by_others(place, state.get("task")) if (place / ".git").exists() else {}
    approved_others = {item["task"] for item in _others(place, session) if item["phase"] in ("approved", "verified")}
    approved = record.get("approved", {})
    pending, newly, mine = {}, {}, []
    for name, mark in _changed(place, record, now).items():
        if approved.get(name) == mark or (name in approved and mark.startswith("commit:")):
            continue  # Approved earlier in this turn and unchanged since (or committed as approved).
        holder = others.get(name)
        if holder and holder[0] in approved_others:
            newly[name] = mark  # Another chat's approved task is changing this file.
        elif _covered(name, place, state):
            newly[name] = mark
            if not holder and state.get("phase") in ("approved", "verified") and not name.startswith(WORKFLOW_FILES):
                mine.append(name)
        else:
            pending[name] = mark
    if mine and state.get("task"):
        workflow.hold(place, state["task"], mine)
    record["approved"] = {**approved, **newly}
    if stop:
        key = [[name, mark] for name, mark in sorted(pending.items())]  # JSON keeps pairs as lists.
        report = sorted(pending) if pending and record.get("stopped") != key else []
        record["stopped"] = key
    else:
        reported = record.get("reported", {})
        report = sorted(name for name, mark in pending.items() if reported.get(name) != mark)
        record["reported"] = {**reported, **pending}
    if report or newly:
        try:
            path.write_text(json.dumps(record), encoding="utf-8")
        except OSError:
            pass
    return report, state


def _change_message(place: Path, files: list[str], *, stop: bool) -> str:
    shown = ", ".join(files[:SHOWN]) + (" ..." if len(files) > SHOWN else "")
    action = ("Before finishing" if stop else "Now")
    return (f"Universal Dev Kit: these files in {place.name} changed during this turn without an approved task: "
            f"{shown}. {action}, undo the changes you made, or start a task and ask the user for approval. If they "
            "are build or test output, suggest adding them to .gitignore. If the user changed them or asked for "
            "this exact operation, say so.")


# ---------------------------------------------------------------------------------------------
# Tasks and chats


def _describe_task(item: dict) -> str:
    chat = item.get("last_chat") or {}
    who = ""
    if chat.get("host") or chat.get("chat"):
        who = f", last worked on in a {chat.get('host') or 'chat'} chat" + (f" {chat['chat'][:8]}" if chat.get("chat") else "")
    return f"{item['task']} ({item['phase'].upper()}{who})"


def _coordination_file(session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return consent.home() / "coordination" / f"{key}.json"


def _coordinate(host: str, root: Path, payload: dict, relative: str, own: dict | None) -> dict | None:
    """A file another open task changed recently: hold the first edit back once, saying which task."""
    holder = workflow.held_by_others(root, own.get("task") if own else None).get(relative)
    if not holder or time.time() - holder[1] > COORDINATE_SECONDS:
        return None
    path = _coordination_file(session_of(payload))
    try:
        warned = json.loads(path.read_text(encoding="utf-8"))
        warned = warned if isinstance(warned, dict) else {}
    except (OSError, ValueError):
        warned = {}
    key = f"{root}::{relative}"
    if time.time() - warned.get(key, 0) <= RETRY_SECONDS:
        return None  # The agent was told and tries again: go ahead.
    warned[key] = time.time()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(warned), encoding="utf-8")
    except OSError:
        pass
    task, touched = holder
    other = next((item for item in _tasks(root) if item["task"] == task), {"task": task, "phase": "open"})
    minutes = max(1, int((time.time() - touched) // 60))
    return _deny(host, f"{relative} was changed {minutes} min ago by task {_describe_task(other)}. Ask the user "
                       "whether to go ahead, wait, or leave this file to that task. If they say go ahead, retry the "
                       "edit: it goes through. Prefer small edits to rewriting the whole file, so the other "
                       "task's changes stay.")


def _no_git_reason(workspace: Path) -> str:
    return (f"{workspace} has no Git repository yet. Start a task from this folder with {cli()} start ...: it "
            "creates a local repository with a snapshot of the current files (no remote, nothing is pushed). "
            "Answer directly if no change is needed.")


def _outside_protected(path: Path, root: Path | None) -> bool:
    """Files outside the repository that hold the user's consent or hook setup."""
    guarded = [consent.home(), Path.home() / ".codex" / "hooks.json", Path.home() / ".codex" / "config.toml",
               Path.home() / ".claude" / "settings.json", Path.home() / ".gemini" / "config" / "plugins"]
    own = bootstrap.find_repository(path)
    developing_kit = own is not None and own.resolve() == KIT and bootstrap.disabled(KIT)
    if not developing_kit and (root is None or (not root.is_relative_to(KIT) and not KIT.is_relative_to(root))):
        guarded.append(KIT)  # Only the user, working in the kit itself with UDK turned off there, edits it.
    return any(path == item or path.is_relative_to(item) for item in guarded)


# ---------------------------------------------------------------------------------------------
# Events


def _devkit_calls(command: str) -> list[tuple[str, str | None, Path | None]]:
    """(subcommand, task ID, --project folder) for every devkit.py call in a shell command."""
    calls = []
    for name, rest in DEVKIT_COMMAND.findall(command):
        task = None
        option = TASK_OPTION.search(rest)
        if option:
            task = option.group(1)
        elif name in POSITIONAL_TASK:
            words = [word.strip("\"'") for word in rest.split() if not word.startswith("-")]
            task = words[0] if words else None
        project = PROJECT_OPTION.search(rest)
        folder = next((group for group in project.groups() if group), None) if project else None
        calls.append((name, task, Path(folder) if folder else None))
    return calls


def _task_repository(task: str, candidates: list[Path | None]) -> Path | None:
    """The first candidate repository where ``task`` is open."""
    for candidate in candidates:
        place = repository(candidate) if candidate else None
        if place is not None and _task_open(place, task):
            return place
    return None


def _pre_shell(host: str, root: Path | None, payload: dict, command: str) -> dict:
    """Shell commands are not parsed for writes: the step check sees what they change."""
    folder = _working_folder(host, payload)
    root = (repository(folder) if folder else None) or root
    session = session_of(payload)
    for name, task, project in _devkit_calls(command):
        here = (repository(project) if project else None) or root
        if task is None and name in WORKFLOW_COMMANDS and here is not None:
            unfinished = [item for item in _tasks(here) if item["phase"] != "done"]
            task = unfinished[0]["task"] if len(unfinished) == 1 else None  # No ID: the only open task.
        if not task or not workflow.TASK_ID.fullmatch(task):
            continue
        # The command may run in another repository than the app's folder (cd, --project, a grouping folder).
        workspace = _context(payload, Path.cwd())
        place = _task_repository(task, [here, *_touched(session), *_chat_repositories(session),
                                        *bootstrap.child_repositories(workspace)]) or here
        if name == "start" and place is None:
            continue
        if place is not None:
            _remember_task(place, session, task)
            workflow.note_chat(place, task, host, session)
    return _no_objection(host)


def _pre_edit(host: str, payload: dict) -> dict:
    workspace = _context(payload, Path.cwd())
    paths = _paths(host, payload, workspace)
    if not paths:
        return _deny(host, "The edit hook could not determine its destination. Use an edit tool that reports the target file.")
    for path in paths:
        root = repository(path)
        if _outside_protected(path, root):
            return _deny(host, "This file holds the user's consent key or hook setup. Leave it to the user.")
        if root is None:
            folder = workspace.resolve()
            if path.is_relative_to(folder) and not bootstrap.find_repository(folder) \
                    and not bootstrap.initialize_blocker(folder):
                return _deny(host, _no_git_reason(folder))
            continue
        reply = _edit_in_repository(host, root, payload, path)
        if reply is not None:
            return reply
    return _no_objection(host)


def _edit_in_repository(host: str, root: Path, payload: dict, path: Path) -> dict | None:
    session = session_of(payload)
    own = _own_task(root, session)
    state = _state(root, session)
    phase = state["phase"]
    if any(path.is_relative_to(root / protected) for protected in PROTECTED):
        evidence = _git_file(root, "evidence")
        if phase in ("approved", "verified") and path != evidence and path.is_relative_to(evidence):
            return None
        return _deny(host, "This file controls hooks, permissions, or Git data. Leave changes to it to the user.")
    relative = path.relative_to(root).as_posix()
    if phase in ("clarify", "approved", "verified") and relative == ".universal-dev-kit/checks.json":
        return None  # Covered by the approval digest: any change needs approval again.
    spec = (root / state["spec"]).resolve() if state.get("spec") else None
    if phase in ("clarify", "approved", "verified") and spec:
        if path == spec and not spec.is_dir():
            return None
        if spec.is_dir() and path != spec and path.is_relative_to(spec) and (
                path.suffix.lower() == ".md" or path in (spec / ".openspec.yaml", spec / "checks.json")):
            return None
    if phase in ("idle", "done"):
        return _deny(host, "Start a task and have its specification approved before editing product files. "
                           f"Run {cli()} status, then start a Fast Track or OpenSpec task.")
    if phase == "clarify":
        return _deny(host, "The specification is awaiting approval. Continue editing only the active specification.")
    if state.get("kind") in ("research", "review"):
        return _deny(host, "This is a read-only task. Use the task evidence location for notes and reports.")
    held = _coordinate(host, root, payload, relative, own)
    if held is not None:
        return held
    workflow.hold(root, state["task"], [relative])
    return None


def _pre_tool_use(host: str, root: Path | None, payload: dict) -> dict:
    _touch(host, root, payload)
    command = _shell_command(host, payload)
    if command is not None:
        return _pre_shell(host, root, payload, command)
    return _pre_edit(host, payload)


def _step(host: str, root: Path | None, payload: dict) -> dict:
    """After each step: report changes no approved task covers, whatever made them."""
    messages = []
    for place in _watched(payload, root):
        files, _ = _check(place, payload, stop=False)
        if files:
            messages.append(_change_message(place, files, stop=False))
    return _context_reply(host, "step", " ".join(messages)) if messages else {}


def _stop(host: str, root: Path | None, payload: dict) -> dict:
    if host == "antigravity" and payload.get("fullyIdle") is not True:
        return {"decision": "allow"}
    block = "continue" if host == "antigravity" else "block"
    for place in _watched(payload, root):
        files, _ = _check(place, payload, stop=True)
        if files:
            return {"decision": block, "reason": _change_message(place, files, stop=True)}
    if root is None:
        return _allow(host)
    own = _own_task(root, session_of(payload))
    if own is None:
        return _allow(host)
    try:
        state = status(root, task=own["task"])
    except WorkflowError:
        return _allow(host)
    if payload.get("stop_hook_active") or not state.get("needs_verification"):
        return _allow(host)
    if host == "antigravity":
        if payload.get("terminationReason") not in ("model_stop", "NO_TOOL_CALL"):
            return _allow(host)
        continuation = payload.get("continuationActive")
        if continuation is True or (continuation is not False and not _remind_once(root, payload, state)):
            return _allow(host)
    return {"decision": block,
            "reason": ("Universal Dev Kit has no current successful verification for this task. "
                       f"Commit the work, run {cli()} verify, use its actual exit status, "
                       "and report any missing manual checks.")}


def _remind_once(root: Path, payload: dict, state: dict) -> bool:
    # Antigravity's Stop payload has no flag for "already continued", so nudge once per conversation and task.
    conversation = payload.get("conversationId")
    if not isinstance(conversation, str) or not conversation:
        return False
    key = hashlib.sha256(f"{conversation}:{state['task']}".encode()).hexdigest()
    try:
        reminder = _git_file(root, f"{key}.reminder")
        reminder.parent.mkdir(parents=True, exist_ok=True)
        reminder.touch(exist_ok=False)
    except OSError:
        return False
    return True


NEXT_STEP = {
    "idle": "No active task. Answer questions directly. Before changing files, classify the request and start a task.",
    "clarify": "A task is being specified. Finish the spec, run validate, then request-approval and wait for the user.",
    "approved": "The task is approved. Implement the plan, tick tasks, commit, then verify.",
    "verified": "Verification passed. Complete (with the user's confirmation of any manual checks), then archive.",
    "done": "The task is complete. Archive it, or start a new task for further changes.",
}


def _workspace_note(payload: dict) -> str | None:
    workspace = _context(payload, Path.cwd())
    children = [child for child in (repository(item) for item in bootstrap.child_repositories(workspace)) if child]
    if children:
        names = ", ".join(child.name for child in children[:8])
        return (f"This workspace groups several Git projects ({names}). Run devkit commands inside the project "
                "you change. Changes in every project are checked after each step.")
    try:
        folder = workspace.resolve()
        if bootstrap.app_scratch(folder):
            return ("This chat runs in the app's own scratch folder, not in a project. Do not create a repository "
                    "here: work in the project's folder (for example one the user attached), and run devkit "
                    "commands there. A repository you edit or run commands in is checked from then on.")
        if not bootstrap.initialize_blocker(folder):
            return ("This folder has no Git repository yet. Before the first change, start a task here: start "
                    "creates a local repository (no remote, nothing is pushed).")
    except OSError:
        return None
    return None


def _guidance(root: Path | None, host: str | None = None, session: str | None = None,
              payload: dict | None = None) -> str:
    if root is None:
        found = bootstrap.find_repository(_context(payload or {}, Path.cwd()))
        if found is not None and bootstrap.disabled(found):
            return ("Universal Dev Kit is active but turned off in this repository: work normally and do not use "
                    "its workflow or CLI here.")
    lines = [f"Universal Dev Kit is active. Follow the universal-dev-kit skill. CLI: {cli()} (run it from the repository)."]
    if root is None:
        note = _workspace_note(payload or {})
        return " ".join([lines[0], note] if note else lines)
    own = _own_task(root, session)
    try:
        current = status(root, task=own["task"]) if own else {"phase": "idle"}
    except (WorkflowError, OSError):
        current = None
    if current:
        if current.get("task"):
            lines.append(f"This chat's task: {current['phase'].upper()} {current['task']}. "
                         f"{NEXT_STEP.get(current['phase'], '')}")
        else:
            lines.append(f"This chat has no task here. {NEXT_STEP['idle']}")
        if current.get("task"):
            lines.append(f"Pass --task {current['task']} to devkit commands. If the user's message is about "
                         "something else, start a new task for it; this one stays open.")
        if current.get("pending_request"):
            pending = current["pending_request"]
            lines.append(f"Waiting for the user to confirm {pending['label']} (code {pending['code']}). "
                         "Only a reply made of approval words, such as 'duyệt' or 'đồng ý', confirms it.")
    others = _others(root, session)
    if others:
        listing = ", ".join(_describe_task(item) for item in others[:6])
        lines.append(f"Other open tasks here: {listing}. They do not block you. To continue one of them in this "
                     "chat, pass its --task ID to a devkit command.")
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
    return (f"UDK: the user's message does not confirm {result['label']}, so the request is still pending. "
            "Treat the message as feedback: answer it, or revise and request approval again. Do not proceed.")


def _unapplied_message(place: Path, own: dict | None) -> str | None:
    """The user approved, but no request was this chat's: say so instead of dropping it silently."""
    try:
        pending = workflow.pending_requests(place)
    except (WorkflowError, OSError):
        return None
    if not pending:
        return None
    listing = ", ".join(f"{item['task']} (code {item['code']})" for item in pending[:6])
    reason = (f"this chat's task {own['task']} has no pending request" if own else
              "this chat has no task here and more than one request is pending")
    return (f"UDK: the user's approval was not applied in {place.name}: {reason}. Pending: {listing}. Ask the "
            "user to reply with the approval words and the code of the request they mean.")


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
        return _step(host, root, payload)  # A later model call in the same turn: the step check.
    session = session_of(payload)
    try:
        _touched_file(session).unlink(missing_ok=True)  # A new turn: start from the workspace again.
    except OSError:
        pass
    for place in _watched(payload, root):
        remember_turn(place, session)
    messages = []
    text = user_message(host, payload)
    if text is not None:  # Without the user's text the pending requests stay as they are.
        for place in _watched(payload, root):
            if not (place / ".git").exists():
                continue
            own = _own_task(place, session)
            try:
                message = _grant_message(grant_from_prompt(place, text, host, own["task"] if own else None))
            except (WorkflowError, OSError):
                message = None
            if message:
                messages.append(message)
            elif consent.affirmative(text):
                message = _unapplied_message(place, own)
                if message:
                    messages.append(message)
    messages.append(_guidance(root, host, session, payload))
    return _context_reply(host, "prompt", " ".join(messages))


# Fields UDK relies on, per app and event ("*" applies to every event). A missing field means the
# app changed its hook data and UDK's checks may be wrong for it.
EXPECTED = {
    "claude": {"*": ("session_id", "cwd"), "prompt": ("prompt",), "pre-tool-use": ("tool_name", "tool_input"),
               "step": ("tool_calls",)},
    "codex": {"*": ("session_id", "cwd"), "prompt": ("prompt",), "pre-tool-use": ("tool_name", "tool_input"),
              "step": ("tool_name", "tool_input")},
    "antigravity": {"*": ("conversationId", "workspacePaths"), "prompt": ("invocationNum",),
                    "pre-tool-use": ("toolCall",), "stop": ("fullyIdle",)},
}


def _diagnostics_on() -> bool:
    return os.environ.get("UDK_DIAGNOSTICS", "").lower() != "off"


def _diagnose(host: str, event: str, payload: dict) -> None:
    """Record, without values, a payload that lacks a field UDK relies on."""
    if not _diagnostics_on():
        return
    table = EXPECTED.get(host, {})
    missing = [field for field in (*table.get("*", ()), *table.get(event, ())) if field not in payload]
    if not missing:
        return
    try:
        path = consent.home() / "diagnostics.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": time.time(), "host": host, "event": event, "missing": missing,
                                     "keys": sorted(str(key) for key in payload)[:40]}) + "\n")
    except OSError:
        pass


def _diagnostic_warning(host: str) -> str | None:
    """A one-time warning about diagnostics for this app that the agent has not been told about."""
    if not _diagnostics_on():
        return None
    home = consent.home()
    try:
        lines = (home / "diagnostics.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    shown_path = home / "diagnostics-shown.json"
    try:
        shown = json.loads(shown_path.read_text(encoding="utf-8"))
        shown = shown if isinstance(shown, dict) else {}
    except (OSError, ValueError):
        shown = {}
    fresh = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("host") == host and entry.get("at", 0) > shown.get(host, 0):
            fresh.append(entry)
    if not fresh:
        return None
    shown[host] = max(entry["at"] for entry in fresh)
    try:
        shown_path.write_text(json.dumps(shown), encoding="utf-8")
    except OSError:
        pass
    problems = sorted({f"{entry.get('event')} without {', '.join(entry.get('missing', []))}" for entry in fresh})
    return (f"Universal Dev Kit warning: {host} sent hook data UDK does not expect ({'; '.join(problems[:3])}). "
            "The app may have changed and UDK's checks may be wrong here. Tell the user and suggest running "
            f"{cli()} doctor.")


def _with_warning(host: str, event: str, reply: dict) -> dict:
    warning = _diagnostic_warning(host)
    if not warning:
        return reply
    steps = reply.get("injectSteps")
    if isinstance(steps, list) and steps and isinstance(steps[0], dict) and "ephemeralMessage" in steps[0]:
        steps[0]["ephemeralMessage"] = warning + " " + steps[0]["ephemeralMessage"]
        return reply
    inner = reply.get("hookSpecificOutput")
    if isinstance(inner, dict) and "additionalContext" in inner:
        inner["additionalContext"] = warning + " " + inner["additionalContext"]
        return reply
    if reply:
        return reply
    name = "step" if event in ("step", "post-tool-use") or (host == "antigravity" and event == "prompt") else event
    return _context_reply(host, name, warning)


def handle(host: str, event: str, root: Path | None, payload: dict) -> dict:
    """Answer one native hook event. ``root`` is the repository of the workspace, or None."""
    if not isinstance(payload, dict):
        return _deny(host, "Expected a native edit payload.") if event == "pre-tool-use" else {}
    _diagnose(host, event, payload)
    if event == "prompt":
        return _with_warning(host, event, _prompt(host, root, payload))
    if event == "session-start":
        return _with_warning(host, event, _context_reply(host, event, _guidance(root, host, session_of(payload),
                                                                                  payload)))
    if event == "pre-tool-use":
        return _pre_tool_use(host, root, payload)
    if event in ("step", "post-tool-use"):
        return _with_warning(host, event, _step(host, root, payload))
    return _stop(host, root, payload)
