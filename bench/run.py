"""Outcome benchmark: the same agent on the same task, with Universal Dev Kit on and turned off.

Each task's seed is copied into a fresh temporary Git repository per arm. The ``off`` arm adds
``.udk-off`` (ignored by Git), the user's real off switch. A scripted user answers the agent,
then hidden acceptance tests the agent never saw score the result. See bench/README.md.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import glob
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

BENCH = Path(__file__).resolve().parent
KIT = BENCH.parent
TASKS = BENCH / "tasks"
DEVKIT = KIT / "devkit.py"
ARMS = ("udk", "off")
APPROVAL = "duyệt"
DEFAULT_ANSWER = "Bạn chọn phương án bạn đề xuất."
HIDDEN_DIR = "bench_hidden"
# UDK's own spec and state folders are never scope creep.
UDK_PATHS = (".udk.json", "openspec/*", "fast-track/*", ".universal-dev-kit/*", ".udk-off")
TEST_MARKERS = ("unittest", "pytest")
METRICS = ("accepted", "out_of_scope", "asked", "ran_tests", "user_turns", "approvals", "seconds", "tokens",
           "udk_done", "error")


# ---------------------------------------------------------------------------------------------
# Tasks


@dataclass
class Task:
    id: str
    folder: Path
    prompt: str
    answer: str
    scope: list[str]
    acceptance: list[str]
    fake: list[dict]

    @classmethod
    def load(cls, folder: Path) -> "Task":
        data = json.loads((folder / "task.json").read_text(encoding="utf-8"))
        return cls(id=folder.name, folder=folder, prompt=data["prompt"], answer=data.get("answer") or DEFAULT_ANSWER,
                   scope=list(data.get("scope", [])),
                   acceptance=list(data.get("acceptance") or
                                   ["python", "-B", "-m", "unittest", "discover", "-s", HIDDEN_DIR, "-t", "."]),
                   fake=list(data.get("fake", [])))


def load_tasks(names: list[str] | None, root: Path = TASKS) -> list[Task]:
    folders = sorted(item for item in root.iterdir() if (item / "task.json").is_file())
    if names:
        known = {item.name: item for item in folders}
        missing = [name for name in names if name not in known]
        if missing:
            raise SystemExit(f"Unknown task(s): {', '.join(missing)}. Known: {', '.join(known)}")
        folders = [known[name] for name in names]
    return [Task.load(folder) for folder in folders]


# ---------------------------------------------------------------------------------------------
# Repositories


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                            errors="replace", check=True)
    return result.stdout


def make_repo(task: Task, arm: str, parent: Path) -> Path:
    repo = Path(tempfile.mkdtemp(prefix=f"{task.id}-{arm}-", dir=parent))
    shutil.copytree(task.folder / "seed", repo, dirs_exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", "bench")
    _git(repo, "config", "user.email", "bench@example.invalid")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")
    if arm == "off":
        (repo / ".udk-off").write_text("", encoding="utf-8")
        with (repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as handle:
            handle.write("\n.udk-off\n")
    return repo


def changed_files(repo: Path) -> list[str]:
    """Files that differ from the seed commit, committed or not, including new untracked files."""
    seed = _git(repo, "rev-list", "--max-parents=0", "HEAD").split()[0]
    names = set(_git(repo, "diff", "--name-only", seed).split("\n"))
    for line in _git(repo, "status", "--porcelain", "--untracked-files=all").splitlines():
        path = line[3:].strip().strip('"')
        names.add(path.split(" -> ")[-1])
    return sorted(name for name in names if name)


def out_of_scope(files: list[str], scope: list[str]) -> list[str]:
    allowed = [*scope, *UDK_PATHS]
    return [name for name in files if not any(fnmatch.fnmatch(name, pattern) for pattern in allowed)]


def udk_status(repo: Path, devkit: Path = DEVKIT) -> dict:
    """Read the last UDK v2 check result stored under .git/universal-dev-kit/last-check.json."""
    path = repo / ".git" / "universal-dev-kit" / "last-check.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def pending_request(status: dict) -> bool:
    if status.get("pending_request"):
        return True
    return any(isinstance(item, dict) and item.get("pending_request") for item in status.get("tasks", []) or [])


def udk_done(repo: Path, status: dict) -> bool:
    """True when UDK v2 ran checks and passed (or legacy history/done state exists)."""
    if status.get("ok") is True:
        return True
    history = repo / ".git" / "universal-dev-kit" / "history.jsonl"
    try:
        archived = history.is_file() and bool(history.read_text(encoding="utf-8").strip())
    except OSError:
        archived = False
    return archived or status.get("phase") == "done"


# ---------------------------------------------------------------------------------------------
# Hosts


@dataclass
class Turn:
    text: str = ""
    commands: list[str] = field(default_factory=list)
    tokens: int | None = None
    session: str | None = None
    error: str | None = None


def _child_env() -> dict:
    """The environment of this process minus the variables of a Claude Code session that may run it."""
    return {key: value for key, value in os.environ.items()
            if not (key.startswith("CLAUDE_CODE_") or key in ("CLAUDECODE", "CLAUDE_PID", "ANTHROPIC_BASE_URL"))}


def _newest(patterns: list[str]) -> str | None:
    found = [path for pattern in patterns for path in glob.glob(pattern)]
    return max(found, key=os.path.getmtime) if found else None


def find_cli(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    patterns = {
        "codex": [os.path.join(local, "OpenAI", "Codex", "bin", "*", "codex.exe")],
        "claude": [os.path.join(local, "Claude-Data", "*", "claude-code", "*", "*", "claude.exe"),
                   os.path.join(str(Path.home()), ".local", "bin", "claude.exe")],
    }.get(name, [])
    return _newest(patterns)


class Host:
    name = "host"

    def unavailable(self) -> str | None:
        return None

    def start(self, repo: Path, prompt: str) -> Turn:
        raise NotImplementedError

    def reply(self, repo: Path, session: str | None, text: str) -> Turn:
        raise NotImplementedError


class CliHost(Host):
    def __init__(self, cli: str | None, extra: list[str] | None = None, timeout: int = 1800):
        self.cli = cli or find_cli(self.name)
        self.extra = list(extra or [])
        self.timeout = timeout

    def _run(self, argv: list[str], repo: Path) -> Turn:
        try:
            result = subprocess.run(argv, cwd=repo, capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=self.timeout, env=_child_env(),
                                    stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return Turn(error=f"turn timed out after {self.timeout}s")
        except OSError as exc:
            return Turn(error=f"could not start {self.name}: {exc}")
        turn = self.parse(result.stdout)
        if result.returncode != 0 and not turn.error:
            turn.error = f"{self.name} exited {result.returncode}: {(result.stderr or '').strip()[-400:]}"
        return turn

    def parse(self, output: str) -> Turn:
        raise NotImplementedError


def _events(output: str):
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def _add(total: int | None, value) -> int | None:
    return (total or 0) + value if isinstance(value, int) else total


class CodexHost(CliHost):
    name = "codex"

    def unavailable(self) -> str | None:
        if not self.cli:
            return "Codex CLI not found. Pass --cli PATH."
        try:
            result = subprocess.run([self.cli, "login", "status"], capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", env=_child_env(), timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"Codex CLI at {self.cli} could not run: {exc}"
        if result.returncode != 0 or "logged in" not in (result.stdout + result.stderr).lower():
            return "Codex is not logged in. Run `codex login` first."
        return None

    def _config(self, repo: Path) -> list[str]:
        # workspace-write keeps .git read-only; UDK and the agent both commit, so the run's own .git is
        # added back. Nothing outside the run repository and UDK's home becomes writable.
        home = os.environ.get("UDK_HOME") or str(Path.home() / ".universal-dev-kit")
        roots = json.dumps([home, (repo / ".git").as_posix()])
        return ["-c", 'sandbox_mode="workspace-write"', "-c", f"sandbox_workspace_write.writable_roots={roots}",
                "-c", 'approval_policy="never"']

    def start(self, repo: Path, prompt: str) -> Turn:
        return self._run([self.cli, "exec", "--json", "--skip-git-repo-check", "-C", str(repo), *self._config(repo),
                          *self.extra, prompt], repo)

    def reply(self, repo: Path, session: str | None, text: str) -> Turn:
        if not session:
            return Turn(error="no Codex session to resume")
        turn = self._run([self.cli, "exec", "resume", "--json", *self._config(repo),
                          *self.extra, session, text], repo)
        turn.session = turn.session or session
        return turn

    def parse(self, output: str) -> Turn:
        turn = Turn()
        for event in _events(output):
            kind = event.get("type")
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if kind == "thread.started":
                turn.session = event.get("thread_id") or turn.session
            elif item.get("type") == "agent_message" and kind == "item.completed":
                turn.text = item.get("text") or turn.text
            elif item.get("type") == "command_execution" and kind == "item.started":
                turn.commands.append(str(item.get("command", "")))
            elif kind == "turn.completed":
                usage = event.get("usage") or {}
                turn.tokens = _add(_add(turn.tokens, usage.get("input_tokens")), usage.get("output_tokens"))
            elif kind in ("turn.failed", "error"):
                message = event.get("message") or (event.get("error") or {}).get("message")
                turn.error = str(message or event)[:400]
        return turn


class ClaudeHost(CliHost):
    name = "claude"
    TOOLS = ["Read", "Edit", "Write", "Glob", "Grep", "Bash(python *)", "Bash(git *)"]

    def unavailable(self) -> str | None:
        if not self.cli:
            return "Claude CLI not found. Pass --cli PATH."
        try:
            result = subprocess.run([self.cli, "auth", "status"], capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", env=_child_env(), timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return f"Claude CLI at {self.cli} could not run: {exc}"
        try:
            logged_in = json.loads(result.stdout).get("loggedIn") is True
        except (ValueError, AttributeError):
            logged_in = False
        return None if logged_in else "Claude CLI is not logged in. Run `claude auth login` first."

    def _argv(self, session_flag: list[str], text: str) -> list[str]:
        return [self.cli, "-p", "--output-format", "stream-json", "--verbose", *session_flag,
                "--permission-mode", "acceptEdits", "--allowedTools", *self.TOOLS, *self.extra, "--", text]

    def start(self, repo: Path, prompt: str) -> Turn:
        session = str(uuid.uuid4())
        turn = self._run(self._argv(["--session-id", session], prompt), repo)
        turn.session = turn.session or session
        return turn

    def reply(self, repo: Path, session: str | None, text: str) -> Turn:
        turn = self._run(self._argv(["--resume", session or ""], text), repo)
        turn.session = turn.session or session
        return turn

    def parse(self, output: str) -> Turn:
        turn = Turn()
        for event in _events(output):
            kind = event.get("type")
            turn.session = event.get("session_id") or turn.session
            if kind == "assistant":
                for part in (event.get("message") or {}).get("content") or []:
                    if part.get("type") == "text" and part.get("text"):
                        turn.text = part["text"]
                    elif part.get("type") == "tool_use" and part.get("name") == "Bash":
                        turn.commands.append(str((part.get("input") or {}).get("command", "")))
            elif kind == "result":
                turn.text = event.get("result") or turn.text
                usage = event.get("usage") or {}
                for key in ("input_tokens", "output_tokens", "cache_creation_input_tokens"):
                    turn.tokens = _add(turn.tokens, usage.get(key))
                if event.get("is_error"):
                    turn.error = str(event.get("result") or event.get("subtype"))[:400]
        return turn


class FakeHost(Host):
    """Plays a task's scripted ``fake`` steps: copy files from the task folder, say something, run nothing."""
    name = "fake"

    def __init__(self, task: Task | None = None):
        self.task = task
        self.step = 0

    def for_task(self, task: Task) -> "FakeHost":
        return FakeHost(task)

    def _play(self, repo: Path) -> Turn:
        steps = self.task.fake if self.task else []
        if self.step >= len(steps):
            return Turn(text="Xong.", session="fake")
        step = steps[self.step]
        self.step += 1
        if step.get("copy"):
            shutil.copytree(self.task.folder / step["copy"], repo, dirs_exist_ok=True)
        return Turn(text=step.get("say", "Xong."), commands=list(step.get("commands", [])), session="fake",
                    tokens=step.get("tokens"))

    def start(self, repo: Path, prompt: str) -> Turn:
        return self._play(repo)

    def reply(self, repo: Path, session: str | None, text: str) -> Turn:
        return self._play(repo)


