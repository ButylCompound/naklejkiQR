import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reconciliation import parse_number, scan_unit


class ParseNumberTests(unittest.TestCase):
    def test_grouped_polish_and_english_quantities_keep_the_full_value(self):
        for text in ('1.200,5', '1 200,5', '1\u00a0200,5', '1\u202f200,5', '1,200.5', '1 200.5',
                     '1.200,5 kg', '1,200.5 szt.'):
            with self.subTest(text=text):
                self.assertEqual(1200.5, parse_number(text, 'test'))
        for text in ('1.234.567,89', '1,234,567.89', '1 234 567,89'):
            self.assertEqual(1234567.89, parse_number(text, 'test'))
        for text in ('1.200.000', '1,200,000'):
            self.assertEqual(1200000, parse_number(text, 'test'))

    def test_plain_decimals_signs_and_numeric_cells_stay_supported(self):
        for text, expected in [('0,125', .125), ('1.200', 1.2), ('12.', 12), (',5', .5),
                               ('-1 200,5', -1200.5), ('+12,5 kg', 12.5), ('1e3', 1000),
                               ('1.25e-3', .00125), (25, 25), (25.5, 25.5)]:
            self.assertEqual(expected, parse_number(text, 'test'))

    def test_malformed_quantities_are_rejected_instead_of_truncated(self):
        for value in ('1 20,5', '12.34,5', '1.2.3', 'abc123', '1,2.3', '10 kg 20',
                      '1,234.5.6', '', 'NaN', 'Infinity', '1e999', float('inf')):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                parse_number(value, 'test')

    def test_units_are_read_after_the_entire_formatted_quantity(self):
        for text, unit in [('1 200,5 kg', 'kg'), ('1.200,5 KG', 'kg'), ('1,200.5 szt.', 'szt.')]:
            self.assertEqual(unit, scan_unit({'Ilość': text}, 'Ilość'))
