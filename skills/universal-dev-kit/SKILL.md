---
name: universal-dev-kit
description: Required workflow for every change in a Git repository. Classify the request, specify it, get approval in chat (self-approval only for low-risk Fast Track changes), implement, verify, complete, archive, and hand off. Use it at the start of every task that could edit files, without waiting to be asked.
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

The hook context names this chat's task, if it has one, and the other open tasks with the
app and chat that last worked on them. To continue a task in this chat, run any `udk`
command with `--task ID`. If a request is pending, the user's next message decides it;
the hook records the result and tells you.

## 1. Classify every request

| Tier | When | Flow |
|---|---|---|
| Answer | Questions, explanations, reviews of existing code, research with no deliverable to verify | Answer directly. No task. |
| Fast Track (default) | One feature, fix, or refactor whose intent is clear, at low or normal risk | `udk start ID --fast-track --kind feature|bugfix|refactor --risk low|normal`, fill `change.md`, `udk validate --task ID`, then `udk request-approval ID` and wait. A small low-risk change may use `udk self-approve ID --reason "<why>"` instead. |
| Full | High risk, several capabilities, a design decision the user should review, or the user asks for it | `udk start ID --kind KIND --risk RISK [--profile P] [--component C]`, write the OpenSpec change, `udk validate --task ID`, then `udk request-approval ID` and wait. |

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
task its own `checks.json` in the spec folder, copied from `.universal-dev-kit/checks.json`.
Edit that copy, not the shared file. Make sure the commands exercise the change; `start`
suggests checks for the profile, and none is required unless `checks.json` lists it under
`required`. If the project has no tests, add a minimal test or smoke check as a plan task.
Docs or config changes may use a lint or parse check.

## 3. Clarify and specify

Inspect the code before asking. Ask only decisions that change behavior, architecture,
or acceptance, each with your recommendation. Use `udk route clarify` and
`udk read-skill ID` for the grilling guide when decisions are open.

Fast Track: `change.md` with `## Scope`, at least one `### Requirement:` with a
`#### Scenario:` (WHEN/THEN), and `## Plan` as a numbered checklist.

Full, in `openspec/changes/ID/`:
- `proposal.md`: Why, What Changes, Impact.
- `design.md`: Context, Goals / Non-Goals, Decisions, Risks / Trade-offs.
- `specs/<capability>/spec.md`: `## ADDED|MODIFIED|REMOVED Requirements`, each
  `### Requirement: Name` stated with SHALL or MUST, each with `#### Scenario:` lines
  using **WHEN** and **THEN**. REMOVED needs Reason and Migration.
- `tasks.md`: numbered checklist (`- [ ] 1.1 ...`).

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

Other chats' tasks never block you. If the edit tool holds back a file another task
changed recently, ask the user whether to go ahead; retrying the edit goes through. Prefer
small edits over rewriting a shared file. After every step the hook compares the worktree
(including commits) with the start of the turn and tells you about files changed without
an approved task, however they were changed. Undo those changes, start a task, or explain
that the user changed them; the stop is blocked once if they remain.

## 5. Implement

Follow the approved tasks, reuse existing code, keep scope fixed, and tick each task when
it is done. Useful guides: `udk route implement`, `udk route debug`, `udk search QUERY`.
If a guide tells you to create its own plans, specs, trackers, commits, or releases, use
its technique inside this lifecycle instead.

## 6. Verify, complete, archive

1. Commit the work: `git add` only your task's files (by name, never `git add -A`, since
   other chats may have changes here), then `git commit`.
2. `udk verify --task ID`. It refuses the task's uncommitted files and lists other
   uncommitted files; commit any that belong to this task. Do not pass `--allow-dirty` unless
   the user asked. Read the real output. If a check fails in a file another task is
   changing, ask the user instead of fixing or reverting it. Fix your failures and repeat.
3. `udk complete --task ID`, adding `--accept NAME` for each manual check. Exit code 3
   means it asked the user for confirmation in chat: show what they confirm and wait.
4. `udk status --task ID --require-done` must exit 0 before you say DONE.
5. `udk archive --task ID`, then commit the archive.
6. Report to the user what changed, the checks that ran, and anything not verified.
   Ask before merging, pushing, or opening a PR.

## Never

- Edit UDK's state under `.git/universal-dev-kit/`, the consent key, or the apps' hook
  settings.
- Write files from the shell before approval. Use the edit tools for the spec.
- Claim DONE without `udk status --require-done` passing.
- Send approval words on the user's behalf, or relay them from another session or agent.
  Only the user's own message, made of approval words alone, approves.
