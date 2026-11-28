"""Inspect and extract pinned upstream source without downloading dependencies."""

import hashlib
import json
import shutil
import stat
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


class CatalogError(Exception):
    """An unavailable, invalid, or ambiguous bundled source."""


def sources(kit: Path) -> list[dict]:
    try:
        lock = json.loads((kit / "sources.lock.json").read_text(encoding="utf-8"))
        return lock["sources"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CatalogError(f"Cannot read the bundled source index: {exc}") from exc


def _archive(kit: Path, source: dict) -> Path:
    archive = (kit / source["archive"]).resolve()
    if not archive.is_relative_to(kit.resolve() / "vendor"):
        raise CatalogError(f"Invalid archive location for {source['id']}.")
    if not archive.is_file():
        raise CatalogError(f"Bundled archive is missing for {source['id']}.")
    return archive


def _source(kit: Path, source_id: str) -> dict:
    for source in sources(kit):
        if source["id"] == source_id:
            return source
    raise CatalogError(f"Unknown source: {source_id}. Run the sources command.")


def check_sources(kit: Path, source_id: str | None = None) -> list[str]:
    selected = [_source(kit, source_id)] if source_id else sources(kit)
    for source in selected:
        archive = _archive(kit, source)
        checksum = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(block)
        if archive.stat().st_size != source["size"] or checksum.hexdigest() != source["sha256"]:
            raise CatalogError(f"Integrity check failed for {source['id']}.")
        with ZipFile(archive) as bundle:
            bad_member = bundle.testzip()
        if bad_member:
            raise CatalogError(f"ZIP member failed integrity check in {source['id']}: {bad_member}")
    return [source["id"] for source in selected]


def _members(bundle: ZipFile) -> dict:
    members = {}
    seen = set()
    prefixes = set()
    for entry in bundle.infolist():
        raw_parts = entry.filename.rstrip("/").split("/")
        if any(not part or part in {".", ".."} or "\\" in part or ":" in part for part in raw_parts):
            raise CatalogError(f"Unsafe archive path: {entry.filename}")
        prefixes.add(raw_parts[0])
        if len(raw_parts) == 1:
            if not entry.is_dir():
                raise CatalogError("Archive contains a file at its root.")
            continue
        path = PurePosixPath(*raw_parts[1:]).as_posix()
        if path.casefold() in seen:
            raise CatalogError(f"Duplicate archive path: {path}")
        seen.add(path.casefold())
        members[path] = entry
    if len(prefixes) != 1:
        raise CatalogError("Archive does not have a single upstream root.")
    return members


def _kind(path: str) -> str:
    parts = PurePosixPath(path).parts
    if parts[-1] == "SKILL.md":
        return "skill"
    for scope, kind in (("hooks", "hook"), ("workflows", "workflow"), ("commands", "command")):
        if scope in parts[:-1]:
            return kind
    return "file"


def inventory(kit: Path, source_id: str | None = None, kind: str = "skill") -> list[dict]:
    selected = [_source(kit, source_id)] if source_id else sources(kit)
    results = []
    for source in selected:
        with ZipFile(_archive(kit, source)) as bundle:
            for path, entry in _members(bundle).items():
                if not entry.is_dir() and (kind == "all" or _kind(path) == kind):
                    results.append({"source": source["id"], "path": path, "kind": _kind(path)})
    return results


def read_asset(kit: Path, source_id: str, selector: str, *, skill: bool = False) -> str:
    source = _source(kit, source_id)
    with ZipFile(_archive(kit, source)) as bundle:
        members = _members(bundle)
        if skill and selector not in members:
            candidates = [
                name for name in members
                if name.endswith(f"/{selector}/SKILL.md") or name == f"{selector}/SKILL.md"
            ]
            if len(candidates) != 1:
                match = ", ".join(candidates) or "no matches"
                raise CatalogError(f"Skill {selector!r} resolved to {match}. Use its full path.")
            selector = candidates[0]
        entry = members.get(selector)
        if not entry or entry.is_dir() or (skill and _kind(selector) != "skill"):
            raise CatalogError(f"Asset not found in {source_id}: {selector}")
        if entry.file_size > 2 * 1024 * 1024:
            raise CatalogError("Asset is too large to display. Extract the bundled source to inspect it.")
        try:
            return bundle.read(entry).decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise CatalogError("Asset is not UTF-8 text. Extract the bundled source to inspect it.") from exc


def unpack(kit: Path, source_id: str, destination: Path) -> Path:
    source = _source(kit, source_id)
    check_sources(kit, source_id)
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise CatalogError("Choose a new extraction directory to keep existing files intact.")
    parent = destination.parent.resolve(strict=True)
    with TemporaryDirectory(prefix=".udk-extract-", dir=parent) as temporary:
        stage = Path(temporary) / "source"
        stage.mkdir()
        with ZipFile(_archive(kit, source)) as bundle:
            for name, entry in _members(bundle).items():
                path = stage / name
                if entry.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                # Keep ZIP symlink payloads as text, like a Git checkout with core.symlinks=false.
                with bundle.open(entry) as original, path.open("xb") as output:
                    shutil.copyfileobj(original, output)
                mode = entry.external_attr >> 16
                if stat.S_ISREG(mode) and mode & 0o111:
                    path.chmod(path.stat().st_mode | (mode & 0o111))
        stage.rename(destination)
    return destination


ERRORS = (CatalogError, OSError, BadZipFile)
