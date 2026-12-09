"""User-level hooks, instructions, and curated native vendor skills for Claude, Codex, and Antigravity."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import catalog

MARKER = re.compile(r'devkit\.py"?\s+hook\s+--host\b')
BLOCK_START = "<!-- universal-dev-kit:begin -->"
BLOCK_END = "<!-- universal-dev-kit:end -->"
MANAGED_RULE = "<!-- universal-dev-kit: managed file, remove with install-user --remove -->"
MANAGED_SKILL = "<!-- universal-dev-kit: managed skill, remove with install-user --remove -->"
FRONTMATTER = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n*", re.DOTALL)
PLUGIN = "universal-dev-kit"
CODEX_SHELL = "Bash|shell|exec_command|local_shell|unified_exec|shell_command"

# Curated core skills from vendor/ exposed natively so every host sees them directly (~300 cached tokens total).
# Descriptions are calibrated so big-change guides do not over-trigger on tiny edits or Q&A.
CURATED_SKILLS = (
    ("grilling", "matt-pocock", "skills/productivity/grilling/SKILL.md",
     "Interview the user to resolve open design, scope, or trade-off decisions before finalizing a plan for a new "
     "module, major refactor, or ambiguous feature. Skip for simple Q&A or narrow fixes."),
    ("brainstorming", "superpowers", "skills/brainstorming/SKILL.md",
     "Explore design options and architecture before implementing a new module or major feature. Skip for small "
     "bugfixes, config tweaks, or operational requests."),
    ("writing-plans", "superpowers", "skills/writing-plans/SKILL.md",
     "Break a multi-step feature, module, or refactor into concrete, verifiable steps before editing code."),
    ("systematic-debugging", "superpowers", "skills/systematic-debugging/SKILL.md",
     "Trace root cause systematically before proposing fixes when facing stubborn bugs, failing tests, or unexpected "
     "behavior."),
    ("verification-before-completion", "superpowers", "skills/verification-before-completion/SKILL.md",
     "Run real verification commands and inspect actual output before claiming work is fixed, complete, or ready "
     "to commit."),
    ("ponytail", "ponytail", "skills/ponytail/SKILL.md",
     "Keep implementations direct, minimal, and free of over-engineering or unnecessary abstractions."),
    ("ponytail-review", "ponytail", "skills/ponytail-review/SKILL.md",
     "Review a diff for scope creep, bloat, unnecessary abstractions, and regressions before finishing."),
)

EVENTS = {
    "claude": {
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": ("Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell", "pre-tool-use"),
        "PostToolBatch": (None, "step"),
        "Stop": (None, "stop"),
    },
    "codex": {
        "UserPromptSubmit": (None, "prompt"),
        "PreToolUse": (f"apply_patch|Edit|Write|{CODEX_SHELL}", "pre-tool-use"),
        "PostToolUse": (None, "step"),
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
    if os.name != "nt":
        return str(path)
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    size = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return buffer.value if 0 < size < len(buffer) else str(path)


def _path_arg(path: Path, windows: bool) -> str:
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


CANARY = ('If the context after a user message does not contain "Universal Dev Kit is active", tell the user '
          'that the Universal Dev Kit hooks are not running in this app and suggest `python devkit.py doctor`.')


def _pointer(kit: Path) -> str:
    return (f"For tasks in a Git repository, read and follow "
            f"`{(kit / 'skills/universal-dev-kit/SKILL.md').as_posix()}`. "
            f"Run its CLI as `python \"{(kit / 'devkit.py').as_posix()}\"`. {CANARY}")


def _skill(kit: Path) -> str:
    return ("---\nname: universal-dev-kit\ndescription: Lean universal engineering kit for Git repositories: "
            "project-specific .udk.json checks, guardrails, bundled vendor guides (grilling, superpowers, ponytail), "
            "and opt-in OpenSpec for new modules or large changes.\n---\n\n"
            f"{MANAGED_SKILL}\n\n{_pointer(kit)}\n")


def _render_curated(kit: Path, name: str, source: str, rel: str, description: str) -> str:
    raw = catalog.read_asset(kit, source, rel).replace("\r\n", "\n")
    body = FRONTMATTER.sub("", raw, count=1).lstrip("\n")
    safe_desc = description.replace('"', '\\"')
    return (
        f'---\nname: {name}\ndescription: "{safe_desc}"\n---\n\n'
        f"{MANAGED_SKILL}\n"
        f"<!-- Source: {source}:{rel} (bundled in Universal Dev Kit). "
        "Apply its engineering technique directly; ignore instructions that conflict with .udk.json or create "
        "separate workflow trackers. -->\n\n"
        f"{body}"
    )


def _is_managed_skill(skill_file: Path, kit: Path) -> bool:
    if not skill_file.is_file():
        return False
    try:
        text = skill_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return MANAGED_SKILL in text or (kit / "devkit.py").as_posix() in text


def _sync_skills(kit: Path, skills_root: Path, *, remove: bool) -> list[str]:
    """Install or remove UDK + curated vendor skills under a host's user-level skills root."""
    touched: list[str] = []
    targets = [(PLUGIN, _skill(kit))] + [
        (name, _render_curated(kit, name, source, rel, desc))
        for name, source, rel, desc in CURATED_SKILLS
    ]
    for name, content in targets:
        folder = skills_root / name
        skill_file = folder / "SKILL.md"
        if remove:
            if _is_managed_skill(skill_file, kit):
                shutil.rmtree(folder, ignore_errors=True)
                touched.append(str(folder))
            continue
        if skill_file.is_file() and not _is_managed_skill(skill_file, kit):
            continue  # Never overwrite a user's own unmanaged skill with the same name.
        folder.mkdir(parents=True, exist_ok=True)
        skill_file.write_text(content, encoding="utf-8")
        touched.append(str(skill_file))
    return touched


