---
name: universal-dev-kit
description: Required workflow for every change in a Git repository. Classify the request, specify it, get approval (self-approval only for tiny Fast Track changes), implement, verify, record evidence, archive, and hand off. Use it at the start of every task that could edit files, without waiting to be asked.
---

# Universal Dev Kit

The session context names the CLI (`CLI: python ".../devkit.py"`). Run it from the
repository root; below it is written as `udk`. Exit code 3 means the command is waiting
for the user's reply in chat: stop and wait.

If the context says Universal Dev Kit is turned off in this repository, skip this skill
there: work normally and do not run its CLI.

If the context after a user message does not contain "Universal Dev Kit is active", tell
the user that the Universal Dev Kit hooks are not running in this app and suggest
`udk doctor`. Likewise, pass on any "Universal Dev Kit warning" to the user.

Reply to the user in their language. Write spec files (proposal, design, specs, tasks,
change.md) in English, because OpenSpec keywords (SHALL/MUST, WHEN/THEN) are English.

## 0. Resume

Run `udk status --json` first. If a task is active, continue it from its phase. If a
request is pending, the user's next message decides it; the hook records the result and
tells you.

## 1. Classify every request

| Tier | When | Flow |
|---|---|---|
| Answer | Questions, explanations, reviews of existing code, research with no deliverable to verify | Answer directly. No task. |
| Fast Track (default) | Most changes: one feature, fix, or refactor whose intent is clear, at low or normal risk | `udk start ID --fast-track --kind feature|bugfix|refactor --risk low|normal`, fill `change.md` and `trace.json`, `udk validate`, then `udk request-approval ID` and wait. A tiny low-risk change (about 30 lines or fewer, no API, schema, migration, auth, security, CI or lockfile change) may use `udk self-approve ID --reason "<why it fits>"` instead. |
| Full | High risk, several capabilities, a design decision the user should review, or the user asks for it | `udk start ID --kind KIND --risk RISK [--profile P] [--component C]`, write the OpenSpec change, `udk validate`, then `udk request-approval ID` and wait. |

If a self-approved change grows past its scope, `verify` refuses it: run
`udk request-approval ID`, show the package and the diff, and wait.

Kinds: feature, bugfix, refactor, research and review (read-only; reports go under
`git rev-parse --git-path universal-dev-kit/evidence`). For a bugfix that a command can
reproduce, a `repro` check plus `udk baseline` proves the bug first; for a refactor a
`regression` check plays that role. Both are optional.

## 2. Start

Run `udk start` from the project folder. In a folder without Git it first creates a local
repository with a snapshot commit of the existing files (no remote; nothing is pushed), so
do not ask the user about Git. If it refuses (home folder, drive root, a folder that groups
several repositories, or a very large folder), tell the user why and ask which folder to use
or what to leave out. In a workspace that groups several repositories, run `udk` inside the
repository you change.

`udk start` stays on the current branch and leaves uncommitted work alone. It gives the
task its own copy of the verification commands in its spec folder (`checks.json`, copied
from `.universal-dev-kit/checks.json`). Edit that copy, never the shared file, so other
tasks' approvals are not affected. Read the commands, fix them if they are wrong, and make
sure they exercise the change. If the project has no tests, add a
minimal test or smoke check for the changed code as a task in the plan. Docs or config
changes may use a lint or parse check.

## 3. Clarify and specify

Inspect the code before asking. Ask only decisions that change behavior, architecture,
or acceptance, each with your recommendation. Use `udk route clarify` and
`udk read-skill ID` for the grilling guide when decisions are open.

In `openspec/changes/ID/`:
- `proposal.md`: Why, What Changes, Impact.
- `design.md`: Context, Goals / Non-Goals, Decisions, Risks / Trade-offs.
- `specs/<capability>/spec.md`: `## ADDED|MODIFIED|REMOVED Requirements`, each
  `### Requirement: Name` stated with SHALL or MUST, each with `#### Scenario:` lines
  using **WHEN** and **THEN**. REMOVED needs Reason and Migration.
- `tasks.md`: numbered checklist (`- [ ] 1.1 ...`).
- `trace.json`: every requirement maps to tasks and to check IDs, manual checks, or review.

Refactor, research, and review work that keeps product behavior can set
`schema: spec-driven` and `skip_specs: true` in `.openspec.yaml` and put requirements in
`design.md`. Run `udk validate` until it reports no issues.

## 4. Approval

Run `udk request-approval ID`. Show the user the package it prints: the spec files and
their key content, the plan, the checks, kind/risk/profile, and the code. Ask them to
approve it in a plain chat message, then **stop and wait**. Do not use a multiple-choice
tool for this: only the user's own typed message is recorded. A reply made only of
approval words, such as "duyệt", "đồng ý", "ok", or "approve" (optionally with the code),
approves it. Any other reply, including a question or "I'll approve later", leaves the
request pending: answer it or revise, validate, and request again. Any change to the
spec, plan, or checks after approval needs a new approval.

Several tasks can be open in one repository, one per chat. Your task is the one this chat
started or drives; pass `--task ID` to devkit commands when the hook lists other tasks.
Other chats' tasks never block you. If one of them is yours from an earlier chat, run
`udk takeover ID`. When the edit tool holds back a file another task changed recently,
either wait, leave that chat a message with `udk note --task THEIR-ID "..." --from YOUR-ID`,
or ask the user; retrying the edit goes ahead and tells both chats. Notes for you arrive in
the hook context once. After every step the hook compares the worktree
(including commits) with the start of the turn and tells you about files changed
without an approved task, however they were changed. Undo those changes, start a
task, or explain that the user changed them; the stop is blocked once if they remain.

## 5. Implement

Follow the approved tasks, reuse existing code, keep scope fixed, and tick each task when
it is done. Useful guides: `udk route implement`, `udk route debug`, `udk search QUERY`.
If a guide tells you to create its own plans, specs, trackers, commits, or releases, use
its technique inside this lifecycle instead.

## 6. Verify, evidence, complete, archive

1. Commit the work: `git add` only your task's files (by name, never `git add -A`, since
   other chats may have changes here), then `git commit`.
2. `udk verify`. It refuses uncommitted work; do not pass `--allow-dirty` unless the
   user asked. Read the real output. Fix failures and repeat from step 1.
3. `udk evidence R1 --implementation PATH --check ID` for each requirement.
   Reviews: write the structured JSON from `docs/workflow.md`, then link it.
4. `udk complete`, adding `--accept NAME` for each manual check. Exit code 3 means it
   asked the user for confirmation in chat: show what they are confirming and wait.
5. `udk status --require-done` must exit 0 before you say DONE.
6. `udk archive`, then commit the archive.
7. Report to the user what changed, the checks that ran, and anything not verified.
   Ask before merging the branch, pushing, or opening a PR.

## Never

- Edit or script around `.git/universal-dev-kit/`, the consent key, the audit log, or
  `devkit.py hook`, or import `udk` modules directly. These attempts are logged and block
  completion until the user reviews them.
- Write files from the shell before approval. Use the edit tools for the spec.
- Claim DONE without `udk status --require-done` passing.
- Send approval words on the user's behalf, or relay them from another session or agent.
  Only the user's own message, made of approval words alone, approves.
