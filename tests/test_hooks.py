import udk_test_env  # noqa: F401  (isolates the consent key)
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from udk import hooks


class HookTests(unittest.TestCase):
    """Pre-tool decisions for edit tools, with the task state injected."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="UDK hooks ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.state = {"phase": "approved", "task": "fixture", "needs_verification": True, "spec": "doc.yaml"}

    def assert_decision(self, host, payload, expected, **state):
        with patch.object(hooks, "_state", return_value={**self.state, **state}):
            response = hooks._pre_tool_use(host, self.root, {"cwd": str(self.root), **payload})
        decision = response.get("decision") or response.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
        # Antigravity answers "ask" for calls UDK does not block, deferring to the user's own permissions.
        self.assertEqual("allow" if decision == "ask" else decision, expected)

    def test_codex_patch_reports_all_paths_including_moves_and_crlf(self):
        for newline in ("\n", "\r\n"):
            patch_text = newline.join(("*** Begin Patch", "*** Update File: ordinary.txt",
                                       "*** Move to: .claude/settings.json", "*** End Patch"))
            self.assert_decision("codex", {"tool_input": {"command": patch_text}}, "deny")
        self.assert_decision("codex", {"tool_input": {"patch": "*** Add File: ordinary.txt\n"}}, "allow")
        self.assert_decision("codex", {"tool_input": {"file_path": ".claude/settings.json"}}, "deny")

    def test_varied_structured_inputs_fail_closed_when_destination_is_malformed(self):
        for host, payload in (
            ("codex", {"tool_input": {"command": []}}),
            ("codex", {"tool_input": {"file_path": 7}}),
            ("claude", {"tool_input": True}),
            ("claude", {"tool_input": {"file_path": "ordinary.txt", "notebook_path": {"bad": "shape"}}}),
            ("antigravity", {"toolCall": {"args": ["ordinary.txt"]}}),
            ("antigravity", {"toolCall": {"args": {"TargetFile": "ordinary.txt", "Path": "\0"}}}),
        ):
            with self.subTest(host=host, payload=payload):
                self.assert_decision(host, payload, "deny", phase="verified")
        self.assert_decision("antigravity", {"toolCall": {"args": {
            "Path": ".claude/settings.json", "TargetFile": "ordinary.txt",
        }}}, "deny")

    def test_clarify_supports_prospective_custom_spec_and_open_spec_trace(self):
        def change(name):
            return {"tool_input": {"file_path": name}}

        self.assert_decision("claude", change("doc.yaml"), "allow", phase="clarify")
        self.assert_decision("claude", change("other.yaml"), "deny", phase="clarify")
        (self.root / "change").mkdir()
        for name in ("change/design.md", "change/trace.json"):
            self.assert_decision("claude", change(name), "allow", phase="clarify", spec="change")
        for name in ("change/other.json", "change/nested/trace.json"):
            self.assert_decision("claude", change(name), "deny", phase="clarify", spec="change")

    def test_read_only_tasks_deny_product_edits_and_protect_git_state(self):
        def change(name):
            return {"tool_input": {"file_path": name}}

        for kind in ("research", "review"):
            self.assert_decision("claude", change("product.txt"), "deny", kind=kind)
            self.assert_decision("claude", change(".git/universal-dev-kit/state.json"), "deny", kind=kind)
            self.assert_decision("claude", change(".git/universal-dev-kit/evidence/report.md"), "allow", kind=kind)

    def test_modern_antigravity_stop_nudges_each_turn_once(self):
        payload = {"cwd": str(self.root), "fullyIdle": True, "terminationReason": "NO_TOOL_CALL",
                   "continuationActive": False}
        with patch.object(hooks, "status", return_value=self.state), \
                patch.object(hooks, "_own_task", return_value={"task": "fixture"}):
            for _ in range(2):
                self.assertEqual(hooks._stop("antigravity", self.root, payload)["decision"], "continue")
                active = {**payload, "continuationActive": True}
                self.assertEqual(hooks._stop("antigravity", self.root, active)["decision"], "allow")
            for changed in ({"fullyIdle": False}, {"terminationReason": "abort"}):
                self.assertEqual(hooks._stop("antigravity", self.root, {**payload, **changed})["decision"], "allow")

    def test_antigravity_stop_without_continuation_flag_reminds_once(self):
        payload = {"cwd": str(self.root), "fullyIdle": True, "terminationReason": "model_stop",
                   "conversationId": "fixture"}
        with patch.object(hooks, "status", return_value=self.state), \
                patch.object(hooks, "_own_task", return_value={"task": "fixture"}):
            for decision in ("continue", "allow"):
                self.assertEqual(hooks._stop("antigravity", self.root, payload)["decision"], decision)

    def test_native_prompt_outputs_only_advisory_context(self):
        payload = {"cwd": str(self.root), "prompt": "unique prompt", "invocationNum": 0}
        for host in ("codex", "claude"):
            reply = hooks.handle(host, "prompt", self.root, payload)["hookSpecificOutput"]
            self.assertEqual(reply["hookEventName"], "UserPromptSubmit")
            self.assertIn("devkit.py status", reply["additionalContext"])
            self.assertNotIn(payload["prompt"], reply["additionalContext"])
        reply = hooks.handle("antigravity", "prompt", self.root, payload)
        self.assertIn("devkit.py status", reply["injectSteps"][0]["ephemeralMessage"])
        self.assertEqual(hooks.handle("antigravity", "prompt", self.root, {**payload, "invocationNum": 1}), {})
        self.assertEqual([item.name for item in self.root.iterdir()], [".git"])

    def test_turned_off_repository_is_announced_and_enabled_one_is_not(self):
        payload = {"cwd": str(self.root), "prompt": "hello"}
        enabled = hooks.handle("claude", "prompt", hooks.repository(self.root), payload)
        self.assertIn("Universal Dev Kit is active. Follow the universal-dev-kit skill.",
                      enabled["hookSpecificOutput"]["additionalContext"])
        (self.root / ".udk-off").write_text("", encoding="utf-8")
        self.assertIsNone(hooks.repository(self.root))
        for event in ("prompt", "session-start"):
            with self.subTest(event=event):
                text = hooks.handle("claude", event, None, payload)["hookSpecificOutput"]["additionalContext"]
                self.assertIn("turned off in this repository", text)
                self.assertNotIn("Follow the universal-dev-kit skill", text)


if __name__ == "__main__":
    unittest.main()
