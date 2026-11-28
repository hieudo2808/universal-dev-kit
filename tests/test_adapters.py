import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from udk.adapters import AdapterError, install, uninstall


def make_kit(root: Path) -> None:
    (root / "udk").mkdir(parents=True)
    (root / "vendor").mkdir()
    for name, text in {
        "devkit.py": "print('devkit')\n",
        "sources.lock.json": json.dumps({"schema": 1, "sources": []}),
        "THIRD_PARTY_NOTICES.md": "# Notices\n",
        "templates/SKILL.md": "---\nname: universal-dev-kit\ndescription: shared workflow\n---\n",
        "templates/CLAUDE-SKILL.md": "---\nname: universal-dev-kit\ndescription: shared workflow\n---\n",
        "udk/core.py": "# bundled\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="udk adapter path ")
        self.root = Path(self.temp.name) / "project with spaces"
        self.root.mkdir()
        self.kit = Path(self.temp.name) / "kit"
        make_kit(self.kit)

    def tearDown(self):
        self.temp.cleanup()

    def test_all_hosts_create_project_files_and_native_hooks(self):
        result = install(self.root, self.kit, ("codex", "claude", "antigravity"), True)
        self.assertEqual(result["hosts"], ["codex", "claude", "antigravity"])
        self.assertTrue((self.root / ".universal-dev-kit/checks.json").exists())
        self.assertTrue((self.root / ".agents/skills/universal-dev-kit/SKILL.md").exists())
        self.assertTrue((self.root / ".claude/skills/universal-dev-kit/SKILL.md").exists())
        self.assertIn("universal-dev-kit", (self.root / "AGENTS.md").read_text())
        self.assertIn("@AGENTS.md", (self.root / "CLAUDE.md").read_text())

        codex = json.loads((self.root / ".codex/hooks.json").read_text())
        self.assertTrue(codex["hooks"]["PreToolUse"][-1]["matcher"])
        self.assertTrue(codex["hooks"]["Stop"][-1]["hooks"][0]["command"])
        claude = json.loads((self.root / ".claude/settings.json").read_text())
        self.assertEqual(claude["hooks"]["PreToolUse"][-1]["matcher"], "^(Edit|Write|MultiEdit|NotebookEdit)$")
        antigravity = json.loads((self.root / ".agents/hooks.json").read_text())
        group = antigravity["universal-dev-kit"]
        self.assertIn("PreToolUse", group)
        self.assertIsInstance(group["Stop"][-1], dict)
        self.assertIn("/.universal-dev-kit/vendor/", (self.root / ".gitignore").read_text())

    def test_existing_entries_are_preserved_and_reinstall_is_idempotent(self):
        (self.root / ".codex").mkdir()
        (self.root / ".codex/hooks.json").write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}}), encoding="utf-8")
        (self.root / ".agents").mkdir()
        (self.root / ".agents/hooks.json").write_text(json.dumps({"unrelated": {"Stop": [{"type": "command", "command": "keep"}]}}), encoding="utf-8")
        install(self.root, self.kit, ("codex", "antigravity"), True)
        first = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        install(self.root, self.kit, ("codex", "antigravity"), True)
        second = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(first, second)
        self.assertIn(b"keep", (self.root / ".codex/hooks.json").read_bytes())
        self.assertIn("unrelated", (self.root / ".agents/hooks.json").read_text())

    def test_uninstall_keeps_changed_owned_file_and_removes_untouched_files(self):
        install(self.root, self.kit, ("codex",), True)
        (self.root / ".universal-dev-kit/devkit.py").write_text("human edit\n", encoding="utf-8")
        with self.assertRaises(AdapterError):
            install(self.root, self.kit, ("codex",), True)
        result = uninstall(self.root)
        self.assertEqual(result["hosts"], [])
        self.assertFalse((self.root / ".codex/hooks.json").exists())
        self.assertTrue((self.root / ".universal-dev-kit/devkit.py").exists())
        self.assertIn(".universal-dev-kit/devkit.py", result["kept"])
        self.assertTrue((self.root / ".universal-dev-kit/checks.json").exists())
        self.assertFalse((self.root / ".agents/skills/universal-dev-kit/SKILL.md").exists())

    def test_uninstall_restores_existing_instruction_and_ignore_bytes(self):
        agents = self.root / "AGENTS.md"
        ignore = self.root / ".gitignore"
        claude = self.root / "CLAUDE.md"
        previous = {agents: b"# Current team instructions\r\nKeep me", ignore: b"dist/\r\n.pycache", claude: b"@AGENTS.md\nOther notes\n"}
        for path, data in previous.items():
            path.write_bytes(data)
        install(self.root, self.kit, ("claude",), True)
        self.assertEqual(claude.read_bytes(), previous[claude])
        uninstall(self.root)
        for path, data in previous.items():
            self.assertEqual(path.read_bytes(), data)

    def test_git_checkout_line_endings_do_not_break_ownership(self):
        install(self.root, self.kit, ("codex",), True)
        skill = self.root / ".agents/skills/universal-dev-kit/SKILL.md"
        skill.write_bytes(skill.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(uninstall(self.root)["kept"], [])
        self.assertFalse(skill.exists())

    def test_native_command_loads_local_runner_and_preserves_stdin_from_nested_cwd(self):
        (self.kit / "devkit.py").write_text(
            "import json, sys\nprint(json.dumps({'argv': sys.argv[1:], 'input': json.load(sys.stdin)}))\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        install(self.root, self.kit, ("codex", "antigravity"), True)
        nested = self.root / "nested path"
        nested.mkdir()
        for host, payload in (("codex", {"cwd": str(nested)}), ("antigravity", {"workspacePaths": [str(nested)]})):
            if host == "codex":
                hooks = json.loads((self.root / ".codex/hooks.json").read_text())["hooks"]
                command = hooks["Stop"][0]["hooks"][0]["command"]
            else:
                hooks = json.loads((self.root / ".agents/hooks.json").read_text())["universal-dev-kit"]
                command = hooks["Stop"][0]["command"]
            result = subprocess.run(command, cwd=self.kit, input=json.dumps(payload), text=True, capture_output=True, shell=True, check=True)
            response = json.loads(result.stdout)
            self.assertEqual(response["input"], payload)
            self.assertEqual(response["argv"][:5], ["hook", "--host", host, "--event", "stop"])


if __name__ == "__main__":
    unittest.main()
