"""Curated entry points into the pinned guides. UDK owns workflow state.

Every route points at a SKILL.md that ``search`` also indexes (registry.BUNDLED_GUIDES),
so a guide the route recommends can always be found and read by ID.
"""

ROUTES = {
    "clarify": (
        "Find facts in the repo, then ask only decisions that affect scope, behavior or acceptance.",
        (
            ("matt-pocock", "skills/productivity/grilling/SKILL.md"),
            ("matt-pocock", "skills/engineering/domain-modeling/SKILL.md"),
        ),
    ),
    "design": (
        "Compare approaches and record the agreed design and acceptance criteria in the active OpenSpec change.",
        (
            ("superpowers", "skills/brainstorming/SKILL.md"),
            ("matt-pocock", "skills/engineering/codebase-design/SKILL.md"),
            ("matt-pocock", "skills/engineering/domain-modeling/SKILL.md"),
        ),
    ),
    "plan": (
        "Plan only against the agreed spec. Keep its task list current. Start a new approval if the design changes.",
        (
            ("superpowers", "skills/writing-plans/SKILL.md"),
        ),
    ),
    "implement": (
        "Implement the approved tasks. Keep scope fixed and use existing primitives where they meet it.",
        (
            ("superpowers", "skills/executing-plans/SKILL.md"),
            ("superpowers", "skills/test-driven-development/SKILL.md"),
            ("matt-pocock", "skills/engineering/tdd/SKILL.md"),
            ("ponytail", "skills/ponytail/SKILL.md"),
        ),
    ),
    "debug": (
        "Get a reproducible failure, trace its cause and rerun the actual checks after the fix.",
        (
            ("superpowers", "skills/systematic-debugging/SKILL.md"),
            ("matt-pocock", "skills/engineering/diagnosing-bugs/SKILL.md"),
        ),
    ),
    "review": (
        "Compare the diff with the approved spec. After fixes, use the local verifier to refresh the evidence.",
        (
            ("superpowers", "skills/requesting-code-review/SKILL.md"),
            ("superpowers", "skills/receiving-code-review/SKILL.md"),
            ("superpowers", "skills/verification-before-completion/SKILL.md"),
            ("matt-pocock", "skills/engineering/code-review/SKILL.md"),
            ("ponytail", "skills/ponytail-review/SKILL.md"),
        ),
    ),
    "resume": (
        "Open the active task and spec from status. Reuse the same worktree when switching apps.",
        (
            ("matt-pocock", "skills/productivity/handoff/SKILL.md"),
        ),
    ),
    "unity": (
        "Use the project's Unity standards and a permitted test environment. Put visual checks in manual acceptance.",
        (
            ("bmad-game-dev", "src/workflows/gametest/gds-playtest-plan/SKILL.md"),
            ("bmad-game-dev", "src/workflows/gametest/gds-test-framework/SKILL.md"),
            ("bmad-game-dev", "src/workflows/gametest/gds-performance-test/SKILL.md"),
        ),
    ),
}


# Role skills a project or user may have installed (for example the game studio
# roles). `route` lists the ones actually installed after the bundled guides.
ROLE_SKILLS = {
    "clarify": ("game-qa-tester",),
    "design": ("level-design", "unity-engine-specialist", "netcode-programmer"),
    "plan": (),
    "implement": ("gameplay-programmer", "game-ai-programmer", "netcode-programmer",
                  "unity-engine-specialist", "unity-ui-specialist", "unity-shader-vfx"),
    "debug": ("game-qa-tester", "netcode-programmer", "unity-engine-specialist"),
    "review": ("game-qa-tester", "unity-engine-specialist"),
    "resume": (),
    "unity": ("unity-engine-specialist", "game-qa-tester"),
}


def candidates(stage: str | None) -> set[tuple[str, str]] | None:
    if stage is None:
        return None
    skills = {asset for asset in ROUTES[stage][1] if asset[1].endswith("/SKILL.md")}
    return skills or None
