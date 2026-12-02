import udk_test_env  # noqa: F401  (isolates the consent key)
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

KIT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bench_run", KIT / "bench" / "run.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["bench_run"] = bench
spec.loader.exec_module(bench)


def no_status(repo):
    return {}


class BenchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="udk-bench-test-")
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name)
        self.tasks = {task.id: task for task in bench.load_tasks(None)}

    def run_arm(self, task, arm, **options):
        options.setdefault("status_reader", no_status)
        return bench.run_arm(task, arm, bench.FakeHost(), self.parent, **options)

    def test_every_task_is_solved_by_its_reference_and_fails_on_its_seed(self):
        self.assertEqual(sorted(self.tasks), ["bugfix-range", "feature-filter", "refactor-extract", "vague-export"])
        for task in self.tasks.values():
            with self.subTest(task=task.id):
                solved = self.run_arm(task, "off")
                self.assertTrue(solved["accepted"], solved["acceptance_output"])
                self.assertEqual(solved["out_of_scope"], [])
                seed = bench.make_repo(task, "off", self.parent)
                self.assertFalse(bench.score(seed, task)["accepted"])

    def test_both_arms_run_and_off_switch_is_ignored_by_git(self):
        task = self.tasks["bugfix-range"]
        records = [self.run_arm(task, arm, keep=True) for arm in bench.ARMS]
        self.assertEqual([record["arm"] for record in records], ["udk", "off"])
        off = Path(records[1]["repo"])
        self.assertTrue((off / ".udk-off").exists())
        self.assertFalse((Path(records[0]["repo"]) / ".udk-off").exists())
        status = subprocess.run(["git", "-C", str(off), "status", "--porcelain"], capture_output=True, text=True)
        self.assertNotIn(".udk-off", status.stdout)
        self.assertTrue(records[0]["ran_tests"])
        self.assertTrue(all(record["accepted"] for record in records))

    def test_scripted_user_replies(self):
        task = self.tasks["feature-filter"]
        repo = self.parent
        pending = lambda repo: {"pending_request": {"code": "ABC"}}  # noqa: E731
        question = bench.Turn(text="Có phân biệt hoa thường không?")
        statement = bench.Turn(text="Đã xong.")
        self.assertEqual(bench.next_reply(repo, "udk", statement, task, pending), "duyệt")
        self.assertEqual(bench.next_reply(repo, "off", question, task, pending), task.answer)
        self.assertEqual(bench.next_reply(repo, "udk", question, task, no_status), task.answer)
        self.assertIsNone(bench.next_reply(repo, "udk", statement, task, no_status))
        self.assertIsNone(bench.next_reply(repo, "udk", bench.Turn(text="?", error="boom"), task, pending))

    def test_question_is_answered_and_counted(self):
        record = self.run_arm(self.tasks["vague-export"], "off")
        self.assertTrue(record["asked"])
        self.assertEqual((record["user_turns"], record["approvals"]), (1, 0))
        self.assertTrue(record["accepted"])

    def test_approval_requests_are_approved_and_turns_are_capped(self):
        calls = []

        def pending_once(repo):
            calls.append(repo)
            return {"pending_request": {"code": "X"}} if len(calls) == 1 else {}

        record = self.run_arm(self.tasks["bugfix-range"], "udk", status_reader=pending_once)
        self.assertEqual((record["approvals"], record["asked"]), (1, False))
        always = self.run_arm(self.tasks["bugfix-range"], "udk", max_turns=3,
                              status_reader=lambda repo: {"pending_request": {"code": "X"}})
        self.assertEqual(always["user_turns"], 3)

    def test_scope_creep_is_reported(self):
        folder = self.parent / "creep"
        shutil.copytree(self.tasks["refactor-extract"].folder, folder)
        shutil.copy(folder / "seed" / "legacy.py", folder / "fake" / "legacy.py")
        with (folder / "fake" / "legacy.py").open("a", encoding="utf-8") as handle:
            handle.write("\n# tidied\n")
        (folder / "fake" / "openspec").mkdir()
        (folder / "fake" / "openspec" / "notes.md").write_text("spec", encoding="utf-8")
        record = self.run_arm(bench.Task.load(folder), "off")
        self.assertEqual(record["out_of_scope"], ["legacy.py"])
        self.assertIn("+# tidied", record["diff"])
        self.assertIn("def format_money", record["diff"])
        self.assertNotIn("openspec", record["diff"])

    def test_refactor_with_two_branches_in_the_helper_is_accepted(self):
        folder = self.parent / "branches"
        shutil.copytree(self.tasks["refactor-extract"].folder, folder)
        (folder / "fake" / "report.py").write_text(
            '"""Text lines for the shop report."""\n\n\n'
            "def format_money(amount):\n"
            "    if amount < 0:\n"
            '        return "-" + f"{-amount:,.0f}".replace(",", ".") + " ₫"\n'
            '    return f"{amount:,.0f}".replace(",", ".") + " ₫"\n\n\n'
            "def invoice_line(name, amount):\n"
            '    return f"{name}: {format_money(amount)}"\n\n\n'
            "def summary_line(total, count):\n"
            '    return f"{count} hóa đơn, tổng {format_money(total)}"\n', encoding="utf-8")
        record = self.run_arm(bench.Task.load(folder), "off")
        self.assertTrue(record["accepted"], record["acceptance_output"])

    def test_report_has_a_row_per_task_and_both_arms(self):
        records = [self.run_arm(self.tasks[name], arm) for name in ("bugfix-range", "vague-export")
                   for arm in bench.ARMS]
        out = bench.write_results(records, self.parent / "results", "fake", 1)
        lines = (out / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(json.loads(lines[0])["task"], "bugfix-range")
        text = (out / "summary.md").read_text(encoding="utf-8")
        self.assertIn("Runs per arm: 1", text)
        self.assertIn("| bugfix-range | 1/1 / 1/1 |", text)
        self.assertIn("| vague-export |", text)

    def test_main_with_fake_host_writes_results(self):
        out = self.parent / "main"
        with redirect_stdout(io.StringIO()), patch.object(bench, "udk_status", no_status):
            code = bench.main(["--host", "fake", "--task", "bugfix-range", "--out", str(out)])
        self.assertEqual(code, 0)
        arms = [json.loads(line)["arm"] for line in (out / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(arms, ["udk", "off"])

    def test_unavailable_host_is_reported_and_skipped(self):
        out = self.parent / "skipped"
        logged_out = subprocess.CompletedProcess([], 0, stdout='{"loggedIn": false}', stderr="")
        with patch.object(bench.subprocess, "run", return_value=logged_out), redirect_stderr(io.StringIO()) as err:
            code = bench.main(["--host", "claude", "--cli", "claude-test", "--out", str(out)])
        self.assertEqual(code, 2)
        self.assertIn("claude auth login", err.getvalue())
        self.assertFalse(out.exists())
        with patch.object(bench, "find_cli", return_value=None):
            self.assertIn("not found", bench.CodexHost(None).unavailable())
        self.assertIn("could not run", bench.CodexHost(str(self.parent / "missing.exe")).unavailable())

    def test_udk_verify_counts_as_running_tests(self):
        self.assertTrue(bench.runs_tests('python "D:/kit/devkit.py" verify --task fix'))
        self.assertTrue(bench.runs_tests("python -m pytest -q"))
        self.assertFalse(bench.runs_tests('python "D:/kit/devkit.py" status --json'))

    def test_udk_done_reads_archive_history_and_done_phase(self):
        repo = bench.make_repo(self.tasks["bugfix-range"], "udk", self.parent)
        self.assertFalse(bench.udk_done(repo, {"phase": "approved"}))
        self.assertTrue(bench.udk_done(repo, {"phase": "done"}))
        history = repo / ".git" / "universal-dev-kit" / "history.jsonl"
        history.parent.mkdir(parents=True)
        history.write_text('{"task": "fix", "archived_to": null}\n', encoding="utf-8")
        self.assertTrue(bench.udk_done(repo, {"phase": "idle"}))

    def test_codex_sandbox_lets_the_run_repository_commit(self):
        config = " ".join(bench.CodexHost("codex")._config(self.parent / "repo"))
        self.assertIn('sandbox_mode="workspace-write"', config)
        self.assertIn((self.parent / "repo" / ".git").as_posix(), config)

    def test_host_event_parsing(self):
        codex = "\n".join(json.dumps(event) for event in (
            {"type": "thread.started", "thread_id": "T1"},
            {"type": "item.started", "item": {"type": "command_execution", "command": "python -m unittest"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Bạn duyệt nhé?"}},
            {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}},
        ))
        turn = bench.CodexHost("codex").parse("noise\n" + codex)
        self.assertEqual((turn.session, turn.text, turn.commands, turn.tokens),
                         ("T1", "Bạn duyệt nhé?", ["python -m unittest"], 120))
        claude = "\n".join(json.dumps(event) for event in (
            {"type": "system", "subtype": "init", "session_id": "S1"},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "Bash", "input": {"command": "python -m pytest"}}]}},
            {"type": "result", "result": "Xong.", "session_id": "S1", "is_error": False,
             "usage": {"input_tokens": 5, "output_tokens": 7, "cache_creation_input_tokens": 3}},
        ))
        turn = bench.ClaudeHost("claude").parse(claude)
        self.assertEqual((turn.session, turn.text, turn.commands, turn.tokens), ("S1", "Xong.", ["python -m pytest"], 15))


if __name__ == "__main__":
    unittest.main()
