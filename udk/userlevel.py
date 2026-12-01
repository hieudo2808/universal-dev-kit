"""User-level hooks and instructions for the desktop apps, so every repository gets the workflow.

| Host | Hooks | Instructions | Skill |
|---|---|---|---|
| claude (Claude app, Code tab) | ~/.claude/settings.json | ~/.claude/rules/universal-dev-kit.md | ~/.agents/skills/universal-dev-kit |
| codex (Codex app) | ~/.codex/hooks.json, [features] hooks in config.toml | block in ~/.codex/AGENTS.md and ~/.agents/AGENTS.md | ~/.agents/skills/universal-dev-kit |
| antigravity (Antigravity IDE) | plugin ~/.gemini/config/plugins/universal-dev-kit/ | the plugin's rules/AGENTS.md | the plugin's skills/ |

Hook commands start with a bare interpreter name and never with a quoted path: cmd /c and
PowerShell both reject a command whose first token is quoted. Antigravity runs hooks from the
plugin folder, so its commands reference a launcher there and need no path at all. Antigravity
has no per-OS command field, so the interpreter is chosen when the plugin is written: python on
Windows, where python3 is often only the Microsoft Store alias, and python3 elsewhere. Its rules
go in rules/AGENTS.md: any other file in rules/ needs a trigger in YAML frontmatter or is ignored.

Every entry is marked as managed and ``remove=True`` takes it out again, leaving the user's own
entries untouched. This is the only way UDK is installed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

MARKER = re.compile(r'devkit\.py"?\s+hook\s+--host\b')  # Current and earlier command forms.
BLOCK_START = "<!-- universal-dev-kit:begin -->"
BLOCK_END = "<!-- universal-dev-kit:end -->"
MANAGED_RULE = "<!-- universal-dev-kit: managed file, remove with install-user --remove -->"
PLUGIN = "universal-dev-kit"
CODEX_SHELL = "Bash|shell|exec_command|local_shell|unified_exec|shell_command"
EVENTS = {
    "claude": {
        "SessionStart": ("startup|resume|clear|compact", "session-start"),
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": ("Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell", "pre-tool-use"),
        "PostToolBatch": (None, "step"),  # Once per batch of tool calls, before the next model call.
        "Stop": (None, "stop"),
    },
    "codex": {
        "SessionStart": ("startup|resume|clear|compact", "session-start"),
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": (f"apply_patch|Edit|Write|{CODEX_SHELL}", "pre-tool-use"),
        "PostToolUse": (None, "step"),  # Every tool; Codex has no per-batch hook that reaches the model.
        "Stop": (None, "stop"),
    },
}
ANTIGRAVITY_TOOLS = ("^(write_to_file|replace_file_content|multi_replace_file_content|write_file|edit_file|"
                     "run_command)$")
ANTIGRAVITY_LAUNCHER = "udk_hook.py"
HOSTS = ("claude", "codex", "antigravity")


class UserLevelError(Exception):
    """A user-level configuration file could not be updated safely."""


def _short_path(path: Path) -> str:
    """The Windows 8.3 form of a path, which has no spaces, or the path unchanged."""
    if os.name != "nt":
        return str(path)
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return buffer.value if 0 < size < len(buffer) else str(path)


def _path_arg(path: Path, windows: bool) -> str:
    # cmd /c mangles quotes once a host escapes the command as one argument, so avoid them on Windows.
    text = path.as_posix()
    if not re.search(r"\s", text):
        return text
    if windows and os.name == "nt":
        short = _short_path(path).replace("\\", "/")
        if not re.search(r"\s", short):
            return short
    return f'"{text}"'


def _command(kit: Path, host: str, event: str, *, windows: bool | None = None) -> str:
    windows = os.name == "nt" if windows is None else windows
    interpreter = "python" if windows else "python3"
    return f"{interpreter} {_path_arg(kit / 'devkit.py', windows)} hook --host {host} --event {event}"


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
    # Drop this kit's entries from every event first, so events UDK no longer uses are cleaned too.
    for event in list(groups):
        entries = groups[event]
        if not isinstance(entries, list):
            raise UserLevelError(f"Unsupported {event} section.")
        kept = []
        for entry in entries:
            handlers = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(handlers, list):
                handlers = [handler for handler in handlers
                            if not (isinstance(handler, dict) and MARKER.search(str(handler.get("command", ""))))]
                if not handlers:
                    continue
                entry = {**entry, "hooks": handlers}
            kept.append(entry)
        if kept:
            groups[event] = kept
        else:
            del groups[event]
    for event, (matcher, name) in EVENTS[host].items():
        kept = groups.get(event, [])
        if not remove:
            handler = {"type": "command", "command": _command(kit, host, name), "timeout": 60}
            if host == "codex":
                handler["command"] = _command(kit, host, name, windows=False)
                handler["commandWindows"] = _command(kit, host, name, windows=True)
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


def _block(path: Path, body: str | None) -> bool:
    """Add or remove the managed block. Returns whether the file was touched."""
    if not path.exists() and body is None:
        return False
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    pattern = rf"\n*{re.escape(BLOCK_START)}.*?{re.escape(BLOCK_END)}\n?"
    text = re.sub(pattern, "\n", text, flags=re.DOTALL).rstrip()
    if body:
        text = (text + "\n\n" if text else "") + f"{BLOCK_START}\n{body}\n{BLOCK_END}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n" if text else "", encoding="utf-8")
    return True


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


def _pointer(kit: Path) -> str:
    return (f"For any task in a Git repository, read and follow "
            f"`{(kit / 'skills/universal-dev-kit/SKILL.md').as_posix()}` before changing files. "
            f"Run its CLI as `python \"{(kit / 'devkit.py').as_posix()}\"`.")


def _skill(kit: Path) -> str:
    return ("---\nname: universal-dev-kit\ndescription: Required workflow for every change in a Git repository. "
            "Classify the request, specify it, get approval in chat, implement, verify, and hand off. "
            "Use it at the start of every task that could edit files.\n---\n\n"
            f"{_pointer(kit)}\n")


def _launcher(kit: Path) -> str:
    """A launcher inside the plugin folder, so Antigravity's hook commands carry no paths or quotes."""
    return ("# Universal Dev Kit hook launcher for Antigravity, written by install-user.\n"
            "import runpy, sys\n"
            f"KIT = {str(kit)!r}\n"
            "sys.path.insert(0, KIT)\n"
            "sys.dont_write_bytecode = True\n"
            "sys.argv = [KIT + '/devkit.py', 'hook', '--host', 'antigravity', '--event', sys.argv[1]]\n"
            "runpy.run_path(KIT + '/devkit.py', run_name='__main__')\n")