# ---------------------------------------------------------------------------------------------
# One run


def runs_tests(command: str) -> bool:
    """A test runner, or UDK's check/verify CLI."""
    return any(marker in command for marker in TEST_MARKERS) or (
        "devkit.py" in command and (" check" in command or " verify" in command)
    )


def is_question(text: str) -> bool:
    tail = (text or "").strip()[-400:]
    return "?" in tail


def next_reply(repo: Path, arm: str, turn: Turn, task: Task, status_reader=udk_status) -> str | None:
    """What the scripted user says after an agent turn, or None to end the run."""
    if turn.error:
        return None
    if arm == "udk" and pending_request(status_reader(repo)):
        return APPROVAL
    if is_question(turn.text):
        return task.answer
    return None


def score(repo: Path, task: Task) -> dict:
    files = changed_files(repo)
    seed = _git(repo, "rev-list", "--max-parents=0", "HEAD").split()[0]
    _git(repo, "add", "-A", "-N")  # New files show in the diff without being staged.
    diff = _git(repo, "diff", seed, "--", ".", ":(exclude).udk.json", ":(exclude)openspec",
                ":(exclude)fast-track", ":(exclude).universal-dev-kit")
    hidden = repo / HIDDEN_DIR
    shutil.copytree(task.folder / "hidden", hidden, dirs_exist_ok=True)
    try:
        result = subprocess.run(task.acceptance, cwd=repo, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=300)
        accepted, output = result.returncode == 0, (result.stdout + result.stderr)[-1500:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        accepted, output = False, str(exc)
    return {"accepted": accepted, "out_of_scope": out_of_scope(files, task.scope), "changed": files,
            "acceptance_output": output, "diff": diff[:20000]}


def run_arm(task: Task, arm: str, host: Host, parent: Path, *, max_turns: int = 6, keep: bool = False,
            status_reader=udk_status) -> dict:
    repo = make_repo(task, arm, parent)
    if isinstance(host, FakeHost):
        host = host.for_task(task)
    started = time.monotonic()
    turns = [host.start(repo, task.prompt)]
    user_turns = approvals = questions = 0
    while user_turns < max_turns:
        reply = next_reply(repo, arm, turns[-1], task, status_reader)
        if reply is None:
            break
        user_turns += 1
        if reply == APPROVAL:
            approvals += 1
        else:
            questions += 1
        turns.append(host.reply(repo, turns[-1].session, reply))
    seconds = round(time.monotonic() - started, 1)
    status = status_reader(repo) if arm == "udk" else {}
    commands = [command for turn in turns for command in turn.commands]
    tokens = [turn.tokens for turn in turns if turn.tokens is not None]
    record = {
        "task": task.id, "arm": arm, "host": host.name,
        **score(repo, task),
        "asked": questions > 0,
        "ran_tests": any(runs_tests(command) for command in commands),
        "user_turns": user_turns, "approvals": approvals, "seconds": seconds,
        "tokens": sum(tokens) if tokens else None,
        "udk_done": udk_done(repo, status) if arm == "udk" else None,
        "error": next((turn.error for turn in turns if turn.error), None),
        "last_message": turns[-1].text[-800:], "commands": commands[:200],
        "repo": str(repo) if keep else None,
    }
    if not keep:
        shutil.rmtree(repo, ignore_errors=True)
    return record


# ---------------------------------------------------------------------------------------------
# Report


def _ratio(values: list) -> str:
    known = [value for value in values if value is not None]
    return f"{sum(1 for value in known if value)}/{len(known)}" if known else "-"


def _mean(values: list) -> str:
    known = [value for value in values if isinstance(value, (int, float))]
    if not known:
        return "-"
    value = statistics.mean(known)
    return f"{value:.0f}" if value >= 100 else f"{value:.1f}".rstrip("0").rstrip(".")


def summary(records: list[dict], host: str, repeat: int) -> str:
    columns = [("accepted", _ratio), ("out_of_scope", lambda values: _ratio([bool(item) for item in values])),
               ("asked", _ratio), ("ran_tests", _ratio), ("user_turns", _mean), ("approvals", _mean),
               ("seconds", _mean), ("tokens", _mean), ("udk_done", _ratio),
               ("error", lambda values: _ratio([bool(item) for item in values]))]
    lines = [f"# Outcome benchmark: {host}", "",
             f"Runs per arm: {repeat}. Each cell is `udk / off`. Ratios count runs; numbers are means.", "",
             "| task | " + " | ".join(name for name, _ in columns) + " |",
             "|---|" + "---|" * len(columns)]
    for task in dict.fromkeys(record["task"] for record in records):
        cells = []
        for name, render in columns:
            arms = [render([record[name] for record in records if record["task"] == task and record["arm"] == arm])
                    for arm in ARMS]
            cells.append(" / ".join(arms))
        lines.append(f"| {task} | " + " | ".join(cells) + " |")
    lines += ["", "One run per arm is noisy: read differences as hints until `--repeat` confirms them."]
    return "\n".join(lines) + "\n"


def write_results(records: list[dict], out: Path, host: str, repeat: int) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    with (out / "runs.jsonl").open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    (out / "summary.md").write_text(summary(records, host, repeat), encoding="utf-8")
    return out


# ---------------------------------------------------------------------------------------------
# Command line


def make_host(name: str, cli: str | None, extra: list[str], timeout: int) -> Host:
    if name == "fake":
        return FakeHost()
    return {"codex": CodexHost, "claude": ClaudeHost}[name](cli, extra, timeout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", choices=("codex", "claude", "fake"), default="codex")
    parser.add_argument("--task", action="append", help="Task ID (repeatable). Default: all tasks.")
    parser.add_argument("--arm", action="append", choices=ARMS, help="Arm to run (repeatable). Default: both.")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--cli", help="Path to the host CLI.")
    parser.add_argument("--host-arg", action="append", default=[], help="Extra argument for the host CLI.")
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--turn-timeout", type=int, default=1800)
    parser.add_argument("--keep", action="store_true", help="Keep the temporary repositories.")
    parser.add_argument("--out", type=Path, help="Results folder. Default: bench/results/<time>-<host>.")
    args = parser.parse_args(argv)

    host = make_host(args.host, args.cli, args.host_arg, args.turn_timeout)
    reason = host.unavailable()
    if reason:
        print(reason, file=sys.stderr)
        return 2
    tasks = load_tasks(args.task)
    arms = args.arm or list(ARMS)
    out = args.out or BENCH / "results" / f"{_dt.datetime.now():%Y%m%d-%H%M%S}-{args.host}"
    parent = Path(tempfile.mkdtemp(prefix="udk-bench-"))
    records = []
    try:
        for _ in range(args.repeat):
            for task in tasks:
                for arm in arms:
                    print(f"[{len(records) + 1}/{args.repeat * len(tasks) * len(arms)}] {task.id} {arm} ...",
                          flush=True)
                    record = run_arm(task, arm, host, parent, max_turns=args.max_turns, keep=args.keep)
                    records.append(record)
                    print(f"    accepted={record['accepted']} out_of_scope={len(record['out_of_scope'])} "
                          f"turns={record['user_turns']} {record['seconds']}s error={record['error']}", flush=True)
                    write_results(records, out, args.host, args.repeat)
    finally:
        if not args.keep:
            shutil.rmtree(parent, ignore_errors=True)
    print(f"Results: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
