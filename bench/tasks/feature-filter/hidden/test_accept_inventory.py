import unittest

from inventory import list_items


def names(items):
    return [item["name"] for item in items]


class AcceptCategoryFilter(unittest.TestCase):
    def test_no_category_keeps_old_behaviour(self):
        self.assertEqual(names(list_items()), ["Bandage", "Grenade", "Medkit", "Pistol Ammo", "Rifle Ammo"])

    def test_filters_by_category(self):
        self.assertEqual(names(list_items(category="Ammo")), ["Pistol Ammo", "Rifle Ammo"])

    def test_category_ignores_case(self):
        self.assertEqual(names(list_items(category="hEALING")), ["Bandage", "Medkit"])

    def test_unknown_category_is_empty(self):
        self.assertEqual(list_items(category="Armor"), [])

    def test_still_hides_empty_stacks(self):
        items = [{"name": "A", "category": "Ammo", "qty": 0}, {"name": "B", "category": "ammo", "qty": 3}]
        self.assertEqual(names(list_items(items, category="AMMO")), ["B"])


if __name__ == "__main__":
    unittest.main()