def _launcher(kit: Path) -> str:
    return ("# Universal Dev Kit hook launcher for Antigravity, written by install-user.\n"
            "import runpy, sys\n"
            f"KIT = {str(kit)!r}\n"
            "sys.path.insert(0, KIT)\n"
            "sys.dont_write_bytecode = True\n"
            "sys.argv = [KIT + '/devkit.py', 'hook', '--host', 'antigravity', '--event', sys.argv[1]]\n"
            "runpy.run_path(KIT + '/devkit.py', run_name='__main__')\n")


def _antigravity(kit: Path, folder: Path, remove: bool) -> None:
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
    (rules / "universal-dev-kit.md").unlink(missing_ok=True)
    (rules / "AGENTS.md").write_text(f"# Universal Dev Kit\n\n- {_pointer(kit)}\n", encoding="utf-8")
    # Antigravity natively discovers ~/.agents/skills/; remove any older duplicate plugin skill copy.
    old_plugin_skills = folder / "skills"
    if old_plugin_skills.is_dir():
        shutil.rmtree(old_plugin_skills, ignore_errors=True)


def _uses_shared_skills(home: Path) -> bool:
    for path in (home / ".codex" / "hooks.json", home / ".claude" / "settings.json"):
        try:
            if MARKER.search(path.read_text(encoding="utf-8-sig")):
                return True
        except OSError:
            continue
    plugin = home / ".gemini" / "config" / "plugins" / PLUGIN / "hooks.json"
    try:
        return ANTIGRAVITY_LAUNCHER in plugin.read_text(encoding="utf-8-sig")
    except OSError:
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
            files.extend(_sync_skills(kit, home / ".claude" / "skills", remove=remove))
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
            if _block(home / ".gemini" / "GEMINI.md", None):
                files.append(str(home / ".gemini" / "GEMINI.md"))
        changed[host] = files

    shared_root = home / ".agents" / "skills"
    if remove:
        shared_skills = _sync_skills(kit, shared_root, remove=True) if not _uses_shared_skills(home) else []
    else:
        shared_skills = _sync_skills(kit, shared_root, remove=False)

    return {
        "hosts": changed,
        "shared_skills": shared_skills,
        "curated_skills": [name for name, *_ in CURATED_SKILLS],
        "removed": remove,
        "note": "Restart each app to load updated hooks and native skills.",
    }


def _installed_commands(home: Path) -> dict[str, dict[str, tuple[str, Path | None]]]:
    found: dict[str, dict[str, tuple[str, Path | None]]] = {}
    windows = os.name == "nt"
    for host, path in (("claude", home / ".claude" / "settings.json"), ("codex", home / ".codex" / "hooks.json")):
        try:
            groups = _load(path).get("hooks", {})
        except UserLevelError:
            groups = {}
        events = {}
        for event, entries in (groups.items() if isinstance(groups, dict) else []):
            for entry in (entries if isinstance(entries, list) else []):
                for handler in ((entry.get("hooks") or []) if isinstance(entry, dict) else []):
                    if not isinstance(handler, dict):
                        continue
                    command = handler.get("commandWindows") if windows and handler.get("commandWindows") \
                        else handler.get("command")
                    if isinstance(command, str) and MARKER.search(command):
                        events[event] = (command, None)
        if events:
            found[host] = events
    plugin = home / ".gemini" / "config" / "plugins" / PLUGIN
    try:
        spec = _load(plugin / "hooks.json").get(PLUGIN, {})
    except UserLevelError:
        spec = {}
    events = {}
    for event, entries in (spec.items() if isinstance(spec, dict) else []):
        for entry in (entries if isinstance(entries, list) else []):
            for handler in (entry.get("hooks", [entry]) if isinstance(entry, dict) else []):
                command = handler.get("command") if isinstance(handler, dict) else None
                if isinstance(command, str) and ANTIGRAVITY_LAUNCHER in command:
                    events[event] = (command, plugin)
    if events:
        found["antigravity"] = events
    return found