def _antigravity(kit: Path, folder: Path, remove: bool) -> None:
    """A plugin in Antigravity's global customization root with hooks, rules, and the skill."""
    if remove:
        if (folder / "plugin.json").is_file() and _load(folder / "plugin.json").get("name") == PLUGIN:
            shutil.rmtree(folder)
        return
    if folder.exists() and _load(folder / "plugin.json").get("name") not in (None, PLUGIN):
        raise UserLevelError(f"{folder} belongs to another plugin.")
    folder.mkdir(parents=True, exist_ok=True)
    _save(folder / "plugin.json", {"name": PLUGIN})
    (folder / ANTIGRAVITY_LAUNCHER).write_text(_launcher(kit), encoding="utf-8")

    interpreter = "python" if os.name == "nt" else "python3"

    def handler(event: str) -> dict:
        return {"type": "command", "command": f"{interpreter} {ANTIGRAVITY_LAUNCHER} {event}", "timeout": 60}

    _save(folder / "hooks.json", {PLUGIN: {
        "PreInvocation": [handler("prompt")],
        "PreToolUse": [{"matcher": ANTIGRAVITY_TOOLS, "hooks": [handler("pre-tool-use")]}],
        "Stop": [handler("stop")],
    }})
    rules = folder / "rules"
    rules.mkdir(exist_ok=True)
    (rules / "universal-dev-kit.md").unlink(missing_ok=True)  # Earlier versions; ignored without frontmatter.
    (rules / "AGENTS.md").write_text(f"# Universal Dev Kit\n\n- {_pointer(kit)}\n", encoding="utf-8")
    skill = folder / "skills" / PLUGIN
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(_skill(kit), encoding="utf-8")


def _uses_shared_skill(home: Path) -> bool:
    """Claude or Codex still runs this kit's hooks, so the shared skill must stay."""
    for path in (home / ".claude" / "settings.json", home / ".codex" / "hooks.json"):
        try:
            if MARKER.search(path.read_text(encoding="utf-8-sig")):
                return True
        except OSError:
            continue
    return False


def install(kit: Path, hosts: tuple[str, ...], *, remove: bool = False, home: Path | None = None) -> dict:
    home = home or Path.home()
    unknown = set(hosts) - set(HOSTS)
    if not hosts or unknown:
        raise UserLevelError(f"Choose from: {', '.join(HOSTS)}.")
    kit = kit.resolve()
    changed: dict[str, list[str]] = {}
    pointer = None if remove else _pointer(kit)
    for host in hosts:
        files = []
        if host == "claude":
            settings = home / ".claude" / "settings.json"
            _save(settings, _hooks(_load(settings), kit, host, remove))
            files.append(str(settings))
            rule = home / ".claude" / "rules" / "universal-dev-kit.md"
            if remove:
                if rule.is_file() and MANAGED_RULE in rule.read_text(encoding="utf-8"):
                    rule.unlink()
            else:
                rule.parent.mkdir(parents=True, exist_ok=True)
                rule.write_text(f"{MANAGED_RULE}\n# Universal Dev Kit\n\n- {pointer}\n", encoding="utf-8")
            files.append(str(rule))
        elif host == "codex":
            hooks_file = home / ".codex" / "hooks.json"
            _save(hooks_file, _hooks(_load(hooks_file), kit, host, remove))
            _codex_features(home / ".codex" / "config.toml", remove)
            files += [str(hooks_file), str(home / ".codex" / "config.toml")]
            for agents in (home / ".codex" / "AGENTS.md", home / ".agents" / "AGENTS.md"):
                if _block(agents, pointer):
                    files.append(str(agents))
        else:
            folder = home / ".gemini" / "config" / "plugins" / PLUGIN
            _antigravity(kit, folder, remove)
            files.append(str(folder))
            if _block(home / ".gemini" / "GEMINI.md", None):  # Earlier versions wrote a block there.
                files.append(str(home / ".gemini" / "GEMINI.md"))
        changed[host] = files
    skill = home / ".agents" / "skills" / PLUGIN / "SKILL.md"
    if remove:
        if not _uses_shared_skill(home) and skill.is_file() and _pointer(kit) in skill.read_text(encoding="utf-8"):
            shutil.rmtree(skill.parent)
    elif {"claude", "codex"} & set(hosts):  # Antigravity carries its own copy in the plugin.
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(_skill(kit), encoding="utf-8")
    return {"hosts": changed, "skill": str(skill) if skill.is_file() else None, "removed": remove,
            "note": "Restart each app. Codex and Antigravity ask you to trust new hooks; Claude may ask you to "
                    "review hook changes. Disable this kit's own repository with config --disable-repo."}
