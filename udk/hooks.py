"""Translate native app hooks into UDK v2: turn-scoped auto-checks, guardrails, probe cleanup, and GC."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import bootstrap, checks, gc, openspec

CODEX_PATH = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE)
HOSTS = ("codex", "claude", "antigravity")
KIT = Path(__file__).resolve().parent.parent

# Project files that control app hooks, opt-out switches, or Git internals.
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
SESSION_FIELDS = ("session_id", "sessionId", "conversationId")
MAX_TRACKED = 5000

# Destructive shell operations that should never run silently without explicit user confirmation.
DESTRUCTIVE_PATTERNS = (
    (re.compile(r"(?i)\bgit\b[^\n;&|]*\bpush\b[^\n;&|]*(?:--force(?!-with-lease)\b|\s-f\b)"),
     "git push --force"),
    (re.compile(r"(?i)\bgit\b[^\n;&|]*\breset\b[^\n;&|]*--hard\b"),
     "git reset --hard"),
    (re.compile(r"(?i)\bgit\b[^\n;&|]*\bclean\b[^\n;&|]*(?:-[a-z]*f|--force\b)"),
     "git clean -f"),
    (re.compile(r"(?i)\brm\b[^\n;&|]*-(?:[a-z]*r[a-z]*f|[a-z]*f[a-z]*r)[a-z]*\s+(?:/\s*$|/\b|~\b|\.\s*$|\.\./)"),
     "destructive rm -rf"),
)


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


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
        return None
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
    return {"decision": "allow"} if host == "antigravity" else {}


def _no_objection(host: str) -> dict:
    """Let a non-blocked tool call proceed according to the host's own permission policy."""
    return {"decision": "ask"} if host == "antigravity" else {}


def _context_reply(host: str, event: str, text: str) -> dict:
    if host == "antigravity":
        return {"injectSteps": [{"ephemeralMessage": text}]}
    name = {"session-start": "SessionStart", "prompt": "UserPromptSubmit",
            "step": "PostToolBatch" if host == "claude" else "PostToolUse"}[event]
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": text}}


# ---------------------------------------------------------------------------------------------
# Repositories & sessions


def repository(path: Path) -> Path | None:
    found = bootstrap.find_repository(path)
    if found is None:
        return None
    root = found.resolve()
    return None if bootstrap.disabled(root) else root


def _workspace_places(payload: dict, root: Path | None) -> list[Path]:
    if root is not None:
        return [root]
    workspace = _context(payload, Path.cwd())
    return [child for child in (repository(item) for item in bootstrap.child_repositories(workspace)) if child]


