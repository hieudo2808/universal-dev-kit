import udk_test_env  # noqa: F401  (isolates the consent key)
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from udk import workflow


class ReviewRecordTests(unittest.TestCase):
    def setUp(self):
        scope = tempfile.TemporaryDirectory(prefix="udk-review-record-")
        self.addCleanup(scope.cleanup)
        self.root = Path(scope.name, "project").resolve()
        self.root.mkdir()
        self.git("init", "-q")
        (self.root / "app.txt").write_text("original", encoding="utf-8")
        config = self.root / workflow.CHECKS
        config.parent.mkdir()
        config.write_text(json.dumps({
            "commands": [[sys.executable, "-B", "-c", "assert open('app.txt').read() == 'changed'"]],
            "review": True,
        }), encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "user.name=Review Tests", "-c", "user.email=review@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def open_change(self, *, risk="normal"):
        relative = "openspec/changes/review"
        change = self.root / relative
        workflow.start(self.root, "review-record", relative, risk=risk)
        (change / "specs/app").mkdir(parents=True)
        (change / "proposal.md").write_text(
            "## Why\nReview the change.\n\n## What Changes\nRecord review results.\n"
            "\n## Impact\nEvidence only.\n", encoding="utf-8")
        (change / "design.md").write_text(
            "## Context\nThe app changes.\n\n## Goals / Non-Goals\nKeep evidence exact.\n"
            "\n## Decisions\nUse JSON.\n\n## Risks / Trade-offs\nReject stale evidence.\n",
            encoding="utf-8")
        (change / "tasks.md").write_text("- [x] 1.1 Change the app\n", encoding="utf-8")
        (change / "specs/app/spec.md").write_text(
            "## ADDED Requirements\n\n### Requirement: Reviewed change\n"
            "The change SHALL be reviewed.\n\n#### Scenario: Review is current\n"
            "- **WHEN** the source is verified\n- **THEN** the review matches it\n",
            encoding="utf-8")
        (change / "trace.json").write_text(json.dumps({
            "requirements": [{
                "id": "R1", "spec": "specs/app/spec.md",
                "heading": "### Requirement: Reviewed change", "tasks": ["1.1"],
                "checks": ["check-1"], "review": True,
            }],
            "decisions": [],
        }), encoding="utf-8")
        return change

    def verify(self, *, risk="normal"):
        change = self.open_change(risk=risk)
        workflow.approve(self.root, "review-record", source="terminal")
        (self.root / "app.txt").write_text("changed", encoding="utf-8")
        workflow.verify(self.root)
        workflow.record_evidence(self.root, "R1", implementation=("app.txt",), checks=("check-1",))
        evidence = workflow._state_path(self.root).parent / "evidence"
        evidence.mkdir()
        return change, evidence

    def write_review(self, evidence, *, verdict="PASS", status="declared",
                     source_revision=None, spec_digest=None, findings=None):
        current = workflow.status(self.root)
        revision = source_revision if source_revision is not None else current["verification"]["snapshot"]
        digest = spec_digest if spec_digest is not None else current["verification"]["spec"]
        record = {
            "verdict": verdict,
            "findings": findings or [],
            "reviewer_identity": "reviewer-session-42",
            "reviewer_provenance": {"source": "session", "status": status},
            "source_revision": revision,
            "spec_digest": digest,
        }
        path = evidence / "review.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def test_structured_pass_record_allows_completion(self):
        _, evidence = self.verify()
        self.write_review(evidence)
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42",
                  "review_source": "session"}
        workflow.record_evidence(self.root, "@task", **review)
        workflow.record_evidence(self.root, "R1", **review)
        self.assertEqual(workflow.complete(self.root)["phase"], "done")

    def test_fail_verdict_and_open_blocking_finding_block_completion(self):
        _, evidence = self.verify()
        self.write_review(evidence, verdict="FAIL", findings=[{
            "id": "F1", "summary": "Unsafe mutation", "severity": "blocking", "status": "open",
        }])
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42",
                  "review_source": "session"}
        workflow.record_evidence(self.root, "@task", **review)
        workflow.record_evidence(self.root, "R1", **review)
        with self.assertRaisesRegex(workflow.WorkflowError, "verdict FAIL"):
            workflow.complete(self.root)

    def test_unstructured_review_and_stale_digest_are_rejected(self):
        _, evidence = self.verify()
        (evidence / "review.json").write_text("Reviewed.", encoding="utf-8")
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42",
                  "review_source": "session"}
        with self.assertRaisesRegex(workflow.WorkflowError, "JSON record"):
            workflow.record_evidence(self.root, "@task", **review)
        self.write_review(evidence, spec_digest="stale")
        with self.assertRaisesRegex(workflow.WorkflowError, "spec_digest"):
            workflow.record_evidence(self.root, "@task", **review)

    def test_high_risk_requires_verified_provenance(self):
        _, evidence = self.verify(risk="high")
        self.write_review(evidence, status="declared")
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42",
                  "review_source": "session"}
        workflow.record_evidence(self.root, "@task", **review)
        workflow.record_evidence(self.root, "R1", **review)
        with self.assertRaisesRegex(workflow.WorkflowError, "verified reviewer provenance"):
            workflow.complete(self.root, ("high-risk acceptance",))

    def test_self_declared_verified_status_does_not_count_as_provenance(self):
        _, evidence = self.verify(risk="high")
        self.write_review(evidence, status="verified")
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42",
                  "review_source": "session"}
        with self.assertRaisesRegex(workflow.WorkflowError, "provenance"):
            workflow.record_evidence(self.root, "@task", **review)

    def test_old_review_cannot_be_reused_after_source_changes_under_same_head(self):
        _, evidence = self.verify()
        receipt = workflow.status(self.root)["verification"]
        self.write_review(evidence, source_revision=receipt["snapshot"])
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42", "review_source": "session"}
        workflow.record_evidence(self.root, "@task", **review)
        (self.root / "another.txt").write_text("new implementation", encoding="utf-8")
        workflow.verify(self.root)
        with self.assertRaisesRegex(workflow.WorkflowError, "source_revision"):
            workflow.record_evidence(self.root, "@task", **review)

    def test_pass_cannot_waive_unresolved_blocking_findings(self):
        _, evidence = self.verify()
        review = {"review": "@evidence/review.json", "reviewer": "reviewer-session-42", "review_source": "session"}
        for status in ("open", "accepted"):
            self.write_review(evidence, findings=[{
                "id": "F1", "summary": "The result is incomplete", "severity": "blocking", "status": status,
            }])
            with self.assertRaisesRegex(workflow.WorkflowError, "unresolved blocking"):
                workflow.record_evidence(self.root, "@task", **review)


if __name__ == "__main__":
    unittest.main()
