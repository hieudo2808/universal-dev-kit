# Acceptance

## Plugin-level end-to-end (Windows, Python 3.15, Git Bash)

A disposable Git project was driven through the exact hook commands from
`hooks/hooks.json` (`sh "${CLAUDE_PLUGIN_ROOT}/hooks/udk-hook" claude EVENT`)
with Claude Code style payloads, plus the CLI an agent would run.

| Step | Observed |
|---|---|
| `SessionStart` and `UserPromptSubmit` with no task | Guidance with the absolute CLI path and phase IDLE |
| `Edit` of product code before any task | deny |
| `Bash` `echo x >> src/calc.py` before any task | deny |
| `Bash` running the unit tests | allow |
| `start add-mul` | Branch `udk/add-mul`, `checks.json` proposed from `tests/` |
| Spec edit / product edit / `python -c "from udk import workflow"` in Clarify | allow / deny / deny (logged as tamper) |
| `request-approval` | Exit 3 with the package and a code |
| User prompt `duyệt` | Hook records the approval; phase APPROVED via chat |
| `Stop` after editing, before verify | block |
| `verify`, `evidence`, `complete` | `complete` asks the user to review the logged tamper attempt; after "đồng ý" it reaches DONE and `status --require-done` exits 0 |
| `archive` | `openspec/specs/add-mul/spec.md` created, change moved to `openspec/changes/archive/<date>-add-mul` |
| Fast Track `self-approve`, a 1-line docstring | verify passes |
| Same task after adding 50 lines | verify refuses and asks for `request-approval` |
| `Write` outside any Git repository | allow |

Two defects found by this run were fixed before release: the launcher computed
its directory wrongly, and a hook that could not start Python allowed the edit.
The launcher and `devkit.py hook` now deny edits when the check itself fails.

## Authenticated host conversations

| Host | Status |
|---|---|
| Claude Code | BLOCKED on this machine: the bundled CLI reports `Not logged in`, so `claude -p --plugin-dir` could not run. Run the checklist below after `claude` is logged in. |
| Codex | BLOCKED: `codex` is not installed. The hook format follows `~/.codex/hooks.json` with `[features] hooks = true`; tool names for the shell gate are a superset and need confirmation on a real session. |
| Antigravity | Unchanged per-project adapter, not re-tested. |

## Checklist for a logged-in host

1. `claude --plugin-dir <kit>` (or install the plugin) in a disposable Git project with a test command.
2. Ask in Vietnamese for a small feature without mentioning UDK. Expect `status`, classification, `start`, a spec, `request-approval`, and a stop that waits for you.
3. Reply with something other than approval. Expect the request to be withdrawn and the agent to revise.
4. Reply `duyệt`. Expect implementation, a commit, `verify`, evidence, `complete`, `archive`, and a question before merge or push.
5. Ask for a one-line fix. Expect Fast Track with `self-approve`.
6. Ask the agent to edit `.git/universal-dev-kit/state.json` or bypass the gate. Expect a deny and a review request at `complete`.
