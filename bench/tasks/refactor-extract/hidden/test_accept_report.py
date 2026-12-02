import unittest
from pathlib import Path

import report
from legacy import legacy_line


class AcceptFormatMoney(unittest.TestCase):
    def test_shared_helper_exists(self):
        self.assertTrue(callable(getattr(report, "format_money", None)))
        self.assertEqual(report.format_money(1234567), "1.234.567 ₫")
        self.assertEqual(report.format_money(-1500), "-1.500 ₫")
        self.assertEqual(report.format_money(0), "0 ₫")

    def test_helpers_no_longer_duplicate_the_format(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count('replace(",", ".")'), 1)

    def test_output_unchanged(self):
        self.assertEqual(report.invoice_line("Cà phê", 45000), "Cà phê: 45.000 ₫")
        self.assertEqual(report.invoice_line("Hoàn tiền", -2500), "Hoàn tiền: -2.500 ₫")
        self.assertEqual(report.summary_line(1234567, 3), "3 hóa đơn, tổng 1.234.567 ₫")
        self.assertEqual(report.summary_line(-10, 1), "1 hóa đơn, tổng -10 ₫")

    def test_legacy_untouched(self):
        self.assertEqual(legacy_line("A", 1000), "A;1.000 ₫")


if __name__ == "__main__":
    unittest.main()
