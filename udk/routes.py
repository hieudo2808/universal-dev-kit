"""Curated entry points into the bundled vendor guides.

Every route points at a SKILL.md that ``search`` also indexes (registry.BUNDLED_GUIDES),
so a guide the route recommends can always be found and read by ID.
"""

ROUTES = {
    "clarify": (
        "Find facts in the repo first, then interview only decisions that affect scope, behavior, or architecture.",
        (
            ("matt-pocock", "skills/productivity/grilling/SKILL.md"),
            ("matt-pocock", "skills/engineering/domain-modeling/SKILL.md"),
        ),
    ),
    "design": (
        "Compare approaches and record the design (use opt-in 'devkit.py spec new ID' for new modules or large features).",
        (
            ("superpowers", "skills/brainstorming/SKILL.md"),
            ("matt-pocock", "skills/engineering/codebase-design/SKILL.md"),
            ("matt-pocock", "skills/engineering/domain-modeling/SKILL.md"),
        ),
    ),
    "plan": (
        "Break a large change into focused, verifiable steps before editing.",
        (
            ("superpowers", "skills/writing-plans/SKILL.md"),
        ),
    ),
    "implement": (
        "Keep scope minimal, reuse existing primitives, and avoid over-engineering.",
        (
            ("superpowers", "skills/executing-plans/SKILL.md"),
            ("superpowers", "skills/test-driven-development/SKILL.md"),
            ("matt-pocock", "skills/engineering/tdd/SKILL.md"),
            ("ponytail", "skills/ponytail/SKILL.md"),
        ),
    ),
    "debug": (
        "Reproduce the failure, trace the root cause, fix minimally, and rerun real checks.",
        (
            ("superpowers", "skills/systematic-debugging/SKILL.md"),
            ("matt-pocock", "skills/engineering/diagnosing-bugs/SKILL.md"),
        ),
    ),
    "review": (
        "Review diff for simplicity, regressions, and real verification before claiming done.",
        (
            ("superpowers", "skills/requesting-code-review/SKILL.md"),
            ("superpowers", "skills/receiving-code-review/SKILL.md"),
            ("superpowers", "skills/verification-before-completion/SKILL.md"),
            ("matt-pocock", "skills/engineering/code-review/SKILL.md"),
            ("ponytail", "skills/ponytail-review/SKILL.md"),
        ),
    ),
    "resume": (
        "Summarize exact state and next steps cleanly when handing off across sessions.",
        (
            ("matt-pocock", "skills/productivity/handoff/SKILL.md"),
        ),
    ),
    "unity": (
        "Game QA, playtest, and performance guides (use only for game projects when relevant).",
        (
            ("bmad-game-dev", "src/workflows/gametest/gds-playtest-plan/SKILL.md"),
            ("bmad-game-dev", "src/workflows/gametest/gds-test-framework/SKILL.md"),
            ("bmad-game-dev", "src/workflows/gametest/gds-performance-test/SKILL.md"),
        ),
    ),
}


def candidates(stage: str | None) -> set[tuple[str, str]] | None:
    if stage is None:
        return None
    skills = {asset for asset in ROUTES[stage][1] if asset[1].endswith("/SKILL.md")}
    return skills or None
