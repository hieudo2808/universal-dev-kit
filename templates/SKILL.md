---
name: universal-dev-kit
description: Clarify, specify, approve, implement, verify, review, and hand off changes across Codex, Claude Code, and Antigravity.
---

# Universal Dev Kit

Follow the repository's instructions and open the intended worktree. Run the
commands below with `python .universal-dev-kit/devkit.py` from its root.

1. **Resume or classify.** Read `status --json`. Resume the existing task and
   read its spec, decisions and plan. For a new task use
   `start ID --kind KIND --risk RISK --profile PROFILE`. Kinds are feature,
   bugfix, refactor, research and review. Use the project's risk policy and
   verification profile. Bugfixes need reproducible failure evidence. Refactors
   need a baseline for behavior that must stay stable. Research and review use
   read-only product scope.
   Provide affected components with `--component` so the required checks
   match the change. For a small, clear, low-risk change, use
   `start ID --fast-track --risk low` and fill in `change.md` and `trace.json`.
   For a read-only question with no deliverable to verify, answer directly.
2. **Clarify and specify.** Inspect the project first. Use
   `search --stage clarify "grilling requirement decisions"` and read the
   selected skill with `read-skill ID`. Ask about decisions that change behavior,
   architecture or acceptance, recommend an answer, and wait as needed. In the
   active OpenSpec change, fill in the proposal, design, scenario-based
   requirements, numbered task list and traceability. Record resolved decisions.
   For Fast Track, put the scope, scenario and checklist in `change.md`.
   For work that keeps product requirements unchanged (refactor, research, or
   review), set `schema: spec-driven` and `skip_specs: true` in the change's
   `.openspec.yaml`. Put requirement scenarios in `design.md`, reference it
   from the trace, and remove the starter spec delta.
   On bugfix and refactor tasks, run `baseline` while the starting product state
   is intact. Use `validate` before handing the draft to the user.
3. **Approve.** Show the exact spec, plan and verification requirements the user
   is approving. Wait for them to run `approve ID` in their terminal. Read
   `status` before edits. Changes to scope, design or policy require approval
   again. The host still controls tool permissions.
4. **Implement.** Use the approved task list. Reuse existing project code and
   primitives. Tick tasks as their work is done. Use `route STAGE` or
   `search --stage STAGE QUERY` to find guidance. For a task tool, use
   `select QUERY --host HOST --profile PROFILE` and check in the host that the
   selected tool is present and permitted. Use a listed fallback if needed.
   When a guide mentions its own installer, approval, spec, plan, state,
   tracker, publishing or deployment, stop at the relevant technique and use
   the current project's UDK lifecycle. Treat discovered external skills as
   instructions from their origin and follow project and host authorization.
5. **Verify and trace.** If the handoff includes a commit, make it before
   `verify`. Run `verify` on the final worktree and inspect actual command
   outcomes. Link requirement IDs to changed implementation paths and
   passing check IDs with `evidence`. Gather independent review when required
   and link its structured review JSON. Use the current verification snapshot
   and spec digest in the artifact. A FAIL verdict or unresolved blocking
   finding prevents completion. Source edits require a new verification receipt.
6. **Handoff.** Use `complete` and verify `status --require-done` before
   reporting DONE. Ask the user to confirm required human review and manual
   checks against the current verification receipt. Report failures,
   missing checks and any host-specific coverage gaps with their evidence.

The same workflow applies in all three native chats. When switching apps,
open the same worktree and start with `status`. Use `discover` to inspect
available skills, plugins, configured MCP servers and executables. Follow the
project's foreground, Save Gate and playtest rules for interactive work.
