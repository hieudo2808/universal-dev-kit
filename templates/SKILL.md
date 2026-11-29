---
name: universal-dev-kit
description: Run the project workflow for clarification, specification, approval, implementation, verification, review, and handoff.
---

# Universal Dev Kit

Use this workflow for a change with product code or acceptance criteria. Follow
the repository's existing instructions and verify that you are in the intended
worktree. Run commands from its root with `python .universal-dev-kit/devkit.py`.

1. **Clarify.** Read the bundled interview guide with
   `skill matt-pocock grilling` when important decisions remain. Inspect the
   code and current specifications first. Ask the user about decisions that materially affect behavior,
   architecture, or acceptance. Offer a recommended answer and wait for the
   user's decision. When later decisions depend on earlier ones, ask in rounds.
2. **Specify.** Choose a short task slug and run `start <id>` before editing the
   product. Fill in the generated OpenSpec draft with the goal, proposed behavior,
   design, edge cases, and testable acceptance criteria. Point `start --spec` to
   the existing spec file or change directory where available. During a design
   revision, carry forward the questions and decisions already settled.
3. **Approve.** Identify the plan the user is being asked to approve. Wait for
   them to run `approve <id>` in their terminal. Never run that command on their
   behalf or treat chat wording as recorded approval. If the accepted spec
   changes, pause implementation and request fresh approval.
4. **Implement.** Use `route plan` and `route implement` to locate planning and
   implementation guidance. Keep the approved OpenSpec task list as the plan.
   Prefer existing code, add a failing regression test first where practical,
   and review against the accepted criteria before handoff.
5. **Verify.** Run `verify` after the final edits. It runs the project's actual
   configured commands. Fix failures, then run it again. Use `status` as the
   authority for current approval and verification. Report pending visual or
   interactive checks explicitly. Ask a human to run `complete --accept NAME`
   for each required manual acceptance item. Never claim completion from an
   old test result or mark human acceptance on someone's behalf.
6. **Handoff.** Report the task, its spec, the commands actually run and their
   outcomes, and any unresolved review. The next host can read `status` and
   continue the same task in the same worktree.

Run `route clarify` for the detailed interview playbook, then use `route design`,
`route plan`, `route implement`, or `route review` when you need guidance on that
stage. Use `route debug` on verification failure and `route resume` when switching
hosts. For game work, `route unity` locates the BMAD playtest and test planning
guides. Open a selected guide with `read SOURCE PATH`. Keep the workflow's shared
task state authoritative when a guide assumes its own lifecycle. The full pinned
upstreams are readable in `.universal-dev-kit/vendor/` or through `sources` and `assets`.

Keep background probes noninteractive and follow the project's rules for any
foreground interaction.
