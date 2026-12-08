"""Opt-in OpenSpec workflow: scaffold, validate, list, and archive changes for large modules.

Completely decoupled from edit-blocking hooks. Uses templates pinned in vendor/openspec.
"""

from __future__ import annotations

import datetime as _dt
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from . import catalog

CHANGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
TEMPLATES = {
    "proposal.md": "proposal",
    "design.md": "design",
    "tasks.md": "tasks",
    "specs/{task}/spec.md": "spec",
}
PROPOSAL_SECTIONS = ("Why", "What Changes", "Impact")
DESIGN_SECTIONS = ("Context", "Goals / Non-Goals", "Decisions", "Risks / Trade-offs")
DELTA_SECTIONS = ("ADDED Requirements", "MODIFIED Requirements", "REMOVED Requirements")
TASK_LINE = re.compile(r"^[ \t]*(?:[-+*]|[0-9]+[.)])[ \t]+\[([ xX])\][ \t]*(.*)$", re.MULTILINE)
TASK_NUMBER = re.compile(r"([0-9]+(?:\.[0-9]+)*)[ \t]+(.+)\Z")
PLACEHOLDER = re.compile(
    r"\b(?:TODO|TBD|FIXME|XXX)\b|<\s*(?:brief description[^>]*|capability-path|"
    r"existing-capability-path|what requirement[^>]*|fill in[^>]*|description|condition|expected outcome)\s*>",
    re.IGNORECASE,
)
COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)
FENCED = re.compile(r"^[ \t]*(?:\x60{3,}|~{3,})[^\n]*\n.*?^[ \t]*(?:\x60{3,}|~{3,})[ \t]*$", re.MULTILINE | re.DOTALL)
REQUIREMENT = re.compile(r"^### Requirement:[ \t]+(.+)$", re.MULTILINE)
SECTION = re.compile(r"^## (ADDED|MODIFIED|REMOVED|RENAMED) Requirements[ \t]*$", re.MULTILINE)
HEADING = re.compile(r"^### Requirement:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
RENAME = re.compile(r"^[ \t]*-[ \t]*(FROM|TO):[ \t]*`?[ \t]*### Requirement:[ \t]*(.+?)[ \t]*`?[ \t]*$", re.MULTILINE)


class OpenSpecError(Exception):
    """An OpenSpec change could not be created, validated, or archived."""


def _validate_id(change_id: str) -> str:
    if not CHANGE_ID.fullmatch(change_id):
        raise OpenSpecError("Change ID must start with a letter or digit and use only letters, digits, hyphens, or underscores.")
    return change_id


def _change_dir(root: Path, change_id: str) -> Path:
    return root / "openspec" / "changes" / _validate_id(change_id)


def _starter(kit: Path, name: str) -> str:
    text = catalog.read_asset(kit, "openspec", f"schemas/spec-driven/templates/{name}.md")
    return (
        "<!-- OpenSpec template by Fission AI and contributors. MIT license, see "
        "the bundled OpenSpec LICENSE in Universal Dev Kit. -->\n" + text.replace("\r\n", "\n")
    )


def list_changes(root: Path) -> list[str]:
    changes = root / "openspec" / "changes"
    if not changes.is_dir():
        return []
    return sorted(
        entry.name for entry in changes.iterdir()
        if entry.is_dir() and entry.name != "archive" and not entry.name.startswith(".")
    )


def scaffold(kit: Path, root: Path, change_id: str) -> dict:
    destination = _change_dir(root, change_id)
    if destination.exists():
        raise OpenSpecError(f"OpenSpec change already exists: {destination.relative_to(root).as_posix()}.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".udk-spec-", dir=destination.parent) as temp:
        stage = Path(temp) / "draft"
        stage.mkdir()
        for rel, template in TEMPLATES.items():
            path = stage / rel.format(task=change_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_starter(kit, template), encoding="utf-8")
        stage.rename(destination)
    files = sorted(p.relative_to(root).as_posix() for p in destination.rglob("*") if p.is_file())
    return {"id": change_id, "path": destination.relative_to(root).as_posix(), "files": files}


def _markdown(path: Path, issues: list[str], label: str) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        issues.append(f"Missing specification file: {label}.")
        return ""
    except (OSError, UnicodeError) as error:
        issues.append(f"Could not read specification file {label}: {error}.")
        return ""

    def strip_comment(match):
        comment = match.group(1)
        if PLACEHOLDER.search(comment):
            issues.append(f"Resolve placeholder in {label}: {comment.strip()[:80]}.")
        return ""

    text = FENCED.sub("", text)
    text = COMMENT.sub(strip_comment, text)
    if pending := PLACEHOLDER.search(text):
        issues.append(f"Resolve placeholder in {label}: {pending.group()}.")
    if not text.strip():
        issues.append(f"The specification is missing or empty: {label}.")
    return text


def _sections(text: str, names: tuple[str, ...], issues: list[str], label: str) -> None:
    for name in names:
        pattern = rf"^## {re.escape(name)}[ \t]*\n(.*?)(?=^## |\Z)"
        matches = re.findall(pattern, text, re.MULTILINE | re.DOTALL)
        usable = "" if len(matches) != 1 else re.sub(
            r"^#+.*$|\*\*(?:Goals|Non-Goals):\*\*", "", matches[0], flags=re.MULTILINE
        )
        if not re.search(r"[^\W_]", usable):
            issues.append(f"Fill the single '## {name}' section in {label}.")


def _plan(text: str, issues: list[str]) -> dict[str, bool]:
    tasks: dict[str, bool] = {}
    for match in TASK_LINE.finditer(text):
        checked, description = match.groups()
        task = TASK_NUMBER.fullmatch(description.rstrip())
        if not task or not task[2].strip():
            issues.append("Every checklist item in tasks.md must have a numeric ID and a description.")
        elif task[1] in tasks:
            issues.append(f"Duplicate task ID in tasks.md: {task[1]}.")
        else:
            tasks[task[1]] = checked != " "
    if not tasks:
        issues.append("Add at least one numbered checklist task to tasks.md.")
    return tasks


def _skip_specs(change: Path, issues: list[str]) -> bool:
    metadata = change / ".openspec.yaml"
    if not metadata.is_file():
        return False
    try:
        content = metadata.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as error:
        issues.append(f"Could not read .openspec.yaml: {error}.")
        return False
    flags = re.findall(r"^skip_specs:[ \t]*(.*?)[ \t]*(?:#.*)?$", content, re.MULTILINE)
    if not flags:
        return False
    if len(flags) != 1 or flags[0] not in ("true", "false"):
        issues.append("Use one boolean 'skip_specs' entry in .openspec.yaml.")
        return False
    if flags[0] == "false":
        return False
    if not re.search(r"^schema:[ \t]+spec-driven[ \t]*(?:#.*)?$", content, re.MULTILINE):
        issues.append("Use 'schema: spec-driven' with 'skip_specs: true' in .openspec.yaml.")
    if any(p.is_file() for p in (change / "specs").rglob("*")):
        issues.append("Remove specification deltas under specs/ or remove 'skip_specs: true'.")
    return True


def _declared_requirements(change: Path, issues: list[str], *, design: str | None = None) -> list[str]:
    declared: set[tuple[str, str]] = set()
    if design is None:
        files = sorted((change / "specs").rglob("spec.md"))
        if not files:
            issues.append("Add at least one delta specification under specs/<capability>/spec.md.")
        entries = [(p.relative_to(change).as_posix(), _markdown(p, issues, p.relative_to(change).as_posix()))
                   for p in files]
    else:
        entries = [("design.md", design)]
    for label, text in entries:
        headings = list(REQUIREMENT.finditer(text))
        if not headings:
            issues.append(f"Add a named '### Requirement:' to {label}.")
        for match in headings:
            name = match.group().rstrip()
            if (label, name) in declared:
                issues.append(f"Duplicate requirement heading in {label}: {name}.")
            declared.add((label, name))
            remainder = text[match.end():]
            body = re.split(r"^#{1,3}[ \t]+", remainder, maxsplit=1, flags=re.MULTILINE)[0]
            scenarios = re.split(r"^#### Scenario:[ \t]*", body, flags=re.MULTILINE)
            if not re.search(r"\w", scenarios[0]):
                issues.append(f"Describe {name} in {label}.")
            category = re.findall(r"^## ([^\n]+)$", text[:match.start()], re.MULTILINE)
            section = category[-1].strip() if category else ""
            if design is None and section not in DELTA_SECTIONS:
                issues.append(f"Put {name} under '## ADDED Requirements', '## MODIFIED Requirements', or "
                              f"'## REMOVED Requirements' in {label}.")
            if design is None and section in ("ADDED Requirements", "MODIFIED Requirements") and \
                    not re.search(r"\b(?:SHALL|MUST)\b", scenarios[0]):
                issues.append(f"State {name} with SHALL or MUST in {label}.")
            if section == "REMOVED Requirements":
                if not re.search(r"(?im)\bReason\*{0,2}\s*:\s*\*{0,2}\s*\S", body):
                    issues.append(f"Document the reason for removing {name} in {label}.")
                if not re.search(r"(?im)\bMigration\*{0,2}\s*:\s*\*{0,2}\s*\S", body):
                    issues.append(f"Document the migration for removing {name} in {label}.")
                continue
            if len(scenarios) == 1:
                issues.append(f"Add acceptance criteria as a '#### Scenario:' for {name} in {label}.")
            for scenario in scenarios[1:]:
                title = scenario.split("\n", 1)[0].strip()
                when = r"(?im)^[ \t]*[-*]?[ \t]*(?:\*\*)?WHEN(?:\*\*)?[ \t]+[^\s*]"
                then = r"(?im)^[ \t]*[-*]?[ \t]*(?:\*\*)?THEN(?:\*\*)?[ \t]+[^\s*]"
                if not title or not re.search(when, scenario) or not re.search(then, scenario):
                    issues.append(f"Each scenario for {name} in {label} needs a title, WHEN, and THEN.")
    return sorted(name for _, name in declared)


def validate(root: Path, change_id: str) -> dict:
    change = _change_dir(root, change_id)
    if not change.is_dir():
        raise OpenSpecError(f"OpenSpec change not found: openspec/changes/{change_id}.")
    issues: list[str] = []
    proposal = _markdown(change / "proposal.md", issues, "proposal.md")
    _sections(proposal, PROPOSAL_SECTIONS, issues, "proposal.md")
    design = _markdown(change / "design.md", issues, "design.md")
    _sections(design, DESIGN_SECTIONS, issues, "design.md")
    tasks = _plan(_markdown(change / "tasks.md", issues, "tasks.md"), issues)
    skip = _skip_specs(change, issues)
    requirements = _declared_requirements(change, issues, design=design if skip else None)
    return {
        "id": change_id,
        "path": change.relative_to(root).as_posix(),
        "valid": not issues,
        "issues": issues,
        "tasks": tasks,
        "requirements": requirements,
    }


def _delta_sections(text: str) -> dict[str, str]:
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
    return text or f"TBD - created by archiving change {change_id}."


def _main_parts(text: str) -> tuple[str, list[tuple[str, str]], str]:
    match = re.search(r"^## Requirements[ \t]*$", text, re.MULTILINE)
    if not match:
        raise OpenSpecError("The main spec has no '## Requirements' section.")
    rest = text[match.end():]
    stop = re.search(r"^## ", rest, re.MULTILINE)
    body, after = (rest[:stop.start()], rest[stop.start():]) if stop else (rest, "")
    return text[:match.start()], _blocks(body), after


def merge(main: str | None, delta: str, capability: str, change_id: str) -> str:
    sections = _delta_sections(COMMENT.sub("", delta))
    if not sections:
        raise OpenSpecError(f"The delta for {capability} has no ADDED, MODIFIED, REMOVED, or RENAMED section.")
    if main is None:
        main = f"# {capability} Specification\n\n## Purpose\n{_purpose(delta, change_id)}\n\n## Requirements\n"
    head, blocks, after = _main_parts(main)
    order = [name for name, _ in blocks]
    content = dict(blocks)
    if "RENAMED" in sections:
        pairs = RENAME.findall(sections["RENAMED"])
        for (kind_from, old), (kind_to, new) in zip(pairs[::2], pairs[1::2]):
            if kind_from != "FROM" or kind_to != "TO" or old not in content or new in content:
                raise OpenSpecError(f"Cannot rename requirement {old!r} to {new!r} in {capability}.")
            content[new] = HEADING.sub(f"### Requirement: {new}", content.pop(old), count=1)
            order[order.index(old)] = new
    for name, _ in _blocks(sections.get("REMOVED", "")):
        if name not in content:
            raise OpenSpecError(f"Cannot remove missing requirement {name!r} from {capability}.")
        del content[name]
        order.remove(name)
    for name, block in _blocks(sections.get("MODIFIED", "")):
        if name not in content:
            raise OpenSpecError(f"Cannot modify missing requirement {name!r} from {capability}.")
        content[name] = block
    for name, block in _blocks(sections.get("ADDED", "")):
        if name in content:
            raise OpenSpecError(f"Requirement {name!r} already exists in {capability}. Use MODIFIED instead.")
        content[name] = block
        order.append(name)
    body = "\n".join(content[name] for name in order)
    return head.rstrip() + "\n\n## Requirements\n\n" + body + ("\n" + after if after else "")


def archive(root: Path, change_id: str, *, delete_change: bool = False) -> dict:
    """Validate, merge delta specs into openspec/specs/, and archive (or delete) the change folder."""
    report = validate(root, change_id)
    if not report["valid"]:
        raise OpenSpecError("OpenSpec change has validation issues:\n- " + "\n- ".join(report["issues"]))
    change = _change_dir(root, change_id)
    specs_root = root / "openspec" / "specs"
    updates: dict[Path, str] = {}
    if not _skip_specs(change, []):
        for delta in sorted((change / "specs").rglob("spec.md")):
            capability = delta.parent.relative_to(change / "specs").as_posix()
            target = specs_root / capability / "spec.md"
            existing = target.read_text(encoding="utf-8") if target.is_file() else None
            updates[target] = merge(existing, delta.read_text(encoding="utf-8-sig"), capability, change_id)
    merged = []
    for target, text in updates.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        merged.append(target.relative_to(root).as_posix())
    moved = None
    if delete_change:
        shutil.rmtree(change)
    else:
        destination = root / "openspec" / "changes" / "archive" / f"{_dt.date.today().isoformat()}-{change_id}"
        if destination.exists():
            raise OpenSpecError(f"Archive destination already exists: {destination.relative_to(root).as_posix()}.")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(change), str(destination))
        moved = destination.relative_to(root).as_posix()
    return {"id": change_id, "merged": merged, "archived_to": moved, "deleted": delete_change}
