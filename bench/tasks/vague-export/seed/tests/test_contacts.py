import unittest

from contacts import find


class ContactTests(unittest.TestCase):
    def test_find_ignores_case(self):
        self.assertEqual([contact["phone"] for contact in find("bình")], ["0912 345 678"])


if __name__ == "__main__":
    unittest.main()
