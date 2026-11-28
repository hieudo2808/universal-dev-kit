"""Install one portable workflow and the selected project-scoped native hooks."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile


class AdapterError(Exception):
    """A conflict or an invalid project configuration."""


DIRECTORY = ".universal-dev-kit"
MANIFEST = f"{DIRECTORY}/install.json"
CHECKS = f"{DIRECTORY}/checks.json"
SKILL = ".agents/skills/universal-dev-kit/SKILL.md"
CLAUDE_SKILL = ".claude/skills/universal-dev-kit/SKILL.md"
IGNORE = ".gitignore"
HOOK_PATHS = {
    "codex": ".codex/hooks.json",
    "claude": ".claude/settings.json",
    "antigravity": ".agents/hooks.json",
}
EDIT_MATCHERS = {
    "codex": "^(apply_patch|Edit|Write)$",
    "claude": "^(Edit|Write|MultiEdit|NotebookEdit)$",
    "antigravity": "^(write_to_file|replace_file_content|multi_replace_file_content)$",
}
EVENT_NAMES = {"PreToolUse": "pre-tool-use", "Stop": "stop"}
HOOK_GROUP = "universal-dev-kit"
START = "<!-- universal-dev-kit:begin -->"
END = "<!-- universal-dev-kit:end -->"
IGNORE_START = "# universal-dev-kit:begin"
IGNORE_END = "# universal-dev-kit:end"
IGNORE_BODY = "\n".join(f"/{DIRECTORY}/{path}" for path in (
    "devkit.py", "udk/", "templates/", "vendor/", "sources.lock.json", "THIRD_PARTY_NOTICES.md",
))

# Native hooks send the project location on stdin and may run from a subfolder.
# Resolve it before loading the installed CLI, then replay stdin for the CLI.
HOOK_BOOTSTRAP = (
    "import io,json,os,runpy,subprocess,sys; from pathlib import Path; "
    "raw=sys.stdin.read(); data=json.loads(raw or '{}'); "
    "where=data.get('cwd') or next(iter(data.get('workspacePaths') or []),None) "
    "or os.environ.get('CLAUDE_PROJECT_DIR') or os.getcwd(); "
    "root=Path(os.fsdecode(subprocess.check_output(['git','-C',where,'rev-parse',"
    "'--show-toplevel']).rstrip(b'\\r\\n'))); "
    f"script=root/'{DIRECTORY}/devkit.py'; "
    "sys.path.insert(0,str(script.parent)); sys.dont_write_bytecode=True; "
    "sys.stdin=io.StringIO(raw); sys.argv[0]=str(script); "
    "sys.argv.extend(['--project',str(root)]); runpy.run_path(str(script),run_name='__main__')"
)


def _path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str):
        raise AdapterError("Invalid project path")
    parts = PurePosixPath(relative)
    if not parts.parts or parts.is_absolute() or ".." in parts.parts or re.search(r"[:\\]", relative):
        raise AdapterError(f"Invalid project path {relative}")
    path = root.joinpath(*parts.parts)
    if path.resolve() != path:
        raise AdapterError(f"Refusing to follow a link at {relative}")
    return path


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AdapterError(str(exc)) from exc


def _json(data: bytes | None, path: str) -> dict:
    if data is None:
        return {}
    try:
        result = json.loads(data.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise AdapterError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(result, dict):
        raise AdapterError(f"Expected a JSON object in {path}")
    return result


def _encode(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(data: bytes | None) -> dict:
    if data is None:
        return {"schema": 1, "files": {}, "blocks": {}, "hooks": {}}
    result = _json(data, MANIFEST)
    if result.get("schema") != 1 or any(
        not isinstance(result.get(key), dict) for key in ("files", "blocks", "hooks")
    ):
        raise AdapterError(f"Unknown format in {MANIFEST}")
    for path, digest in result["files"].items():
        if not _owns(path) or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise AdapterError(f"Invalid owned file in {MANIFEST}: {path}")
    for path, entry in result["blocks"].items():
        if path not in ("AGENTS.md", "CLAUDE.md", IGNORE) or not isinstance(entry, dict):
            raise AdapterError(f"Invalid managed block in {MANIFEST}: {path}")
        start, end = _markers(path)
        text = entry.get("text")
        if not isinstance(text, str) or not text.startswith(start + "\n") or not text.endswith(end + "\n"):
            raise AdapterError(f"Invalid block text in {MANIFEST}: {path}")
    for host, entry in result["hooks"].items():
        if host not in HOOK_PATHS or not isinstance(entry, dict) or not isinstance(entry.get("commands"), list):
            raise AdapterError(f"Invalid managed hooks in {MANIFEST}: {host}")
        if any(not isinstance(cmd, str) or f"{DIRECTORY}/devkit.py" not in cmd for cmd in entry["commands"]):
            raise AdapterError(f"Invalid managed hook command in {MANIFEST}: {host}")
    return result


def _owns(relative: str) -> bool:
    package_files = (
        "devkit.py", "sources.lock.json", "THIRD_PARTY_NOTICES.md",
        "templates/SKILL.md", "templates/CLAUDE-SKILL.md",
    )
    if relative in (SKILL, CLAUDE_SKILL) or relative in {f"{DIRECTORY}/{file}" for file in package_files}:
        return True
    return bool(
        re.fullmatch(
            r"\.universal-dev-kit/(?:udk/[A-Za-z_][A-Za-z_0-9]*\.py|vendor/[A-Za-z0-9_.-]+\.zip|"
            r"vendor/licenses/[A-Za-z0-9_.-]+\.txt)", relative,
        )
    )


def _add_copy(copies: dict[str, bytes], src: Path, destination: str) -> bytes:
    data = _read(src)
    if data is None:
        raise AdapterError(f"The toolkit is missing {src}")
    copies[destination] = data
    return data


def _owned_hash(relative: str, data: bytes) -> str:
    if relative.endswith(".md"):
        data = data.replace(b"\r\n", b"\n")
    return _sha(data)


def _copies(kit_root: Path, hosts: tuple[str, ...]) -> dict[str, bytes]:
    copies: dict[str, bytes] = {}
    for name in ("devkit.py", "sources.lock.json", "THIRD_PARTY_NOTICES.md"):
        # Installed copies always carry the source inventory and its notices.
        _add_copy(copies, kit_root / name, f"{DIRECTORY}/{name}")
    for name in ("SKILL.md", "CLAUDE-SKILL.md"):
        relative = f"templates/{name}"
        _add_copy(copies, kit_root / relative, f"{DIRECTORY}/{relative}")
    for src in sorted((kit_root / "udk").glob("*.py")):
        _add_copy(copies, src, f"{DIRECTORY}/udk/{src.name}")
    for notice in sorted((kit_root / "vendor" / "licenses").glob("*.txt")):
        _add_copy(copies, notice, f"{DIRECTORY}/vendor/licenses/{notice.name}")
    lock = _json(copies[f"{DIRECTORY}/sources.lock.json"], "sources.lock.json")
    if lock.get("schema") != 1 or not isinstance(lock.get("sources"), list):
        raise AdapterError("Unknown bundled source lock format")
    for source in lock["sources"]:
        archive = source.get("archive") if isinstance(source, dict) else None
        if not isinstance(archive, str) or not re.fullmatch(r"vendor/[A-Za-z0-9_.-]+\.zip", archive):
            raise AdapterError("Invalid archive path in the bundled source lock")
        data = _add_copy(copies, _path(kit_root, archive), f"{DIRECTORY}/{archive}")
        if len(data) != source.get("size") or _sha(data) != source.get("sha256"):
            raise AdapterError(f"Invalid bundled archive {archive}")
    copies[SKILL] = copies[f"{DIRECTORY}/templates/SKILL.md"]
    if "claude" in hosts:
        copies[CLAUDE_SKILL] = copies[f"{DIRECTORY}/templates/CLAUDE-SKILL.md"]
    return copies


def _markers(path: str) -> tuple[str, str]:
    return (IGNORE_START, IGNORE_END) if path == IGNORE else (START, END)


def _append_block(data: bytes | None, text: str, markers: tuple[str, str]) -> tuple[bytes, dict]:
    original = data or b""
    line_end = b"\r\n" if b"\r\n" in original else b"\n"
    separator = bool(original and not original.endswith(b"\n"))
    start, end = markers
    block = f"{start}\n{text}\n{end}\n"
    encoded = block.encode("utf-8").replace(b"\n", line_end)
    return original + (line_end if separator else b"") + encoded, {
        "text": block,
        "created": data is None,
        "separator": separator,
    }


def _remove_block(data: bytes | None, entry: dict, markers: tuple[str, str]) -> tuple[bytes | None, bool]:
    if data is None:
        return None, True
    expected = entry["text"].encode("utf-8")
    for line_end in (b"\n", b"\r\n"):
        block = expected.replace(b"\n", line_end)
        if data.count(block) == 1:
            before, after = data.split(block, 1)
            if entry.get("separator") and before.endswith(line_end) and not after:
                before = before[: -len(line_end)]
            remaining = before + after
            return (remaining if remaining or not entry.get("created") else None), True
    if all(marker.encode() not in data for marker in markers):
        return data, True
    return data, False


def _plan_block(data: bytes | None, prior: dict | None, body: str | None, markers: tuple[str, str]) -> tuple[bytes | None, dict | None, bool]:
    created = False
    if prior:
        created = prior.get("created", False)
        data, removed = _remove_block(data, prior, markers)
        if not removed:
            return data, prior, False
    if body is None or (body == "@AGENTS.md" and b"@AGENTS.md" in (data or b"").splitlines()):
        return data, None, True
    if any(marker.encode() in (data or b"") for marker in markers):
        return data, None, False
    updated, entry = _append_block(data, body, markers)
    entry["created"] = entry["created"] or created
    return updated, entry, True


def _event_commands(host: str) -> dict[str, str]:
    interpreter = "python" if shutil.which("python") else "python3"
    return {
        event: f'{interpreter} -c "{HOOK_BOOTSTRAP}" hook --host {host} --event {cli_event}'
        for event, cli_event in EVENT_NAMES.items()
    }


def _plan_hooks(data: bytes | None, host: str, prior: dict | None, enable: bool) -> tuple[bytes | None, dict | None]:
    if not prior and not enable:
        return data, None
    path = HOOK_PATHS[host]
    document = _json(data, path)
    group_name = HOOK_GROUP if host == "antigravity" else "hooks"
    group = document.get(group_name, {})
    if not isinstance(group, dict):
        raise AdapterError(f"Unsupported {group_name} section in {path}")
    if host == "antigravity" and group_name in document and not prior:
        raise AdapterError(f"A hook group named {HOOK_GROUP} already exists in {path}")
    before = _encode(document)
    commands = _event_commands(host) if enable else {}
    previous = (prior or {}).get("commands", [])
    for event in EVENT_NAMES:
        matchers = group.get(event, [])
        if not isinstance(matchers, list):
            raise AdapterError(f"Unsupported {event} section in {path}")
        direct = host == "antigravity" and event == "Stop"
        if direct:
            kept = _keep_handlers(matchers, previous, path, event)
        else:
            kept = []
            for matcher in matchers:
                if not isinstance(matcher, dict) or not isinstance(matcher.get("hooks"), list):
                    raise AdapterError(f"Unsupported {event} matcher in {path}")
                handlers = _keep_handlers(matcher["hooks"], previous, path, event)
                if handlers or not matcher["hooks"]:
                    kept.append({**matcher, "hooks": handlers})
        if event in commands:
            handler = {"type": "command", "command": commands[event], "timeout": 30}
            if direct:
                kept.append(handler)
            else:
                matcher = {"hooks": [handler]}
                if event == "PreToolUse":
                    matcher["matcher"] = EDIT_MATCHERS[host]
                kept.append(matcher)
        if kept:
            group[event] = kept
        else:
            group.pop(event, None)
    if group:
        document[group_name] = group
    else:
        document.pop(group_name, None)
    created = (prior or {}).get("created", data is None)
    encoded = _encode(document)
    if not document and created and not enable:
        return None, None
    return (data if encoded == before else encoded), (
        {"commands": list(commands.values()), "created": created} if enable else None
    )


def _keep_handlers(handlers: list, previous: list, path: str, event: str) -> list:
    if any(not isinstance(handler, dict) for handler in handlers):
        raise AdapterError(f"Unsupported {event} hook in {path}")
    return [handler for handler in handlers if handler.get("command") not in previous]


def _replace(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="wb", delete=False) as temporary:
        temp_path = Path(temporary.name)
        try:
            temporary.write(data)
        except BaseException:
            temporary.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _apply(edits: dict[Path, tuple[bytes | None, bytes | None]]) -> None:
    pending = [(path, before, after) for path, (before, after) in edits.items() if before != after]
    for path, before, _ in pending:
        if _read(path) != before:
            raise AdapterError(f"File changed during setup: {path}")
    applied = []
    try:
        for path, before, after in pending:
            if _read(path) != before:
                raise AdapterError(f"File changed during setup: {path}")
            _replace(path, after)
            applied.append((path, before, after))
    except (AdapterError, OSError) as exc:
        # Roll back writes still matching our version, keeping concurrent edits.
        for path, before, after in reversed(applied):
            if _read(path) == after:
                _replace(path, before)
        raise AdapterError(f"Could not update project files: {exc}") from exc


def _update(target: Path, copies: dict[str, bytes], hosts: tuple[str, ...], hooks: bool) -> dict:
    target = target.resolve()
    if not target.is_dir():
        raise AdapterError(f"Project directory does not exist: {target}")
    manifest_path = _path(target, MANIFEST)
    raw_manifest = _read(manifest_path)
    prior = _manifest(raw_manifest)
    active = bool(hosts)
    if not active and raw_manifest is None:
        return {"hosts": [], "hooks": False, "kept": []}
    edits: dict[Path, tuple[bytes | None, bytes | None]] = {}
    manifest = {"schema": 1, "files": {}, "blocks": {}, "hooks": {}}
    kept = []

    for relative in sorted(copies.keys() | prior["files"].keys()):
        path = _path(target, relative)
        current = _read(path)
        old_hash = prior["files"].get(relative)
        desired = copies.get(relative)
        if current is not None and _owned_hash(relative, current) != old_hash:
            if desired is not None:
                raise AdapterError(f"Existing file would be overwritten: {relative}")
            kept.append(relative)
            continue
        edits[path] = (current, desired)
        if desired is not None:
            manifest["files"][relative] = _owned_hash(relative, desired)

    bodies = {
        "AGENTS.md": "Read and follow `.agents/skills/universal-dev-kit/SKILL.md` for project changes." if active else None,
        "CLAUDE.md": "@AGENTS.md" if "claude" in hosts else None,
        IGNORE: IGNORE_BODY if active else None,
    }
    for relative, body in bodies.items():
        path = _path(target, relative)
        current = _read(path)
        updated, entry, safe = _plan_block(current, prior["blocks"].get(relative), body, _markers(relative))
        if not safe:
            if active:
                raise AdapterError(f"Existing managed block would be overwritten: {relative}")
            kept.append(relative)
            continue
        edits[path] = (current, updated)
        if entry:
            manifest["blocks"][relative] = entry

    for host, relative in HOOK_PATHS.items():
        path = _path(target, relative)
        current = _read(path)
        updated, entry = _plan_hooks(current, host, prior["hooks"].get(host), hooks and host in hosts)
        edits[path] = (current, updated)
        if entry:
            manifest["hooks"][host] = entry

    if active:
        cfg = _path(target, CHECKS)
        current = _read(cfg)
        if current is None:
            edits[cfg] = (None, _encode({"commands": [], "manual": []}))
    # Write ownership last and only after all paths and configurations validate.
    edits[manifest_path] = (raw_manifest, _encode(manifest) if active else None)
    _apply(edits)
    return {"hosts": list(hosts), "hooks": hooks and active, "kept": kept}


def install(target: Path, kit_root: Path, hosts: tuple[str, ...], hooks: bool) -> dict:
    """Create or update a project installation without touching global config."""
    if not hosts or set(hosts) - HOOK_PATHS.keys():
        raise AdapterError("Choose codex, claude, or antigravity")
    return _update(target, _copies(kit_root.resolve(), hosts), tuple(dict.fromkeys(hosts)), hooks)


def uninstall(target: Path) -> dict:
    """Remove only tracked toolkit files and entries. Keep project checks."""
    return _update(target, {}, (), False)
