import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from udk import catalog, routes

KIT = Path(__file__).resolve().parents[1]


class CatalogTests(unittest.TestCase):
    def test_source_integrity_and_routed_assets(self):
        self.assertEqual(len(catalog.check_sources(KIT)), 9)
        for _, guides in routes.ROUTES.values():
            for source, path in guides:
                with self.subTest(source=source, path=path):
                    self.assertTrue(catalog.read_asset(KIT, source, path))

    def test_inventory_and_complete_extraction(self):
        with tempfile.TemporaryDirectory(prefix="UDK upstream sources ") as temporary:
            destination = Path(temporary) / "Matt Pocock"
            catalog.unpack(KIT, "matt-pocock", destination)
            listed = catalog.inventory(KIT, "matt-pocock")
            self.assertGreaterEqual(len(listed), 30)
            self.assertTrue((destination / "LICENSE").is_file())
            self.assertTrue(all((destination / asset["path"]).is_file() for asset in listed))
            self.assertIn("design tree", catalog.read_asset(KIT, "matt-pocock", "grilling", skill=True))
            with self.assertRaises(catalog.CatalogError):
                catalog.unpack(KIT, "matt-pocock", destination)

    def test_rejects_ambiguous_directory_and_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "archive.zip")
            with ZipFile(path, "w") as bundle:
                bundle.writestr("repo/../outside", "unsafe member")
            with ZipFile(path) as bundle, self.assertRaises(catalog.CatalogError):
                catalog._members(bundle)


if __name__ == "__main__":
    unittest.main()
