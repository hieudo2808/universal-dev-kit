import unittest

from inventory import list_items


class InventoryTests(unittest.TestCase):
    def test_sorted_by_name(self):
        names = [item["name"] for item in list_items()]
        self.assertEqual(names, sorted(names))

    def test_hides_empty_stacks(self):
        items = [{"name": "A", "category": "Ammo", "qty": 0}, {"name": "B", "category": "Ammo", "qty": 1}]
        self.assertEqual([item["name"] for item in list_items(items)], ["B"])


if __name__ == "__main__":
    unittest.main()
