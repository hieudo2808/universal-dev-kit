import udk_test_env  # noqa: F401  (isolates the consent key)
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest

from udk import spec, workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory(prefix="udk-workflow-")
        self.addCleanup(scope.cleanup)
        self.root = Path(scope.name, "project").resolve()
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

    def config_path(self):
        """The check policy the current task reads: its own copy once its spec folder exists."""
        try:
            own = workflow.status(self.root).get("checks")
        except workflow.WorkflowError:
            own = None
        if own and (self.root / own).parent.is_dir():
            return self.root / own
        return self.root / workflow.CHECKS

    def set_checks(self, script, manual=()):
        config = self.config_path()
        config.parent.mkdir(exist_ok=True)
        config.write_text(json.dumps({"commands": [[sys.executable, "-B", "-c", script]],
                                      "manual": list(manual)}), encoding="utf-8")

    def open_task(self, spec_name=".universal-dev-kit/specs/task.md"):
        spec = self.root / spec_name
        self.start_existing_legacy(self.root, spec_name)
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text("# Specification\n\nDeliver the agreed change.\n", encoding="utf-8")
        return spec

    def start_existing_legacy(self, root, spec_name):
        workflow.start(root, "task", spec_name)
        path = workflow._state_path(root)
        state = json.loads(path.read_bytes())
        state.pop("components")
        state.pop("fast_track")
        workflow._write_state(path, state)

    def open_change(self, *, check="check-1", manual=(), review=False, **settings):
        relative = "openspec/changes/task"
        root = self.root / relative
        workflow.start(self.root, "task", relative, **settings)
        delta = root / "specs" / "app" / "spec.md"
        delta.parent.mkdir(parents=True)
        (root / "proposal.md").write_text(
            "## Why\nThe app needs a reliable start.\n\n## What Changes\nStart the app.\n"
            "\n## Impact\nStartup path.\n", encoding="utf-8"
        )
        (root / "design.md").write_text(
            "## Context\nThe app has a startup routine.\n\n## Goals / Non-Goals\nPass a startup smoke test.\n"
            "\n## Decisions\nUse the existing routine.\n\n## Risks / Trade-offs\nStartup options stay the same.\n",
            encoding="utf-8"
        )
        (root / "tasks.md").write_text("- [ ] 1.1 Update startup routine\n", encoding="utf-8")
        delta.write_text(
            "## ADDED Requirements\n\n### Requirement: Launch app\nThe app SHALL open.\n"
            "\n#### Scenario: Valid invocation\n- **WHEN** the app starts\n- **THEN** it opens\n",
            encoding="utf-8"
        )
        data = {"requirements": [{"id": "R1", "spec": "specs/app/spec.md", "heading": "### Requirement: Launch app",
                                  "tasks": ["1.1"], "checks": [check], "manual": list(manual), "review": review}],
                "decisions": []}
        (root / "trace.json").write_text(json.dumps(data), encoding="utf-8")
        return root

    def finish_plan(self, spec):
        tasks = spec / "tasks.md"
        tasks.write_text(tasks.read_text(encoding="utf-8").replace("[ ]", "[x]"), encoding="utf-8")
        return tasks

    def test_approval_requires_spec_and_unchanged_product(self):
        name = ".universal-dev-kit/specs/task.md"
        self.assertEqual(workflow.status(self.root)["phase"], "idle")
        self.assertEqual(workflow.start(self.root, "task", name)["phase"], "clarify")
        self.assertFalse((self.root / name).exists())
        self.assertFalse(workflow.status(self.root)["needs_verification"])
        with self.assertRaisesRegex(workflow.WorkflowError, "missing or empty"):
            workflow.approve(self.root, "task", source="terminal")
        spec = self.open_task()
        self.git("add", spec.relative_to(self.root).as_posix())
        self.app.write_text("unapproved edit", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "outside the specification"):
            workflow.approve(self.root, "task", source="terminal")
        self.git("restore", "--", "app.txt")
        approved = workflow.approve(self.root, "task", source="terminal")
        self.assertEqual(approved["phase"], "approved")
        self.assertFalse(approved["needs_verification"])
        self.assertEqual(workflow.root_from(spec.parent), self.root.resolve())

    def test_source_change_or_red_build_cannot_complete(self):
        self.open_task()
        workflow.approve(self.root, "task", source="terminal")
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
        spec = self.open_change()
        workflow.approve(self.root, "task", source="terminal")
        self.app.write_text("fixed", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "unchecked tasks"):
            workflow.verify(self.root)
        tasks = self.finish_plan(spec)
        self.assertEqual(workflow.status(self.root)["phase"], "approved")
        verified = workflow.verify(self.root)
        tasks.write_text("- [x] 1.1 Implement a different requirement\n", encoding="utf-8")
        self.assertEqual(workflow.status(self.root)["phase"], "clarify")
        with self.assertRaisesRegex(workflow.WorkflowError, "Approve the current"):
            workflow.verify(self.root)
        self.assertEqual(workflow.approve(self.root, "task", source="terminal")["phase"], "approved")
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")

    def test_config_and_untracked_content_bind_verification(self):
        self.open_task()
        workflow.approve(self.root, "task", source="terminal")
        new_source = self.root / "new.py"
        new_source.write_text("old", encoding="utf-8")
        verified = workflow.verify(self.root)
        new_source.write_text("new", encoding="utf-8")
        self.assertFalse(workflow.status(self.root)["verification"]["current"])
        workflow.verify(self.root)
        self.set_checks("print('different checks')")
        self.assertEqual(workflow.status(self.root)["phase"], "clarify")
        self.assertFalse(workflow.status(self.root)["verification"]["current"])
        with self.assertRaisesRegex(workflow.WorkflowError, "Approve the current"):
            workflow.verify(self.root)

    def test_completes_only_with_exact_manual_checks(self):
        self.set_checks("print('green')", ["Editor playtest", "HUD review"])
        self.open_task()
        workflow.approve(self.root, "task", source="terminal")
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
        workflow.approve(self.root, "task", source="terminal")
        (self.config_path()).write_text('{"commands":[]}', encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "at least one"):
            workflow.approve(self.root, "task", source="terminal")
        self.set_checks("from pathlib import Path; Path('app.txt').write_text('generated')")
        workflow.approve(self.root, "task", source="terminal")
        with self.assertRaisesRegex(workflow.WorkflowError, "changed during verification. Changed: app.txt"):
            workflow.verify(self.root)
        self.assertIsNone(workflow.status(self.root)["verification"])

    def test_concurrent_task_cannot_reset_the_active_baseline(self):
        spec = self.open_task()
        self.app.write_text("unapproved edit", encoding="utf-8")
        workflow.start(self.root, "task", spec.relative_to(self.root).as_posix())
        workflow.start(self.root, "other", "other.md")  # Another task opens beside it.
        with self.assertRaisesRegex(workflow.WorkflowError, "outside the specification"):
            workflow.approve(self.root, "task", source="terminal")
        with self.assertRaises(workflow.SeveralTasks):
            workflow.status(self.root)
        self.assertEqual(workflow.status(self.root, task="other")["phase"], "clarify")

    def test_cancellation_keeps_the_project_files(self):
        spec = self.open_task()
        with self.assertRaisesRegex(workflow.WorkflowError, "No active task"):
            workflow.cancel(self.root, "other")
        self.assertEqual(workflow.cancel(self.root, "task")["phase"], "idle")
        self.assertTrue(spec.exists())
        self.assertTrue(self.app.exists())

    def test_approval_compares_the_displayed_digest(self):
        spec = self.open_task()
        digest = workflow.pending_approval(self.root, "task")
        spec.write_text("Different requirements\n", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "during confirmation"):
            workflow.approve(self.root, "task", expected=digest, source="terminal")
        self.assertEqual(workflow.status(self.root)["phase"], "clarify")

    def test_timeout_cannot_produce_a_green_receipt(self):
        self.set_checks("import time; time.sleep(10)")
        checks = self.config_path()
        data = json.loads(checks.read_text(encoding="utf-8"))
        data["timeout_seconds"] = 1
        checks.write_text(json.dumps(data), encoding="utf-8")
        self.open_task()
        workflow.approve(self.root, "task", source="terminal")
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
        workflow.approve(self.root, "task", source="terminal")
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
        self.assertEqual(workflow.approve(self.root, "task", source="terminal")["phase"], "approved")
        self.assertFalse(workflow.status(self.root)["needs_verification"])

    def test_ignored_spec_progress_still_invalidates_verification(self):
        (self.root / ".gitignore").write_text("openspec/\n", encoding="utf-8")
        spec = self.open_change()
        workflow.approve(self.root, "task", source="terminal")
        tasks = self.finish_plan(spec)
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")
        tasks.write_text("- [ ] 1.1 Update startup routine\n", encoding="utf-8")
        state = workflow.status(self.root)
        self.assertEqual(state["phase"], "approved")
        self.assertFalse(state["verification"]["current"])

    def test_spec_validation_checks_missing_files_and_bom_placeholders(self):
        spec = self.open_change()
        (spec / "design.md").unlink()
        (spec / "proposal.md").write_text(
            "## Why\nRelease TODO\n\n## What Changes\nSetup\n\n## Impact\nStart\n", encoding="utf-8-sig"
        )
        trace = spec / "trace.json"
        raw = json.loads(trace.read_text(encoding="utf-8"))
        raw["requirements"][0]["tasks"] = ["1.2"]
        raw["decisions"] = [{"id": "D1", "status": "open", "resolution": ""}]
        trace.write_text(json.dumps(raw), encoding="utf-8")
        result = workflow.validate(self.root)
        self.assertFalse(result["valid"])
        issues = "\n".join(result["issues"])
        for phrase in ("TODO", "Missing specification file: design.md", "decision D1", "Unknown task IDs", "Tasks without"):
            self.assertIn(phrase, issues)
        with self.assertRaisesRegex(workflow.WorkflowError, "incomplete"):
            workflow.approve(self.root, "task", source="terminal")

    def test_traced_requirement_needs_implementation_and_successful_check_link_by_receipt(self):
        spec = self.open_change()
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        self.app.write_text("changed", encoding="utf-8")
        verified = workflow.verify(self.root)
        with self.assertRaisesRegex(workflow.WorkflowError, "implementation evidence for R1"):
            workflow.complete(self.root)
        with self.assertRaisesRegex(workflow.WorkflowError, "changed implementation path"):
            workflow.record_evidence(self.root, "R1", implementation=("missing.txt",))
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",))
        with self.assertRaisesRegex(workflow.WorkflowError, "successful checks for R1"):
            workflow.complete(self.root)
        workflow.record_evidence(self.root, "R1", checks=("check-1",))
        token = workflow.pending_completion(self.root)
        self.assertEqual(workflow.complete(self.root, expected=token)["phase"], "done")
        replacement = workflow.verify(self.root)
        self.assertNotEqual(verified["verification"]["id"], replacement["verification"]["id"])
        self.assertTrue(replacement["pending_evidence"])
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        with self.assertRaisesRegex(workflow.WorkflowError, "changed during confirmation"):
            workflow.complete(self.root, expected=token)

    def test_check_policy_changes_during_approval_and_first_setup_can_follow_start(self):
        config = self.config_path()
        config.unlink()
        spec = self.open_change()
        self.set_checks("print('first approved policy')")
        token = workflow.pending_approval(self.root, "task")
        self.set_checks("print('another policy')")
        with self.assertRaisesRegex(workflow.WorkflowError, "during confirmation"):
            workflow.approve(self.root, "task", expected=token, source="terminal")
        self.assertEqual(workflow.approve(self.root, "task", source="terminal")["phase"], "approved")
        self.assertTrue(spec.exists())

    def test_web_profile_requires_named_verification_checks(self):
        spec = self.open_change(check="test", profile="web")
        with self.assertRaisesRegex(workflow.WorkflowError, "required verification commands: build, smoke, test"):
            workflow.approve(self.root, "task", source="terminal")
        config = self.config_path()
        config.write_text(json.dumps({"commands": [
            {"id": name, "argv": [sys.executable, "-c", "print('passed')"]}
            for name in ("build", "test", "smoke")
        ]}), encoding="utf-8")
        self.assertTrue(workflow.validate(self.root)["valid"])
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        result = workflow.verify(self.root)
        self.assertEqual(set(result["verification"]["checks"]), {"build", "test", "smoke"})

    def test_profile_components_require_checks_for_affected_work(self):
        spec = self.open_change(profile="unity", components=("gameplay",), check="edit-mode")
        config = self.config_path()
        config.write_text(json.dumps({"commands": [
            {"id": "compile", "argv": [sys.executable, "-c", "print('compile')"]},
            {"id": "edit-mode", "argv": [sys.executable, "-c", "print('edit')"]},
        ]}), encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "play-mode"):
            workflow.approve(self.root, "task", source="terminal")
        config.write_text(json.dumps({"commands": [
            {"id": "compile", "argv": [sys.executable, "-c", "print('compile')"]},
            {"id": "edit-mode", "argv": [sys.executable, "-c", "print('edit')"]},
            {"id": "play-mode", "argv": [sys.executable, "-c", "print('play')"]},
        ]}), encoding="utf-8")
        self.assertTrue(workflow.validate(self.root)["valid"])

        workflow.cancel(self.root, "task")
        shutil.rmtree(self.root / "openspec" / "changes" / "task")
        spec = self.open_change(profile="unity", components=("production-build",), check="edit-mode")
        config.write_text(json.dumps({"commands": [
            {"id": "compile", "argv": [sys.executable, "-c", "print('compile')"]},
            {"id": "edit-mode", "argv": [sys.executable, "-c", "print('edit')"]},
        ]}), encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "build"):
            workflow.approve(self.root, "task", source="terminal")

    def test_ai_tool_component_requires_integration_check(self):
        spec = self.open_change(profile="ai", components=("tool",))
        config = self.config_path()
        config.write_text(json.dumps({"commands": [
            {"id": "eval", "argv": [sys.executable, "-c", "print('eval')"]},
        ]}), encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "integration"):
            workflow.approve(self.root, "task", source="terminal")

    def test_new_standard_file_spec_requires_traceability_with_default_arguments(self):
        spec = self.root / "legacy.md"
        workflow.start(self.root, "standard", "legacy.md")
        spec.write_text("# Specification\n\nThe app SHALL open.\n", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "OpenSpec directory"):
            workflow.approve(self.root, "standard", source="terminal")

    def test_fast_track_is_low_or_normal_risk_but_still_requires_verification(self):
        relative = "fast-track/task"
        with self.assertRaisesRegex(workflow.WorkflowError, "low and normal risk"):
            workflow.start(self.root, "task", relative, risk="high", fast_track=True)
        workflow.start(self.root, "normal", "fast-track/normal", risk="normal", fast_track=True)
        self.assertFalse(workflow._self_approvable(workflow.status(self.root, task="normal")))
        workflow.cancel(self.root, "normal")
        workflow.start(self.root, "task", relative, risk="low", fast_track=True)
        self.assertTrue(workflow.status(self.root)["fast_track"])
        spec.scaffold_fast_track(self.root, "task", relative)
        (self.config_path()).write_text(json.dumps({
            "commands": [{"id": "check-1", "argv": [sys.executable, "-c", "print('fast')"]}],
        }), encoding="utf-8")
        self.assertFalse(workflow.validate(self.root)["valid"])
        draft = self.root / relative / "change.md"
        draft.write_text("## Scope\nUpdate the app text.\n\n### Requirement: Small change\n"
                         "The app SHALL display updated text.\n\n#### Scenario: Open app\n"
                         "- **WHEN** the app starts\n- **THEN** it displays updated text\n"
                         "\n## Plan\n- [ ] 1.1 Update app text\n", encoding="utf-8")
        workflow.approve(self.root, "task", source="terminal")
        self.app.write_text("fixed", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "unchecked tasks"):
            workflow.verify(self.root)
        draft.write_text(draft.read_text(encoding="utf-8").replace("[ ]", "[x]"), encoding="utf-8")
        workflow.verify(self.root)
        with self.assertRaisesRegex(workflow.WorkflowError, "implementation evidence"):
            workflow.complete(self.root)
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        self.assertEqual(workflow.complete(self.root)["phase"], "done")

    def test_high_risk_requires_bound_reviews_and_human_acceptance(self):
        spec = self.open_change(risk="high", review=True)
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        self.app.write_text("changed", encoding="utf-8")
        verified = workflow.verify(self.root)
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        evidence_dir = workflow._base(self.root) / "evidence"
        evidence_dir.mkdir()
        report = evidence_dir / "review.json"
        report.write_text(json.dumps({
            "verdict": "PASS", "findings": [{"id": "F1", "summary": "Changed after token",
                                              "severity": "info", "status": "resolved"}],
            "reviewer_identity": "reviewer-session-1",
            "reviewer_provenance": {"source": "session", "status": "declared"},
            "source_revision": verified["verification"]["snapshot"],
            "spec_digest": verified["verification"]["spec"],
        }), encoding="utf-8")
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-1", "review_source": "session"}
        workflow.record_evidence(self.root, "@task", **review)
        workflow.record_evidence(self.root, "R1", **review)
        with self.assertRaisesRegex(workflow.WorkflowError, "verified reviewer provenance"):
            workflow.pending_completion(self.root, ("high-risk acceptance",))
        report.write_text(json.dumps({
            "verdict": "PASS", "findings": [],
            "reviewer_identity": "Project owner",
            "reviewer_provenance": {"source": "human", "status": "declared"},
            "source_revision": verified["verification"]["snapshot"],
            "spec_digest": verified["verification"]["spec"],
        }), encoding="utf-8")
        review.update(reviewer="Project owner", review_source="human")
        token = workflow.pending_evidence(self.root, "R1", **review)
        report.write_text(json.dumps({
            "verdict": "PASS", "findings": [{"id": "F1", "summary": "Changed after token",
                                              "severity": "info", "status": "resolved"}],
            "reviewer_identity": "Project owner",
            "reviewer_provenance": {"source": "human", "status": "declared"},
            "source_revision": verified["verification"]["snapshot"],
            "spec_digest": verified["verification"]["spec"],
        }), encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "changed during confirmation"):
            workflow.record_evidence(self.root, "R1", expected=token, **review)
        report.write_text(json.dumps({
            "verdict": "PASS", "findings": [],
            "reviewer_identity": "Project owner",
            "reviewer_provenance": {"source": "human", "status": "declared"},
            "source_revision": verified["verification"]["snapshot"],
            "spec_digest": verified["verification"]["spec"],
        }), encoding="utf-8")
        for requirement in ("@task", "R1"):
            pending = workflow.pending_evidence(self.root, requirement, **review)
            workflow.record_evidence(self.root, requirement, expected=pending, human_confirmed=True, **review)
        with self.assertRaisesRegex(workflow.WorkflowError, "Manual checks still awaiting"):
            workflow.complete(self.root)
        self.assertEqual(workflow.complete(self.root, ("high-risk acceptance",))["phase"], "done")
        report.write_text("Edited after completion.", encoding="utf-8")
        self.assertEqual(workflow.status(self.root)["phase"], "verified")

    def test_bugfix_requires_actual_red_baseline_then_green_reproduction(self):
        spec = self.open_change(kind="bugfix", check="repro")
        config = self.config_path()
        original = [sys.executable, "-c", "from pathlib import Path; assert Path('app.txt').read_text() == 'fixed'"]
        for argv, phrase in (
            (["__missing_test_executable_bad__"], "Could not start"),
            ([sys.executable, "-c", "raise SystemExit(2)"], "expected 1"),
            ([sys.executable, "-c", "pass"], "expected 1"),
        ):
            config.write_text(json.dumps({"commands": [{"id": "repro", "argv": argv}]}), encoding="utf-8")
            with self.assertRaisesRegex(workflow.WorkflowError, phrase):
                workflow.capture_baseline(self.root)
            self.assertIsNone(workflow.status(self.root)["baseline_check"])
        config.write_text(json.dumps({"commands": [{"id": "repro", "argv": original}]}), encoding="utf-8")
        result = workflow.capture_baseline(self.root)  # Optional, still recorded when the check exists.
        self.assertEqual(result["baseline_check"]["exit_code"], 1)
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        self.app.write_text("fixed", encoding="utf-8")
        self.assertEqual(workflow.verify(self.root)["verification"]["checks"]["repro"]["exit_code"], 0)

    def test_bugfix_without_a_repro_check_needs_no_baseline(self):
        spec = self.open_change(kind="bugfix")
        self.assertTrue(workflow.validate(self.root)["valid"])
        with self.assertRaisesRegex(workflow.WorkflowError, "optional"):
            workflow.capture_baseline(self.root)
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")

    def test_refactor_uses_green_baseline_and_read_only_review_rejects_source_edits(self):
        root = self.open_change(kind="refactor", check="regression")
        config = self.config_path()
        argv = [sys.executable, "-c", "pass"]
        config.write_text(json.dumps({"commands": [{"id": "regression", "argv": argv}]}), encoding="utf-8")
        self.assertEqual(workflow.capture_baseline(self.root)["baseline_check"]["exit_code"], 0)
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(root)
        self.assertEqual(workflow.verify(self.root)["phase"], "verified")
        workflow.cancel(self.root, "task")
        config.write_text(json.dumps({"commands": [{"id": "regression", "argv": argv}]}), encoding="utf-8")
        workflow.start(self.root, "task", root.relative_to(self.root).as_posix(), kind="review")
        workflow.approve(self.root, "task", source="terminal")
        self.app.write_text("product edit", encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "read-only review"):
            workflow.verify(self.root)

    def test_start_resume_preserves_settings_and_rejects_explicit_mismatch(self):
        spec = self.open_change(kind="bugfix", risk="high")
        relative = spec.relative_to(self.root).as_posix()
        current = workflow.start(self.root, "task", relative)
        self.assertEqual((current["kind"], current["risk"]), ("bugfix", "high"))
        with self.assertRaisesRegex(workflow.WorkflowError, "uses kind bugfix"):
            workflow.start(self.root, "task", relative, kind="feature")

    def test_dirty_starting_files_cannot_substitute_for_implementation_evidence(self):
        self.app.write_text("work from before the task", encoding="utf-8")
        self.git("add", "app.txt")
        (self.root / "preexisting.txt").write_text("an already untracked file", encoding="utf-8")
        spec = self.open_change()
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        (self.root / "feature.txt").write_text("the task's own change", encoding="utf-8")
        workflow.verify(self.root)
        for name in ("app.txt", "preexisting.txt"):
            with self.assertRaisesRegex(workflow.WorkflowError, "changed implementation path"):
                workflow.record_evidence(self.root, "R1", implementation=(name,))
        self.app.write_text("original", encoding="utf-8")
        workflow.verify(self.root)
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        self.assertEqual(workflow.complete(self.root)["phase"], "done")

    def test_maps_manual_acceptance_in_current_done_receipt(self):
        self.set_checks("print('green')", ("Editor playtest",))
        spec = self.open_change(manual=("Editor playtest",))
        workflow.approve(self.root, "task", source="terminal")
        self.finish_plan(spec)
        self.app.write_text("changed", encoding="utf-8")
        workflow.verify(self.root)
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        self.assertEqual(workflow.complete(self.root, ("Editor playtest",))["accepted_manual_by_requirement"],
                         {"R1": ["Editor playtest"]})

    def test_skip_specs_uses_design_acceptance_and_rejects_behavior_delta_conflict(self):
        spec = self.open_change(kind="research")
        (spec / ".openspec.yaml").write_text(
            "schema: spec-driven\nskip_specs: true # No behavior changes\n", encoding="utf-8"
        )
        delta = spec / "specs" / "app" / "spec.md"
        design = spec / "design.md"
        with design.open("a", encoding="utf-8") as output:
            output.write("\n## Acceptance\n" + delta.read_text(encoding="utf-8"))
        trace = spec / "trace.json"
        data = json.loads(trace.read_text(encoding="utf-8"))
        data["requirements"][0]["spec"] = "design.md"
        trace.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(workflow.WorkflowError, "Remove specification deltas"):
            workflow.approve(self.root, "task", source="terminal")
        delta.unlink()
        token, task, path = workflow.pending_approval(self.root, "task", with_context=True)
        self.assertEqual((task, path), ("task", spec.relative_to(self.root).as_posix()))
        self.assertEqual(workflow.approve(self.root, "task", expected=token, source="terminal")["phase"], "approved")

    def test_relative_root_retains_repository_path_resolution(self):
        import os

        previous = Path.cwd()
        try:
            os.chdir(self.root)
            root = Path(".")
            self.start_existing_legacy(root, "spec.md")
            Path("spec.md").write_text("The app should open.", encoding="utf-8")
            workflow.approve(root, "task", source="terminal")
            self.assertEqual(workflow.verify(root)["phase"], "verified")
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
