import udk_test_env  # noqa: F401  (isolates the consent key)
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from udk import registry, routes

KIT = Path(__file__).resolve().parents[1]
GRILLING = "matt-pocock:skills/productivity/grilling/SKILL.md"
UNITY_TEST = "bmad-game-dev:src/workflows/gametest/gds-playtest-plan/SKILL.md"


def _node_supported():
    node = shutil.which("node")
    if not node:
        return False
    result = subprocess.run([node, "--version"], check=True, capture_output=True, text=True)
    return int(result.stdout.strip().lstrip("v").split(".")[0]) >= 20


class RegistryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="UDK registry test ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.project = (self.root / "project").resolve()
        self.home.mkdir()
        self.project.mkdir()

    def write(self, base, relative, content):
        file = base / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        return file

    def skill(self, base, relative, name, description):
        return self.write(base, relative, f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n")

    def discover(self, **fields):
        return registry.discover(KIT, self.project, home=self.home, **fields)

    def search(self, query, **fields):
        return registry.search(KIT, self.project, query, home=self.home, **fields)

    def read(self, reference):
        return registry.read_skill(KIT, self.project, reference, home=self.home)

    def test_discover_configured_and_discovered_capabilities_without_exposing_values(self):
        self.write(self.home, ".codex/config.toml", """
[mcp_servers."verified-name"]
command = "never-start-this-command"
env = { TOKEN = "fictional-config-secret" }

[plugins."configured@marketplace"]
enabled = true
""")
        self.write(self.home, ".claude.json", json.dumps({"projects": {str(self.project): {"mcpServers": {
            "app-claude": {"command": "fictional-config-secret"},
        }}}}))
        self.write(self.project, ".mcp.json", '{"mcpServers":{"repo-claude":{"url":"fictional-config-secret"}}}')
        self.write(self.home, ".gemini/config/mcp_config.json", '{"mcpServers":{"antigravity-tool":{"disabled":true}}}')
        self.write(self.home, ".gemini/antigravity/mcp_config.json", '{"fictional-config-secret":}')
        cached_plugin = self.home / ".codex/plugins/cache/marketplace/fixture-plugin/1.0.0"
        self.write(cached_plugin, ".codex-plugin/plugin.json", '{"name":"fixture-plugin","skills":"extra-skills"}')
        self.skill(cached_plugin, "extra-skills/compiler-flow/SKILL.md", "compiler-flow", "Experimental compiler flow for a local fixture.")
        gravity_plugin = self.home / ".gemini/config/plugins/gravity-plugin"
        self.write(gravity_plugin, ".antigravity-plugin/plugin.json", '{"name":"gravity-plugin"}')
        self.skill(gravity_plugin, "skills/gravity-plan/SKILL.md", "gravity-plan", "Planning a sample Antigravity application task.")
        self.skill(self.project, ".agents/skills/sample/SKILL.md", "project-skill", "A local project skill for working through examples.")

        result = self.discover(cli_tools=("missing-udk-fixture-executable",))
        by_name = {(item["kind"], item["name"]): item for item in result["entries"] if item["status"] != "bundled"}
        if registry.tomllib:
            self.assertEqual(by_name["mcp", "verified-name"]["status"], "configured")
            self.assertEqual(by_name["plugin", "configured@marketplace"]["status"], "configured")
        self.assertEqual(by_name["mcp", "antigravity-tool"]["status"], "disabled")
        self.assertEqual(by_name["mcp", "app-claude"]["hosts"], ["claude"])
        self.assertEqual(by_name["mcp", "repo-claude"]["hosts"], ["claude"])
        self.assertEqual(by_name["plugin", "fixture-plugin"]["status"], "discovered")
        self.assertEqual(by_name["skill", "compiler-flow"]["hosts"], ["codex"])
        self.assertEqual(by_name["plugin", "gravity-plugin"]["hosts"], ["antigravity"])
        self.assertEqual(by_name["skill", "gravity-plan"]["hosts"], ["antigravity"])
        self.assertEqual(by_name["skill", "project-skill"]["hosts"], ["codex", "antigravity"])
        self.assertEqual(by_name["cli", "missing-udk-fixture-executable"]["status"], "missing")
        self.assertTrue(any("malformed config" in message and "mcp_config.json" in message for message in result["warnings"]))
        self.assertNotIn("fictional-config-secret", json.dumps(result))
        self.assertNotIn("never-start-this-command", json.dumps(result))
        self.assertTrue(any(item["kind"] == "mcp" and item["status"] == "bundled" for item in result["entries"]))

    def test_configured_profile_reports_capabilities_and_unavailable_entries(self):
        self.skill(self.project, ".agents/skills/independent-evals/SKILL.md", "independent-evals", "Evaluate AI models with independent grading.")
        self.write(self.project, ".universal-dev-kit/checks.json", json.dumps({"capabilities": {
            "ai": ["independent-evals", "path:missing-udk-eval-tool"],
        }}))
        result = self.discover(profile="ai")
        self.assertEqual([entry["name"] for entry in result["preferred"]], ["independent-evals"])
        self.assertTrue(any("path:missing-udk-eval-tool" in item and "unavailable" in item for item in result["warnings"]))
        self.assertEqual(self.discover(profile="unity")["preferred"][0]["id"], UNITY_TEST)

    def test_blank_mcp_config_is_silent_but_malformed_config_warns(self):
        path = self.write(self.home, ".gemini/config/mcp_config.json", "")
        for content in (b"", b" \t\n", b"\xef\xbb\xbf\n", b"{"):
            with self.subTest(content=content):
                path.write_bytes(content)
                self.assertEqual(any(str(path) in warning for warning in self.discover()["warnings"]),
                                 content == b"{")

    def test_missing_node_is_reported_while_discovery_remains_available(self):
        with patch("udk.registry.shutil.which", return_value=None):
            result = self.search("grilling")
            self.assertEqual(result["backend"], "unavailable")
            self.assertEqual(result["hits"], [])
            self.assertTrue(any("Node.js 20" in message for message in result["warnings"]))
            with self.assertRaisesRegex(registry.RegistryError, "Node.js 20"):
                self.read(GRILLING)

    def test_vietnamese_prompt_is_normalized_for_english_skill_routing(self):
        result = self.search("Hãy làm rõ yêu cầu và quyết định", stage="clarify")
        self.assertEqual(result["backend"], registry.BACKEND)
        self.assertIn("grilling", [item["name"] for item in result["hits"]])
        normalized = registry.normalize_query("Tạo hệ thống nhiệm vụ cho game và phần thưởng")
        self.assertIn("quest system", normalized)
        self.assertIn("rewards", normalized)

    def test_selects_task_capabilities_with_host_filter_and_fallback(self):
        self.write(self.project, ".claude/settings.json", json.dumps({
            "mcpServers": {"browser-check": {"command": "missing-browser-check", "requires": ["path:git"]}},
            "enabledPlugins": {"browser-fallback": True},
        }))
        selected = registry.select(KIT, self.project, "browser test",
                                   home=self.home, host="claude", kinds=("mcp", "plugin", "cli"))
        self.assertEqual(selected["backend"], registry.CAPABILITY_BACKEND)
        self.assertEqual(selected["selected"][0]["name"], "browser-fallback")
        self.assertTrue(selected["unavailable"])
        self.assertTrue(any(item["name"] == "browser-check" for item in selected["candidates"]))

    def test_selection_uses_task_requirements_before_capability_kind(self):
        self.write(self.project, ".claude/settings.json", json.dumps({"mcpServers": {
            "generic-runner": {"command": "git"},
            "unity-playmode": {"command": "git", "requires": ["git"]},
        }}))
        self.skill(self.project, ".claude/skills/unity-gameplay/SKILL.md", "unity-gameplay",
                   "Unity gameplay PlayMode test and scene validation")
        selected = registry.select(KIT, self.project, "run the acceptance checks",
                                   requirements=("Unity gameplay PlayMode",), home=self.home,
                                   host="claude", kinds=("mcp", "skill"))
        self.assertEqual(selected["selected"][0]["name"], "unity-gameplay")
        self.assertIn("state", selected["selected"][0])
        self.assertFalse(selected["selected"][0]["runtime_verified"])

    def test_selection_reports_capability_states(self):
        self.write(self.project, ".mcp.json", json.dumps({"mcpServers": {
            "local-tool": {"command": "git"},
            "missing-tool": {"command": "missing-udk-tool"},
        }}))
        selected = registry.select(KIT, self.project, "local tool", home=self.home,
                                   host="claude", kinds=("mcp",))
        states = {item["name"]: item["state"] for item in selected["candidates"]}
        self.assertEqual(states["local-tool"], "host-available")
        self.assertEqual(states["missing-tool"], "configured")

    def test_discovery_reports_conflicts_dependencies_and_availability_evidence(self):
        self.write(self.project, ".mcp.json", json.dumps({"mcpServers": {
            "same-tool": {"command": "missing-same-tool", "requires": ["missing-same-dependency"]},
        }}))
        self.write(self.home, ".claude/settings.json", json.dumps({"mcpServers": {
            "same-tool": {"command": "missing-same-tool"},
        }}))
        result = self.discover(cli_tools=("missing-registry-tool",))
        self.assertTrue(any(conflict["name"] == "same-tool" for conflict in result["conflicts"]))
        mcp = next(item for item in result["entries"] if item["kind"] == "mcp" and item["name"] == "same-tool")
        self.assertIn("dependencies", mcp["availability"])
        self.assertFalse(mcp["availability"]["dependencies"]["ok"])
        self.assertTrue(mcp["availability"]["evidence"])

    @unittest.skipUnless(_node_supported(), "SkillRouter integration needs real Node.js 20+")
    def test_actual_pinned_router_ranks_and_reads_without_using_host_router_home(self):
        fake_router_home = self.home / ".skillrouter"
        sentinel = self.write(fake_router_home, "index.json", "existing user settings")
        self.skill(self.project, ".agents/skills/grilling/SKILL.md", "grilling", "A different skill with the same bare name.")
        variable = "SKILLROUTER_HOME"
        previous = os.environ.get(variable)
        if previous is None:
            self.addCleanup(os.environ.pop, variable, None)
        else:
            self.addCleanup(os.environ.__setitem__, variable, previous)
        os.environ[variable] = str(fake_router_home)
        result = self.search("grilling", stage="clarify", candidates=routes.candidates("clarify"))
        self.assertEqual(result["backend"], registry.BACKEND)
        self.assertEqual([item["id"] for item in result["hits"]], [GRILLING])
        guide = self.read(GRILLING)
        self.assertEqual(guide["entry"]["id"], GRILLING)
        self.assertIn("design tree", guide["content"])
        with self.assertRaisesRegex(registry.RegistryError, "Ambiguous skill"):
            self.read("grilling")
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing user settings")
        self.assertEqual([item.name for item in fake_router_home.iterdir()], ["index.json"])

    @unittest.skipUnless(_node_supported(), "SkillRouter integration needs real Node.js 20+")
    def test_rank_external_skill_excludes_nested_fixtures_and_bundle_lifecycle(self):
        root = self.root / "explicit skill root"
        self.skill(root, "parent/SKILL.md", "ordinary-guide", "A guide that ranks for commonplace workflow notes.")
        self.skill(root, "parent/fixtures/nested/SKILL.md", "phantom-scale-flow", "Phantom scale pipeline automation.")
        self.skill(root, "real/SKILL.md", "calibration-math", "Phantom scale pipeline automation and numerical calibration.")
        result = self.search("phantom scale pipeline automation", skill_roots=[root])
        self.assertEqual(result["backend"], registry.BACKEND)
        self.assertIn("calibration-math", [hit["name"] for hit in result["hits"]])
        self.assertNotIn("phantom-scale-flow", [hit["name"] for hit in result["hits"]])
        lifecycle = "superpowers:skills/using-superpowers/SKILL.md"
        self.write(self.project, ".universal-dev-kit/checks.json", json.dumps({"capabilities": {"web": [lifecycle]}}))
        result = self.search(lifecycle, profile="web")
        self.assertEqual([item["id"] for item in result["preferred"]], [lifecycle])
        self.assertNotIn("using-superpowers", [hit["name"] for hit in result["hits"]])
        self.assertEqual(self.search(UNITY_TEST, profile="unity")["hits"][0]["id"], UNITY_TEST)


if __name__ == "__main__":
    unittest.main()
