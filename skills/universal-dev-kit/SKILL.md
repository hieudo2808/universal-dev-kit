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

- Each project can declare a single `.udk.json` at repository root (`udk init` generates one by auto-detecting the stack):
  - `on_stop`: fast checks (types, lint, quick compile) — run automatically by the `Stop` hook **only when files changed in that turn** (bounded retries, cached by hash).
  - `on_demand`: heavier tests and builds — never auto-run on Stop; run via `udk check --full` or `udk check --id <name>` when appropriate or asked.
  - `probe_paths`: optional in-repo scratch globs for stack-specific diagnostic scripts (locally git-excluded and auto-deleted on Stop).
  - `guard`: blast-radius threshold (`max_files`, `max_lines`, default `5` / `150`). If the hook warns that a small request is expanding too wide, stop and confirm scope with the user.

## 4. Guardrails & hygiene

- Never edit UDK/app hook configs, `.udk-off`, or `.git/` internals.
- Never run destructive commands (`git push --force`, `git reset --hard`, `git clean -f`, etc.) without explicit user confirmation.
- Ask before pushing, merging, or opening a PR.
- Clean up any temporary scratch files, worktrees, or out-of-repo clones created during testing once finished (unless the user asked to keep them). Run `udk clean` to purge local UDK cache/state.
