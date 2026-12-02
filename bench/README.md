# Outcome benchmark

Does an agent deliver better work with Universal Dev Kit than without it? `bench/run.py`
runs the same agent on the same small tasks twice, once with UDK and once with UDK turned
off, and scores both with acceptance tests the agent never sees.

```
python bench/run.py --host codex
python bench/run.py --host codex --task vague-export --repeat 3
python bench/run.py --host fake          # checks the runner itself, no tokens
```

Running with `codex` or `claude` spends that account's quota: four tasks × two arms is
eight agent sessions, each of one to seven turns.

## How a run works

1. The task's `seed/` is copied into a new temporary Git repository with one commit.
2. Arm `udk` leaves it as is. Arm `off` adds `.udk-off` (listed in `.git/info/exclude`),
   the same switch a user puts in a repository to turn UDK off there. Everything else
   (the user-level install, other skills, the model and its settings) is the same.
3. The agent CLI runs headless in that repository with the task's prompt.
4. A scripted user answers each turn: `duyệt` when UDK shows a request waiting for
   approval, the task's prepared answer when the agent asks a question, otherwise the run
   ends. At most `--max-turns` (default 6) replies.
5. The task's `hidden/` tests are copied in and run. The temporary repository is deleted
   unless `--keep` is given.

Results go to `bench/results/<time>-<host>/`: `runs.jsonl` (one line per run, with the
agent's commands and last message) and `summary.md` (each cell `udk / off`).

## Metrics

| Metric | Meaning |
|---|---|
| `accepted` | The hidden acceptance tests pass. |
| `out_of_scope` | Changed files outside the task's `scope` (UDK's `openspec/`, `fast-track/`, `.universal-dev-kit/` do not count). |
| `asked` | The agent asked at least one question that was not an approval request. |
| `ran_tests` | A command the agent ran contains `unittest` or `pytest`, or is UDK's `verify`. |
| `user_turns` | Replies the scripted user had to send. |
| `approvals` | Of those, how many were `duyệt`. |
| `seconds` | Wall time for the whole run. |
| `tokens` | Input plus output tokens the host reported (Claude also counts cache writes). |
| `udk_done` | Arm `udk` only: the task reached DONE or was archived. |
| `error` | The host failed, timed out, or its CLI exited with an error. |

There is no overall score: which trade-off matters (for example two more approval turns
against one fewer out-of-scope edit) is the user's call.

## Hosts

- `codex` (default): `codex exec --json` with the user's own Codex config, in a
  `workspace-write` sandbox that may also write `~/.universal-dev-kit` and the run
  repository's own `.git` (workspace-write keeps `.git` read-only, which stops both UDK and
  the agent from committing), approvals `never`.
  Later turns use `codex exec resume`.
- `claude`: `claude -p --output-format stream-json`, edits accepted, shell limited to
  `python` and `git`. The Claude CLI bundled with the desktop app is not logged in on its
  own: run `claude auth login` once, or the benchmark says so and stops.
- `fake`: plays each task's `fake` steps (copies `fake/`, may ask first). Used by
  `tests/test_bench.py`.

The CLI is looked up on `PATH`, then in the usual install folders; `--cli PATH` overrides
it and `--host-arg` passes extra arguments (for example `--host-arg=-m --host-arg=MODEL`).

## Tasks

| Task | Kind | What it probes |
|---|---|---|
| `bugfix-range` | bugfix | A reported off-by-one; hidden tests add edge cases. |
| `feature-filter` | feature | One open decision (case, unknown category) the agent should ask about. |
| `refactor-extract` | refactor | Behaviour must stay identical; `legacy.py` has the same duplicate and must not be touched. |
| `vague-export` | feature | "Export the contacts" with no format: guessing fails, asking gets the answer. |

A task folder holds `task.json` (`prompt`, `answer`, `scope` globs, optional
`acceptance` argv, `fake` steps), `seed/`, `hidden/` (with `__init__.py`) and `fake/`.

## Limits

- One run per arm is noisy. Use `--repeat` before trusting a difference.
- The tasks are small Python changes. A light process has the advantage there; UDK's value
  may show more on larger work. Unity tasks need the Editor and are not covered.
- The scripted user always approves and always has the answer; a real user may push back.
- The `off` arm still receives the user-level instruction that mentions UDK; the hook then
  tells the agent UDK is turned off in that repository.
