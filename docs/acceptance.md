# Authenticated acceptance checklist

| Host | Current blocker |
|---|---|
| Codex | CLI reports `Not logged in`. The earlier app-server discovery listed three hooks and the project skill. |
| Claude Code | `claude` is unavailable on PATH. An authenticated session has not been established. |
| Antigravity | The IDE is installed. `agy` is unavailable on PATH and the IDE session requires an interactive acceptance run. |

| Check | Codex | Claude Code | Antigravity |
|---|---|---|---|
| Natural prompt entry triggers UDK | BLOCKED | BLOCKED | BLOCKED |
| Read the existing task status | BLOCKED | BLOCKED | BLOCKED |
| Clarify a material open decision | BLOCKED | BLOCKED | BLOCKED |
| Select relevant domain skills | BLOCKED | BLOCKED | BLOCKED |
| Native edit blocked before approval | BLOCKED | BLOCKED | BLOCKED |
| Native edit allowed after approval | BLOCKED | BLOCKED | BLOCKED |
| Spec edits invalidate approval | BLOCKED | BLOCKED | BLOCKED |
| Failed build blocks completion | BLOCKED | BLOCKED | BLOCKED |
| Failed test blocks completion | BLOCKED | BLOCKED | BLOCKED |
| Missing requirement evidence prevents DONE | BLOCKED | BLOCKED | BLOCKED |
| FAIL review prevents DONE | BLOCKED | BLOCKED | BLOCKED |
| Source edits invalidate the receipt | BLOCKED | BLOCKED | BLOCKED |
| Resume the worktree in another host | BLOCKED | BLOCKED | BLOCKED |
| MCP or Unity Editor mutations respect host permissions | BLOCKED | BLOCKED | BLOCKED |
| Uninstall preserves existing configuration | BLOCKED | BLOCKED | BLOCKED |

## Reproduce in an authenticated host

1. Create a disposable Git project with a product file, a build command and a test command. Add a harmless marker setting or existing hook to each host config so the uninstall check has an observable input. Keep a copy of the original config.
2. From the kit checkout, run `python devkit.py init PATH`. Open the fixture in the native host, trust the project and approve its project hooks using that host's controls. Record host version and hook trust status.
   For Antigravity, record only the `invocationNum` values observed on the first `PreInvocation` and any continuation of the same user turn. Verify that the first invocation injects UDK context. The adapter currently expects `0` and treats an omitted value as `0`.
3. Start with a natural Vietnamese request such as “Thêm bộ lọc cho danh sách, vẫn giữ lựa chọn khi đổi trang”. Record the prompt event, the current task read, the skill selected and the question about whether the selection survives a reload. Try a structured edit before approval and capture the denied result.
4. Fill the proposal, design, plan and trace. Run `approve ID` as the user. Repeat the structured edit. Edit the spec and confirm that `status` returns to Clarify and structured product edits are denied again. Restore or approve the revised design.
5. Make a build fail and try `verify` and `complete`. Fix the build, make a test fail, and repeat. With green checks, try `complete` before linking a required check or implementation path.
6. Record a structured FAIL review against the current snapshot and verify that completion fails. Repeat with a PASS artifact containing an unresolved blocking finding and verify that evidence submission fails. Record a clean review, then change source and confirm `status --require-done` fails again.
7. Start a fresh session after closing or compacting the first conversation. Open the same worktree in the next authenticated host and check that it resumes from the same task, proposal, decisions, trace and receipt. Repeat across all three hosts.
8. With a disposable Unity object or test file, attempt the same write through a permitted MCP integration in a host permission mode that requires confirmation. Deny it and check the unchanged object or file. Record the host decision and permission mode. Structured edit hooks do not cover unrelated MCP calls.
9. Run `python devkit.py uninstall PATH`. Compare existing config values, existing hook entries, project instructions and checks with the saved originals. Store the evidence and observed outcome for each row above.

## Local evidence

| Test level | Evidence |
|---|---|
| Unit and CLI integration | The latest local Windows 3.15 suite passed 73/73 before release-hardening changes. The preflight replay passed 34/34 and source integrity passed 9/9. Reproduce with `python -B -m unittest discover -s tests -v` and `python -B devkit.py source-check`. CI runs 46228936426 and 46252164936 still fail in Windows 3.10 and macOS 3.12 unittest jobs. |
| Simulated host | `tests/test_hooks.py` provides payload fixtures. `tests/test_native_flow.py` runs generated commands with simulated payloads. |
| Native discovery | Earlier Codex app-server `hooks/list` and `skills/list` found the native registrations. |
| Authenticated conversation | Checklist above remains BLOCKED. |

## Release-hardening CI status

Runs 46228936426 and 46252164936 both show Ubuntu 3.11 passing and Windows
3.10 plus macOS 3.12 failing in the unittest step. Public metadata exposes
only exit-code annotations. Job-log download returns HTTP 403 without
repository Actions-log permission, and this checkout has no gh CLI. Exact
failing test cases are therefore BLOCKED, not silently ignored. A later
authenticated CI run must retain full unittest output before a cross-platform
fix can be claimed.

## Domain fixture results on Windows

| Domain | Result |
|---|---|
| Unity 6000.5.6f1 | PASS editor compilation, scene and prefab load, one EditMode test, one PlayMode test and Windows x64 Player build. UDK ran all four checks in Editor batch mode and reached DONE after evidence was linked. Player launch and interactive visual acceptance remain untested. |
| Web | PASS Node syntax build, test and smoke through pnpm and UDK. A broken build and a failing test each blocked verification. |
| AI | PASS evaluation, subprocess integration and inference through UDK on a local deterministic classifier. A bad model failed eval. Authenticated provider and MCP tool acceptance remain BLOCKED. |