def _session_file(session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return gc.home() / "sessions" / f"{key}.json"


def _touched(session: str | None) -> list[Path]:
    try:
        data = json.loads(_session_file(session).read_text(encoding="utf-8"))
        return [Path(item) for item in data] if isinstance(data, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _watched(payload: dict, root: Path | None) -> list[Path]:
    places = _workspace_places(payload, root)
    for item in _touched(session_of(payload)):
        if item not in places:
            places.append(item)
    return places


def _working_folder(host: str, payload: dict) -> Path | None:
    if host == "codex":
        folder = _object(payload.get("tool_input")).get("workdir")
    elif host == "antigravity":
        folder = _object(_object(payload.get("toolCall")).get("args")).get("Cwd")
    else:
        folder = None
    return Path(folder) if isinstance(folder, str) and folder else None


def _touch(host: str, root: Path | None, payload: dict) -> None:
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
        remember_turn(place, session)
        added.append(place)
    if added:
        try:
            path = _session_file(session)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps([str(item) for item in _touched(session) + added]), encoding="utf-8")
        except OSError:
            pass


# ---------------------------------------------------------------------------------------------
# Turn snapshots & diff accounting


def _mark(path: Path) -> str:
    try:
        info = path.stat()
        return f"{info.st_size}:{info.st_mtime_ns}"
    except OSError:
        return "missing"


def _git_snapshot(root: Path) -> dict | None:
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
    return {"head": head, "files": files}


def _turn_file(place: Path, session: str | None) -> Path:
    key = hashlib.sha256((session or "default").encode("utf-8")).hexdigest()[:16]
    return gc.repo_dir(place) / "turns" / f"{key}.json"


def _read_turn(place: Path, session: str | None) -> tuple[Path | None, dict | None]:
    if not (place / ".git").exists():
        return None, None
    try:
        path = _turn_file(place, session)
        data = json.loads(path.read_text(encoding="utf-8"))
        return (path, data) if isinstance(data, dict) else (path, None)
    except (bootstrap.BootstrapError, OSError, ValueError):
        return None, None


def _write_turn(path: Path, record: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
    except OSError:
        pass


def remember_turn(place: Path, session: str | None) -> None:
    if not (place / ".git").exists():
        return
    try:
        path = _turn_file(place, session)
    except (bootstrap.BootstrapError, OSError):
        return
    snapshot = _git_snapshot(place)
    if snapshot is None:
        path.unlink(missing_ok=True)
        return
    _write_turn(path, {"baseline": snapshot, "blast_warned": False, "retries": 0, "probes": []})


def _committed(place: Path, before: str | None, after: str | None) -> list[str]:
    if not before or not after or before == after or "(" in before or "(" in after:
        return []
    output = subprocess.run(["git", "-C", str(place), "diff", "--name-only", "-z", "--no-renames", before, after],
                            capture_output=True, check=False)
    return [os.fsdecode(name) for name in output.stdout.split(b"\0") if name] if not output.returncode else []


def _turn_changes(place: Path, record: dict) -> list[str]:
    """Files created, modified, deleted, or committed during THIS turn."""
    baseline = record.get("baseline") or {}
    now = _git_snapshot(place)
    if now is None:
        return []
    before = baseline.get("files", {})
    changed = {name for name, mark in now["files"].items() if before.get(name) != mark}
    for name in _committed(place, baseline.get("head"), now.get("head")):
        changed.add(name)
    return sorted(changed)


def _diff_lines(place: Path, record: dict, files: list[str]) -> int:
    """Approximate lines added/removed across ``files`` in this turn."""
    total = 0
    tracked: list[str] = []
    baseline_files = (record.get("baseline") or {}).get("files", {})
    head = (record.get("baseline") or {}).get("head")
    now = _git_snapshot(place) or {}
    now_head = now.get("head")
    if head and now_head and head != now_head and "(" not in head and "(" not in now_head:
        res = subprocess.run(["git", "-C", str(place), "diff", "--numstat", head, now_head, "--", *files],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                total += int(parts[0]) + int(parts[1])
    res = subprocess.run(["git", "-C", str(place), "diff", "--numstat", "HEAD", "--", *files],
                         capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
            total += int(parts[0]) + int(parts[1])
            tracked.append(parts[2])
    tracked_set = set(tracked)
    for name in files:
        if name in tracked_set or name in baseline_files:
            continue
        path = place / name
        if path.is_file() and not path.is_symlink():
            try:
                if path.stat().st_size <= 512 * 1024:
                    total += len(path.read_bytes().splitlines())
            except OSError:
                pass
    return total


# ---------------------------------------------------------------------------------------------
# Guardrails & probe cleanup


def _outside_protected(path: Path, root: Path | None) -> bool:
    guarded = [
        gc.home(),
        Path.home() / ".codex" / "hooks.json",
        Path.home() / ".codex" / "config.toml",
        Path.home() / ".claude" / "settings.json",
        Path.home() / ".gemini" / "config" / "plugins",
    ]
    if root is None or (not root.is_relative_to(KIT) and not KIT.is_relative_to(root)):
        guarded.append(KIT)
    return any(path == item or path.is_relative_to(item) for item in guarded)


def _destructive_shell(command: str) -> str | None:
    for pattern, label in DESTRUCTIVE_PATTERNS:
        if pattern.search(command):
            return label
    return None


def _record_probe(place: Path, session: str | None, relative: str) -> None:
    path, record = _read_turn(place, session)
    if path is None or record is None:
        return
    probes = record.get("probes") if isinstance(record.get("probes"), list) else []
    if relative not in probes:
        probes.append(relative)
        record["probes"] = probes
        _write_turn(path, record)


def _cleanup_probes(place: Path, record: dict, path: Path) -> list[str]:
    probes = record.get("probes") if isinstance(record.get("probes"), list) else []
    if not probes:
        return []
    cleaned: list[str] = []
    for relative in list(probes):
        target = (place / relative).resolve()
        if not target.is_relative_to(place.resolve()):
            continue
        try:
            if target.is_file() or target.is_symlink():
                target.unlink(missing_ok=True)
                cleaned.append(relative)
                parent = target.parent
                while parent != place.resolve() and parent.is_dir():
                    if any(parent.iterdir()):
                        break
                    parent.rmdir()
                    parent = parent.parent
        except OSError:
            continue
    record["probes"] = []
    _write_turn(path, record)
    return cleaned


def _probe_patterns(place: Path) -> list[str]:
    try:
        cfg = checks.load_config(place)
        return cfg["probe_paths"] if cfg else []
    except checks.CheckError:
        return []


# ---------------------------------------------------------------------------------------------
# Event handlers


def _pre_edit(host: str, payload: dict) -> dict:
    workspace = _context(payload, Path.cwd())
    paths = _paths(host, payload, workspace)
    if not paths:
        return _deny(host, "The edit hook could not determine its target file. Use an edit tool with a valid path.")
    session = session_of(payload)
    for target in paths:
        root = repository(target)
        if _outside_protected(target, root):
            return _deny(host, "This file holds hook setup or UDK config outside the project. Leave it to the user.")
        if root is None:
            continue
        if any(target == (root / prot) or target.is_relative_to(root / prot) for prot in PROTECTED):
            return _deny(host, "This file controls hooks, opt-out flags, or Git internals. Leave changes to the user.")
        relative = target.relative_to(root).as_posix()
        probe_pats = _probe_patterns(root)
        if probe_pats and checks.matches_probe(relative, probe_pats):
            bootstrap.ensure_local_exclude(root, probe_pats)
            if not target.exists():
                _record_probe(root, session, relative)
    return _no_objection(host)


def _pre_tool_use(host: str, root: Path | None, payload: dict) -> dict:
    _touch(host, root, payload)
    command = _shell_command(host, payload)
    if command is not None:
        danger = _destructive_shell(command)
        if danger:
            return _deny(host, f"Blocked potentially destructive command ({danger}). Ask the user to run or explicitly confirm it.")
        return _no_objection(host)
    return _pre_edit(host, payload)


def _step(host: str, root: Path | None, payload: dict) -> dict:
    """After tool calls: check blast-radius guard once per turn."""
    session = session_of(payload)
    warnings: list[str] = []
    for place in _watched(payload, root):
        turn_path, record = _read_turn(place, session)
        if turn_path is None or record is None or record.get("blast_warned"):
            continue
        try:
            cfg = checks.effective_config(place)
        except checks.CheckError:
            continue
        guard = cfg["guard"]
        if not guard["enabled"]:
            continue
        probe_pats = cfg.get("probe_paths", [])
        changed = [
            name for name in _turn_changes(place, record)
            if name != checks.CONFIG_FILE and not name.startswith("openspec/")
            and not (probe_pats and checks.matches_probe(name, probe_pats))
        ]
        if not changed:
            continue
        max_files, max_lines = guard["max_files"], guard["max_lines"]
        exceeded_files = bool(max_files and len(changed) > max_files)
        lines = _diff_lines(place, record, changed) if (max_lines and not exceeded_files) else (
            _diff_lines(place, record, changed) if exceeded_files else 0
        )
        exceeded_lines = bool(max_lines and lines > max_lines)
        if exceeded_files or exceeded_lines:
            record["blast_warned"] = True
            _write_turn(turn_path, record)
            warnings.append(
                f"Universal Dev Kit (blast-radius guard in {place.name}): this turn modified {len(changed)} files "
                f"(~{lines} lines), exceeding the small-change guard ({max_files} files / {max_lines} lines). "
                "If the user asked for a small, narrow, or operational change, STOP expanding scope and confirm "
                "with the user before making further edits."
            )
    return _context_reply(host, "step", " ".join(warnings)) if warnings else {}


def _stop(host: str, root: Path | None, payload: dict) -> dict:
    if host == "antigravity":
        if payload.get("fullyIdle") is not True:
            return _allow(host)
        if payload.get("terminationReason") not in ("model_stop", "NO_TOOL_CALL", None):
            return _allow(host)

    session = session_of(payload)
    block = "continue" if host == "antigravity" else "block"

    for place in _watched(payload, root):
        turn_path, record = _read_turn(place, session)
        if turn_path is None or record is None:
            continue
        cleaned_probes = set(_cleanup_probes(place, record, turn_path))
        changed = [name for name in _turn_changes(place, record) if name not in cleaned_probes]
        if not changed:
            continue  # Read-only / Q&A turn: never run checks or hide the response.

        try:
            cfg = checks.effective_config(place, changed_files=changed)
        except checks.CheckError as error:
            if record.get("retries", 0) >= 1:
                continue
            record["retries"] = record.get("retries", 0) + 1
            _write_turn(turn_path, record)
            return {"decision": block, "reason": f"Universal Dev Kit: {error}"}

        max_retries = cfg["max_retries"]
        retries = int(record.get("retries", 0))
        if retries >= max_retries:
            continue
        if payload.get("stop_hook_active") and retries >= max_retries:
            continue

        report = checks.run_checks(place, mode="stop", changed_files=changed, use_cache=True)
        if report["ok"]:
            continue

        failed = next((item for item in report["results"] if not item["ok"]), None)
        if failed is None:
            continue
        retries += 1
        record["retries"] = retries
        _write_turn(turn_path, record)
        tail = checks.tail_lines(failed.get("output", ""))
        status_note = f"timed out after {failed['duration']}s" if failed.get("timed_out") else f"exited {failed.get('exit_code')}"
        return {
            "decision": block,
            "reason": (
                f"Universal Dev Kit check '{failed['id']}' failed in {place.name} ({status_note}, "
                f"attempt {retries}/{max_retries}). Fix the error before finishing:\n{tail}"
            ),
        }

    return _allow(host)


def _guidance(root: Path | None, payload: dict | None = None, *, first_turn: bool = True) -> str:
    if root is None:
        found = bootstrap.find_repository(_context(payload or {}, Path.cwd()))
        if found is not None and bootstrap.disabled(found):
            return ("Universal Dev Kit is active but turned off in this repository: work normally and do not use "
                    "its CLI here.")
    parts = [f"Universal Dev Kit is active. Follow the universal-dev-kit skill. CLI: {cli()}."]
    if root is None:
        children = [child for child in (repository(item) for item in bootstrap.child_repositories(
            _context(payload or {}, Path.cwd()))) if child]
        if children:
            names = ", ".join(child.name for child in children[:8])
            parts.append(f"Workspace projects: {names}.")
        return " ".join(parts)

    try:
        cfg = checks.load_config(root)
    except checks.CheckError as error:
        parts.append(f"Config warning: {error}")
        cfg = None

    if cfg is not None:
        stop_ids = [item["id"] for item in cfg["on_stop"]]
        demand_ids = [item["id"] for item in cfg["on_demand"]]
        if stop_ids:
            parts.append(f"Auto on_stop checks: {', '.join(stop_ids)}.")
        if demand_ids:
            parts.append(f"On-demand checks: {', '.join(demand_ids)} (run via 'devkit.py check --full' when needed).")
        if cfg["probe_paths"]:
            parts.append(f"Auto-cleaned probe_paths: {', '.join(cfg['probe_paths'])}.")
    elif first_turn:
        parts.append("No .udk.json yet (run 'devkit.py init' once to configure project checks).")

    active_specs = openspec.list_changes(root)
    if active_specs:
        parts.append(f"OpenSpec changes: {', '.join(active_specs[:5])}.")
    return " ".join(parts)


def _prompt(host: str, root: Path | None, payload: dict) -> dict:
    if host == "antigravity" and payload.get("invocationNum", 0) != 0:
        return _step(host, root, payload)
    session = session_of(payload)
    first_turn = True
    if root is not None and (root / ".git").exists():
        turn_path, existing = _read_turn(root, session)
        first_turn = existing is None
    try:
        _session_file(session).unlink(missing_ok=True)
    except OSError:
        pass
    gc.sweep(root)
    for place in _watched(payload, root):
        remember_turn(place, session)
    return _context_reply(host, "prompt", _guidance(root, payload, first_turn=first_turn))


# ---------------------------------------------------------------------------------------------
# Diagnostics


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
    if not _diagnostics_on():
        return
    table = EXPECTED.get(host, {})
    missing = [field for field in (*table.get("*", ()), *table.get(event, ())) if field not in payload]
    if not missing:
        return
    try:
        path = gc.home() / "diagnostics.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": time.time(), "host": host, "event": event, "missing": missing,
                                     "keys": sorted(str(key) for key in payload)[:40]}) + "\n")
        gc.trim_diagnostics()
    except OSError:
        pass


def _diagnostic_warning(host: str) -> str | None:
    if not _diagnostics_on():
        return None
    home = gc.home()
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
    return (f"Universal Dev Kit warning: {host} sent unexpected hook data ({'; '.join(problems[:3])}). "
            f"Tell the user and suggest running {cli()} doctor.")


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
    if not isinstance(payload, dict):
        return _deny(host, "Expected a native edit payload.") if event == "pre-tool-use" else {}
    _diagnose(host, event, payload)
    if event == "prompt":
        return _with_warning(host, event, _prompt(host, root, payload))
    if event == "session-start":
        gc.sweep(root)
        return _with_warning(host, event, _context_reply(host, event, _guidance(root, payload)))
    if event == "pre-tool-use":
        return _pre_tool_use(host, root, payload)
    if event in ("step", "post-tool-use"):
        return _with_warning(host, event, _step(host, root, payload))
    return _stop(host, root, payload)
