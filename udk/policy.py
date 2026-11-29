"""Validate the approved OpenSpec change and its verification policy."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re


KINDS = ("feature", "bugfix", "refactor", "research", "review")
RISKS = ("low", "normal", "high")
PROFILES = ("default", "unity", "web", "ai")
PROFILE_CHECKS = {
    "default": (),
    "unity": ("compile", "edit-mode"),
    "web": ("build", "test", "smoke"),
    "ai": ("eval",),
}
COMPONENT_CHECKS = {
    "unity": {
        "gameplay": ("play-mode",),
        "production-build": ("build",),
        "ui": ("play-mode", "visual"),
        "network": ("integration",),
        "scene": ("scene-validation",),
        "prefab": ("prefab-validation",),
    },
    "web": {
        "ui": ("browser",),
        "api": ("integration",),
        "production-build": ("build",),
        "security": ("security",),
    },
    "ai": {
        "tool": ("integration",),
        "mcp": ("integration",),
        "prompt": ("eval",),
        "model": ("eval", "quality"),
        "inference": ("integration", "inference"),
        "production-build": ("build", "integration"),
    },
}
COMPONENTS = tuple(sorted({component for groups in COMPONENT_CHECKS.values() for component in groups}))
CHECKS = Path(".universal-dev-kit/checks.json")
TRACE = "trace.json"
TASK_REVIEW = "@task"
BASELINE_CHECKS = {"bugfix": ("repro", 1), "refactor": ("regression", 0)}
HIGH_RISK_ACCEPTANCE = "high-risk acceptance"
REVIEW_VERDICTS = ("PASS", "FAIL")
REVIEW_SEVERITIES = ("info", "low", "medium", "high", "critical", "blocking")
REVIEW_STATUSES = ("open", "resolved", "accepted")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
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
DELTA_SECTIONS = ("ADDED Requirements", "MODIFIED Requirements", "REMOVED Requirements")
PROPOSAL_SECTIONS = ("Why", "What Changes", "Impact")
DESIGN_SECTIONS = ("Context", "Goals / Non-Goals", "Decisions", "Risks / Trade-offs")


class PolicyError(Exception):
    """The specification and check configuration are incomplete or inconsistent."""


def review_record(content: bytes | None, *, source_revision: str | None,
                  spec_digest: str | None) -> dict:
    """Validate a review record against the exact verified source and spec."""
    if content is None:
        raise PolicyError("Missing structured review record.")
    try:
        value = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as error:
        raise PolicyError("Review evidence must be a UTF-8 JSON record.") from error
    if not isinstance(value, dict):
        raise PolicyError("Review evidence must be a JSON object.")
    verdict = value.get("verdict")
    if verdict not in REVIEW_VERDICTS:
        raise PolicyError("Review verdict must be PASS or FAIL.")
    identity = value.get("reviewer_identity")
    if not isinstance(identity, str) or not identity.strip():
        raise PolicyError("Review evidence needs a declared reviewer_identity.")
    provenance = value.get("reviewer_provenance")
    if not isinstance(provenance, dict):
        raise PolicyError("Review evidence needs reviewer_provenance with source and status.")
    source = provenance.get("source")
    status = provenance.get("status")
    if source not in ("human", "session") or status != "declared":
        raise PolicyError("Review artifacts declare provenance. A self-asserted verified status is invalid.")
    revision = value.get("source_revision")
    if not isinstance(revision, str) or not revision.strip() or revision != source_revision:
        raise PolicyError("Review source_revision does not match the verified source.")
    digest = value.get("spec_digest")
    if not isinstance(digest, str) or not digest.strip() or digest != spec_digest:
        raise PolicyError("Review spec_digest does not match the verified specification.")
    findings = value.get("findings")
    if not isinstance(findings, list):
        raise PolicyError("Review findings must be a list.")
    seen = set()
    for finding in findings:
        if not isinstance(finding, dict):
            raise PolicyError("Each review finding must be an object.")
        finding_id = finding.get("id")
        severity = finding.get("severity")
        finding_status = finding.get("status")
        summary = finding.get("summary")
        if (not isinstance(finding_id, str) or not IDENTIFIER.fullmatch(finding_id) or finding_id in seen or
                severity not in REVIEW_SEVERITIES or finding_status not in REVIEW_STATUSES or
                not isinstance(summary, str) or not summary.strip()):
            raise PolicyError("Each review finding needs a unique id, summary, severity, and resolution status.")
        seen.add(finding_id)
    blocking = [finding["id"] for finding in findings
                if finding["severity"] in ("blocking", "critical", "high") and finding["status"] != "resolved"]
    if verdict == "PASS" and blocking:
        raise PolicyError("A PASS review cannot contain unresolved blocking findings.")
    return {
        "verdict": verdict,
        "findings": findings,
        "reviewer_identity": identity.strip(),
        "reviewer_provenance": {"source": source, "status": status},
        "source_revision": revision,
        "spec_digest": digest,
    }


def dimensions(state: dict) -> dict:
    components = state.get("components", [])
    values = {"kind": state.get("kind", "feature"), "risk": state.get("risk", "normal"),
              "profile": state.get("profile", "default"),
              "components": components}
    for key, choices in (("kind", KINDS), ("risk", RISKS), ("profile", PROFILES)):
        if values[key] not in choices:
            raise PolicyError(f"Invalid {key}: {values[key]!r}. Choose one of {', '.join(choices)}.")
    if (not isinstance(values["components"], list) or
            any(not isinstance(component, str) or not IDENTIFIER.fullmatch(component)
                for component in values["components"]) or
            len(set(values["components"])) != len(values["components"])):
        raise PolicyError("components must be a list of unique valid component IDs.")
    return values


def _strings(value, label: str, *, identifiers: bool = False) -> list[str]:
    if (not isinstance(value, list) or
            any(not isinstance(name, str) or not name.strip() or name != name.strip() or
                any(ord(char) < 32 for char in name) or
                (identifiers and not IDENTIFIER.fullmatch(name)) for name in value) or
            len(set(value)) != len(value)):
        raise PolicyError(f"{label} must be a list of unique, nonempty {'IDs' if identifiers else 'strings'}.")
    return value


def _object(content: bytes | None, label: str) -> dict:
    if content is None:
        raise PolicyError(f"Missing {label}.")
    try:
        value = json.loads(content)
    except ValueError as error:
        raise PolicyError(f"Invalid JSON in {label}.") from error
    if not isinstance(value, dict):
        raise PolicyError(f"Expected a JSON object in {label}.")
    return value


def verification_config(content: bytes | None, state: dict) -> dict:
    settings = dimensions(state)
    raw = _object(content, f"verification config: {CHECKS.as_posix()}")
    commands = raw.get("commands")
    if not isinstance(commands, list) or not commands:
        raise PolicyError(f"Configure at least one verification command in {CHECKS.as_posix()}.")
    parsed = {}
    for index, command in enumerate(commands, start=1):
        if isinstance(command, list):
            command = {"id": f"check-{index}", "argv": command}
        if not isinstance(command, dict):
            raise PolicyError(f"Verification command {index} must be an argv list or an object with id and argv.")
        name, argv = command.get("id"), command.get("argv")
        if not isinstance(name, str) or not IDENTIFIER.fullmatch(name) or name in parsed:
            raise PolicyError(f"Every verification command needs a unique, valid ID. Invalid ID at position {index}.")
        if (not isinstance(argv, list) or not argv or
                any(not isinstance(arg, str) or "\0" in arg for arg in argv) or not argv[0].strip()):
            raise PolicyError(f"Verification command {name} must have a nonempty array of argument strings.")
        parsed[name] = argv
    required = set(PROFILE_CHECKS[settings["profile"]])
    for component in settings["components"]:
        if component not in COMPONENT_CHECKS.get(settings["profile"], {}):
            raise PolicyError(
                f"Component {component!r} is not supported by profile {settings['profile']!r}. "
                f"Choose one of {', '.join(sorted(COMPONENT_CHECKS.get(settings['profile'], {})))}."
            )
        required.update(COMPONENT_CHECKS[settings["profile"]][component])
    profile = settings["profile"]
    writing = settings["kind"] not in ("research", "review")
    if profile == "unity" and writing and not settings["components"]:
        required.update(("play-mode", "build"))
    if profile == "ai" and writing and settings["kind"] == "feature":
        required.add("integration")
    if settings["risk"] == "high" and writing:
        if profile == "unity":
            required.update(("play-mode", "build"))
        elif profile == "ai":
            required.update(("quality", "integration"))
        elif profile == "web":
            required.add("integration")
    if settings["kind"] in BASELINE_CHECKS:
        required.add(BASELINE_CHECKS[settings["kind"]][0])
    required.update(_strings(raw.get("required", []), "Required verification commands", identifiers=True))
    if missing := required - parsed.keys():
        raise PolicyError(f"Missing required verification commands: {', '.join(sorted(missing))}.")
    manual = list(_strings(raw.get("manual", []), "Manual checks"))
    review = raw.get("review", False)
    if not isinstance(review, bool):
        raise PolicyError("review must be true or false.")
    timeout = raw.get("timeout_seconds", 900)
    if type(timeout) is not int or timeout < 1:
        raise PolicyError("timeout_seconds must be a positive whole number.")
    high = settings["risk"] == "high"
    if high and HIGH_RISK_ACCEPTANCE not in manual:
        manual.append(HIGH_RISK_ACCEPTANCE)
    return {"commands": parsed, "manual": manual, "timeout": timeout,
            "review": review or settings["kind"] == "review" or (high and settings["kind"] != "research")}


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


def _plan(text: str, issues: list[str]) -> dict:
    tasks = {}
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


def _declared_requirements(draft: Path, issues: list[str], *, design: str | None = None,
                           design_name: str = "design.md") -> set[tuple[str, str]]:
    declared = set()
    if design is None:
        files = sorted((draft / "specs").rglob("spec.md"))
        if not files:
            issues.append("Add at least one delta specification under specs/<capability>/spec.md.")
        entries = [(p.relative_to(draft).as_posix(), _markdown(p, issues, p.relative_to(draft).as_posix()))
                   for p in files]
    else:
        entries = [(design_name, design)]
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
    return declared


def _trace(draft: Path, declared: set, tasks: dict, checks: dict | None, issues: list[str]) -> dict:
    path = draft / TRACE
    try:
        trace = _object(path.read_bytes() if path.is_file() else None, f"traceability file: {TRACE}")
    except (PolicyError, OSError) as error:
        issues.append(str(error))
        return {}
    decisions = trace.get("decisions", [])
    if not isinstance(decisions, list):
        issues.append("decisions must be a list in trace.json.")
        decisions = []
    seen_decisions = set()
    for decision in decisions:
        if (not isinstance(decision, dict) or not isinstance(decision.get("id"), str) or
                not IDENTIFIER.fullmatch(decision["id"]) or decision["id"] in seen_decisions):
            issues.append("Each decision in trace.json needs a unique ID.")
        else:
            seen_decisions.add(decision["id"])
            resolution = decision.get("resolution")
            if (decision.get("status") != "resolved" or not isinstance(resolution, str) or
                    not resolution.strip() or PLACEHOLDER.search(resolution)):
                issues.append(f"Resolve decision {decision['id']} before approval.")
    entries = trace.get("requirements")
    if not isinstance(entries, list) or not entries:
        issues.append("Add at least one requirement mapping to trace.json.")
        return {}
    requirements = {}
    covered = set()
    planned = set()
    for entry in entries:
        if (not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or
                not IDENTIFIER.fullmatch(entry["id"]) or entry["id"] in requirements):
            issues.append("Each requirement mapping needs a unique ID.")
            continue
        name = entry["id"]
        reference = (entry.get("spec"), entry.get("heading"))
        if not all(isinstance(value, str) for value in reference) or reference not in declared:
            issues.append(f"Requirement {name} must reference an exact spec path and '### Requirement:' heading.")
        elif reference in covered:
            issues.append(f"Requirement {name} duplicates the mapping for {reference[1]} in {reference[0]}.")
        else:
            covered.add(reference)
        try:
            task_ids = _strings(entry.get("tasks", []), f"Task IDs for {name}", identifiers=True)
            automatic = _strings(entry.get("checks", []), f"Verification IDs for {name}", identifiers=True)
            manual = _strings(entry.get("manual", []), f"Manual checks for {name}")
        except PolicyError as error:
            issues.append(str(error))
            continue
        review = entry.get("review", False)
        if not isinstance(review, bool):
            issues.append(f"review for {name} must be true or false.")
        if not task_ids:
            issues.append(f"Map requirement {name} to at least one task.")
        if unknown := set(task_ids) - tasks.keys():
            issues.append(f"Unknown task IDs for {name}: {', '.join(sorted(unknown))}.")
        if not (automatic or manual or review):
            issues.append(f"Map requirement {name} to at least one check, manual acceptance, or independent review.")
        if checks is not None:
            if unknown := set(automatic) - checks["commands"].keys():
                issues.append(f"Unknown verification IDs for {name}: {', '.join(sorted(unknown))}.")
            if unknown := set(manual) - set(checks["manual"]):
                issues.append(f"Unknown manual checks for {name}: {', '.join(sorted(unknown))}.")
        planned.update(task_ids)
        requirements[name] = {"spec": reference[0], "heading": reference[1], "tasks": task_ids,
                              "checks": automatic, "manual": manual, "review": review}
    for label, name in sorted(declared - covered):
        issues.append(f"Missing traceability for {name} in {label}.")
    if unmapped := tasks.keys() - planned:
        issues.append(f"Tasks without a requirement: {', '.join(sorted(unmapped))}.")
    return requirements


def _skip_specs(path: Path, state: dict | None, issues: list[str]) -> bool:
    metadata = path / ".openspec.yaml"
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
    if state and state["kind"] not in ("refactor", "research", "review"):
        issues.append("Only refactor, research, and review tasks can skip behavior deltas.")
    if any(p.is_file() for p in (path / "specs").rglob("*")):
        issues.append("Remove specification deltas under specs/ or remove 'skip_specs: true'.")
    return True


def specification(path: Path, *, config: dict | None = None, state: dict | None = None) -> dict:
    issues: list[str] = []
    if not path.exists():
        issues.append("The specification is missing or empty.")
        return {"issues": issues, "tasks": {}, "requirements": {}}
    if path.is_file():
        text = _markdown(path, issues, path.name)
        if not re.search(r"(?m)^\s*[^#\s]", text):
            issues.append(f"Describe the requirements in {path.name}.")
        if state and (state["risk"] == "high" or state["profile"] != "default" or
                      state["kind"] != "feature" or not state.get("legacy_spec_allowed", False)):
            issues.append("This policy requires an OpenSpec directory with a numbered plan and trace.json.")
        return {"issues": issues, "tasks": {}, "requirements": {}}
    if state and state.get("fast_track"):
        summary = _markdown(path / "change.md", issues, "change.md")
        _sections(summary, ("Scope",), issues, "change.md")
        tasks = _plan(summary, issues)
        declared = _declared_requirements(path, issues, design=summary, design_name="change.md")
        requirements = _trace(path, declared, tasks, config, issues)
        return {"issues": issues, "tasks": tasks, "requirements": requirements}
    proposal = _markdown(path / "proposal.md", issues, "proposal.md")
    _sections(proposal, PROPOSAL_SECTIONS, issues, "proposal.md")
    design = _markdown(path / "design.md", issues, "design.md")
    _sections(design, DESIGN_SECTIONS, issues, "design.md")
    tasks = _plan(_markdown(path / "tasks.md", issues, "tasks.md"), issues)
    skip_specs = _skip_specs(path, state, issues)
    declared = _declared_requirements(path, issues, design=design if skip_specs else None)
    requirements = _trace(path, declared, tasks, config, issues)
    return {"issues": issues, "tasks": tasks, "requirements": requirements}
