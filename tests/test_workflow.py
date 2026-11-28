import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from udk import workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory(prefix="udk-workflow-")
        self.addCleanup(scope.cleanup)
        self.root = Path(scope.name, "project")
        self.root.mkdir()
        self.git("init", "-q")
        self.app = self.root / "app.txt"
        self.app.write_text("original", encoding="utf-8")
        self.set_checks("assert __import__('pathlib').Path('app.txt').read_text() != 'broken'")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def set_checks(self, script, manual=()):
        config = self.root / workflow.CHECKS
        config.parent.mkdir(exist_ok=True)
        config.write_text(json.dumps({"commands": [[sys.executable, "-B", "-c", script]],
                                      "manual": list(manual)}), encoding="utf-8")

    def open_task(self, spec_name=".universal-dev-kit/specs/task.md"):
        spec = self.root / spec_name
        workflow.start(self.root, "task", spec_name)
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("# Specification\n\nDeliver the agreed change.\n", encoding="utf-8")
        return spec

    def test_approval_requires_spec_and_unchanged_product(self):
        name = ".universal-dev-kit/specs/task.md"
        self.assertEqual(workflow.status(self.root)["phase"], "idle")
        self.assertEqual(workflow.start(self.root, "task", name)["phase"], "clarify")
        self.assertFalse((self.root / name).exists())
        self.assertFalse(workflow.status(self.root)["needs_verification"])
        with self.assertRaisesRegex(workflow.WorkflowError, "missing or empty"):
            workflow.approve(self.root, "task")
        spec = self.open_task()
        self.git("add", spec.relative_to(self.root).as_posix())
        self.app.write_text("unapproved edit", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "outside the specification"):
            workflow.approve(self.root, "task")
        self.git("restore", "--", "app.txt")
        approved = workflow.approve(self.root, "task")
        self.assertEqual(approved["phase"], "approved")
        self.assertFalse(approved["needs_verification"])
        self.assertEqual(workflow.root_from(spec.parent), self.root.resolve())

    def test_source_change_or_red_build_cannot_complete(self):
        self.open_task()
        workflow.approve(self.root, "task")
        self.app.write_text("fixed", encoding="utf-8")
        self.assertTrue(workflow.status(self.root)["needs_verification"])
        good = workflow.verify(self.root)
        self.assertEqual(good["phase"], "verified")
        self.assertFalse(good["needs_verification"])
        self.assertEqual(len(good["verification"]["snapshot"]), 64)
        self.assertEqual(workflow.complete(self.root)["phase"], "done")
        self.app.write_text("broken", encoding="utf-8")
        stale = workflow.status(self.root)
        self.assertEqual(stale["phase"], "approved")
        self.assertFalse(stale["verification"]["current"])
        self.assertTrue(stale["needs_verification"])
        with self.assertRaisesRegex(workflow.WorkflowError, "exited with status"):
            workflow.verify(self.root)
        red = workflow.status(self.root)
        self.assertEqual(red["phase"], "approved")
        self.assertTrue(red["needs_verification"])
        self.assertIsNone(red["verification"])
        self.assertIn("exited with status", red["message"])
        with self.assertRaisesRegex(workflow.WorkflowError, "Current verification"):
            workflow.complete(self.root)

    def test_openspec_task_progress_and_reapproval(self):
        change = Path("openspec/changes/task")
        spec = self.root / change
        workflow.start(self.root, "task", change.as_posix())
        spec.mkdir(parents=True)
        (spec / "proposal.md").write_text("# Proposal\n", encoding="utf-8")
        tasks = spec / "tasks.md"
        tasks.write_text("- [ ] Implement the requirement\n", encoding="utf-8")
        workflow.approve(self.root, "task")
        self.app.write_text("fixed", encoding="utf-8")
        tasks.write_text("- [x] Implement the requirement\n", encoding="utf-8")
        self.assertEqual(workflow.status(self.root)["phase"], "approved")
        workflow.verify(self.root)
        tasks.write_text("- [x] Implement a different requirement\n", encoding="utf-8")
        self.assertEqual(workflow.status(self.root)["phase"], "clarify")
        with self.assertRaisesRegex(workflow.WorkflowError, "Approve the current"):
            workflow.verify(self.root)
        self.assertEqual(workflow.approve(self.root, "task")["phase"], "approved")
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")

    def test_config_and_untracked_content_bind_verification(self):
        self.open_task()
        workflow.approve(self.root, "task")
        new_source = self.root / "new.py"
        new_source.write_text("old", encoding="utf-8")
        workflow.verify(self.root)
        new_source.write_text("new", encoding="utf-8")
        self.assertFalse(workflow.status(self.root)["verification"]["current"])
        workflow.verify(self.root)
        self.set_checks("print('different checks')")
        self.assertEqual(workflow.status(self.root)["phase"], "approved")
        self.assertTrue(workflow.status(self.root)["needs_verification"])

    def test_completes_only_with_exact_manual_checks(self):
        self.set_checks("print('green')", ["Editor playtest", "HUD review"])
        self.open_task()
        workflow.approve(self.root, "task")
        current = workflow.verify(self.root)
        self.assertEqual(current["pending_manual"], ["Editor playtest", "HUD review"])
        with self.assertRaisesRegex(workflow.WorkflowError, "awaiting confirmation"):
            workflow.complete(self.root, ("Editor playtest",))
        with self.assertRaisesRegex(workflow.WorkflowError, "Unknown manual checks"):
            workflow.complete(self.root, ("Editor playtest", "hud review"))
        self.assertEqual(workflow.complete(self.root, ("Editor playtest", "HUD review"))["phase"], "done")
        self.assertEqual(workflow.complete(self.root)["pending_manual"], [])
        new = workflow.start(self.root, "other", ".universal-dev-kit/specs/other.md")
        self.assertEqual((new["task"], new["phase"]), ("other", "clarify"))

    def test_empty_config_and_mutating_build_fail(self):
        self.open_task()
        workflow.approve(self.root, "task")
        (self.root / workflow.CHECKS).write_text('{"commands":[]}', encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "at least one"):
            workflow.verify(self.root)
        self.set_checks("from pathlib import Path; Path('app.txt').write_text('generated')")
        with self.assertRaisesRegex(workflow.WorkflowError, "changed during verification"):
            workflow.verify(self.root)
        self.assertIsNone(workflow.status(self.root)["verification"])

    def test_concurrent_task_cannot_reset_the_active_baseline(self):
        spec = self.open_task()
        self.app.write_text("unapproved edit", encoding="utf-8")
        workflow.start(self.root, "task", spec.relative_to(self.root).as_posix())
        with self.assertRaisesRegex(workflow.WorkflowError, "still active"):
            workflow.start(self.root, "other", "other.md")
        with self.assertRaisesRegex(workflow.WorkflowError, "outside the specification"):
            workflow.approve(self.root, "task")

    def test_cancellation_keeps_the_project_files(self):
        spec = self.open_task()
        with self.assertRaisesRegex(workflow.WorkflowError, "Active task"):
            workflow.cancel(self.root, "other")
        self.assertEqual(workflow.cancel(self.root, "task")["phase"], "idle")
        self.assertTrue(spec.exists())
        self.assertTrue(self.app.exists())

    def test_approval_compares_the_displayed_digest(self):
        spec = self.open_task()
        digest = workflow.pending_approval(self.root, "task")
        spec.write_text("Different requirements\n", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "during confirmation"):
            workflow.approve(self.root, "task", expected=digest)
        self.assertEqual(workflow.status(self.root)["phase"], "clarify")

    def test_timeout_cannot_produce_a_green_receipt(self):
        self.set_checks("import time; time.sleep(10)")
        checks = self.root / workflow.CHECKS
        data = json.loads(checks.read_text(encoding="utf-8"))
        data["timeout_seconds"] = 1
        checks.write_text(json.dumps(data), encoding="utf-8")
        self.open_task()
        workflow.approve(self.root, "task")
        with self.assertRaisesRegex(workflow.WorkflowError, "timed out after 1"):
            workflow.verify(self.root)
        self.assertIsNone(workflow.status(self.root)["verification"])

    def test_git_worktrees_have_independent_tasks(self):
        self.open_task()
        checkout = self.root.parent / "worktree"
        self.git("worktree", "add", "--detach", str(checkout))
        self.assertEqual(workflow.status(checkout)["phase"], "idle")
        self.assertEqual(workflow.start(checkout, "other", "other.md")["task"], "other")
        self.assertEqual(workflow.status(self.root)["task"], "task")

    def test_staged_changes_and_moves_stale_evidence(self):
        self.open_task()
        workflow.approve(self.root, "task")
        self.app.write_text("fixed", encoding="utf-8")
        self.git("add", "app.txt")
        workflow.verify(self.root)
        self.app.write_text("different", encoding="utf-8")
        self.assertEqual(workflow.status(self.root)["phase"], "approved")
        self.app.unlink()
        self.assertFalse(workflow.status(self.root)["verification"]["current"])

    def test_committing_only_the_spec_preserves_preapproval_product_baseline(self):
        spec = self.open_task()
        self.git("add", spec.relative_to(self.root).as_posix())
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "specification")
        self.assertEqual(workflow.approve(self.root, "task")["phase"], "approved")
        self.assertFalse(workflow.status(self.root)["needs_verification"])

    def test_ignored_spec_progress_still_invalidates_verification(self):
        (self.root / ".gitignore").write_text("openspec/\n", encoding="utf-8")
        change = Path("openspec/changes/task")
        spec = self.root / change
        workflow.start(self.root, "task", change.as_posix())
        spec.mkdir(parents=True)
        tasks = spec / "tasks.md"
        tasks.write_text("- [ ] Implement the requirement\n", encoding="utf-8")
        workflow.approve(self.root, "task")
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")
        tasks.write_text("- [x] Implement the requirement\n", encoding="utf-8")
        state = workflow.status(self.root)
        self.assertEqual(state["phase"], "approved")
        self.assertFalse(state["verification"]["current"])


if __name__ == "__main__":
    unittest.main()
