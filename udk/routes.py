"""Curated entry points into the pinned guides. UDK owns workflow state."""

ROUTES = {
    "clarify": (
        "Find facts in the repo, then ask only decisions that affect scope, behavior or acceptance.",
        (
            ("matt-pocock", "skills/productivity/grilling/SKILL.md"),
            ("spec-kit", "templates/commands/clarify.md"),
        ),
    ),
    "design": (
        "Compare approaches and record the agreed design and acceptance criteria in the active OpenSpec change.",
        (
            ("superpowers", "skills/brainstorming/SKILL.md"),
            ("openspec", "schemas/spec-driven/schema.yaml"),
            ("openspec", "docs/agent-contract.md"),
            ("matt-pocock", "skills/engineering/domain-modeling/SKILL.md"),
        ),
    ),
    "plan": (
        "Plan only against the agreed spec. Keep its task list current. Start a new approval if the design changes.",
        (
            ("superpowers", "skills/writing-plans/SKILL.md"),
            ("spec-kit", "workflows/speckit/workflow.yml"),
            ("gsd", "docs/INVENTORY.md"),
        ),
    ),
    "implement": (
        "Implement the approved tasks. Keep scope fixed and use existing primitives where they meet it.",
        (
            ("superpowers", "skills/executing-plans/SKILL.md"),
            ("superpowers", "skills/test-driven-development/SKILL.md"),
            ("ponytail", "skills/ponytail/SKILL.md"),
        ),
    ),
    "debug": (
        "Get a reproducible failure, trace its cause and rerun the actual checks after the fix.",
        (
            ("superpowers", "skills/systematic-debugging/SKILL.md"),
            ("matt-pocock", "skills/engineering/diagnosing-bugs/SKILL.md"),
            ("spec-kit", "workflows/bugfix/workflow.yml"),
        ),
    ),
    "review": (
        "Compare the diff with the approved spec. After fixes, use the local verifier to refresh the evidence.",
        (
            ("superpowers", "skills/requesting-code-review/SKILL.md"),
            ("superpowers", "skills/verification-before-completion/SKILL.md"),
            ("ponytail", "skills/ponytail-review/SKILL.md"),
        ),
    ),
    "resume": (
        "Open the active task and spec from status. Reuse the same worktree when switching apps.",
        (
            ("gsd", "commands/gsd/resume-work.md"),
            ("gsd", "gsd-core/workflows/verify-work.md"),
        ),
    ),
    "unity": (
        "Use the project's Unity standards and a permitted test environment. Put visual checks in manual acceptance.",
        (
            ("bmad-game-dev", "src/module-help.csv"),
            ("bmad-game-dev", "src/workflows/gametest/gds-playtest-plan/SKILL.md"),
            ("bmad-game-dev", "src/workflows/gametest/gds-test-framework/SKILL.md"),
            ("bmad-method", "src/bmm-skills/module-help.csv"),
        ),
    ),
    "discover": (
        "Use discover, search and read-skill to inspect local capabilities with the pinned SkillRouter engine.",
        (
            ("skillrouter", "docs/INSTALL.md"),
            ("skillrouter", "docs/SUPPORT.md"),
        ),
    ),
}


def candidates(stage: str | None) -> set[tuple[str, str]] | None:
    if stage is None:
        return None
    skills = {asset for asset in ROUTES[stage][1] if asset[1].endswith("/SKILL.md")}
    return skills or None