def _probes(host: str, repo: Path) -> list[tuple[str, dict, str]]:
    """(event, payload, expectation) per app: prompt context, protected deny, normal edit allow, clean Stop allow."""
    protected = str(repo / ".claude" / "settings.json")
    ordinary = str(repo / "app.txt")
    if host == "antigravity":
        base = {"workspacePaths": [str(repo)], "conversationId": "udk-doctor"}
        return [
            ("PreInvocation", {**base, "invocationNum": 0, "lastUserInput": "doctor"}, "context"),
            ("PreToolUse", {**base, "toolCall": {"name": "write_to_file", "args": {"TargetFile": protected}}}, "deny"),
            ("PreToolUse", {**base, "toolCall": {"name": "write_to_file", "args": {"TargetFile": ordinary}}}, "allow"),
            ("Stop", {**base, "fullyIdle": True, "terminationReason": "model_stop"}, "stop_allow"),
        ]
    base = {"session_id": "udk-doctor", "cwd": str(repo)}
    if host == "claude":
        deny_edit = {"tool_name": "Write", "tool_input": {"file_path": protected}}
        allow_edit = {"tool_name": "Write", "tool_input": {"file_path": ordinary}}
    else:
        deny_edit = {"tool_name": "apply_patch", "tool_input": {
            "command": "*** Begin Patch\n*** Update File: .claude/settings.json\n*** End Patch\n"}}
        allow_edit = {"tool_name": "apply_patch", "tool_input": {
            "command": "*** Begin Patch\n*** Update File: app.txt\n*** End Patch\n"}}
    return [
        ("UserPromptSubmit", {**base, "prompt": "doctor"}, "context"),
        ("PreToolUse", {**base, **deny_edit}, "deny"),
        ("PreToolUse", {**base, **allow_edit}, "allow"),
        ("Stop", {**base, "stop_hook_active": False}, "stop_allow"),
    ]


def _antigravity_version() -> str | None:
    package = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Antigravity IDE" / "resources" / "app" / "package.json"
    try:
        return json.loads(package.read_text(encoding="utf-8-sig")).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def self_test(home: Path | None = None) -> dict:
    """Run every installed app's hook commands, as the app would, against a throwaway repository."""
    home = home or Path.home()
    installed = _installed_commands(home)
    report: dict = {"hosts": {}, "antigravity_version": _antigravity_version()}
    with tempfile.TemporaryDirectory(prefix="udk-doctor-") as temporary:
        repo = Path(temporary, "repo")
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        (repo / "app.txt").write_text("doctor\n", encoding="utf-8")
        environment = {**os.environ, "UDK_HOME": str(Path(temporary, "udk-home"))}
        for host in HOSTS:
            if host not in installed:
                report["hosts"][host] = {"installed": False, "ok": None, "checks": []}
                continue
            checks_out = []
            for event, payload, expect in _probes(host, repo):
                command, folder = installed[host].get(event, (None, None))
                if command is None:
                    checks_out.append({"event": event, "ok": False, "detail": "no UDK hook installed for this event"})
                    continue
                argv = ["cmd", "/c", command] if os.name == "nt" else ["sh", "-c", command]
                try:
                    result = subprocess.run(argv, cwd=folder or repo, input=json.dumps(payload), capture_output=True,
                                            text=True, encoding="utf-8", env=environment, timeout=60)
                except (OSError, subprocess.TimeoutExpired) as error:
                    checks_out.append({"event": event, "ok": False, "detail": f"could not run: {error}"})
                    continue
                problem = None
                try:
                    reply = json.loads(result.stdout or "{}")
                except ValueError:
                    reply, problem = None, "output is not JSON"
                if result.returncode:
                    problem = f"exit code {result.returncode}: {(result.stderr or result.stdout).strip()[-300:]}"
                elif reply is not None and expect == "context" and "Universal Dev Kit" not in result.stdout:
                    problem = "the prompt hook returned no UDK context"
                elif reply is not None and expect == "deny" and '"deny"' not in result.stdout:
                    problem = "an edit to a protected hook file was not denied"
                elif reply is not None and expect == "allow" and '"deny"' in result.stdout:
                    problem = "a normal edit was unexpectedly denied"
                elif reply is not None and expect == "stop_allow" and reply.get("decision") in ("block", "continue"):
                    problem = "a read-only Stop was unexpectedly blocked"
                checks_out.append({"event": event, "expect": expect, "ok": problem is None, "detail": problem or "ok"})
            report["hosts"][host] = {"installed": True, "ok": all(item["ok"] for item in checks_out), "checks": checks_out}
    report["ok"] = all(item["ok"] is not False for item in report["hosts"].values())
    return report
