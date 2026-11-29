"""Install one portable workflow and the selected project-scoped native hooks."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZipFile

from . import catalog


class AdapterError(Exception):
    """A conflict or an invalid project configuration."""


DIRECTORY = ".universal-dev-kit"
MANIFEST = f"{DIRECTORY}/install.json"
CHECKS = f"{DIRECTORY}/checks.json"
SHARED_POINTER = f"{DIRECTORY}/cache/shared-root"
SHARED_REVISION = "shared_revision"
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
    "antigravity": "^(write_to_file|replace_file_content|multi_replace_file_content|write_file|edit_file)$",
}
EVENT_NAMES = {"PreToolUse": "pre-tool-use", "Stop": "stop", "UserPromptSubmit": "prompt"}
LEGACY_AG_MATCHER = "^(write_to_file|replace_file_content|multi_replace_file_content)$"
HOOK_GROUP = "universal-dev-kit"
START = "<!-- universal-dev-kit:begin -->"
END = "<!-- universal-dev-kit:end -->"
IGNORE_START = "# universal-dev-kit:begin"
IGNORE_END = "# universal-dev-kit:end"
LEGACY_IGNORE_BODY = "\n".join(f"/{DIRECTORY}/{path}" for path in (
    "devkit.py", "udk/", "templates/", "vendor/", "sources.lock.json", "THIRD_PARTY_NOTICES.md",
))
IGNORE_BODY = f"{LEGACY_IGNORE_BODY}\n/{MANIFEST}\n/{DIRECTORY}/cache/"
AGENTS_BODY = "Read and follow `.agents/skills/universal-dev-kit/SKILL.md` for project changes."
LEGACY_SKILLS = {
    SKILL: "b55bb267d37dbc1c282cb51e003ceab44f8f2b1442d717955893f0d73d737271",
    CLAUDE_SKILL: "2374c21338809dee3c1e41d91752e073581c557a4d228f35043ed37e5043accd",
}

# Native hooks send the project location on stdin and may run from a subfolder.
# Resolve it before loading the installed CLI, then replay stdin for the CLI.
LEGACY_BOOTSTRAP = (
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

# Keep the command portable across clones and do not rely on the pipe's system code page.
HOOK_BOOTSTRAP = r"""
import io, json, os, runpy, subprocess, sys
from pathlib import Path

def git(where, *args):
    return subprocess.check_output(
        ['git', '-C', os.fspath(where), *args], stderr=subprocess.DEVNULL,
    )

def failure(reason):
    print(reason, file=sys.stderr)
    if sys.argv[sys.argv.index('--event') + 1] != 'pre-tool-use':
        return {}
    if sys.argv[sys.argv.index('--host') + 1] == 'antigravity':
        return {'decision': 'deny', 'reason': reason}
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse',
            'permissionDecision': 'deny', 'permissionDecisionReason': reason}}

def invoke():
    relative_runner = sys.argv.pop(1)
    try:
        raw = sys.stdin.buffer.read().decode('utf-8-sig') or '{}'
        data = json.loads(raw)
        if not isinstance(data, dict):
            return failure('Universal Dev Kit expected a native hook object.')
        workspaces = data.get('workspacePaths')
        workspace = next((path for path in workspaces if isinstance(path, str) and path), None) if isinstance(workspaces, list) else None
        cwd = data.get('cwd')
        where = cwd if isinstance(cwd, str) and cwd else workspace or os.environ.get('CLAUDE_PROJECT_DIR') or os.getcwd()
        root = Path(os.fsdecode(git(where, 'rev-parse', '--show-toplevel').rstrip(b'\r\n'))).resolve()
        script = root / relative_runner
        if not script.exists():
            main_entry = git(root, 'worktree', 'list', '--porcelain', '-z').split(b'\0', 1)[0]
            if main_entry.startswith(b'worktree '):
                main = Path(os.fsdecode(main_entry[9:])).resolve()
                args = ('rev-parse', '--path-format=absolute', '--git-common-dir')
                if main != root and git(root, *args) == git(main, *args):
                    script = main / relative_runner
        if not script.is_file():
            return failure('Universal Dev Kit runner is missing. Run python <kit>/devkit.py init <project> from the kit checkout.')
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError):
        return failure('Universal Dev Kit could not open the hook workspace. Check the Git project and run the kit init command.')
    sys.path.insert(0, str(script.parent))
    sys.dont_write_bytecode = True
    sys.stdin = io.StringIO(raw)
    sys.argv[0] = str(script)
    sys.argv.extend(['--project', str(root)])
    try:
        runpy.run_path(str(script), run_name='__main__')
    except SystemExit as exc:
        if isinstance(exc.code, str):
            return failure(exc.code)
        raise

