"""Merge a finished OpenSpec change into the living specs and close the task.

Follows OpenSpec's archive semantics: RENAMED, then REMOVED, then MODIFIED, then
ADDED requirement blocks are applied to ``openspec/specs/<capability>/spec.md``,
and the change folder moves to ``openspec/changes/archive/YYYY-MM-DD-<id>/``.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import shutil
from pathlib import Path

from . import workflow

SECTION = re.compile(r"^## (ADDED|MODIFIED|REMOVED|RENAMED) Requirements[ \t]*$", re.MULTILINE)
HEADING = re.compile(r"^### Requirement:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
RENAME = re.compile(r"^[ \t]*-[ \t]*(FROM|TO):[ \t]*`?[ \t]*### Requirement:[ \t]*(.+?)[ \t]*`?[ \t]*$",
                    re.MULTILINE)


class ArchiveError(workflow.WorkflowError):
    """The change cannot be merged into the main specs."""


def _sections(text: str) -> dict[str, str]:
    found = {}
    matches = list(SECTION.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():end]
        stop = re.search(r"^## ", body, re.MULTILINE)
        found[match.group(1)] = body[:stop.start()] if stop else body
    return found


def _blocks(text: str) -> list[tuple[str, str]]:
    headings = list(HEADING.finditer(text))
    blocks = []
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        blocks.append((match.group(1).strip(), text[match.start():end].strip() + "\n"))
    return blocks


def _purpose(delta: str, change_id: str) -> str:
    match = re.search(r"^## Purpose[ \t]*\n(.*?)(?=^## |\Z)", delta, re.MULTILINE | re.DOTALL)
    text = COMMENT.sub("", match.group(1)).strip() if match else ""
    return text or f"TBD - created by archiving change {change_id}. Update Purpose after archive."


def _main_parts(text: str) -> tuple[str, list[tuple[str, str]], str]:
    match = re.search(r"^## Requirements[ \t]*$", text, re.MULTILINE)
    if not match:
        raise ArchiveError("The main spec has no '## Requirements' section.")
    rest = text[match.end():]
    stop = re.search(r"^## ", rest, re.MULTILINE)
    body, after = (rest[:stop.start()], rest[stop.start():]) if stop else (rest, "")
    return text[:match.start()], _blocks(body), after


def merge(main: str | None, delta: str, capability: str, change_id: str) -> str:
    sections = _sections(COMMENT.sub("", delta))
    if not sections:
        raise ArchiveError(f"The delta for {capability} has no ADDED, MODIFIED, REMOVED, or RENAMED section.")
    if main is None:
        main = (f"# {capability} Specification\n\n## Purpose\n{_purpose(delta, change_id)}\n\n"
                "## Requirements\n")
    head, blocks, after = _main_parts(main)
    order = [name for name, _ in blocks]
    content = dict(blocks)
    if "RENAMED" in sections:
        pairs = RENAME.findall(sections["RENAMED"])
        for (kind_from, old), (kind_to, new) in zip(pairs[::2], pairs[1::2]):
            if kind_from != "FROM" or kind_to != "TO" or old not in content or new in content:
                raise ArchiveError(f"Cannot rename requirement {old!r} to {new!r} in {capability}.")
            content[new] = HEADING.sub(f"### Requirement: {new}", content.pop(old), count=1)
            order[order.index(old)] = new
    for name, _ in _blocks(sections.get("REMOVED", "")):
        if name not in content:
            raise ArchiveError(f"Cannot remove missing requirement {name!r} from {capability}.")
        del content[name]
        order.remove(name)
    for name, block in _blocks(sections.get("MODIFIED", "")):
        if name not in content:
            raise ArchiveError(f"Cannot modify missing requirement {name!r} in {capability}.")
        content[name] = block
    for name, block in _blocks(sections.get("ADDED", "")):
        if name in content:
            raise ArchiveError(f"Requirement {name!r} already exists in {capability}. Use MODIFIED instead.")
        content[name] = block
        order.append(name)
    body = "\n".join(content[name] for name in order)
    return head.rstrip() + "\n\n## Requirements\n\n" + body + ("\n" + after if after else "")


def _skip_specs(change: Path) -> bool:
    metadata = change / ".openspec.yaml"
    return metadata.is_file() and bool(
        re.search(r"^skip_specs:[ \t]*true\b", metadata.read_text(encoding="utf-8-sig"), re.MULTILINE))


def archive(root: Path, task: str | None = None) -> dict:
    current = workflow.status(root, task=task)
    if current["phase"] != "done":
        raise workflow.WorkflowError("Archive runs after the task is DONE (status --require-done).")
    state_path = workflow._state_path(root, task)
    state = workflow._read_state(state_path)
    change = root / state["spec"]
    merged, moved = [], None
    if change.is_dir() and change.parent.name == "changes" and not state.get("fast_track"):
        specs_root = change.parent.parent / "specs"
        updates = {}
        if not _skip_specs(change):
            for delta in sorted((change / "specs").rglob("spec.md")):
                capability = delta.parent.relative_to(change / "specs").as_posix()
                target = specs_root / capability / "spec.md"
                existing = target.read_text(encoding="utf-8") if target.is_file() else None
                updates[target] = merge(existing, delta.read_text(encoding="utf-8-sig"), capability, state["task"])
        for target, text in updates.items():  # Validate every capability before writing any.
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            merged.append(target.relative_to(root).as_posix())
        destination = change.parent / "archive" / f"{_dt.date.today().isoformat()}-{state['task']}"
        if destination.exists():
            raise ArchiveError(f"Archive destination already exists: {destination.relative_to(root)}.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(change), str(destination))
        moved = destination.relative_to(root).as_posix()
    history = workflow._base(root) / "history.jsonl"
    with history.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"task": state["task"], "spec": state["spec"], "archived_to": moved,
                                 "merged": merged, "approval": state.get("approval", {}).get("source"),
                                 "verification": (state.get("verification") or {}).get("id")}) + "\n")
    with workflow._lock(state_path):
        state_path.unlink()
    workflow._release_holds(root, state["task"])
    result = workflow._describe(root, None)
    result["message"] = ("Archived. " + (f"Merged {', '.join(merged)}. " if merged else "") +
                         (f"Change moved to {moved}. " if moved else "") +
                         "Commit the archive, then ask the user before merging or pushing the branch.")
    return result
