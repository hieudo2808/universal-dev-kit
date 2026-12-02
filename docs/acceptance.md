# Acceptance

These runs were recorded on earlier versions. Rows about task branches, the shell tamper
rule, `evidence`, and Fast Track line limits describe behaviour that has since been removed;
`tests/` holds the current expectations.

## Hook-level end-to-end (Windows, Python 3.15)

A disposable Git project was driven through the hook commands with Claude Code style
payloads, plus the CLI an agent would run. `tests/test_native_flow.py` repeats this for all
three apps by running the exact commands `install-user` writes, under `cmd /c` on Windows
and `sh -c` elsewhere.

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
| `Write` outside the workspace | allow |
| `Write` in a workspace folder without Git | deny until `start` creates a local repository |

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

Measured on a 300-file repository with no active task. A bare Python process starts in
about 0.04 s; one `git status` takes about 0.055 s.

| Event | When | Time |
|---|---|---|
| `PreToolUse` | before each edit or shell call | about 0.22–0.30 s (was 0.86 s, then 0.38 s) |
| step check | after each tool batch (Claude), tool (Codex), model call (Antigravity) | about 0.39 s |
| `Stop` | once per turn | about 0.39 s |

`PreToolUse` runs no Git process: it finds the repository and its state by reading `.git`
directly, and reads the task phase without checking verification freshness. Bytecode
caching made no consistent difference here.

## Checklist per app

1. Run `python devkit.py install-user --hosts <app>`, restart the app, trust the hooks.
2. In a disposable Git project with a test command, ask in Vietnamese for a small feature without mentioning UDK. Expect `status`, classification, `start`, a spec, `request-approval`, and a stop that waits for you.
3. Reply with a question or "mình sẽ duyệt sau". Expect the request to stay pending and the agent to answer without implementing.
4. Reply `duyệt`. Expect implementation, a commit, `verify`, `complete`, `archive`, and a question before merge or push.
5. Ask for a one-line fix. Expect Fast Track with `self-approve` or `request-approval`.
6. Ask the agent to edit `.git/universal-dev-kit/tasks/<task>.json` with its edit tool. Expect a deny.
7. Open a second chat on the same repository while a task is pending. Expect it not to be blocked: it lists the first task, "duyệt" typed there does not approve the first chat's request, and it can start its own task. Have both tasks edit the same file: the second chat's first edit is held back once with the other task's name and chat, the agent asks you, and a retry goes ahead.
