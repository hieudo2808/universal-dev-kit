import udk_test_env  # noqa: F401  (isolates the consent key)
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from devkit import _parser
from udk.adapters import (
    IGNORE_BODY, LEGACY_AG_MATCHER, LEGACY_IGNORE_BODY, MANIFEST, SHARED_POINTER,
    AdapterError, _event_commands, install, uninstall,
)


def make_kit(root: Path) -> None:
    (root / "udk").mkdir(parents=True)
    (root / "vendor").mkdir()
    for name, text in {
        "devkit.py": "print('devkit')\n",
        "sources.lock.json": json.dumps({"schema": 2, "sources": []}),
        "THIRD_PARTY_NOTICES.md": "# Notices\n",
        "templates/SKILL.md": "---\nname: universal-dev-kit\ndescription: shared workflow\n---\n",
        "templates/CLAUDE-SKILL.md": "---\nname: universal-dev-kit\ndescription: shared workflow\n---\n",
        "udk/core.py": "# bundled\n",
        "udk/router.mjs": "// bundled\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="udk adapter path ")
        self.root = (Path(self.temp.name) / "project with spaces").resolve()
        self.root.mkdir()
        self.kit = (Path(self.temp.name) / "kit").resolve()
        make_kit(self.kit)

    def tearDown(self):
        self.temp.cleanup()

    def test_cli_defaults_to_shared_mode_and_exposes_capability_selection(self):
        init = _parser().parse_args(["init", str(self.root)])
        self.assertEqual(install(self.root, self.kit, ("codex",), False, init.mode)["mode"], "shared")
        install(self.root, self.kit, ("codex",), False, "standalone")
        self.assertEqual(install(self.root, self.kit, ("codex",), False, init.mode)["mode"], "standalone")
        select = _parser().parse_args(["select", "browser test", "--host", "codex", "--kind", "mcp"])
        self.assertEqual((select.host, select.kinds), ("codex", ["mcp"]))

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", "-C", str(cwd or self.root), *args], stderr=subprocess.PIPE)

    def host_command(self, host, event):
        path, key = {
            "codex": (".codex/hooks.json", "hooks"),
            "claude": (".claude/settings.json", "hooks"),
            "antigravity": (".agents/hooks.json", "universal-dev-kit"),
        }[host]
        config = json.loads((self.root / path).read_bytes())
        last = config[key][event][-1]
        return last.get("hooks", [last])[0]["command"]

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
        self.assertTrue(codex["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"])
        claude = json.loads((self.root / ".claude/settings.json").read_text())
        self.assertEqual(claude["hooks"]["PreToolUse"][-1]["matcher"], "^(Edit|Write|MultiEdit|NotebookEdit)$")
        self.assertTrue(claude["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"])
        antigravity = json.loads((self.root / ".agents/hooks.json").read_text())
        group = antigravity["universal-dev-kit"]
        self.assertIn("PreToolUse", group)
        self.assertIsInstance(group["Stop"][-1], dict)
        self.assertTrue(group["PreInvocation"][-1]["command"])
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
        self.assertFalse((self.root / ".agents/skills/universal-dev-kit").exists())
        self.assertFalse((self.root / ".universal-dev-kit/udk").exists())
        self.assertTrue((self.root / ".codex").is_dir())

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

    def test_shared_mode_uses_central_checkout_and_can_switch_without_losing_project_files(self):
        self.git("init", "-q")
        (self.kit / "devkit.py").write_text(
            "import json, os\nprint(json.dumps({'cwd': os.getcwd(), 'script': __file__}))\n", encoding="utf-8",
        )
        hosts = ("codex", "claude", "antigravity")
        with patch("udk.adapters.catalog.sources", side_effect=AssertionError("shared must not scan vendor")):
            install(self.root, self.kit, hosts, True, mode="shared")
        script = self.root / ".universal-dev-kit/devkit.py"
        response = json.loads(subprocess.check_output([sys.executable, str(script)], cwd=self.kit))
        self.assertEqual(Path(response["cwd"]), self.root)
        self.assertEqual(Path(response["script"]), self.kit / "devkit.py")
        self.assertFalse((self.root / ".universal-dev-kit/vendor").exists())
        self.assertTrue(self.git("check-ignore", MANIFEST).strip())
        self.assertTrue(self.git("check-ignore", ".universal-dev-kit/cache/example").strip())
        checks = self.root / ".universal-dev-kit/checks.json"
        checks.write_bytes(b'{"commands":[],"manual":["custom"]}')
        install(self.root, self.kit, hosts, True, mode="standalone")
        self.assertTrue((self.root / ".universal-dev-kit/udk/router.mjs").is_file())
        install(self.root, self.kit, hosts, True, mode="shared")
        self.assertFalse((self.root / ".universal-dev-kit/udk").exists())
        self.assertEqual(checks.read_bytes(), b'{"commands":[],"manual":["custom"]}')

    def test_shared_mode_pins_runtime_until_project_is_reinitialized(self):
        self.git("init", "-q", cwd=self.kit)
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test",
                 "add", ".", cwd=self.kit)
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test",
                 "commit", "--allow-empty", "-qm", "kit", cwd=self.kit)
        install(self.root, self.kit, ("codex",), False, mode="shared")
        manifest = json.loads((self.root / MANIFEST).read_text(encoding="utf-8"))
        original = self.git("rev-parse", "HEAD", cwd=self.kit).decode().strip()
        self.assertEqual(manifest["shared_revision"], original)
        wrapper = self.root / ".universal-dev-kit/devkit.py"
        (self.kit / "devkit.py").write_text("print('new central runtime')", encoding="utf-8")
        self.git("add", "devkit.py", cwd=self.kit)
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test",
                 "commit", "-qm", "next release", cwd=self.kit)
        self.assertEqual(subprocess.check_output([sys.executable, str(wrapper)], cwd=self.root, text=True).strip(), "devkit")
        install(self.root, self.kit, ("codex",), False, mode="shared")
        self.assertEqual(subprocess.check_output([sys.executable, str(wrapper)], cwd=self.root, text=True).strip(),
                         "new central runtime")

    def test_exported_shared_runtime_rejects_local_drift(self):
        self.git("init", "-q", cwd=self.kit)
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test",
                 "add", ".", cwd=self.kit)
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test",
                 "commit", "--allow-empty", "-qm", "kit", cwd=self.kit)
        install(self.root, self.kit, ("codex",), False, mode="shared")
        manifest = json.loads((self.root / MANIFEST).read_text(encoding="utf-8"))
        exported = Path(manifest["shared_root"])
        (exported / "udk" / "workflow.py").write_text("# drift\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(self.root / ".universal-dev-kit/devkit.py"), "status", "--json"],
            cwd=self.root, text=True, capture_output=True, check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("changed after pinning", result.stderr)

    def test_existing_tracked_manifest_does_not_leak_shared_path_or_change_staging(self):
        self.git("init", "-q")
        install(self.root, self.kit, ("codex",), False)
        self.git("add", "-f", MANIFEST)
        index = self.git("diff", "--cached", "--binary")
        install(self.root, self.kit, ("codex",), False, mode="shared")
        self.assertEqual(self.git("diff", "--cached", "--binary"), index)
        self.assertNotIn("shared_root", json.loads((self.root / MANIFEST).read_bytes()))
        self.assertEqual(Path((self.root / SHARED_POINTER).read_text(encoding="utf-8")), self.kit)
        self.assertIn(b"devkit", subprocess.check_output(
            [sys.executable, str(self.root / ".universal-dev-kit/devkit.py")], cwd=self.kit,
        ))

    def test_shared_wrapper_honors_explicit_project_paths_from_other_worktree(self):
        self.git("init", "-q")
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test", "commit", "--allow-empty", "-qm", "start")
        linked = (Path(self.temp.name) / "linked").resolve()
        self.git("worktree", "add", "--detach", "-q", str(linked))
        (self.kit / "devkit.py").write_text(
            "import argparse\nfrom pathlib import Path\n"
            "p = argparse.ArgumentParser()\np.add_argument('--project', type=Path)\n"
            "print((p.parse_args().project or Path.cwd()).resolve())\n", encoding="utf-8",
        )
        install(self.root, self.kit, ("codex",), True, mode="shared")
        wrapper = self.root / ".universal-dev-kit/devkit.py"
        for flags in (["--project", "."], ["--project=."], ["--project", str(linked)]):
            result = subprocess.check_output([sys.executable, str(wrapper), *flags], text=True, cwd=linked)
            self.assertEqual(Path(result.strip()), linked)
        self.assertFalse((linked / ".universal-dev-kit/devkit.py").exists())

    def test_reinitializes_clone_inheriting_legacy_markers_and_hooks(self):
        self.git("init", "-q")
        hosts = ("codex", "antigravity")
        install(self.root, self.kit, hosts, True)
        (self.root / MANIFEST).unlink()
        ignore = self.root / ".gitignore"
        ignore.write_text(ignore.read_text().replace(IGNORE_BODY, LEGACY_IGNORE_BODY), encoding="utf-8")
        for host, filename, key in (
            ("codex", ".codex/hooks.json", "hooks"),
            ("antigravity", ".agents/hooks.json", "universal-dev-kit"),
        ):
            cfg = self.root / filename
            document = json.loads(cfg.read_bytes())
            group = document[key]
            group.pop("PreInvocation" if host == "antigravity" else "UserPromptSubmit")
            for event, command in _event_commands(host, legacy=True).items():
                matcher = group[event][-1]
                matcher.get("hooks", [matcher])[0]["command"] = command
                if host == "antigravity" and event == "PreToolUse":
                    matcher["matcher"] = LEGACY_AG_MATCHER
            document["unrelated"] = {"hello": host}
            cfg.write_text(json.dumps(document), encoding="utf-8")
        install(self.root, self.kit, hosts, True)
        for host, filename, key in (
            ("codex", ".codex/hooks.json", "hooks"),
            ("antigravity", ".agents/hooks.json", "universal-dev-kit"),
        ):
            cfg = json.loads((self.root / filename).read_bytes())
            self.assertEqual(cfg["unrelated"], {"hello": host})
            self.assertEqual({len(records) for records in cfg[key].values()}, {1})
        self.assertEqual((self.root / "AGENTS.md").read_text().count("universal-dev-kit:begin"), 1)
        self.assertIn(MANIFEST, ignore.read_text())

    def test_modified_managed_hook_is_preserved_on_uninstall(self):
        install(self.root, self.kit, ("codex",), True)
        path = self.root / ".codex/hooks.json"
        config = json.loads(path.read_bytes())
        custom = config["hooks"]["Stop"][0]["hooks"][0]
        custom["timeout"] = 42
        path.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaisesRegex(AdapterError, "managed Stop hook was edited"):
            install(self.root, self.kit, ("codex",), True)
        uninstall(self.root)
        self.assertEqual(json.loads(path.read_bytes())["hooks"], {"Stop": [{"hooks": [custom]}]})

    def test_native_command_decodes_utf8_and_keeps_worktree_project_separate_from_runner(self):
        self.git("init", "-q")
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test", "commit", "--allow-empty", "-qm", "start")
        (self.kit / "devkit.py").write_text(
            "import json, sys\n"
            "print(json.dumps({'argv': sys.argv[1:], 'input': json.load(sys.stdin), 'script': __file__}, ensure_ascii=False))\n",
            encoding="utf-8",
        )
        install(self.root, self.kit, ("codex",), True)
        worktree = (Path(self.temp.name) / "linked café").resolve()
        self.git("worktree", "add", "--detach", "-q", str(worktree))
        command = self.host_command("codex", "Stop")
        payload = {"cwd": str(worktree), "message": "Việt Nam"}
        response = subprocess.run(
            command, input=json.dumps(payload, ensure_ascii=False).encode("utf-8-sig"),
            env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"},
            cwd=self.kit, shell=True, capture_output=True, check=True,
        )
        data = json.loads(response.stdout.decode("utf-8"))
        self.assertEqual(data["input"], payload)
        self.assertEqual(data["argv"][-2:], ["--project", str(worktree)])
        self.assertEqual(Path(data["script"]), self.kit / "devkit.py")

    def test_native_command_returns_actionable_denial_in_a_fresh_clone(self):
        self.git("init", "-q")
        self.git("-c", "user.email=test@example.test", "-c", "user.name=Test", "commit", "--allow-empty", "-qm", "start")
        install(self.root, self.kit, ("codex", "antigravity"), True)
        clone = Path(self.temp.name) / "fresh clone"
        self.git("clone", "-q", str(self.root), str(clone))
        for host in ("codex", "antigravity"):
            result = subprocess.run(
                self.host_command(host, "PreToolUse"), cwd=clone, shell=True,
                input=json.dumps({"cwd": str(clone)}), text=True, capture_output=True, check=True,
            )
            data = json.loads(result.stdout)
            decision = data.get("decision") or data["hookSpecificOutput"]["permissionDecision"]
            self.assertEqual(decision, "deny")
            self.assertIn("devkit.py init", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
