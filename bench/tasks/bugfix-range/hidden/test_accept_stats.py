import unittest

from stats import moving_average


class AcceptMovingAverage(unittest.TestCase):
    def test_reported_case(self):
        self.assertEqual(moving_average([1, 2, 3, 4], 2), [1.5, 2.5, 3.5])

    def test_window_equal_to_length(self):
        self.assertEqual(moving_average([2, 4, 6], 3), [4])

    def test_window_one_returns_values(self):
        self.assertEqual(moving_average([5, 7], 1), [5, 7])

    def test_window_longer_than_values(self):
        self.assertEqual(moving_average([1, 2], 3), [])

    def test_window_must_be_positive(self):
        with self.assertRaises(ValueError):
            moving_average([1, 2], 0)


if __name__ == "__main__":
    unittest.main()