sys.stdout.reconfigure(encoding='utf-8')
sys.stderr.reconfigure(encoding='utf-8')
reply = invoke()
if reply is not None:
    print(json.dumps(reply, ensure_ascii=False))
"""

SHARED_RUNNER = b"""#!/usr/bin/env python3
import hashlib
import json
import os
import runpy
import sys
from pathlib import Path

folder = Path(__file__).resolve().parent

def runtime_digest(root):
    names = ["devkit.py", "sources.lock.json", "templates/SKILL.md", "templates/CLAUDE-SKILL.md"]
    names.extend(
        path.relative_to(root).as_posix()
        for path in sorted((root / "udk").glob("*"))
        if path.is_file() and path.suffix in {".py", ".mjs"}
    )
    digest = hashlib.sha256()
    for name in names:
        path = root / name
        if not path.is_file():
            raise ValueError("shared runtime is incomplete")
        digest.update(name.encode("utf-8"))
        digest.update(b"\\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()

try:
    manifest = json.loads((folder / "install.json").read_text(encoding="utf-8-sig"))
    location = manifest.get("shared_root")
    if location is None:
        location = (folder / "cache/shared-root").read_text(encoding="utf-8")
    root = Path(location)
    script = root / "devkit.py"
    if not root.is_absolute() or not script.is_file() or script.resolve() == Path(__file__).resolve():
        raise ValueError("kit checkout missing")
    pinned = manifest.get("shared_digest") or manifest.get("shared_revision")
    if pinned and pinned != runtime_digest(root):
        raise ValueError("shared checkout changed after this project was pinned")
except (OSError, ValueError, TypeError, KeyError):
    raise SystemExit("Universal Dev Kit shared checkout is missing or changed after pinning. Run init --mode shared from the current kit checkout.")
sys.dont_write_bytecode = True
sys.path.insert(0, str(root))
args = sys.argv[1:]
explicit_project = any(arg == "--project" or arg.startswith("--project=") for arg in args)
if not explicit_project and args[:1] not in (["init"], ["uninstall"], ["unpack"]):
    os.chdir(folder.parent)
sys.argv[0] = str(script)
runpy.run_path(str(script), run_name="__main__")
"""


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
        if any(not _valid_command(host, cmd) for cmd in entry["commands"]):
            raise AdapterError(f"Invalid managed hook command in {MANIFEST}: {host}")
    return result


def _owns(relative: str) -> bool:
    package_files = (
        "devkit.py", "sources.lock.json", "THIRD_PARTY_NOTICES.md",
        "templates/SKILL.md", "templates/CLAUDE-SKILL.md",
    )
    if relative in (SKILL, CLAUDE_SKILL, SHARED_POINTER) or relative in {f"{DIRECTORY}/{file}" for file in package_files}:
        return True
    parts = PurePosixPath(relative).parts
    if len(parts) >= 4 and parts[:2] == (DIRECTORY, "vendor"):
        return not any(part.casefold() in {"..", ".git"} or re.search(r"[:\\]", part) for part in parts)
    return bool(
        re.fullmatch(
            r"\.universal-dev-kit/(?:udk/[A-Za-z_][A-Za-z_0-9]*\.(?:py|mjs)|vendor/[A-Za-z0-9_.-]+\.zip|"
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


def _runtime_digest(root: Path) -> str:
    names = ["devkit.py", "sources.lock.json", "templates/SKILL.md", "templates/CLAUDE-SKILL.md"]
    names.extend(
        path.relative_to(root).as_posix()
        for path in sorted((root / "udk").glob("*"))
        if path.is_file() and path.suffix in {".py", ".mjs"}
    )
    digest = hashlib.sha256()
    for name in names:
        path = root / name
        if not path.is_file():
            raise AdapterError(f"Shared runtime is missing {name}.")
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _shared_version(root: Path) -> tuple[Path, str, str]:
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)

    top = git("rev-parse", "--show-toplevel")
    if top.returncode or Path(top.stdout.decode("utf-8").strip()).resolve() != root:
        digest = _runtime_digest(root)
        return root, digest, digest
    head = git("rev-parse", "--verify", "HEAD")
    if head.returncode:
        digest = _runtime_digest(root)
        return root, digest, digest
    revision = head.stdout.decode("ascii").strip()
    common = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if common.returncode:
        raise AdapterError("Could not locate the central kit Git directory.")
    versions = Path(common.stdout.decode("utf-8").strip()) / "universal-dev-kit" / "versions"
    versions.mkdir(parents=True, exist_ok=True)
    destination = versions / revision
    if not destination.is_dir():
        with TemporaryDirectory(prefix=".runtime-", dir=versions) as temp:
            archive = Path(temp) / "runtime.zip"
            draft = Path(temp) / "files"
            result = git("archive", "--format=zip", f"--output={archive}", revision)
            if result.returncode:
                raise AdapterError(f"Could not export the central kit revision {revision}.")
            with ZipFile(archive) as source:
                source.extractall(draft)
            if not (draft / "devkit.py").is_file():
                raise AdapterError(f"Central kit revision {revision} has no runtime.")
            try:
                draft.rename(destination)
            except OSError:
                if not destination.is_dir():
                    raise
    return destination, revision, _runtime_digest(destination)


def _copies(kit_root: Path, hosts: tuple[str, ...], mode: str) -> dict[str, bytes]:
    copies: dict[str, bytes] = {}
    _add_copy(copies, kit_root / "templates/SKILL.md", SKILL)
    if "claude" in hosts:
        _add_copy(copies, kit_root / "templates/CLAUDE-SKILL.md", CLAUDE_SKILL)
    if mode == "shared":
        copies[f"{DIRECTORY}/devkit.py"] = SHARED_RUNNER
        return copies
    for name in ("devkit.py", "sources.lock.json", "THIRD_PARTY_NOTICES.md"):
        # Installed copies always carry the source inventory and its notices.
        _add_copy(copies, kit_root / name, f"{DIRECTORY}/{name}")
    for name in ("SKILL.md", "CLAUDE-SKILL.md"):
        relative = f"templates/{name}"
        _add_copy(copies, kit_root / relative, f"{DIRECTORY}/{relative}")
    for src in sorted(path for path in (kit_root / "udk").iterdir() if path.suffix in {".py", ".mjs"}):
        _add_copy(copies, src, f"{DIRECTORY}/udk/{src.name}")
    for notice in sorted((kit_root / "vendor" / "licenses").glob("*.txt")):
        _add_copy(copies, notice, f"{DIRECTORY}/vendor/licenses/{notice.name}")
    for source in catalog.sources(kit_root):
        for name, path in catalog.verified_files(kit_root, source).items():
            _add_copy(copies, path, f"{DIRECTORY}/{source['directory']}/{name}")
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
    if any(marker.encode() in (data or b"") for marker in markers):
        return data, None, False
    if body is None or (body == "@AGENTS.md" and b"@AGENTS.md" in (data or b"").splitlines()):
        return data, None, True
    updated, entry = _append_block(data, body, markers)
    entry["created"] = entry["created"] or created
    return updated, entry, True


def _recover_block(path: str, data: bytes | None) -> dict | None:
    bodies = {
        "AGENTS.md": (AGENTS_BODY,),
        "CLAUDE.md": ("@AGENTS.md",),
        IGNORE: (LEGACY_IGNORE_BODY, IGNORE_BODY),
    }
    normalized = (data or b"").replace(b"\r\n", b"\n")
    for body in bodies[path]:
        _, entry = _append_block(None, body, _markers(path))
        block = entry["text"].encode()
        if normalized.count(block) == 1 and all(normalized.count(marker.encode()) == 1 for marker in _markers(path)):
            return {**entry, "created": False}
    return None


def _event_commands(host: str, interpreter: str = "python", *, legacy: bool = False) -> dict[str, str]:
    if legacy:
        return {
            event: f'{interpreter} -c "{LEGACY_BOOTSTRAP}" hook --host {host} --event {EVENT_NAMES[event]}'
            for event in ("PreToolUse", "Stop")
        }
    encoded = base64.b64encode(HOOK_BOOTSTRAP.encode()).decode()
    script = f'{interpreter} -c "import base64; exec(base64.b64decode(\'{encoded}\'))" {DIRECTORY}/devkit.py'
    return {
        ("PreInvocation" if host == "antigravity" and event == "UserPromptSubmit" else event):
            f"{script} hook --host {host} --event {cli_event}"
        for event, cli_event in EVENT_NAMES.items()
    }


def _valid_command(host: str, value: object) -> bool:
    if not isinstance(value, str):
        return False
    return bool(re.fullmatch(
        r"python3? -c \"import base64; exec\(base64\.b64decode\('[A-Za-z0-9+/=]+'\)\)\" "
        rf"{re.escape(DIRECTORY)}/devkit\.py hook --host {host} --event (?:pre-tool-use|stop|prompt)", value,
    )) or any(value in _event_commands(host, interpreter, legacy=True).values() for interpreter in ("python", "python3"))


def _direct(host: str, event: str) -> bool:
    return host == "antigravity" and event in {"Stop", "PreInvocation"}


def _recover_hooks(data: bytes | None, host: str) -> dict | None:
    if data is None or f"{DIRECTORY}/devkit.py".encode() not in data:
        return None
    group = _json(data, HOOK_PATHS[host]).get(HOOK_GROUP if host == "antigravity" else "hooks")
    if not isinstance(group, dict):
        return None
    known = {
        cmd
        for interpreter in ("python", "python3")
        for legacy in (False, True)
        for cmd in _event_commands(host, interpreter, legacy=legacy).values()
    }
    commands = set()
    for event in _event_commands(host):
        candidates = group.get(event, [])
        if not isinstance(candidates, list):
            continue
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            handlers = [candidate] if _direct(host, event) else candidate.get("hooks")
            if not isinstance(handlers, list):
                continue
            for handler in handlers:
                command = handler.get("command") if isinstance(handler, dict) else None
                if isinstance(command, str) and command in known:
                    commands.add(command)
    return {"commands": sorted(commands), "created": False} if commands else None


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
    events = _event_commands(host, "python" if shutil.which("python") else "python3")
    commands = events if enable else {}
    previous = (prior or {}).get("commands", [])
    for event in events:
        matchers = group.get(event, [])
        if not isinstance(matchers, list):
            raise AdapterError(f"Unsupported {event} section in {path}")
        direct = _direct(host, event)
        if direct:
            kept = _keep_handlers(matchers, previous, path, event, enable)
        else:
            kept = []
            for matcher in matchers:
                if not isinstance(matcher, dict) or not isinstance(matcher.get("hooks"), list):
                    raise AdapterError(f"Unsupported {event} matcher in {path}")
                approved_matcher = {"hooks"} if event != "PreToolUse" else {"hooks", "matcher"}
                expected = set(matcher) == approved_matcher and (
                    event != "PreToolUse" or matcher.get("matcher") == EDIT_MATCHERS[host] or
                    (host == "antigravity" and matcher.get("matcher") == LEGACY_AG_MATCHER)
                )
                handlers = _keep_handlers(matcher["hooks"], previous, path, event, enable, expected)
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


def _keep_handlers(
    handlers: list, previous: list, path: str, event: str, enable: bool, expected_matcher: bool = True,
) -> list:
    if any(not isinstance(handler, dict) for handler in handlers):
        raise AdapterError(f"Unsupported {event} hook in {path}")
    kept = []
    for handler in handlers:
        command = handler.get("command")
        if command in previous:
            if expected_matcher and handler == {"type": "command", "command": command, "timeout": 30}:
                continue
            if enable:
                raise AdapterError(f"A managed {event} hook was edited in {path}")
        kept.append(handler)
    return kept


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


def _remove_empty_dirs(root: Path, edits: dict[Path, tuple[bytes | None, bytes | None]]) -> None:
    managed = tuple(root / path for path in (
        f"{DIRECTORY}/udk", f"{DIRECTORY}/vendor", f"{DIRECTORY}/templates",
        f"{DIRECTORY}/cache",
        str(PurePosixPath(SKILL).parent), str(PurePosixPath(CLAUDE_SKILL).parent),
    ))
    empty = {
        parent for path, (before, after) in edits.items() if before is not None and after is None
        for parent in path.parents if any(parent.is_relative_to(base) for base in managed)
    }
    for path in sorted(empty, key=lambda path: len(path.parts), reverse=True):
        try:
            if path.resolve() == path:
                path.rmdir()
        except (OSError, RuntimeError):
            continue


def _manifest_tracked(target: Path) -> bool:
    try:
        return subprocess.run(
            ["git", "-C", str(target), "ls-files", "--error-unmatch", "--", MANIFEST],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
        ).returncode == 0
    except OSError:
        return False


def _update(
    target: Path, copies: dict[str, bytes], hosts: tuple[str, ...], hooks: bool,
    *, mode: str = "standalone", shared_root: Path | None = None,
    shared_revision: str | None = None, shared_digest: str | None = None,
) -> dict:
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
    manifest = {"schema": 1, "files": {}, "blocks": {}, "hooks": {}, "mode": mode}
    if shared_root is not None:
        manifest["shared_root"] = str(shared_root)
    if shared_revision is not None:
        manifest[SHARED_REVISION] = shared_revision
        if shared_digest is not None:
            manifest["shared_digest"] = shared_digest
    kept = []

    for relative in sorted(copies.keys() | prior["files"].keys()):
        path = _path(target, relative)
        current = _read(path)
        old_hash = prior["files"].get(relative)
        desired = copies.get(relative)
        current_hash = _owned_hash(relative, current) if current is not None else None
        if raw_manifest is None and desired is not None and current_hash in (
            _owned_hash(relative, desired), LEGACY_SKILLS.get(relative),
        ):
            old_hash = current_hash
        if current is not None and current_hash != old_hash:
            if desired is not None:
                raise AdapterError(f"Existing file would be overwritten: {relative}")
            kept.append(relative)
            continue
        edits[path] = (current, desired)
        if desired is not None:
            manifest["files"][relative] = _owned_hash(relative, desired)

    bodies = {
        "AGENTS.md": AGENTS_BODY if active else None,
        "CLAUDE.md": "@AGENTS.md" if "claude" in hosts else None,
        IGNORE: IGNORE_BODY if active else None,
    }
    for relative, body in bodies.items():
        path = _path(target, relative)
        current = _read(path)
        ownership = prior["blocks"].get(relative) or (None if raw_manifest else _recover_block(relative, current))
        updated, entry, safe = _plan_block(current, ownership, body, _markers(relative))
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
        ownership = prior["hooks"].get(host) or (None if raw_manifest else _recover_hooks(current, host))
        updated, entry = _plan_hooks(current, host, ownership, hooks and host in hosts)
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
    _remove_empty_dirs(target, edits)
    result = {"hosts": list(hosts), "hooks": hooks and active, "kept": kept}
    if active:
        result["mode"] = mode
    if shared_revision is not None:
        result[SHARED_REVISION] = shared_revision
    return result


def install(target: Path, kit_root: Path, hosts: tuple[str, ...], hooks: bool, mode: str | None = None) -> dict:
    """Create or update a project installation without touching global config."""
    if not hosts or set(hosts) - HOOK_PATHS.keys():
        raise AdapterError("Choose codex, claude, or antigravity")
    kit_root = kit_root.resolve()
    target = target.resolve()
    if mode is None:
        previous = _manifest(_read(_path(target, MANIFEST)))
        mode = previous.get("mode") or "shared"
    if mode not in {"shared", "standalone"}:
        raise AdapterError("Choose shared or standalone installation")
    if mode == "shared" and kit_root == target / DIRECTORY:
        raise AdapterError("Use a separate kit checkout to initialize shared mode")
    if mode == "shared":
        shared_root, shared_revision, shared_digest = _shared_version(kit_root)
    else:
        shared_root, shared_revision, shared_digest = None, None, None
    copies = _copies(shared_root or kit_root, hosts, mode)
    if shared_root is not None and _manifest_tracked(target):
        copies[SHARED_POINTER] = str(shared_root).encode("utf-8")
        shared_root = None
    return _update(
        target, copies, tuple(dict.fromkeys(hosts)), hooks,
        mode=mode, shared_root=shared_root, shared_revision=shared_revision, shared_digest=shared_digest,
    )


def uninstall(target: Path) -> dict:
    """Remove only tracked toolkit files and entries. Keep project checks."""
    return _update(target, {}, (), False)
