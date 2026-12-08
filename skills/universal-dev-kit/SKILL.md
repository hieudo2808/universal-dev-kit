---
name: universal-dev-kit
description: Lean universal engineering workflow for Git repositories. Match effort to task size, leverage bundled vendor guides (grilling, superpowers, ponytail) and opt-in OpenSpec for new modules or large changes, and let .udk.json hooks verify changes automatically.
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
| **Bug investigation** | Trace root cause first. Use `udk route debug` (`superpowers/systematic-debugging`, `matt-pocock/diagnosing-bugs`) for stubborn bugs. For diagnostic scripts, prefer inline commands, OS temp dir, or the project's `.udk.json` `probe_paths` (auto-cleaned on Stop). |
| **New module / large feature / vague request** | Follow the vendor guide chain below and use opt-in OpenSpec when building a lasting module. |

## 2. Large changes & new modules (vendor guides + opt-in OpenSpec)

Use the bundled guides in order — read only what helps the current step via `udk route <stage>`, `udk search <query>`, and `udk read-skill <id>`:

1. **Clarify (`udk route clarify`):** Inspect the codebase first, then use `matt-pocock/grilling` to ask only high-leverage decisions (each with your recommendation) when requirements are genuinely ambiguous.
2. **Design & Spec (`udk route design`):** Use `superpowers/brainstorming` + `matt-pocock/codebase-design`. For a new module or major feature that deserves lasting specs, scaffold an opt-in OpenSpec change:
   - `udk spec new <id>` → fill `openspec/changes/<id>/` (`proposal.md`, `design.md`, `specs/`, `tasks.md`)
   - `udk spec validate <id>` → verify structure
3. **Plan & Implement (`udk route plan` → `udk route implement`):** Use `superpowers/writing-plans`, `executing-plans`, `test-driven-development`, and `ponytail` (keep implementation simple, avoid over-engineering).
4. **Verify & Close (`udk route review`):** Run `udk check --full` when heavier `on_demand` tests/builds are appropriate, review with `ponytail` / `superpowers/verification-before-completion`, and if you used OpenSpec, run `udk spec archive <id>` to merge into `openspec/specs/`.
5. **Cross-session handoff (`udk route resume`):** Use `matt-pocock/handoff`.

## 3. Project checks (`.udk.json`)

- Each project can declare a single `.udk.json` at repository root (`udk init` generates one by auto-detecting the stack):
  - `on_stop`: fast checks (types, lint, quick compile) — run automatically by the `Stop` hook **only when files changed in that turn** (bounded retries, cached by hash).
  - `on_demand`: heavier tests and builds — never auto-run on Stop; run via `udk check --full` or `udk check --id <name>` when appropriate or asked.
  - `probe_paths`: optional in-repo scratch globs for stack-specific diagnostic scripts (locally git-excluded and auto-deleted on Stop).
  - `guard`: blast-radius threshold (`max_files`, `max_lines`, default `5` / `150`). If the hook warns that a small request is expanding too wide, stop and confirm scope with the user.

## 4. Guardrails

- Never edit UDK/app hook configs, `.udk-off`, or `.git/` internals.
- Never run destructive commands (`git push --force`, `git reset --hard`, `git clean -f`, etc.) without explicit user confirmation.
- Ask before pushing, merging, or opening a PR.
- Keep repositories clean: never leave scratch or temporary scripts behind (`udk clean` purges local UDK cache/state).
