import udk_test_env  # noqa: F401  (isolates the consent key)
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from udk import adapters, workflow

KIT = Path(__file__).resolve().parents[1]


def fill_draft(draft: Path, *, task="demo", check="check-1", completed=False):
    """A minimal real OpenSpec change reused by the CLI and preflight tests."""
    contents = {
        "proposal.md": "## Why\nThe demo can fail.\n## What Changes\nMake the demo predictable.\n"
                       "## Impact\nUpdate the demo file.\n",
        "design.md": "## Context\nA file drives the demo.\n## Goals / Non-Goals\nKeep it readable.\n"
                     "## Decisions\nUse plain text.\n## Risks / Trade-offs\nCover the invalid value.\n",
        "tasks.md": f"## 1. Demo\n- [{'x' if completed else ' '}] 1.1 Fix the demo file\n",
        f"specs/{task}/spec.md": "## ADDED Requirements\n\n### Requirement: Demo value\n"
                              "The demo SHALL remain readable.\n\n#### Scenario: Read the demo\n"
                              "- **WHEN** it opens\n- **THEN** display the current value\n",
        "trace.json": json.dumps({"decisions": [], "requirements": [{
            "id": "R1", "spec": f"specs/{task}/spec.md", "heading": "### Requirement: Demo value",
            "tasks": ["1.1"], "checks": [check],
        }]}),
    }
    for name, content in contents.items():
        path = draft / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


