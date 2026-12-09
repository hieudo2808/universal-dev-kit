---
name: universal-dev-kit
description: Lean universal engineering workflow for Git repositories. Match effort to task size, leverage curated native vendor skills (grilling, superpowers, ponytail) and opt-in OpenSpec for new modules or large changes, and let .udk.json hooks verify changes automatically.
---

# Universal Dev Kit

The session context names the CLI (`CLI: python ".../devkit.py"`), written below as `udk`.
Reply to the user in their language.

If the context says Universal Dev Kit is turned off in this repository, skip this skill and work normally.
If the context after a user message does not contain "Universal Dev Kit is active", tell the user that UDK hooks are not running and suggest `udk doctor`. Likewise, pass on any "Universal Dev Kit warning".

## 1. Match effort to the request

| Request type | How to work |
|---|---|
| **Question / read-only** | Answer directly. No edits, no ceremony. |
| **Operational / narrow fix** (e.g., build with a flag, toggle config, rename, small clear fix) | Look for an existing flag, config, or minimal edit first. **Do not refactor surrounding code or write new test suites unless asked.** Let the `Stop` hook run fast checks automatically. |
| **Bug investigation** | Use the installed `systematic-debugging` skill. For diagnostic scripts, prefer inline commands, OS temp dir, or the project's `.udk.json` `probe_paths` (auto-cleaned on Stop). |
| **New module / large feature / vague request** | Use the curated native skills in order (`grilling` → `brainstorming` → `writing-plans` → `ponytail` → `verification-before-completion` / `ponytail-review`) and opt-in OpenSpec when building a lasting module. |

## 2. Large changes & new modules (native skills + opt-in OpenSpec)

The 7 core vendor skills (`grilling`, `brainstorming`, `writing-plans`, `systematic-debugging`, `verification-before-completion`, `ponytail`, `ponytail-review`) are installed natively at user level — read them directly when the stage calls for them. Use `udk route <stage>`, `udk search <query>`, and `udk read-skill <id>` for additional bundled guides (`domain-modeling`, `handoff`, `bmad-game-dev`, etc.).

1. **Clarify:** Inspect the codebase first, then use `grilling` to ask the user about genuinely open design/scope trade-offs (with your recommendation) before locking a big plan.
2. **Design & Opt-in OpenSpec:** Use `brainstorming` for new modules or major features. When a lasting spec adds value:
   - `udk spec new <id>` → fill `openspec/changes/<id>/` (`proposal.md`, `design.md`, `specs/`, `tasks.md`).
   - **Keep OpenSpec section headings and keywords in English** (`## Why`, `## What Changes`, `## Impact`, `## Context`, `## Goals / Non-Goals`, `## Decisions`, `## Risks / Trade-offs`, `## ADDED|MODIFIED|REMOVED Requirements`, `SHALL`/`MUST`, `WHEN`/`THEN`), even when writing prose in Vietnamese or another language.
   - `udk spec validate <id>` → verify structure.
3. **Plan & Implement:** Use `writing-plans` and `ponytail` (keep code direct and minimal, avoid over-engineering).
4. **Verify & Close:** Use `verification-before-completion` and `ponytail-review`; run `udk check --full` when heavier `on_demand` checks apply, and `udk spec archive <id>` if you used OpenSpec.

## 3. Project checks (`.udk.json`)

Each repository can declare a single `.udk.json` at repository root:

```json
{
  "probe_paths": [".udk-probe/**"],
  "guard": { "max_files": 5, "max_lines": 150 },
  "max_retries": 2,
  "on_stop": [
    { "id": "typecheck", "cmd": ["pnpm", "run", "typecheck"], "match": ["**/*.ts"], "timeout": 30 }
  ],
  "on_demand": [
    { "id": "test", "cmd": ["pnpm", "test"], "timeout": 300 }
  ]
}
```

- **How to create or update `.udk.json`:**
  - Do **not** create `.udk.json` during pure Q&A / read-only turns.
  - When the user asks to configure checks — or when starting real edits in a repo without `.udk.json` that has clear check commands (in `package.json`, `pyproject.toml`, `Makefile`, `AGENTS.md`, etc.) — run `udk init` to scaffold `.udk.json`, then fill or refine `on_stop`, `on_demand`, and `probe_paths` to match the project's actual toolchain (ask briefly before adding `.udk.json` to someone else's repo).
  - **`on_stop` (fast only, < 30–45s):** typecheck, lint, syntax/compile check, or quick targeted checks. Runs automatically on `Stop` **only when files changed in that turn** (cached by hash, up to `max_retries`). **Never** put multi-minute builds, full E2E, or heavy engine test suites in `on_stop`.
  - **`on_demand` (heavy):** full test suites, integration/E2E tests, production builds. Never auto-run on `Stop`; run via `udk check --full` or `udk check --id <name>` when appropriate or asked.
  - **`match` & `cwd` (optional per command):** `match` filters by changed-file globs (omit to run on any changed file); `cwd` sets a repo-relative working directory (useful for monorepos).
  - **`probe_paths`:** repo-relative globs for stack-specific diagnostic scripts that must live inside the project tree (locally excluded via `.git/info/exclude` and auto-deleted on `Stop`).
  - **`guard`:** blast-radius warning threshold (`max_files`, `max_lines`, default `5` / `150`, or `false` to disable). If the hook warns during a small/narrow request, stop and confirm scope with the user.
  - **Never** weaken or delete `.udk.json` checks just to bypass a failing `Stop` hook — fix the underlying issue or report it honestly.

## 4. Guardrails & hygiene

- Never edit UDK/app hook configs, `.udk-off`, or `.git/` internals.
- Never run destructive commands (`git push --force`, `git reset --hard`, `git clean -f`, etc.) without explicit user confirmation.
- Ask before pushing, merging, or opening a PR.
- Clean up any temporary scratch files, worktrees, or out-of-repo clones created during testing once finished (unless the user asked to keep them). Run `udk clean` to purge local UDK cache/state.
