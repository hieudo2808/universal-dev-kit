import udk_test_env  # noqa: F401  (isolates the consent key)
import tempfile
import unittest
from pathlib import Path

from udk import catalog, routes

KIT = Path(__file__).resolve().parents[1]


class CatalogTests(unittest.TestCase):
    def test_source_integrity_and_routed_assets(self):
        self.assertEqual(len(catalog.check_sources(KIT)), 6)
        for _, guides in routes.ROUTES.values():
            for source, path in guides:
                with self.subTest(source=source, path=path):
                    self.assertTrue(catalog.read_asset(KIT, source, path))

    def test_inventory_and_skill_text(self):
        listed = catalog.inventory(KIT, "matt-pocock")
        self.assertGreaterEqual(len(listed), 30)
        self.assertTrue((KIT / "vendor/matt-pocock/LICENSE").is_file())
        self.assertIn("design tree", catalog.read_asset(KIT, "matt-pocock", "grilling", skill=True))

    def test_agent_workflows_exclude_github_actions(self):
        entries = catalog.inventory(KIT, "bmad-game-dev", "workflow")
        self.assertTrue(entries)
        self.assertFalse(any(item["path"].startswith(".github/workflows/") for item in entries))

    def test_rejects_traversal_and_altered_content(self):
        with self.assertRaises(catalog.CatalogError):
            catalog.read_asset(KIT, "matt-pocock", "../openspec/LICENSE")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initial = catalog.sources(KIT)[0]
            (root / initial["directory"]).mkdir(parents=True)
            (root / initial["directory"] / "README.md").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(catalog.CatalogError, "integrity check failed"):
                catalog.verified_files(root, initial)


if __name__ == "__main__":
    unittest.main()
