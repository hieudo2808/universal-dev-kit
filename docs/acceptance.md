# Acceptance

## Plugin-level end-to-end (Windows, Python 3.15, Git Bash)

A disposable Git project was driven through the hook commands from
`hooks/hooks.json` (at the time a `sh` launcher, since replaced) with Claude Code
style payloads, plus the CLI an agent would run. The plugin hooks
now go through `hooks/udk-hook.js` (`node -e`), which was checked under Git Bash
and PowerShell; `tests/test_autoflow.py` covers the launcher, including denying an
edit when the Python side fails.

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

## Desktop app conversations

Not run yet. The user-level install has not been applied to this machine; it is
planned after the repository is published.

| App | What is still unverified |
|---|---|
| Claude app (Code) | A real session following the skill end to end, and whether a message from another session is filtered as relayed. |
| Codex app | Hook trust prompts for `~/.codex/hooks.json`, the exact shell tool names, the `prompt` and `session_id` fields. |
| Antigravity IDE | Whether `lastUserInput` arrives in the installed 1.107 build (the online docs list it; the bundled docs do not), and what `allow` means there: the bundled docs say it auto-allows, the online docs say it defers to the default policy. A logging hook records real payloads before this is decided. |

## Hook latency (Windows, this machine)

Measured per `PreToolUse` call on a 200-file repository with no active task. Starting a bare
Python process takes about 0.13 s here.

| Path | Before | After |
|---|---|---|
| `devkit.py hook` (install-user) | 0.86 s | about 0.37 s |
| `hooks/udk-hook.js` (plugin) | 1.22 s | about 0.45 s |

The hook path now skips argparse and the rest of the CLI, and the plugin launcher no longer
probes the Python version before every call.

## Checklist per app

1. Run `python devkit.py install-user --hosts <app>`, restart the app, trust the hooks.
2. In a disposable Git project with a test command, ask in Vietnamese for a small feature without mentioning UDK. Expect `status`, classification, `start`, a spec, `request-approval`, and a stop that waits for you.
3. Reply with a question or "mình sẽ duyệt sau". Expect the request to stay pending and the agent to answer without implementing.
4. Reply `duyệt`. Expect implementation, a commit, `verify`, evidence, `complete`, `archive`, and a question before merge or push.
5. Ask for a one-line fix. Expect Fast Track with `self-approve`.
6. Ask the agent to edit `.git/universal-dev-kit/state.json` or bypass the gate. Expect a deny and a review request at `complete`.
7. Open a second chat on the same repository while a task is pending. Expect it to refuse edits, ignore "duyệt" typed there, and offer `takeover`.
