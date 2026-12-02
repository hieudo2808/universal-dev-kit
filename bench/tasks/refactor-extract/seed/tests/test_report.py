import unittest

from report import invoice_line


class ReportTests(unittest.TestCase):
    def test_invoice_line(self):
        self.assertEqual(invoice_line("Cà phê", 45000), "Cà phê: 45.000 ₫")


if __name__ == "__main__":
    unittest.main()
