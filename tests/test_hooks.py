import udk_test_env  # noqa: F401
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from udk import gc, hooks


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


class HookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="UDK hooks v2 ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.name", "test")
        _git(self.root, "config", "user.email", "test@example.invalid")
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "init")

    def assert_decision(self, host, payload, expected):
        response = hooks._pre_tool_use(host, self.root, {"cwd": str(self.root), **payload})
        decision = response.get("decision") or response.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
        self.assertEqual("allow" if decision == "ask" else decision, expected)

    def test_ordinary_edits_allowed_and_protected_files_denied(self):
        for newline in ("\n", "\r\n"):
            patch_text = newline.join(("*** Begin Patch", "*** Update File: app.py",
                                       "*** Move to: .claude/settings.json", "*** End Patch"))
            self.assert_decision("codex", {"tool_input": {"command": patch_text}}, "deny")
        self.assert_decision("codex", {"tool_input": {"patch": "*** Update File: app.py\n"}}, "allow")
        self.assert_decision("codex", {"tool_input": {"file_path": ".claude/settings.json"}}, "deny")
        self.assert_decision("claude", {"tool_input": {"file_path": "app.py"}}, "allow")
        self.assert_decision("claude", {"tool_input": {"file_path": ".udk-off"}}, "deny")
        self.assert_decision("claude", {"tool_input": {"file_path": ".git/config"}}, "deny")
        self.assert_decision("antigravity", {"toolCall": {"args": {"TargetFile": "app.py"}}}, "allow")
        self.assert_decision("antigravity", {"toolCall": {"args": {"TargetFile": ".agents/hooks.json"}}}, "deny")

    def test_malformed_edit_payloads_fail_closed(self):
        for host, payload in (
            ("codex", {"tool_input": {"command": []}}),
            ("codex", {"tool_input": {"file_path": 7}}),
            ("claude", {"tool_input": True}),
            ("claude", {"tool_input": {"file_path": "app.py", "notebook_path": {"bad": "shape"}}}),
            ("antigravity", {"toolCall": {"args": ["app.py"]}}),
            ("antigravity", {"toolCall": {"args": {"TargetFile": "app.py", "Path": "\0"}}}),
        ):
            with self.subTest(host=host, payload=payload):
                self.assert_decision(host, payload, "deny")

    def test_destructive_shell_commands_blocked_while_normal_commands_allowed(self):
        for bad in (
            "git push --force origin main",
            "git push -f origin main",
            "git reset --hard HEAD~1",
            "git clean -fdx",
            "rm -rf /",
        ):
            with self.subTest(cmd=bad):
                self.assert_decision("claude", {"tool_name": "Bash", "tool_input": {"command": bad}}, "deny")
                self.assert_decision("antigravity", {"toolCall": {"name": "run_command", "args": {"CommandLine": bad}}}, "deny")
        for ok in (
            "git push --force-with-lease origin feat",
            "git status",
            "python -m unittest discover -s tests",
            "rm -rf dist",
        ):
            with self.subTest(cmd=ok):
                self.assert_decision("claude", {"tool_name": "Bash", "tool_input": {"command": ok}}, "allow")

    def test_read_only_question_turn_never_blocks_stop_even_on_dirty_repo(self):
        # Configure a check that would always fail if Stop ran it.
        (self.root / ".udk.json").write_text(json.dumps({
            "on_stop": [{"id": "fail", "cmd": [sys.executable, "-c", "import sys; sys.exit(1)"], "timeout": 10}],
        }), encoding="utf-8")
        # Dirty the repo BEFORE the user's question turn.
        (self.root / "app.py").write_text("x = 2\n", encoding="utf-8")

        for host in ("claude", "codex", "antigravity"):
            with self.subTest(host=host):
                base = ({"workspacePaths": [str(self.root)], "conversationId": f"q-{host}", "invocationNum": 0,
                         "lastUserInput": "Bạn đã làm gì?"} if host == "antigravity"
                        else {"cwd": str(self.root), "session_id": f"q-{host}", "prompt": "Bạn đã làm gì?"})
                hooks.handle(host, "prompt", self.root, base)
                stop_payload = ({**base, "fullyIdle": True, "terminationReason": "model_stop"}
                                if host == "antigravity" else {**base, "stop_hook_active": False})
                reply = hooks.handle(host, "stop", self.root, stop_payload)
                self.assertNotIn(reply.get("decision"), ("block", "continue"))

    def test_stop_runs_on_stop_checks_on_edit_and_respects_retry_cap(self):
        (self.root / ".udk.json").write_text(json.dumps({
            "max_retries": 2,
            "on_stop": [{
                "id": "check-val",
                "cmd": [sys.executable, "-c",
                        "from pathlib import Path; import sys; "
                        "good = 'FIXED' in Path('app.py').read_text(); "
                        "print('FAIL: missing FIXED') if not good else print('PASS'); "
                        "sys.exit(0 if good else 1)"],
                "timeout": 15,
            }],
        }), encoding="utf-8")
        base = {"cwd": str(self.root), "session_id": "edit-session", "prompt": "fix app"}
        hooks.handle("claude", "prompt", self.root, base)
        (self.root / "app.py").write_text("broken = True\n", encoding="utf-8")

        r1 = hooks.handle("claude", "stop", self.root, {**base, "stop_hook_active": False})
        self.assertEqual(r1.get("decision"), "block")
        self.assertIn("FAIL: missing FIXED", r1.get("reason", ""))
        self.assertIn("1/2", r1.get("reason", ""))

        r2 = hooks.handle("claude", "stop", self.root, {**base, "stop_hook_active": True})
        self.assertEqual(r2.get("decision"), "block")
        self.assertIn("2/2", r2.get("reason", ""))

        # Third Stop hits max_retries -> allows so agent never loops forever.
        r3 = hooks.handle("claude", "stop", self.root, {**base, "stop_hook_active": True})
        self.assertEqual(r3, {})

        # New turn where agent fixes the file -> passes immediately!
        hooks.handle("claude", "prompt", self.root, base)
        (self.root / "app.py").write_text("FIXED = True\n", encoding="utf-8")
        r4 = hooks.handle("claude", "stop", self.root, {**base, "stop_hook_active": False})
        self.assertEqual(r4, {})

    def test_probe_paths_excluded_from_git_and_cleaned_on_stop(self):
        (self.root / ".udk.json").write_text(json.dumps({
            "probe_paths": [".udk-probe/**"],
            "on_stop": [{"id": "fail-if-run", "cmd": [sys.executable, "-c", "import sys; sys.exit(1)"], "timeout": 10}],
        }), encoding="utf-8")
        base = {"cwd": str(self.root), "session_id": "probe-session", "prompt": "investigate"}
        hooks.handle("claude", "prompt", self.root, base)

        probe_file = self.root / ".udk-probe" / "check_scene.py"
        reply = hooks.handle("claude", "pre-tool-use", self.root, {
            **base, "tool_name": "Write", "tool_input": {"file_path": str(probe_file)},
        })
        self.assertEqual(reply, {})
        probe_file.parent.mkdir(parents=True, exist_ok=True)
        probe_file.write_text("print('probing')\n", encoding="utf-8")

        exclude = (self.root / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn("/.udk-probe/", exclude)

        # On Stop, probe file is deleted automatically and does NOT trigger on_stop checks!
        stop_reply = hooks.handle("claude", "stop", self.root, {**base, "stop_hook_active": False})
        self.assertEqual(stop_reply, {})
        self.assertFalse(probe_file.exists())
        self.assertFalse(probe_file.parent.exists())

    def test_blast_radius_guard_warns_once_when_exceeded(self):
        (self.root / ".udk.json").write_text(json.dumps({
            "guard": {"max_files": 2, "max_lines": 50},
        }), encoding="utf-8")
        base = {"cwd": str(self.root), "session_id": "blast-session", "prompt": "small tweak"}
        hooks.handle("claude", "prompt", self.root, base)
        for idx in range(3):
            (self.root / f"extra_{idx}.py").write_text("a = 1\n", encoding="utf-8")

        step1 = hooks.handle("claude", "step", self.root, {**base, "tool_calls": []})
        msg = step1.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("blast-radius guard", msg)

        # Does not spam on subsequent steps in the same turn.
        step2 = hooks.handle("claude", "step", self.root, {**base, "tool_calls": []})
        self.assertEqual(step2, {})

    def test_antigravity_stop_ignores_non_idle_and_abort(self):
        (self.root / ".udk.json").write_text(json.dumps({
            "on_stop": [{"id": "fail", "cmd": [sys.executable, "-c", "import sys; sys.exit(1)"], "timeout": 10}],
        }), encoding="utf-8")
        base = {"workspacePaths": [str(self.root)], "conversationId": "ag-stop", "invocationNum": 0, "lastUserInput": "edit"}
        hooks.handle("antigravity", "prompt", self.root, base)
        (self.root / "app.py").write_text("x = 99\n", encoding="utf-8")

        self.assertEqual(hooks.handle("antigravity", "stop", self.root,
                                      {**base, "fullyIdle": False, "terminationReason": "model_stop"})["decision"], "allow")
        self.assertEqual(hooks.handle("antigravity", "stop", self.root,
                                      {**base, "fullyIdle": True, "terminationReason": "abort"})["decision"], "allow")
        self.assertEqual(hooks.handle("antigravity", "stop", self.root,
                                      {**base, "fullyIdle": True, "terminationReason": "model_stop"})["decision"], "continue")

    def test_turned_off_repository_is_announced_and_skipped(self):
        payload = {"cwd": str(self.root), "prompt": "hello", "session_id": "off-test"}
        enabled = hooks.handle("claude", "prompt", hooks.repository(self.root), payload)
        ctx1 = enabled["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Universal Dev Kit is active. Follow the universal-dev-kit skill.", ctx1)
        self.assertIn("No .udk.json yet", ctx1)
        # Second turn in the same session does not repeat the "No .udk.json yet" hint.
        ctx2 = hooks.handle("claude", "prompt", hooks.repository(self.root), payload)["hookSpecificOutput"]["additionalContext"]
        self.assertNotIn("No .udk.json yet", ctx2)
        (self.root / ".udk-off").write_text("", encoding="utf-8")
        self.assertIsNone(hooks.repository(self.root))
        for event in ("prompt", "session-start"):
            text = hooks.handle("claude", event, None, payload)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("turned off in this repository", text)
            self.assertNotIn("Follow the universal-dev-kit skill", text)

    def test_diagnostics_recorded_trimmed_and_warned_once(self):
        with tempfile.TemporaryDirectory(prefix="udk-diag-") as temp:
            with patch.dict(os.environ, {"UDK_HOME": temp, "UDK_DIAGNOSTICS": "on"}):
                reply = hooks.handle("claude", "prompt", self.root, {"cwd": str(self.root)})
                text = reply["hookSpecificOutput"]["additionalContext"]
                self.assertIn("Universal Dev Kit warning", text)
                # Second call without new issues does not repeat warning.
                reply2 = hooks.handle("claude", "prompt", self.root,
                                      {"cwd": str(self.root), "session_id": "ok", "prompt": "hi"})
                self.assertNotIn("Universal Dev Kit warning", reply2["hookSpecificOutput"]["additionalContext"])
                # Diagnostics ring buffer cap works.
                diag = Path(temp) / "diagnostics.jsonl"
                diag.write_text("\n".join(json.dumps({"i": i}) for i in range(300)) + "\n", encoding="utf-8")
                self.assertTrue(gc.trim_diagnostics(Path(temp), max_lines=50))
                self.assertEqual(len(diag.read_text(encoding="utf-8").splitlines()), 50)


if __name__ == "__main__":
    unittest.main()
