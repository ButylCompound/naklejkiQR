import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconciliation import reconcile_raw_materials


class RawMaterialsMatchingTests(unittest.TestCase):
    def compare_units(self, expected, rows):
        with tempfile.TemporaryDirectory() as temp_dir:
            excel_path = Path(temp_dir) / 'expected.xlsx'
            csv_path = Path(temp_dir) / 'scans.csv'
            self._write_expected(excel_path, expected)
            pd.DataFrame(rows).to_csv(csv_path, sep=';', index=False)
            return reconcile_raw_materials(excel_path, csv_path)

    def test_formatted_excel_and_scan_quantities_compare_without_truncation(self):
        result = self.compare_units([('Material', '1.200,5')], [
            {'Lp': 1, 'Produkt': 'Material', 'Ilość': '1,200.5 kg'},
        ])
        self.assertEqual(1, result['summary']['matched_groups'])
        self.assertEqual(0, result['summary']['review_groups'])
        self.assertEqual(0, result['records'][0]['Różnica'])

    def test_mixed_units_cannot_be_added_into_a_false_excel_match(self):
        result = self.compare_units([('Material', 520)], [
            {'Lp': 1, 'Produkt': 'Material', 'Ilość': 500, 'Jednostka': 'kg', 'ID': '00000001'},
            {'Lp': 2, 'Produkt': 'Material', 'Ilość': 20, 'Jednostka': 'szt.', 'ID': '00000002'},
        ])
        record = result['records'][0]
        self.assertEqual(record['Kategoria'], 'weryfikacja')
        self.assertEqual(record['Zeskanowana Ilość'], '500 kg, 20 szt.')
        self.assertEqual(record['Różnica'], '')
        self.assertEqual(record['ID'], '00000001, 00000002')
        self.assertEqual(result['summary']['matched_groups'], 0)
        self.assertEqual(result['summary']['review_groups'], 1)
        self.assertEqual(result['summary']['total_scanned'], '500 kg, 20 szt.')

    def test_unit_aliases_do_not_create_false_mixed_unit_warnings(self):
        for variants, unit in [(('kg', ' KG '), 'kg'), (('szt.', 'SZT'), 'szt.')]:
            with self.subTest(unit=unit):
                result = self.compare_units([('Material', 30)], [
                    {'Lp': 1, 'Produkt': 'Material', 'Ilość': 10, 'Jednostka': variants[0]},
                    {'Lp': 2, 'Produkt': 'Material', 'Ilość': 20, 'Jednostka': variants[1]},
                ])
                self.assertEqual(result['records'][0]['Kategoria'], 'zgodne')
                self.assertEqual(result['records'][0]['Jednostka'], unit)
                self.assertEqual(result['summary']['review_groups'], 0)

    def test_different_materials_with_different_units_compare_separately(self):
        result = self.compare_units([('Weight Material', 500), ('Piece Material', 20)], [
            {'Lp': 1, 'Produkt': 'Weight Material', 'Ilość': 500, 'Jednostka': 'kg'},
            {'Lp': 2, 'Produkt': 'Piece Material', 'Ilość': 20, 'Jednostka': 'szt.'},
        ])
        self.assertEqual(result['summary']['matched_groups'], 2)
        self.assertEqual(result['summary']['review_groups'], 0)
        self.assertEqual(result['summary']['total_scanned'], '500 kg, 20 szt.')

    def test_units_embedded_in_quantities_are_also_kept_separate(self):
        result = self.compare_units([('Material', 30)], [
            {'Lp': 1, 'Produkt': 'Material', 'Ilość': '10 kg'},
            {'Lp': 2, 'Produkt': 'Material', 'Ilość': '20 szt'},
        ])
        self.assertEqual(result['records'][0]['Kategoria'], 'weryfikacja')
        self.assertEqual(result['records'][0]['Zeskanowana Ilość'], '10 kg, 20 szt.')

    def test_unknown_materials_and_missing_units_cannot_hide_mixed_quantities(self):
        for name, units in [('ZZZZ', ('kg', 'szt.')), ('Material', ('kg', ''))]:
            with self.subTest(name=name):
                result = self.compare_units([('Material', 30)], [
                    {'Lp': 1, 'Produkt': name, 'Ilość': 10, 'Jednostka': units[0]},
                    {'Lp': 2, 'Produkt': name, 'Ilość': 20, 'Jednostka': units[1]},
                ])
                self.assertEqual(result['summary']['review_groups'], 1)
                review = next(r for r in result['records'] if r['Kategoria'] == 'weryfikacja')
                self.assertEqual(review['Różnica'], '')

    def test_ids_are_shown_for_exact_fuzzy_and_unknown_groups_without_affecting_matching(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            excel_path = Path(temp_dir) / 'expected.xlsx'
            csv_path = Path(temp_dir) / 'scans.csv'
            self._write_expected(excel_path, [('Raw Material', 30), ('Missing', 5)])
            rows = [
                {'Lp': 1, 'Produkt': 'Raw Material', 'Ilość': 10},
                {'Lp': 2, 'Produkt': 'Raw Material', 'Ilość': 20},
                {'Lp': 3, 'Produkt': 'ZZZZ', 'Ilość': 2},
                {'Lp': 4, 'Produkt': 'ZZZZ', 'Ilość': 3},
                {'Lp': 5, 'Produkt': 'ZZZZ', 'Ilość': 1},
            ]
            pd.DataFrame(rows).to_csv(csv_path, sep=';', index=False)
            legacy = reconcile_raw_materials(excel_path, csv_path)
            for row, label_id in zip(rows, ['00000001', '00000002', 'aB3dE_fG', 'aB3dE_fG', '']):
                row['ID'] = label_id
            pd.DataFrame(rows).to_csv(csv_path, sep=';', index=False)
            recent = reconcile_raw_materials(excel_path, csv_path)
            records = {r['Produkt']: r for r in recent['records']}

            self.assertEqual(records['Raw Material']['ID'], '00000001, 00000002')
            self.assertEqual(records['ZZZZ (Brak w bazie)']['ID'], 'aB3dE_fG')
            self.assertEqual(records['Missing']['ID'], '')
            self.assertEqual(recent['summary'], legacy['summary'])
            self.assertEqual(
                [{k: v for k, v in r.items() if k != 'ID'} for r in recent['records']],
                [{k: v for k, v in r.items() if k != 'ID'} for r in legacy['records']],
            )

    def _write_expected(self, path, items):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Stan magazynowy surowców'
        sheet['A3'] = 'Row Labels'
        sheet['B3'] = 'Quantity'
        for row_number, (name, quantity) in enumerate(items, 4):
            sheet.cell(row=row_number, column=1, value=name).alignment = Alignment(indent=1)
            sheet.cell(row=row_number, column=2, value=quantity)
        workbook.save(path)

    def _write_scans(self, path, items):
        pd.DataFrame(
            [
                {'Lp': index, 'Produkt': name, 'Ilość': quantity}
                for index, (name, quantity) in enumerate(items, 1)
            ]
        ).to_csv(path, sep=';', index=False)

    def compare_names(self, expected, scans):
        with tempfile.TemporaryDirectory() as temp_dir:
            excel_path = Path(temp_dir) / 'expected.xlsx'
            csv_path = Path(temp_dir) / 'scans.csv'
            self._write_expected(excel_path, expected)
            self._write_scans(csv_path, scans)
            result = reconcile_raw_materials(excel_path, csv_path)
            return {r['Produkt']: r for r in result['records']}

    def test_letters_scattered_in_a_long_name_do_not_match(self):
        records = self.compare_names(
            [('Pansil', 252), ('Addforce FA 406', 200), ('Addforce FR APP201 A', 950)],
            [('Papier dwustronnie silikonowany DOLPAP', 2), ('ADDFORCE FA 406', 200)],
        )

        self.assertEqual(records['Pansil']['Zeskanowana Ilość'], 0)
        self.assertIn('Papier dwustronnie silikonowany DOLPAP (Brak w bazie)', records)
        self.assertEqual(records['Addforce FA 406']['Kategoria'], 'zgodne')

    def test_word_order_does_not_matter(self):
        records = self.compare_names([('MCC 2S BB', 30)], [('BB MCC 2S', 10), ('MCC 2S BB', 20)])

        self.assertEqual(records['MCC 2S BB']['Kategoria'], 'zgodne')

    def test_specific_grade_beats_generic_name(self):
        records = self.compare_names(
            [('Bromobutyl', 0), ('Bromobutyl BBK-232', 1620)],
            [('KAUCZUK bromobutylowy BBK-232', 1620)],
        )

        self.assertEqual(records['Bromobutyl BBK-232']['Kategoria'], 'zgodne')

    def test_name_matching_several_materials_equally_goes_to_review(self):
        records = self.compare_names([('BIIR 2828', 10), ('BIIR - 2302', 20)], [('BIIR', 5), ('BIIR', 6)])
        review = records['BIIR (pasuje do: BIIR 2828 / BIIR - 2302)']

        self.assertEqual((review['Zeskanowana Ilość'], review['Kategoria']), (11, 'weryfikacja'))
        self.assertEqual(records['BIIR 2828']['Zeskanowana Ilość'], 0)
        self.assertEqual(records['BIIR - 2302']['Zeskanowana Ilość'], 0)

    def test_exact_name_wins_over_longer_fuzzy_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            excel_path = temp_path / 'expected.xlsx'
            csv_path = temp_path / 'scans.csv'
            short_name = 'P1M22 135/3,0/1100'
            long_name = short_name + ' poza tolerancją'
            self._write_expected(excel_path, [(short_name, 0), (long_name, 100)])
            self._write_scans(csv_path, [(short_name, 25)])

            result = reconcile_raw_materials(excel_path, csv_path)
            records = {record['Produkt']: record for record in result['records']}

            self.assertEqual(records[short_name]['Zeskanowana Ilość'], 25)
            self.assertEqual(records[long_name]['Zeskanowana Ilość'], 0)

    def test_polish_only_name_does_not_crash_or_become_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            excel_path = temp_path / 'expected.xlsx'
            csv_path = temp_path / 'scans.csv'
            self._write_expected(excel_path, [('ABC', 10), ('ĄĘĆ', 5)])
            self._write_scans(csv_path, [('ĄĘĆ', 5)])

            result = reconcile_raw_materials(excel_path, csv_path)
            records = {record['Produkt']: record for record in result['records']}

            self.assertEqual(records['ĄĘĆ']['Zeskanowana Ilość'], 5)
            self.assertEqual(records['ĄĘĆ']['Kategoria'], 'zgodne')

    def test_totals_statuses_duplicate_expected_rows_and_footer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            excel_path = temp_path / 'expected.xlsx'
            csv_path = temp_path / 'scans.csv'
            self._write_expected(excel_path, [
                ('Matched', 40),
                ('Matched', 60),
                ('Missing', 50),
                ('Surplus', 25),
            ])
            pd.DataFrame([
                {'Lp': 1, 'Produkt': 'Matched', 'Ilość': 100},
                {'Lp': 2, 'Produkt': 'Missing', 'Ilość': 20},
                {'Lp': 3, 'Produkt': 'Surplus', 'Ilość': 40},
                {'Lp': 4, 'Produkt': 'Unknown', 'Ilość': 5},
                {'Lp': 'Liczba palet', 'Produkt': 'Footer', 'Ilość': 'invalid'},
            ]).to_csv(csv_path, sep=';', index=False)

            result = reconcile_raw_materials(excel_path, csv_path)
            records = {record['Produkt']: record for record in result['records']}

            self.assertEqual(result['summary'], {
                'total_expected': 175,
                'total_scanned': 165,
                'matched_groups': 1,
                'missing_groups': 1,
                'surplus_groups': 2,
                'review_groups': 0,
            })
            self.assertEqual(records['Matched']['Kategoria'], 'zgodne')
            self.assertEqual(records['Missing']['Różnica'], -30)
            self.assertEqual(records['Surplus']['Różnica'], 15)
            self.assertEqual(records['Unknown (Brak w bazie)']['Zeskanowana Ilość'], 5)
            self.assertEqual([record['Lp'] for record in result['records']], [1, 2, 3, 4])

    def test_alternate_sheet_and_quantity_column_are_supported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            excel_path = temp_path / 'expected.xlsx'
            csv_path = temp_path / 'scans.csv'

            workbook = Workbook()
            sheet = workbook.active
            sheet.title = 'custom'
            sheet['A3'] = 'Row Labels'
            sheet['B3'] = 'Quantity'
            sheet['A4'] = 'Materiał Łódź'
            sheet['A4'].alignment = Alignment(indent=1)
            sheet['B4'] = 10.5
            workbook.save(excel_path)
            pd.DataFrame([
                {'Lp': 1, 'Produkt': 'Material Lodz', 'Waga': '10,5 kg'},
            ]).to_csv(csv_path, sep=';', index=False)

            result = reconcile_raw_materials(excel_path, csv_path, excel_sheet='custom')

            self.assertEqual(result['summary']['matched_groups'], 1)
            self.assertEqual(result['records'][0]['Zeskanowana Ilość'], 10.5)

    def test_difference_below_one_hundredth_is_treated_as_equal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            excel_path = temp_path / 'expected.xlsx'
            csv_path = temp_path / 'scans.csv'
            self._write_expected(excel_path, [('Material', 10)])
            self._write_scans(csv_path, [('Material', 10.005)])

            result = reconcile_raw_materials(excel_path, csv_path)

            self.assertEqual(result['summary']['matched_groups'], 1)
            self.assertEqual(result['records'][0]['Kategoria'], 'zgodne')

    def test_exact_known_name_with_trailing_number_beats_suffix_alias(self):
        records = self.compare_names(
            [('ABC-123', 100), ('ABC', 50)],
            [('ABC-123', 100)],
        )

        self.assertEqual(('zgodne', 100), (records['ABC-123']['Kategoria'], records['ABC-123']['Zeskanowana Ilość']))
        self.assertEqual(('brakujace', 0), (records['ABC']['Kategoria'], records['ABC']['Zeskanowana Ilość']))

    def test_exact_known_name_with_parentheses_is_kept_literal(self):
        records = self.compare_names(
            [('SM (3)', 10), ('SM', 20)],
            [('SM (3)', 10)],
        )

        self.assertEqual(('zgodne', 10), (records['SM (3)']['Kategoria'], records['SM (3)']['Zeskanowana Ilość']))
        self.assertEqual(records['SM']['Zeskanowana Ilość'], 0)

    def test_pa_6_is_never_split_into_pa(self):
        records = self.compare_names(
            [('PA', 5), ('PA 6', 30)],
            [('PA 6', 30)],
        )

        self.assertEqual(('zgodne', 30), (records['PA 6']['Kategoria'], records['PA 6']['Zeskanowana Ilość']))
        self.assertEqual(records['PA']['Zeskanowana Ilość'], 0)

    def test_unknown_scan_with_trailing_number_keeps_original_name(self):
        records = self.compare_names(
            [('Material', 10)],
            [('CROSIL-123', 2), ('NEW MAT 6', 3)],
        )

        self.assertIn('CROSIL-123 (Brak w bazie)', records)
        self.assertEqual(records['CROSIL-123 (Brak w bazie)']['Zeskanowana Ilość'], 2)
        self.assertIn('NEW MAT 6 (Brak w bazie)', records)
        self.assertEqual(records['NEW MAT 6 (Brak w bazie)']['Zeskanowana Ilość'], 3)



if __name__ == '__main__':
    unittest.main()
