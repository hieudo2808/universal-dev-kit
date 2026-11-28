import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from udk import workflow

KIT = Path(__file__).resolve().parents[1]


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
        self.run_kit("init", str(self.root))
        self.config = self.root / ".universal-dev-kit" / "checks.json"
        self.config.write_text(json.dumps({
            "commands": [[sys.executable, "-c", "from pathlib import Path; "
                          "assert Path('app.txt').read_text() != 'broken'"]],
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
                self.assertEqual(decision != "deny", allowed)

    def test_three_adapters_share_approval_and_verification(self):
        self.assert_edit("app.txt", False)
        self.run_kit("start", "demo", installed=True)
        draft = "openspec/changes/demo"
        self.assert_edit(f"{draft}/design.md", True)
        self.assert_edit(f"{draft}/payload.cs", False)
        self.assert_edit("app.txt", False)
        self.assert_edit(".universal-dev-kit/checks.json", False)
        starter = self.run_kit("approve", "demo", check=False, installed=True, data="demo\n")
        self.assertIn("Fill in the specification draft", starter.stderr)
        for path in (self.root / draft).rglob("*.md"):
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\nAcceptance: current code must pass the fixture check.\n")
        denied = self.run_kit("approve", "demo", check=False, installed=True, data="demo\n")
        self.assertIn("interactively", denied.stderr)
        workflow.approve(self.root, "demo")  # Simulate the human console transition.
        self.assert_edit("app.txt", True)
        (self.root / "app.txt").write_text("broken", encoding="utf-8")
        self.assertNotEqual(self.run_kit("verify", check=False, installed=True).returncode, 0)
        for host in ("codex", "claude", "antigravity"):
            payload = {"cwd": str(self.root / "src"), "fullyIdle": True,
                       "terminationReason": "model_stop", "conversationId": "fixture"}
            response = self.host_command(host, "Stop", payload)
            self.assertEqual(response["decision"], "continue" if host == "antigravity" else "block")
        self.assertNotEqual(self.run_kit("status", "--require-done", check=False, installed=True).returncode, 0)
        (self.root / "app.txt").write_text("fixed", encoding="utf-8")
        self.run_kit("verify", installed=True)
        self.run_kit("complete", installed=True)
        self.run_kit("status", "--require-done", installed=True)
        (self.root / draft / "design.md").write_text("Changed design", encoding="utf-8")
        self.assert_edit("app.txt", False)
        self.assertNotEqual(self.run_kit("status", "--require-done", check=False, installed=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
