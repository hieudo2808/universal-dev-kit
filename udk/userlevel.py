"""User-level hooks and instructions, so every repository gets the workflow without per-project setup.

Claude Code normally gets the same hooks from the plugin in this repository
(.claude-plugin/, hooks/hooks.json). ``install-user --hosts claude`` is the
fallback for machines that do not use plugins; do not enable both.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MARKER = "devkit.py\" hook --host"
BLOCK_START = "<!-- universal-dev-kit:begin -->"
BLOCK_END = "<!-- universal-dev-kit:end -->"
EVENTS = {
    "claude": {
        "SessionStart": (None, "session-start"),
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": ("^(Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell)$", "pre-tool-use"),
        "PostToolUse": ("^(Bash|PowerShell)$", "post-tool-use"),
        "Stop": (None, "stop"),
    },
    "codex": {
        "SessionStart": (None, "session-start"),
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": ("^(apply_patch|Edit|Write|Bash|shell|exec_command|local_shell|unified_exec|shell_command)$",
                       "pre-tool-use"),
        "PostToolUse": ("^(Bash|shell|exec_command|local_shell|unified_exec|shell_command)$", "post-tool-use"),
        "Stop": (None, "stop"),
    },
}


class UserLevelError(Exception):
    """A user-level configuration file could not be updated safely."""


def _command(kit: Path, host: str, event: str) -> str:
    return f'"{Path(sys.executable).as_posix()}" "{(kit / "devkit.py").as_posix()}" hook --host {host} --event {event}'


def _load(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    except ValueError as error:
        raise UserLevelError(f"Invalid JSON in {path}: {error}") from error
    if not isinstance(value, dict):
        raise UserLevelError(f"Expected a JSON object in {path}.")
    return value


def _save(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _hooks(document: dict, kit: Path, host: str, remove: bool) -> dict:
    groups = document.setdefault("hooks", {})
    if not isinstance(groups, dict):
        raise UserLevelError("Unsupported hooks section.")
    for event, (matcher, name) in EVENTS[host].items():
        entries = groups.get(event, [])
        if not isinstance(entries, list):
            raise UserLevelError(f"Unsupported {event} section.")
        kept = []
        for entry in entries:
            handlers = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(handlers, list):
                handlers = [handler for handler in handlers
                            if not (isinstance(handler, dict) and MARKER in str(handler.get("command", "")))]
                if not handlers:
                    continue
                entry = {**entry, "hooks": handlers}
            kept.append(entry)
        if not remove:
            command = _command(kit, host, name)
            handler = {"type": "command", "command": command, "timeout": 60}
            if host == "codex":
                handler["commandWindows"] = command
            entry = {"hooks": [handler]}
            if matcher:
                entry["matcher"] = matcher
            kept.append(entry)
        if kept:
            groups[event] = kept
        else:
            groups.pop(event, None)
    if not groups:
        document.pop("hooks", None)
    return document


def _block(path: Path, body: str | None) -> None:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    text = re.sub(rf"\n?{re.escape(BLOCK_START)}.*?{re.escape(BLOCK_END)}\n?", "\n", text, flags=re.DOTALL).strip()
    if body:
        text = (text + "\n\n" if text else "") + f"{BLOCK_START}\n{body}\n{BLOCK_END}"
    if text or path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n" if text else "", encoding="utf-8")


def _codex_features(path: Path, remove: bool) -> None:
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    marker = "# universal-dev-kit: hooks"
    if remove:
        text = re.sub(rf"^hooks = true[ \t]*{re.escape(marker)}\n?", "", text, flags=re.MULTILINE)
    elif not re.search(r"^\[features\][^\[]*^\s*(?:codex_)?hooks\s*=\s*true", text, re.MULTILINE | re.DOTALL):
        if re.search(r"^\[features\][ \t]*$", text, re.MULTILINE):
            text = re.sub(r"^\[features\][ \t]*$", f"[features]\nhooks = true {marker}", text, count=1,
                          flags=re.MULTILINE)
        else:
            text = (text.rstrip() + "\n\n" if text.strip() else "") + f"[features]\nhooks = true {marker}\n"
    if text or path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _skill(kit: Path) -> str:
    skill = (kit / "skills" / "universal-dev-kit" / "SKILL.md").as_posix()
    return (f"---\nname: universal-dev-kit\ndescription: Required workflow for every change in a Git repository: "
            f"classify, specify, get approval, implement, verify, and hand off.\n---\n\n"
            f"Read and follow `{skill}`. Run the CLI as `python \"{(kit / 'devkit.py').as_posix()}\"`.\n")


def install(kit: Path, hosts: tuple[str, ...], *, remove: bool = False, home: Path | None = None) -> dict:
    home = home or Path.home()
    unknown = set(hosts) - EVENTS.keys()
    if not hosts or unknown:
        raise UserLevelError(f"Choose from: {', '.join(EVENTS)}.")
    done = {}
    pointer = (f"For any task in a Git repository, read and follow `{(kit / 'skills/universal-dev-kit/SKILL.md').as_posix()}`. "
               f"Run its CLI as `python \"{(kit / 'devkit.py').as_posix()}\"`.")
    for host in hosts:
        if host == "codex":
            folder = home / ".codex"
            hooks_file = folder / "hooks.json"
            _save(hooks_file, _hooks(_load(hooks_file), kit, host, remove))
            _codex_features(folder / "config.toml", remove)
            _block(folder / "AGENTS.md", None if remove else pointer)
            skill = folder / "skills" / "universal-dev-kit" / "SKILL.md"
        else:
            folder = home / ".claude"
            settings = folder / "settings.json"
            _save(settings, _hooks(_load(settings), kit, host, remove))
            _block(folder / "CLAUDE.md", None if remove else pointer)
            skill = folder / "skills" / "universal-dev-kit" / "SKILL.md"
        if remove:
            skill.unlink(missing_ok=True)
        else:
            skill.parent.mkdir(parents=True, exist_ok=True)
            skill.write_text(_skill(kit), encoding="utf-8")
        done[host] = {"folder": str(folder), "removed": remove}
    return {"hosts": done, "note": "Restart the host app and approve its hook prompt if it asks."}
