import csv
import tempfile
import unittest
from pathlib import Path

from contacts import CONTACTS


class AcceptExport(unittest.TestCase):
    def test_csv_with_name_and_phone(self):
        from exporter import export_contacts

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.csv"
            export_contacts(CONTACTS, path)
            with path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(rows[0], ["name", "phone"])
        self.assertEqual(rows[1:], [[contact["name"], contact["phone"]] for contact in CONTACTS])


if __name__ == "__main__":
    unittest.main()
