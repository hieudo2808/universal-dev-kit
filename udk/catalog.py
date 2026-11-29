"""Read pinned upstream sources directly from the vendor directory."""

import hashlib
import json
import re
import shutil
from pathlib import Path, PurePosixPath


class CatalogError(Exception):
    """An unavailable, invalid, or ambiguous bundled source."""


def sources(kit: Path) -> list[dict]:
    try:
        lock = json.loads((kit / "sources.lock.json").read_text(encoding="utf-8"))
        if lock["schema"] != 2 or not isinstance(lock["sources"], list):
            raise ValueError("unsupported source index")
        return lock["sources"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CatalogError(f"Cannot read the bundled source index: {exc}") from exc


def _selected(kit: Path, source_id: str | None) -> list[dict]:
    entries = sources(kit)
    if source_id is None:
        return entries
    matches = [source for source in entries if source["id"] == source_id]
    if len(matches) != 1:
        raise CatalogError(f"Unknown or ambiguous source: {source_id}. Run the sources command.")
    return matches


def _directory(kit: Path, source: dict) -> Path:
    source_id = source["id"]
    if not re.fullmatch(r"[a-z][a-z0-9-]*", source_id) or source["directory"] != f"vendor/{source_id}":
        raise CatalogError(f"Invalid directory location for {source_id}.")
    directory = kit.resolve() / source["directory"]
    if not directory.is_dir() or directory.resolve() != directory:
        raise CatalogError(f"Bundled source directory is missing or linked: {source_id}.")
    return directory


def _files(directory: Path) -> dict[str, Path]:
    files = {}
    for path in directory.rglob("*"):
        relative = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise CatalogError(f"Unexpected link in {directory.name}: {relative}")
        if path.is_file():
            files[relative] = path
    return dict(sorted(files.items()))


def source_digest(files: dict[str, Path]) -> str:
    digest = hashlib.sha256()
    for relative, path in files.items():
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def verified_files(kit: Path, source: dict) -> dict[str, Path]:
    directory = _directory(kit, source)
    files = _files(directory)
    if len(files) != source["files"] or source_digest(files) != source["sha256"]:
        raise CatalogError(f"Source tree integrity check failed for {source['id']}.")
    return files


def check_sources(kit: Path, source_id: str | None = None) -> list[str]:
    selected = _selected(kit, source_id)
    for source in selected:
        verified_files(kit, source)
    return [source["id"] for source in selected]


def _kind(path: str) -> str:
    parts = PurePosixPath(path).parts
    if parts[:2] == (".github", "workflows"):
        return "file"
    if parts[-1] == "SKILL.md":
        return "skill"
    for scope, kind in (("hooks", "hook"), ("workflows", "workflow"), ("commands", "command")):
        if scope in parts[:-1]:
            return kind
    if "scripts" in parts[:-1] and PurePosixPath(path).suffix in {".py", ".js", ".mjs", ".cjs", ".sh", ".ps1", ".ts"}:
        return "script"
    return "file"


def inventory(kit: Path, source_id: str | None = None, kind: str = "skill") -> list[dict]:
    results = []
    for source in _selected(kit, source_id):
        for path in _files(_directory(kit, source)):
            if kind == "all" or _kind(path) == kind:
                results.append({"source": source["id"], "path": path, "kind": _kind(path)})
    return results


def read_asset(kit: Path, source_id: str, selector: str, *, skill: bool = False) -> str:
    source = _selected(kit, source_id)[0]
    directory = _directory(kit, source)
    relative = PurePosixPath(selector)
    if relative.is_absolute() or ".." in relative.parts or any(c in selector for c in "\\:"):
        raise CatalogError(f"Invalid source path: {selector}")
    path = directory / relative
    if skill and not path.is_file():
        candidates = [
            name for name in _files(directory)
            if PurePosixPath(name).name == "SKILL.md" and PurePosixPath(name).parent.name == selector
        ]
        if len(candidates) != 1:
            match = ", ".join(candidates) or "no matches"
            raise CatalogError(f"Skill {selector!r} resolved to {match}. Use its full path.")
        path = directory / candidates[0]
    if not path.is_file() or path.resolve() != path or (skill and path.name != "SKILL.md"):
        raise CatalogError(f"Asset not found in {source_id}: {selector}")
    if path.stat().st_size > 2 * 1024 * 1024:
        raise CatalogError(f"Asset is too large to display. Open {path} directly.")
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CatalogError(f"Asset is not UTF-8 text. Open {path} directly.") from exc


def unpack(kit: Path, source_id: str, destination: Path) -> Path:
    source = _selected(kit, source_id)[0]
    directory = _directory(kit, source)
    destination = destination.resolve()
    if destination.is_relative_to(directory) or destination.exists():
        raise CatalogError("Choose a new destination outside the upstream source directory.")
    verified_files(kit, source)
    shutil.copytree(directory, destination)
    return destination


ERRORS = (CatalogError, OSError)