class NativeFlowTests(unittest.TestCase):
    def run_command(self, args, *, check=True, data=None):
        return subprocess.run(
            args, cwd=self.root, input=data, capture_output=True, text=True,
            encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, check=check,
        )

    def run_kit(self, *args, check=True, data=None, installed=False):
        script = (self.root / ".universal-dev-kit" if installed else KIT) / "devkit.py"
        return self.run_command([sys.executable, "-B", str(script), *args], check=check, data=data)

    def setUp(self):
        temporary = TemporaryDirectory(prefix="UDK three hosts ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run_command(["git", "init", "-q"])
        (self.root / "app.txt").write_text("healthy", encoding="utf-8")
        (self.root / "src").mkdir()
        digest = adapters._runtime_digest(KIT)
        with patch.object(adapters, "_shared_version", return_value=(KIT, digest, digest)):
            adapters.install(self.root, KIT, ("codex", "claude", "antigravity"), True, "shared")
        self.config = self.root / ".universal-dev-kit" / "checks.json"
        self.config.write_text(json.dumps({
            "commands": [[sys.executable, "-c", "from pathlib import Path; "
                          "assert Path('app.txt').read_text() != 'broken'; print('build OK')"]],
            "manual": [],
        }), encoding="utf-8")

    def host_command(self, host, event, payload):
        rel, key = {
            "codex": (".codex/hooks.json", "hooks"),
            "claude": (".claude/settings.json", "hooks"),
            "antigravity": (".agents/hooks.json", "universal-dev-kit"),
        }[host]
        settings = json.loads((self.root / rel).read_text(encoding="utf-8"))
        group = settings[key][event][0]
        command = group.get("hooks", [group])[0]["command"]
        result = self.run_command(command, data=json.dumps(payload)) if os.name == "nt" else subprocess.run(
            command, shell=True, cwd=self.root, input=json.dumps(payload),
            capture_output=True, text=True, check=True,
        )
        return json.loads(result.stdout)

    def _edit_payloads(self, name):
        subfolder = self.root / "src"
        return {
            "codex": {"cwd": str(subfolder), "tool_input": {
                "command": f"*** Begin Patch\n*** Update File: ../{name}\n*** End Patch\n"}},
            "claude": {"cwd": str(subfolder), "tool_input": {"file_path": str(self.root / name)}},
            "antigravity": {"workspacePaths": [str(self.root)], "toolCall": {
                "name": "write_to_file", "args": {"TargetFile": str(self.root / name)}}},
        }

    def assert_edit(self, path, allowed):
        for host, payload in self._edit_payloads(path).items():
            with self.subTest(host=host, allowed=allowed, path=path):
                result = self.host_command(host, "PreToolUse", payload)
                decision = result.get("decision") or result.get("hookSpecificOutput", {}).get("permissionDecision")
                self.assertEqual(decision != "deny", allowed, result)

    def test_three_adapters_share_approval_and_verification(self):
        self.assert_edit("app.txt", False)
        self.run_kit("start", "demo", installed=True)
        draft = "openspec/changes/demo"
        self.assert_edit(f"{draft}/design.md", True)
        self.assert_edit(f"{draft}/trace.json", True)
        self.assert_edit(f"{draft}/.openspec.yaml", True)
        self.assert_edit(f"{draft}/payload.cs", False)
        self.assert_edit("app.txt", False)
        self.assert_edit(".universal-dev-kit/checks.json", True)  # Covered by the approval digest.
        starter = self.run_kit("validate", "--json", check=False, installed=True)
        self.assertNotEqual(starter.returncode, 0)
        self.assertTrue(json.loads(starter.stdout)["issues"])
        fill_draft(self.root / draft)
        self.run_kit("validate", installed=True)
        pending = self.run_kit("approve", "demo", check=False, installed=True, data="demo\n")
        self.assertEqual(pending.returncode, 3, pending.stderr)  # Non-interactive: ask in chat instead.
        self.assertIn("approve it in chat", pending.stdout)
        approved = workflow.approve(self.root, "demo", source="terminal")  # Simulate the human console transition.
        self.assertEqual(approved["phase"], "approved", approved)
        state = json.loads(self.run_kit("status", "--json", installed=True).stdout)
        self.assertEqual(state["phase"], "approved", state)
        self.assert_edit("app.txt", True)
        failed = self.run_kit("verify", "--json", "--allow-dirty", check=False, installed=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("unchecked tasks", json.loads(failed.stdout)["error"])
        tasks = self.root / draft / "tasks.md"
        tasks.write_text(tasks.read_text(encoding="utf-8").replace("[ ]", "[x]"), encoding="utf-8")
        (self.root / "app.txt").write_text("broken", encoding="utf-8")
        failed = self.run_kit("verify", "--json", "--allow-dirty", check=False, installed=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("exited with status", json.loads(failed.stdout)["error"])
        self.assertIn("AssertionError", failed.stderr)
        for host in ("codex", "claude", "antigravity"):
            payload = {"cwd": str(self.root / "src"), "fullyIdle": True,
                       "terminationReason": "model_stop", "conversationId": "fixture"}
            response = self.host_command(host, "Stop", payload)
            self.assertEqual(response.get("decision"), "continue" if host == "antigravity" else "block", response)
        self.assertNotEqual(self.run_kit("status", "--require-done", check=False, installed=True).returncode, 0)
        (self.root / "app.txt").write_text("fixed", encoding="utf-8")
        verification = self.run_kit("verify", "--json", "--allow-dirty", installed=True)
        self.assertEqual(json.loads(verification.stdout)["phase"], "verified")
        self.assertIn("build OK", verification.stderr)
        self.assertNotEqual(self.run_kit("complete", check=False, installed=True).returncode, 0)
        self.run_kit("evidence", "R1", "--implementation", "app.txt", "--check", "check-1", installed=True)
        self.run_kit("complete", installed=True)
        self.run_kit("status", "--require-done", installed=True)
        (self.root / draft / "design.md").write_text("Changed design", encoding="utf-8")
        self.assert_edit("app.txt", False)
        self.assertNotEqual(self.run_kit("status", "--require-done", check=False, installed=True).returncode, 0)

    def test_standalone_skillrouter_and_prompt_events(self):
        self.run_kit("init", str(self.root), "--mode", "standalone")
        for host, event in (("codex", "UserPromptSubmit"), ("claude", "UserPromptSubmit"),
                            ("antigravity", "PreInvocation")):
            with self.subTest(host=host):
                reply = self.host_command(host, event, {"cwd": str(self.root), "invocationNum": 0})
                self.assertIn("Universal Dev Kit", json.dumps(reply))
        self.assertEqual(len(self.run_kit("source-check", installed=True).stdout.splitlines()), 6)
        if shutil.which("node"):
            result = json.loads(self.run_kit("search", "grilling requirement decisions", "--stage", "clarify",
                                             installed=True).stdout)
            self.assertEqual(result["backend"], "skillrouter-lexical")
            guide = next(hit for hit in result["hits"] if hit["name"] == "grilling")
            contents = json.loads(self.run_kit("read-skill", guide["id"], installed=True).stdout)
            self.assertIn("design tree", contents["content"])


if __name__ == "__main__":
    unittest.main()
