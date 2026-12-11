import contextlib
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from typer.testing import CliRunner

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

import gui as generator_gui
import label_generator
import main
import name_lists
import print_log
import label_utils
from label_generator import LatexError, TemplateError, generate_pdf
from label_utils import (
    escape_latex,
    normalize_label_date,
    validate_label_input,
    validate_qr_fields,
    validate_lot_allocations,
    validate_lot_number,
)


PDFLATEX = shutil.which('pdflatex') or (shutil.which('pdflatex.exe') if os.name == 'nt' else None)


class FakeVar:
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class GeneratorTestCase(unittest.TestCase):
    def setUp(self):
        """Print records are checked by their own tests; elsewhere they must not touch disk or the network."""
        self.recorded = patch.object(print_log, 'record').start()
        self.uploaded = patch.object(generator_gui, 'upload_prints').start()
        self.cli_uploaded = patch.object(main, '_upload_prints').start()
        self.addCleanup(patch.stopall)

    @contextlib.contextmanager
    def project_directory(self, production_template=False, template=None):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            if production_template:
                shutil.copy2(PROJECT_DIR / 'sticker_template.tex', root)
                shutil.copy2(PROJECT_DIR / 'sticker_template_lots.tex', root)
                shutil.copy2(PROJECT_DIR / 'logo.png', root)
            elif template is not None:
                (root / 'sticker_template.tex').write_text(template, encoding='utf-8')
            previous = Path.cwd()
            os.chdir(root)
            try:
                yield root
            finally:
                os.chdir(previous)

    @staticmethod
    def successful_pdflatex(tex_path):
        Path(tex_path).with_suffix('.pdf').write_bytes(b'%PDF-1.4\n%%EOF\n')
        return subprocess.CompletedProcess(['pdflatex'], 0, 'ok', '')


class LabelInputTests(GeneratorTestCase):
    def test_lot_allocations_must_match_the_pack_count(self):
        self.assertEqual(validate_lot_allocations([(' A-01 ', ' 3 '), ('B/02', '9')], 12), [('A-01', 3), ('B/02', 9)])
        for rows in ([('A', 11)], [('A', 13)], []):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                validate_lot_allocations(rows, 12)

    def test_lot_rows_reject_missing_numbers_bad_counts_and_qr_separators(self):
        for lot in ('', ' ', 'A|B', 'A\nB', 'A\tB'):
            with self.subTest(lot=lot), self.assertRaisesRegex(ValueError, 'Numer partii'):
                validate_lot_number(lot)
        for count in ('', '0', '-1', '1.5', 'abc'):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, 'Wiersz 1: Liczba opakowań'):
                validate_lot_allocations([('A', count)], 12)

    def test_all_latex_special_characters_are_escaped(self):
        value = '50%_A&B#1${x}~^\\'

        self.assertEqual(
            escape_latex(value),
            r'50\%\_A\&B\#1\$\{x\}\textasciitilde{}\textasciicircum{}\textbackslash{}',
        )

    def test_polish_and_other_safe_characters_are_unchanged(self):
        value = 'Zażółć gęślą jaźń / + - (12) [A] “test”'

        self.assertEqual(escape_latex(value), value)

    def test_separator_is_rejected_in_every_qr_field_with_field_name(self):
        field_sets = [
            (('A|B', '10', 'kg', 'QC'), 'product name'),
            (('AB', '1|0', 'kg', 'QC'), 'quantity'),
            (('AB', '10', 'k|g', 'QC'), 'unit'),
            (('AB', '10', 'kg', 'Q|C'), 'operator'),
        ]

        for fields, field_name in field_sets:
            with self.subTest(fields=fields):
                with self.assertRaisesRegex(ValueError, field_name):
                    validate_qr_fields(*fields)

    def test_valid_inputs_are_trimmed_and_decimal_comma_is_accepted(self):
        result = validate_label_input('  Materiał Łódź  ', ' 12,5 ', 'kg', ' QC ')

        self.assertEqual(result, ('Materiał Łódź', '12,5', 'kg', 'QC'))

    def test_invalid_label_inputs_have_clear_messages(self):
        cases = [
            (('', '10', 'kg', ''), 'Product name is required'),
            (('Name\nNext', '10', 'kg', ''), 'line breaks or tabs'),
            (('Name', '', 'kg', ''), 'Quantity must be a number'),
            (('Name', 'heavy', 'kg', ''), 'Quantity must be a number'),
            (('Name', '0', 'kg', ''), 'greater than zero'),
            (('Name', '-1', 'kg', ''), 'greater than zero'),
            (('Name', 'nan', 'kg', ''), 'greater than zero'),
            (('Name', 'inf', 'kg', ''), 'greater than zero'),
            (('Name', '10', 'litres', ''), "Unit must be 'kg', 'szt.' or empty"),
            (('Name', '10', 'kg', 'Q'), '2 or 3 characters'),
            (('Name', '10', 'kg', 'LONG'), '2 or 3 characters'),
        ]

        for fields, message in cases:
            with self.subTest(fields=fields):
                with self.assertRaisesRegex(ValueError, message):
                    validate_label_input(*fields)

    def test_date_formats_are_normalized_and_invalid_date_is_clear(self):
        self.assertEqual(normalize_label_date('2026-08-25 09:05'), '2026-08-25 09:05')
        self.assertEqual(normalize_label_date('2026-08-25 09:05:59'), '2026-08-25 09:05')
        with self.assertRaisesRegex(ValueError, 'YYYY-MM-DD HH:MM'):
            normalize_label_date('25.08.2026 09:05')


class PdfGenerationTests(GeneratorTestCase):
    def test_shared_android_reader_fixtures_match_generated_payloads(self):
        fixtures = json.loads((PROJECT_DIR.parent / 'contracts' / 'generated-labels.json').read_text(encoding='utf-8'))
        for row in fixtures:
            if 'generator' not in row:
                continue
            with self.subTest(row=row['name']), self.project_directory(production_template=True):
                with (
                    patch.object(label_generator.qrcode, 'QRCode') as qr,
                    patch.object(label_generator, 'compile_pdf', return_value='label.pdf'),
                    patch.object(label_generator.secrets, 'token_urlsafe', return_value=row['labelId']),
                ):
                    generate_pdf(**row['generator'])
                self.assertEqual(row['payload'], qr.return_value.add_data.call_args.args[0])

    def test_lot_is_escaped_on_the_label_and_appended_as_sixth_qr_field(self):
        with self.project_directory(production_template=True):
            with (
                patch.object(label_generator.qrcode, 'QRCode') as qr,
                patch.object(label_generator, 'compile_pdf', return_value='label.pdf') as compile_pdf,
                patch.object(label_generator.secrets, 'token_urlsafe', return_value='aB3dE_fG'),
            ):
                generate_pdf('Material', '25', operator='QC', date_override='2026-11-02 08:00',
                             lot_number='LOT_01&A#5', template_file='sticker_template_lots.tex')

            self.assertEqual(qr.return_value.add_data.call_args.args[0],
                             'Material | 25 kg | 2026-11-02 08:00 | QC | aB3dE_fG | LOT_01&A#5')
            tex = compile_pdf.call_args.args[0]
            self.assertIn(r'LOT\_01\&A\#5', tex)
            self.assertLess(tex.index('Nazwa:'), tex.index('Nr partii:'))
            self.assertLess(tex.index('Nr partii:'), tex.index('Ilość netto:'))

    def test_invalid_lot_cannot_reach_qr_or_pdf_generation(self):
        with patch.object(label_generator.qrcode, 'QRCode') as qr:
            with self.assertRaisesRegex(ValueError, 'Numer partii'):
                generate_pdf('Material', '25', lot_number='A|B')
        qr.assert_not_called()

    def test_qr_contains_a_fresh_short_id_without_printing_it_as_text(self):
        for operator in ('QC', ''):
            with self.subTest(operator=operator), self.project_directory(production_template=True):
                with (
                    patch.object(label_generator.qrcode, 'QRCode') as qr,
                    patch.object(label_generator, 'compile_pdf', return_value='label.pdf') as compile_pdf,
                    patch.object(
                        label_generator.secrets, 'token_urlsafe',
                        wraps=label_generator.secrets.token_urlsafe,
                    ) as token,
                ):
                    for _ in range(2):
                        generate_pdf('Materiał', '12,5', operator=operator, date_override='2026-10-16 08:00')
                        payload = qr.return_value.add_data.call_args.args[0]
                        fields = [field.strip() for field in payload.split('|')]
                        self.assertEqual(fields[:4], ['Materiał', '12,5 kg', '2026-10-16 08:00', operator])
                        self.assertRegex(fields[4], r'^[A-Za-z0-9_-]{8}$')
                        self.assertNotIn(fields[4], compile_pdf.call_args.args[0])
                    self.assertEqual(token.call_count, 2)
                    token.assert_called_with(6)

    def test_gui_and_cli_use_the_shared_generator(self):
        self.assertIs(generator_gui.generate_pdf, label_generator.generate_pdf)
        self.assertIs(main.generate_pdf, label_generator.generate_pdf)

    def test_unusual_characters_are_escaped_in_tex_and_pdf_is_returned(self):
        product = 'Zażółć gęślą jaźń & 50%_A#1${x}~^\\'
        with self.project_directory(production_template=True) as root:
            with patch.object(
                label_generator,
                'run_pdflatex',
                side_effect=self.successful_pdflatex,
            ):
                pdf_path = generate_pdf(
                    product,
                    '12,5',
                    operator='Q#',
                    date_override='2026-08-25 09:05:59',
                    unit='kg',
                )

            tex = (root / 'output.tex').read_text(encoding='utf-8')
            self.assertIn('Zażółć gęślą jaźń', tex)
            self.assertIn(r'\& 50\%\_A\#1\$\{x\}', tex)
            self.assertIn(r'\textasciitilde{}\textasciicircum{}\textbackslash{}', tex)
            self.assertIn(r'12,5 kg', tex)
            self.assertIn(r'Q\#', tex)
            self.assertIn('2026-08-25', tex)
            self.assertIn('09:05', tex)
            self.assertTrue((root / 'output_qr.png').is_file())
            self.assertTrue(Path(pdf_path).samefile(root / 'output.pdf'))

    def test_custom_output_name_with_spaces_is_supported(self):
        template = r'\documentclass{article}\begin{document}<< product_name >>\end{document}'
        with self.project_directory(template=template) as root:
            with patch.object(
                label_generator,
                'run_pdflatex',
                side_effect=self.successful_pdflatex,
            ):
                result = generate_pdf('Name', '10', output_stem='label 01')

            self.assertTrue(Path(result).samefile(root / 'label 01.pdf'))
            self.assertTrue((root / 'label 01.tex').is_file())
            self.assertTrue((root / 'label 01_qr.png').is_file())

    def test_missing_template_has_clear_error(self):
        with self.project_directory():
            with self.assertRaisesRegex(TemplateError, "Template file 'missing.tex' was not found"):
                generate_pdf('Name', '10', template_file='missing.tex')

    def test_invalid_template_syntax_has_clear_error(self):
        with self.project_directory(template='<BLOCK> if product_name </BLOCK>'):
            with self.assertRaisesRegex(TemplateError, "Template file 'sticker_template.tex' is invalid"):
                generate_pdf('Name', '10')

    def test_missing_template_variable_has_clear_error(self):
        with self.project_directory(template='<< unknown_value >>'):
            with self.assertRaisesRegex(TemplateError, 'unknown_value'):
                generate_pdf('Name', '10')

    def test_pdflatex_failure_contains_file_and_compiler_output(self):
        template = r'\documentclass{article}\begin{document}test\end{document}'
        failed = subprocess.CompletedProcess(
            ['pdflatex'],
            1,
            '! Undefined control sequence on line 7.',
            'fatal compile error',
        )
        with self.project_directory(template=template):
            with patch.object(label_generator, 'run_pdflatex', return_value=failed):
                with self.assertRaises(LatexError) as caught:
                    generate_pdf('Name', '10')

        message = str(caught.exception)
        self.assertIn("pdflatex failed while compiling 'output.tex'", message)
        self.assertIn('Undefined control sequence', message)
        self.assertIn('fatal compile error', message)

    def test_success_without_expected_pdf_has_clear_error(self):
        template = r'\documentclass{article}\begin{document}test\end{document}'
        success = subprocess.CompletedProcess(['pdflatex'], 0, 'ok', '')
        with self.project_directory(template=template):
            with patch.object(label_generator, 'run_pdflatex', return_value=success):
                with self.assertRaisesRegex(LatexError, 'did not create the expected PDF'):
                    generate_pdf('Name', '10')

    @unittest.skipUnless(PDFLATEX, 'pdflatex.exe or pdflatex is not available')
    def test_real_pdflatex_compiles_production_template_with_unusual_characters(self):
        with self.project_directory(production_template=True):
            for label_size in label_generator.LABEL_SIZES:
                with self.subTest(label_size=label_size):
                    pdf_path = generate_pdf(
                        'Zażółć & 50%_A#1',
                        '12,5',
                        operator='Q#',
                        date_override='2026-08-25 09:05',
                        label_size=label_size,
                    )

                    pdf = Path(pdf_path)
                    self.assertTrue(pdf.is_file())
                    self.assertGreater(pdf.stat().st_size, 1000)
                    self.assertEqual(pdf.read_bytes()[:4], b'%PDF')

    @unittest.skipUnless(PDFLATEX, 'pdflatex.exe or pdflatex is not available')
    def test_real_pdflatex_compiles_lot_template_at_both_sizes(self):
        with self.project_directory(production_template=True):
            for label_size in label_generator.LABEL_SIZES:
                with self.subTest(label_size=label_size):
                    result = generate_pdf(
                        'MIESZANKA XYZ-123 CZARNA (12)', '1234,5', operator='QC',
                        lot_number='LOT_2026/11&A#5', template_file='sticker_template_lots.tex',
                        date_override='2026-11-02 08:00', label_size=label_size,
                    )
                    self.assertGreater(Path(result).stat().st_size, 1000)


class PdflatexCommandTests(GeneratorTestCase):
    def test_windows_name_is_tried_first(self):
        completed = subprocess.CompletedProcess(['pdflatex.exe'], 0, '', '')
        with patch.object(label_generator.subprocess, 'run', return_value=completed) as run:
            result = label_generator.run_pdflatex('label.tex')

        self.assertIs(result, completed)
        self.assertEqual(run.call_args.args[0][0], 'pdflatex.exe')
        self.assertIn('-halt-on-error', run.call_args.args[0])

    def test_portable_name_is_used_if_windows_name_is_missing(self):
        completed = subprocess.CompletedProcess(['pdflatex'], 0, '', '')
        with patch.object(
            label_generator.subprocess,
            'run',
            side_effect=[FileNotFoundError(), completed],
        ) as run:
            result = label_generator.run_pdflatex('label.tex')

        self.assertIs(result, completed)
        self.assertEqual(run.call_args_list[1].args[0][0], 'pdflatex')

    def test_missing_pdflatex_has_clear_error(self):
        with patch.object(
            label_generator.subprocess,
            'run',
            side_effect=[FileNotFoundError(), FileNotFoundError()],
        ):
            with self.assertRaisesRegex(LatexError, "Neither 'pdflatex.exe' nor 'pdflatex'"):
                label_generator.run_pdflatex('label.tex')


class CliTests(GeneratorTestCase):
    def setUp(self):
        self.runner = CliRunner()

    def invoke(self, arguments, state=None, input=None):
        state = state or {'last_product_name': '', 'last_operator': ''}
        lists = SimpleNamespace(products=['Product'], materials=['Material'])
        with patch.object(main, 'load_state', return_value=state), patch.object(main, 'load_lists', return_value=lists):
            return self.runner.invoke(main.app, arguments, input=input)

    def test_cli_production_requires_date_initials_and_small_size(self):
        cases = [
            ([], 'Date and time are required'),
            (['--date', '2026-11-12 10:00'], 'Operator initials are required'),
            (['--date', '2026-11-12 10:00', '--operator', 'QC', '--size', '100x150'], '100x60 mm'),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments), patch.object(main, 'generate_pdf') as generate:
                result = self.invoke(['--mode', 'production', '--name', 'Product', '--weight', '25', '--no-print', *arguments])
                self.assertEqual(result.exit_code, 1)
                self.assertIn(expected, result.output)
                generate.assert_not_called()

    def test_cli_production_asks_before_using_an_unusual_date(self):
        with patch.object(main, 'generate_pdf') as generate:
            result = self.invoke([
                '--mode', 'production', '--name', 'Product', '--weight', '25',
                '--operator', 'QC', '--date', '2000-01-01 08:00', '--no-print',
            ])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('neither today nor yesterday', result.output)
        generate.assert_not_called()

    def test_cli_production_generates_a_label_with_required_fields(self):
        with (
            patch.object(main, 'factory_date_needs_warning', return_value=False),
            patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(main, 'save_state'),
        ):
            result = self.invoke([
                '--mode', 'production', '--name', 'Product', '--weight', '25',
                '--operator', 'QC', '--date', '2026-11-12 08:00', '--no-print',
            ])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(generate.call_args.kwargs['operator'], 'QC')
        self.assertEqual(generate.call_args.kwargs['date_override'], '2026-11-12 08:00')
        self.assertEqual(generate.call_args.kwargs['label_size'], label_generator.LABEL_SIZES[0])

    def test_cli_stops_the_batch_when_printing_fails(self):
        with (
            patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(main, '_send_to_printer', return_value=False) as print_label,
            patch.object(main, 'save_state') as save_state,
        ):
            result = self.invoke(['--mode', 'packs', '--packs', '12', '--copies', '6', '--name', 'Material', '--weight', '25'])
        self.assertEqual(result.exit_code, 1)
        generate.assert_called_once()
        print_label.assert_called_once()
        save_state.assert_not_called()

    def test_cli_checks_names_against_the_lists_in_production_and_packs(self):
        with (
            patch.object(main, 'factory_date_needs_warning', return_value=False),
            patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(main, 'save_state'),
        ):
            production = ['--mode', 'production', '--weight', '25', '--operator', 'QC', '--date', '2026-11-12 08:00', '--no-print']
            declined = self.invoke([*production, '--name', 'Unlisted'], input='n\n')
            self.assertEqual(declined.exit_code, 1)
            self.assertIn('not on the product or material list', declined.output)
            generate.assert_not_called()
            for typed, listed in (('product', 'Product'), ('MATERIAL', 'Material')):
                self.assertEqual(self.invoke([*production, '--name', typed]).exit_code, 0)
                self.assertEqual(generate.call_args.args[0], listed)
            generate.reset_mock()
            refused = self.invoke(['--mode', 'packs', '--packs', '2', '--name', 'Material (1)', '--weight', '25', '--no-print'])
            self.assertEqual(refused.exit_code, 1)
            self.assertIn('not on the material list', refused.output)
            generate.assert_not_called()

    def test_cli_office_accepts_blank_date_and_initials_at_both_sizes(self):
        for size, expected in zip(('100x60', '100x150'), label_generator.LABEL_SIZES):
            with (
                patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
                patch.object(main, 'save_state'),
                patch.object(label_utils, 'datetime') as clock,
            ):
                clock.now.return_value.strftime.return_value = '2026-11-12 10:00'
                result = self.invoke(['--mode', 'office', '--name', 'Product', '--weight', '25', '--size', size, '--no-print'])
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertEqual(generate.call_args.kwargs['operator'], '')
            self.assertEqual(generate.call_args.kwargs['date_override'], '2026-11-12 10:00')
            self.assertEqual(generate.call_args.kwargs['label_size'], expected)

    def test_cli_packs_allocates_lots_and_prints_copies_per_pack(self):
        with (
            patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(main, '_send_to_printer', return_value=True) as print_label,
            patch.object(main, 'save_state'),
        ):
            result = self.invoke([
                '--mode', 'packs', '--packs', '12', '--copies', '6', '--name', 'Material', '--weight', '25',
                '--size', '100x150', '--lot', 'LOT-A:3', '--lot', 'LOT-B:9',
            ])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(generate.call_count, 12)
        self.assertEqual(print_label.call_count, 72)
        self.assertEqual([call.args[0] for call in generate.call_args_list], ['Material'] * 12)
        self.assertEqual([call.kwargs['lot_number'] for call in generate.call_args_list], ['LOT-A'] * 3 + ['LOT-B'] * 9)
        self.assertEqual(len({call.kwargs['date_override'] for call in generate.call_args_list}), 1)
        self.assertTrue(all(call.kwargs['template_file'] == 'sticker_template_lots.tex' for call in generate.call_args_list))
        self.assertTrue(all(call.kwargs['label_size'] == label_generator.LABEL_SIZES[1] for call in generate.call_args_list))

    def test_cli_rejects_bad_pack_options_before_generating_anything(self):
        cases = [
            (['--packs', '12'], '--mode packs'),
            (['--mode', 'packs'], '--packs with a positive integer'),
            (['--mode', 'packs', '--packs', '0'], 'positive integer'),
            (['--mode', 'packs', '--packs', '12', '--lot', 'LOT-A'], 'LOT:COUNT'),
            (['--mode', 'packs', '--packs', '12', '--lot', 'LOT-A:11'], 'wynosi 11'),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments), patch.object(main, 'generate_pdf') as generate:
                result = self.invoke(['--name', 'Material', '--weight', '25', '--no-print', *arguments])
                self.assertEqual(result.exit_code, 1)
                self.assertIn(expected, result.output)
                generate.assert_not_called()

    def test_cli_packs_without_lots_can_generate_without_printing(self):
        with (
            patch.object(main, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(main, '_send_to_printer') as print_label,
            patch.object(main, 'save_state'),
        ):
            result = self.invoke(['--mode', 'packs', '--packs', '2', '--name', 'Material', '--weight', '25', '--no-print'])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(generate.call_count, 2)
        self.assertNotIn('lot_number', generate.call_args.kwargs)
        self.assertEqual(generate.call_args.kwargs['template_file'], 'sticker_template.tex')
        print_label.assert_not_called()

    def test_invalid_cli_inputs_have_clear_errors(self):
        cases = [
            (['--weight', '10', '--name', ' '], 'Product name is required'),
            (['--weight', 'heavy', '--name', 'Name'], 'Quantity must be a number'),
            (['--weight', '0', '--name', 'Name'], 'greater than zero'),
            (['--weight', '10', '--name', 'Name', '--unit', 'litres'], 'Unit must be'),
            (['--weight', '10', '--name', 'Name', '--operator', 'Q'], '2 or 3 characters'),
            (['--weight', '10', '--name', 'A|B'], 'product name'),
            (['--weight', '10', '--name', 'Name', '--date', '25.08.2026'], 'Date must use'),
            (['--weight', '10', '--name', 'Name', '--copies', '0'], 'at least 1'),
        ]

        with self.project_directory():
            for arguments, message in cases:
                with self.subTest(arguments=arguments):
                    result = self.invoke([*arguments, '--no-print'])
                    self.assertEqual(result.exit_code, 1)
                    self.assertIn('Error:', result.output)
                    self.assertIn(message, result.output)

    def test_missing_name_and_empty_state_has_clear_error(self):
        result = self.invoke(['--weight', '10', '--no-print'])

        self.assertEqual(result.exit_code, 1)
        self.assertIn('No product name provided', result.output)

    def test_template_and_pdflatex_errors_reach_cli(self):
        errors = [
            TemplateError("Template file 'missing.tex' was not found."),
            LatexError("Neither 'pdflatex.exe' nor 'pdflatex' could be run from PATH."),
            LatexError("pdflatex failed while compiling 'output.tex'."),
        ]
        for error in errors:
            with self.subTest(error=error):
                with patch.object(main, 'generate_pdf', side_effect=error):
                    result = self.invoke(['--weight', '10', '--name', 'Name', '--no-print'])
                self.assertEqual(result.exit_code, 1)
                self.assertIn(str(error), result.output)

    def test_successful_cli_preserves_unicode_and_saves_state_after_generation(self):
        with (
            patch.object(main, 'generate_pdf', return_value='output.pdf') as generate,
            patch.object(main, 'save_state') as save_state,
        ):
            result = self.invoke([
                '--weight', '12,5',
                '--name', 'Zażółć & test',
                '--operator', 'Q#',
                '--date', '2026-08-25 09:05',
                '--no-print',
            ])

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(generate.call_args.args[:2], ('Zażółć & test', '12,5'))
        save_state.assert_called_once_with({
            'last_product_name': 'Zażółć & test',
            'last_operator': 'Q#',
        })
        self.assertIn('PDF successfully generated', result.output)


class PackModeTests(GeneratorTestCase):
    @staticmethod
    def app(label_size=label_generator.LABEL_SIZES[0]):
        return SimpleNamespace(
            pack_mode=True,
            production_mode=False,
            name_var=FakeVar('Raw Material'),
            lists=SimpleNamespace(products=[], materials=['Raw Material']),
            weight_var=FakeVar('25'),
            unit_var=FakeVar('kg'),
            operator_var=FakeVar('QC'),
            date_var=FakeVar(''),
            copies_var=FakeVar('6'),
            pack_count_var=FakeVar('12'),
            add_lots_var=FakeVar(False),
            lots=[],
            label_size_var=FakeVar(label_size),
            printer_var=FakeVar('Zebra'),
            status_var=FakeVar('Gotowy.'),
            state={},
            root=SimpleNamespace(update_idletasks=lambda: None),
            weight_entry=SimpleNamespace(focus=lambda: None),
        )

    def test_twelve_packs_and_six_copies_print_seventy_two_labels(self):
        fake_app = self.app()
        with (
            patch.object(generator_gui.messagebox, 'askyesno', return_value=True) as confirm,
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'print_pdf') as print_label,
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=True)

        generated_names = [call.args[0] for call in generate.call_args_list]
        generated_dates = {call.kwargs['date_override'] for call in generate.call_args_list}
        self.assertEqual(generated_names, ['Raw Material'] * 12)
        self.assertEqual(generate.call_args_list[0].kwargs['output_stem'], 'output_pack_001')
        self.assertEqual(generate.call_args_list[-1].kwargs['output_stem'], 'output_pack_012')
        self.assertEqual(len(generated_dates), 1)
        self.assertEqual(generate.call_count, 12)
        self.assertEqual(print_label.call_count, 72)
        self.assertEqual(generate.call_args.kwargs['label_size'], label_generator.LABEL_SIZES[0])
        self.assertTrue(print_label.call_args.kwargs['match_pdf_size'])
        self.assertIn('Łącznie naklejek: 72', confirm.call_args.args[1])
        self.assertIn('Wydrukowano 72 naklejek', fake_app.status_var.get())
        show_error.assert_not_called()

    def test_lot_packs_share_the_material_name_and_multiply_copies_at_both_sizes(self):
        for label_size in label_generator.LABEL_SIZES:
            fake_app = self.app(label_size)
            fake_app.add_lots_var.set(True)
            fake_app.lots = [('A-01', 3), ('B-02', 9)]
            with (
                patch.object(generator_gui.messagebox, 'askyesno', return_value=True),
                patch.object(generator_gui.messagebox, 'showerror') as show_error,
                patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
                patch.object(generator_gui, 'print_pdf') as print_label,
                patch.object(generator_gui, 'save_state'),
            ):
                generator_gui.App._process(fake_app, do_print=True)

            self.assertEqual(generate.call_count, 12)
            self.assertEqual(print_label.call_count, 72)
            self.assertEqual([call.kwargs['lot_number'] for call in generate.call_args_list], ['A-01'] * 3 + ['B-02'] * 9)
            self.assertEqual([call.args[0] for call in generate.call_args_list], ['Raw Material'] * 12)
            self.assertTrue(all(call.kwargs['template_file'] == 'sticker_template_lots.tex' for call in generate.call_args_list))
            self.assertTrue(all(call.kwargs['label_size'] == label_size for call in generate.call_args_list))
            show_error.assert_not_called()

    def test_mismatched_lot_totals_stop_printing_and_pdf_generation(self):
        for do_print in (True, False):
            for lots in ([('A', 11)], [('A', 13)], []):
                with self.subTest(do_print=do_print, lots=lots):
                    fake_app = self.app()
                    fake_app.add_lots_var.set(True)
                    fake_app.lots = lots
                    with (
                        patch.object(generator_gui.messagebox, 'showerror') as show_error,
                        patch.object(generator_gui, 'generate_pdf') as generate,
                        patch.object(generator_gui, 'print_pdf') as print_label,
                    ):
                        generator_gui.App._process(fake_app, do_print=do_print)
                    show_error.assert_called_once()
                    generate.assert_not_called()
                    print_label.assert_not_called()

    def test_unchecked_lots_use_the_original_template(self):
        fake_app = self.app()
        fake_app.lots = [('old lot', 1)]
        with (
            patch.object(generator_gui.messagebox, 'showinfo'),
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=False)
        self.assertEqual(generate.call_count, 12)
        self.assertNotIn('lot_number', generate.call_args.kwargs)
        self.assertNotIn('template_file', generate.call_args.kwargs)
        show_error.assert_not_called()

    def test_lot_dialog_confirmation_prints_without_a_second_prompt(self):
        fake_app = self.app()
        fake_app.add_lots_var.set(True)
        fake_app.lots = [('A', 12)]
        with (
            patch.object(generator_gui.messagebox, 'askyesno') as confirm,
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf'),
            patch.object(generator_gui, 'print_pdf') as print_label,
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=True, print_confirmed=True)
        confirm.assert_not_called()
        print_label.assert_called()
        show_error.assert_not_called()

    def test_both_sizes_apply_to_every_pack_when_printing_or_saving(self):
        for label_size in label_generator.LABEL_SIZES:
            for do_print in (True, False):
                with self.subTest(label_size=label_size, do_print=do_print):
                    fake_app = self.app(label_size)
                    with (
                        patch.object(generator_gui.messagebox, 'askyesno', return_value=True),
                        patch.object(generator_gui.messagebox, 'showinfo'),
                        patch.object(generator_gui.messagebox, 'showerror') as show_error,
                        patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
                        patch.object(generator_gui, 'print_pdf') as print_label,
                        patch.object(generator_gui, 'save_state') as save_state,
                    ):
                        generator_gui.App._process(fake_app, do_print=do_print)

                    self.assertEqual(generate.call_count, 12)
                    self.assertTrue(all(call.kwargs['label_size'] == label_size for call in generate.call_args_list))
                    self.assertEqual(print_label.call_count, 72 if do_print else 0)
                    self.assertTrue(all(call.kwargs['match_pdf_size'] for call in print_label.call_args_list))
                    self.assertEqual(save_state.call_args.args[0]['last_label_size'], label_size)
                    self.assertEqual(save_state.call_args.args[0]['last_pack_count'], 12)
                    show_error.assert_not_called()

    def test_invalid_copy_and_pack_counts_have_clear_errors(self):
        base = {
            'pack_mode': True,
            'production_mode': False,
            'name_var': FakeVar('Raw Material'),
            'lists': SimpleNamespace(products=[], materials=['Raw Material']),
            'weight_var': FakeVar('25'),
            'unit_var': FakeVar('kg'),
            'operator_var': FakeVar('QC'),
            'date_var': FakeVar(''),
            'printer_var': FakeVar('Zebra'),
            'status_var': FakeVar('Gotowy.'),
            'state': {},
            'root': SimpleNamespace(update_idletasks=lambda: None),
            'weight_entry': SimpleNamespace(focus=lambda: None),
        }
        cases = [
            (FakeVar('bad'), FakeVar('1'), 'Liczba kopii'),
            (FakeVar('1'), FakeVar('0'), 'Liczba opakowań'),
        ]
        for copies, packs, message in cases:
            with self.subTest(message=message):
                fake_app = SimpleNamespace(**base, copies_var=copies, pack_count_var=packs)
                with patch.object(generator_gui.messagebox, 'showerror') as show_error:
                    generator_gui.App._process(fake_app, do_print=True)
                self.assertIn(message, show_error.call_args.args[1])


class FactoryModeTests(GeneratorTestCase):
    @staticmethod
    def app(date_value, production_mode=True):
        return SimpleNamespace(
            pack_mode=False,
            production_mode=production_mode,
            name_var=FakeVar('Product'),
            lists=SimpleNamespace(products=['Product'], materials=['Material']),
            weight_var=FakeVar('25'),
            unit_var=FakeVar('kg'),
            operator_var=FakeVar('QC'),
            date_var=FakeVar(date_value),
            copies_var=FakeVar('1'),
            label_size_var=FakeVar(label_generator.LABEL_SIZES[0]),
            printer_var=FakeVar('Zebra'),
            status_var=FakeVar('Gotowy.'),
            state={},
            root=SimpleNamespace(update_idletasks=lambda: None),
            weight_entry=SimpleNamespace(focus=lambda: None),
        )

    def test_date_and_time_are_required(self):
        fake_app = self.app('')
        with (
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf') as generate,
        ):
            generator_gui.App._process(fake_app, do_print=False)

        self.assertIn('Data i czas są wymagane', show_error.call_args.args[1])
        generate.assert_not_called()

    def test_initials_are_required_for_production(self):
        fake_app = self.app('2026-11-12 10:00')
        fake_app.operator_var.set(' ')
        with (
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf') as generate,
        ):
            generator_gui.App._process(fake_app, do_print=False)
        self.assertEqual(show_error.call_args.args[1], 'Inicjały operatora są wymagane!')
        generate.assert_not_called()

    def test_production_always_uses_small_size_and_preserves_office_size_preference(self):
        fake_app = self.app('2026-11-12 10:00')
        fake_app.label_size_var.set(label_generator.LABEL_SIZES[1])
        fake_app.state['last_label_size'] = label_generator.LABEL_SIZES[1]
        with (
            patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'print_pdf'),
            patch.object(generator_gui, 'save_state') as save_state,
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
        ):
            generator_gui.App._process(fake_app, do_print=True)
        self.assertEqual(generate.call_args.kwargs['label_size'], label_generator.LABEL_SIZES[0])
        self.assertEqual(save_state.call_args.args[0]['last_label_size'], label_generator.LABEL_SIZES[1])
        show_error.assert_not_called()

    def test_office_and_packs_allow_empty_initials_and_use_current_time_for_blank_date(self):
        for pack_mode in (False, True):
            fake_app = self.app('', production_mode=False) if not pack_mode else PackModeTests.app()
            fake_app.operator_var.set('')
            with (
                patch.object(label_utils, 'datetime') as clock,
                patch.object(generator_gui.messagebox, 'askyesno', return_value=True),
                patch.object(generator_gui.messagebox, 'showerror') as show_error,
                patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
                patch.object(generator_gui, 'print_pdf'),
                patch.object(generator_gui, 'save_state'),
            ):
                clock.now.return_value.strftime.return_value = '2026-11-12 10:00'
                generator_gui.App._process(fake_app, do_print=True)
            self.assertEqual(generate.call_args.kwargs['operator'], '')
            self.assertEqual(generate.call_args.kwargs['date_override'], '2026-11-12 10:00')
            show_error.assert_not_called()

    def test_empty_quantity_error_is_polish(self):
        fake_app = self.app('2026-09-17 08:00')
        fake_app.weight_var = FakeVar('')
        with (
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
            patch.object(generator_gui, 'generate_pdf') as generate,
        ):
            generator_gui.App._process(fake_app, do_print=False)

        self.assertEqual(show_error.call_args.args[1], 'Ilość netto jest wymagana!')
        generate.assert_not_called()

    def test_shared_errors_are_translated_for_the_gui(self):
        cases = [
            ('Product name is required.', 'Nazwa produktu jest wymagana.'),
            ('Quantity must be greater than zero.', 'Ilość netto musi być większa od zera.'),
            ('Date must use the format YYYY-MM-DD HH:MM or YYYY-MM-DD HH:MM:SS.', 'Data i czas muszą mieć format RRRR-MM-DD GG:MM.'),
            ("The product name cannot contain the '|' character because it is reserved as the QR field separator.", 'Nazwa produktu nie może zawierać znaku „|”, ponieważ oddziela on pola kodu QR.'),
            ("Template file 'missing.tex' was not found.", 'Nie znaleziono pliku szablonu „missing.tex”.'),
            ("Neither 'pdflatex.exe' nor 'pdflatex' could be run from PATH.", 'Nie można uruchomić programu pdflatex. Sprawdź, czy jest dostępny w zmiennej PATH.'),
            ('Błąd drukowania (Windows): returned non-zero exit status 1', 'Nie udało się wysłać pliku PDF do drukarki w systemie Windows.'),
        ]

        for message, expected in cases:
            with self.subTest(message=message):
                self.assertEqual(generator_gui.polish_error_message(Exception(message)), expected)

    def test_only_today_and_yesterday_avoid_warning(self):
        today = date(2026, 9, 17)

        self.assertFalse(generator_gui.factory_date_needs_warning('2026-09-17 08:00', today))
        self.assertFalse(generator_gui.factory_date_needs_warning('2026-09-16 23:59', today))
        self.assertTrue(generator_gui.factory_date_needs_warning('2026-09-15 23:59', today))
        self.assertTrue(generator_gui.factory_date_needs_warning('2026-09-18 00:00', today))

    def test_unusual_date_requires_confirmation(self):
        fake_app = self.app('2000-01-01 08:00')
        with (
            patch.object(generator_gui.messagebox, 'askyesno', return_value=False) as confirm,
            patch.object(generator_gui, 'generate_pdf') as generate,
        ):
            generator_gui.App._process(fake_app, do_print=False)

        self.assertIn('nie jest dzisiejsza ani wczorajsza', confirm.call_args.args[1])
        generate.assert_not_called()

    def test_selected_size_is_used_for_generation_printing_and_saved(self):
        for label_size in label_generator.LABEL_SIZES:
            with self.subTest(label_size=label_size):
                fake_app = self.app('2026-10-16 08:00', production_mode=False)
                fake_app.label_size_var.set(label_size)
                with (
                    patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
                    patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
                    patch.object(generator_gui, 'print_pdf') as print_label,
                    patch.object(generator_gui, 'save_state') as save_state,
                    patch.object(generator_gui.messagebox, 'showerror') as show_error,
                ):
                    generator_gui.App._process(fake_app, do_print=True)

                self.assertEqual(generate.call_args.kwargs['label_size'], label_size)
                print_label.assert_called_once_with('label.pdf', printer_name='Zebra', match_pdf_size=True, label_size=label_size)
                self.assertEqual(save_state.call_args.args[0]['last_label_size'], label_size)
                show_error.assert_not_called()

    def test_selected_size_is_used_when_saving_a_pdf(self):
        fake_app = self.app('2026-10-16 08:00', production_mode=False)
        fake_app.label_size_var.set(label_generator.LABEL_SIZES[1])
        with (
            patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'print_pdf') as print_label,
            patch.object(generator_gui, 'save_state'),
            patch.object(generator_gui.subprocess, 'call'),
            patch.object(generator_gui.os, 'startfile', create=True),
            patch.object(generator_gui.messagebox, 'showerror') as show_error,
        ):
            generator_gui.App._process(fake_app, do_print=False)

        self.assertEqual(generate.call_args.kwargs['label_size'], label_generator.LABEL_SIZES[1])
        print_label.assert_not_called()
        show_error.assert_not_called()


@unittest.skipUnless(os.name == 'nt' or os.environ.get('DISPLAY'), 'No graphical display')
class GuiModeTests(GeneratorTestCase):
    def test_modes_show_the_right_controls_and_ignore_saved_size_for_production(self):
        for mode in ('production', 'office', 'packs'):
            with self.subTest(mode=mode):
                try:
                    root = generator_gui.tk.Tk()
                except generator_gui.tk.TclError as error:
                    self.skipTest(str(error))
                root.withdraw()
                try:
                    with (
                        self.project_directory(),
                        patch.object(generator_gui.App, 'refresh_lists'),
                        patch.object(generator_gui, 'load_state', return_value={'last_label_size': label_generator.LABEL_SIZES[1]}),
                        patch.object(generator_gui, 'get_printers', return_value=['Zebra']),
                    ):
                        app = generator_gui.App(root, mode=mode)
                    root.update_idletasks()
                    widgets = app.form.body.winfo_children()
                    selectors = [widget for widget in widgets
                                 if widget.winfo_class() == 'TCombobox' and tuple(widget['values']) == label_generator.LABEL_SIZES]
                    labels = [widget['text'] for widget in widgets if widget.winfo_class() == 'TLabel']
                    self.assertEqual(len(selectors), 0 if mode == 'production' else 1)
                    self.assertEqual(app.label_size_var.get(), label_generator.LABEL_SIZES[0 if mode == 'production' else 1])
                    self.assertEqual(any('Inicjały operatora (wymagane)' in label for label in labels), mode == 'production')
                    self.assertEqual(any('Data i czas (wymagane' in label for label in labels), mode == 'production')
                    self.assertEqual(hasattr(app, 'pack_count_var'), mode == 'packs')
                    self.assertEqual(hasattr(app, 'lots_btn'), mode == 'packs')
                finally:
                    root.destroy()


class NameListTests(GeneratorTestCase):
    @contextlib.contextmanager
    def server(self, payload):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(payload).encode()
                self.send_response(200 if self.path == '/materials/catalogue' else 404)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_address[1]}'
        finally:
            server.shutdown()
            server.server_close()

    def test_settings_file_is_created_empty_and_addresses_are_server_roots(self):
        with self.project_directory():
            with self.assertRaisesRegex(ValueError, 'Brak adresu serwera w pliku .*settings.ini'):
                name_lists.NameLists().refresh()
            self.assertIn('adres_zapasowy =', Path('settings.ini').read_text(encoding='utf-8'))
            Path('settings.ini').write_text(
                '[serwer]\nadres = http://10.0.0.1:3000/materials/catalogue\nadres_zapasowy = http://10.0.0.1:3000/\n', encoding='utf-8-sig')
            self.assertEqual(name_lists.server_roots(), ['http://10.0.0.1:3000'])
            for content, error in (
                ('[serwer]\nadres = 10.0.0.1:3000\n', 'Nieprawidłowy adres serwera „10.0.0.1:3000”'),
                ('[serwer]\nadres = "http://10.0.0.1:3000"\n', 'Nieprawidłowy adres'),
                ('adres = http://10.0.0.1:3000\n', 'Nie można odczytać pliku'),
            ):
                with self.subTest(content=content):
                    Path('settings.ini').write_text(content, encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, error):
                        name_lists.server_roots()
            Path('settings.ini').write_bytes('# Ąę\n[serwer]\nadres = http://10.0.0.1:3000\n'.encode('cp1250'))
            with self.assertRaisesRegex(ValueError, 'Nie można odczytać pliku'):
                name_lists.server_roots()

    def test_fallback_address_is_used_and_lists_survive_a_lost_connection(self):
        catalogue = {'updatedAt': '2026-12-05T08:00:00Z', 'products': ['Wyrób A'],
                     'materials': [{'id': '65', 'name': 'Kreda'}], 'suppliers': ['Dostawca']}
        with self.project_directory(), self.server(catalogue) as fallback:
            Path('settings.ini').write_text(f'[serwer]\nadres = http://127.0.0.1:9\nadres_zapasowy = {fallback}\n', encoding='utf-8')
            lists = name_lists.NameLists()
            self.assertEqual((lists.products, lists.materials), ([], []))
            self.assertEqual(lists.status(ValueError('brak')), 'Listy nazw niedostępne: brak')
            lists.refresh()
            self.assertEqual((lists.products, lists.materials), (['Wyrób A'], ['Kreda']))

            Path('settings.ini').write_text('[serwer]\nadres = http://127.0.0.1:9\n', encoding='utf-8')
            offline = name_lists.NameLists()
            with self.assertRaises(ConnectionError) as failure:
                offline.refresh()
            self.assertEqual((offline.products, offline.materials), (['Wyrób A'], ['Kreda']))
            self.assertTrue(offline.status(failure.exception).startswith('Brak połączenia z serwerem, listy nazw z '))

    def test_names_match_without_regard_to_case_or_extra_spaces(self):
        self.assertEqual(name_lists.NameLists.find('  kreda   MIELONA ', ['Kreda', 'Kreda mielona']), 'Kreda mielona')
        self.assertIsNone(name_lists.NameLists.find('Kreda (1)', ['Kreda']))

    def test_production_warns_about_names_missing_from_both_lists(self):
        for answer, name, generated in ((False, 'Nieznany', None), (True, 'Nieznany', 'Nieznany'), (None, '  product ', 'Product'), (None, 'MATERIAL', 'Material')):
            with self.subTest(name=name, answer=answer):
                fake_app = FactoryModeTests.app('2026-11-12 08:00')
                fake_app.name_var.set(name)
                with (
                    patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
                    patch.object(generator_gui.messagebox, 'askyesno', return_value=answer) as confirm,
                    patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
                    patch.object(generator_gui, 'print_pdf'),
                    patch.object(generator_gui, 'save_state'),
                ):
                    generator_gui.App._process(fake_app, do_print=True)
                self.assertEqual(confirm.called, answer is not None)
                if answer is not None:
                    self.assertIn('nie ma na liście produktów ani surowców', confirm.call_args.args[1])
                self.assertEqual(generate.call_args.args[0] if generate.called else None, generated)

    def test_packs_refuse_names_missing_from_the_material_list(self):
        for materials, name in ((['Raw Material'], 'Raw Material (1)'), ([], 'Raw Material')):
            with self.subTest(materials=materials):
                fake_app = PackModeTests.app()
                fake_app.lists.materials = materials
                fake_app.name_var.set(name)
                with (
                    patch.object(generator_gui.messagebox, 'showerror') as show_error,
                    patch.object(generator_gui, 'generate_pdf') as generate,
                ):
                    generator_gui.App._process(fake_app, do_print=False)
                self.assertIn('nie ma na liście surowców', show_error.call_args.args[1])
                self.assertEqual('nie została jeszcze pobrana' in show_error.call_args.args[1], not materials)
                generate.assert_not_called()
        fake_app = PackModeTests.app()
        fake_app.name_var.set('raw  material')
        fake_app.pack_count_var.set('2')
        with (
            patch.object(generator_gui.messagebox, 'showinfo'),
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=False)
        self.assertEqual([call.args[0] for call in generate.call_args_list], ['Raw Material'] * 2)

    def test_office_prints_any_name_without_asking(self):
        fake_app = FactoryModeTests.app('', production_mode=False)
        fake_app.name_var.set('Dowolna nazwa')
        with (
            patch.object(generator_gui.messagebox, 'askyesno') as confirm,
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'print_pdf'),
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=True)
        confirm.assert_not_called()
        self.assertEqual(generate.call_args.args[0], 'Dowolna nazwa')

    def test_name_field_completes_and_narrows_the_list_while_typing(self):
        try:
            root = generator_gui.tk.Tk()
        except generator_gui.tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        try:
            box = generator_gui.NameCombobox(root)
            box.set_choices(['Kaolin', 'Kreda', 'Kreda mielona', 'Talk'])
            box.insert(0, 'kr')
            box._typed(SimpleNamespace(keysym='r', char='r'))
            self.assertEqual(box.get(), 'Kreda')
            self.assertEqual(box.selection_get(), 'eda')
            self.assertEqual(list(box['values']), ['Kreda', 'Kreda mielona'])
            box.delete(0, 'end')
            box.insert(0, 'mielona')
            box._typed(SimpleNamespace(keysym='a', char='a'))
            self.assertEqual(box.get(), 'mielona')
            self.assertEqual(list(box['values']), ['Kreda mielona'])
        finally:
            root.destroy()

    def test_office_and_production_offer_both_lists_and_packs_only_materials(self):
        lists = SimpleNamespace(products=['Wyrób', 'Kreda'], materials=['kreda', 'Akryl'])
        for production in (False, True):
            self.assertEqual(generator_gui.App.choices(SimpleNamespace(production_mode=production, pack_mode=False, lists=lists)), ['Akryl', 'Kreda', 'Wyrób'])
        self.assertEqual(generator_gui.App.choices(SimpleNamespace(production_mode=False, pack_mode=True, lists=lists)), ['kreda', 'Akryl'])


@unittest.skipIf(os.name == 'nt', 'Native CUPS printing tests')
class LinuxPrintingTests(GeneratorTestCase):
    def setUp(self):
        patcher = patch.object(generator_gui.os, 'uname', return_value=SimpleNamespace(release='Linux'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_discovers_cups_queues_without_inventing_a_printer(self):
        with patch.object(generator_gui.subprocess, 'check_output', return_value='Zebra_ZD421\nOther\n'):
            self.assertEqual(generator_gui.get_printers(), ['Zebra_ZD421', 'Other'])
        with patch.object(generator_gui.subprocess, 'check_output', return_value=''):
            self.assertEqual(generator_gui.get_printers(), [])

    def test_prints_the_selected_size_without_scaling_or_rotation(self):
        for size, media in zip(label_generator.LABEL_SIZES, ('100x60', '100x150')):
            with self.subTest(size=size), patch.object(generator_gui.subprocess, 'run') as run:
                generator_gui.print_pdf('/tmp/label.pdf', 'Zebra_ZD421', match_pdf_size=True, label_size=size)
                command = run.call_args.args[0]
                self.assertEqual(command[:3], ['lp', '-d', 'Zebra_ZD421'])
                self.assertIn(f'media=Custom.{media}mm', command)
                self.assertIn('orientation-requested=3', command)
                self.assertIn('fit-to-page=false', command)
                self.assertEqual(command[-1], '/tmp/label.pdf')
                self.assertTrue(run.call_args.kwargs['check'])

    def test_rejects_a_missing_printer_before_submitting_a_job(self):
        with patch.object(generator_gui.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'wybierz drukarkę'):
                generator_gui.print_pdf('/tmp/label.pdf', '')
            run.assert_not_called()

    def test_cups_failure_is_reported_instead_of_claiming_success(self):
        error = subprocess.CalledProcessError(1, ['lp'], stderr='Printer unavailable')
        with patch.object(generator_gui.subprocess, 'run', side_effect=error):
            with self.assertRaisesRegex(RuntimeError, 'Printer unavailable'):
                generator_gui.print_pdf('/tmp/label.pdf', 'Zebra_ZD421')


class PrintingTests(GeneratorTestCase):
    def test_factory_windows_printing_uses_pdf_paper_size_without_forcing_landscape(self):
        with (
            patch.object(generator_gui.os, 'name', 'nt'),
            patch.object(generator_gui.subprocess, 'run') as run,
        ):
            generator_gui.print_pdf('label.pdf', 'Zebra', match_pdf_size=True)

        command = run.call_args.args[0]
        self.assertEqual(command[command.index('-print-settings') + 1], 'shrink,disable-auto-rotation')
        self.assertIn('Zebra', command)

    def test_default_windows_printing_uses_landscape(self):
        with (
            patch.object(generator_gui.os, 'name', 'nt'),
            patch.object(generator_gui.subprocess, 'run') as run,
        ):
            generator_gui.print_pdf('label.pdf', 'Zebra')

        command = run.call_args.args[0]
        self.assertEqual(command[command.index('-print-settings') + 1], 'shrink,landscape')

    @unittest.skipIf(os.name == 'nt', 'WSL-specific command test')
    def test_factory_wsl_printing_uses_pdf_size_and_windows_path(self):
        with (
            patch.object(generator_gui.os, 'uname', return_value=SimpleNamespace(release='microsoft')),
            patch.object(generator_gui.subprocess, 'run') as run,
        ):
            run.return_value.stdout = 'C:\\labels\\label.pdf\n'
            generator_gui.print_pdf('/mnt/c/labels/label.pdf', 'Zebra', match_pdf_size=True)

        command = run.call_args.args[0]
        self.assertEqual(command[command.index('-print-settings') + 1], 'shrink,disable-auto-rotation')
        self.assertEqual(command[-1], 'C:\\labels\\label.pdf')

    def test_windows_print_failure_is_returned_to_caller(self):
        with patch.object(
            main.subprocess,
            'run',
            side_effect=subprocess.CalledProcessError(1, ['SumatraPDF.exe']),
        ):
            self.assertFalse(main._print_windows('label.pdf', 'Zebra'))

    def test_windows_print_success_is_returned_to_caller(self):
        with patch.object(main.subprocess, 'run'):
            self.assertTrue(main._print_windows('label.pdf', 'Zebra'))

    @unittest.skipUnless(shutil.which('zsh'), 'zsh is not available')
    def test_batch_script_stops_and_reports_failure(self):
        script_path = PROJECT_DIR / 'print_batch.zsh'
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            (temp_path / 'dist').mkdir()
            (temp_path / 'do_wydruku.csv').write_text(
                'Nazwa,Data,Waga,Operator,Kopie\nProduct,2026-08-13 10:00,10,QC,1\n',
                encoding='utf-8',
            )
            fake_exe = temp_path / 'dist' / 'GeneratorNaklejek_CLI.exe'
            fake_exe.write_text('#!/bin/sh\nexit 1\n', encoding='utf-8')
            fake_exe.chmod(0o755)

            result = subprocess.run(
                ['zsh', str(script_path), '-d', '0'],
                cwd=temp_path,
                capture_output=True,
                text=True,
            )

        self.assertEqual(result.returncode, 1)
        self.assertIn('Pomyślnie wydrukowano etykiety dla 0 palet', result.stdout)


if __name__ == '__main__':
    unittest.main()


class PrintLogTests(GeneratorTestCase):
    @contextlib.contextmanager
    def receiver(self, refuse=()):
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                entry = json.loads(body)
                received.append((self.path, self.headers['X-Content-SHA256'], entry))
                self.send_response(422 if entry['name'] in refuse else 201)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f'http://127.0.0.1:{server.server_address[1]}', received
        finally:
            server.shutdown()
            server.server_close()

    def queue(self, *names):
        for number, name in enumerate(names):
            print_log.record('packs', 'Zebra', name, '25', 'kg', '2026-12-11 09:00', '', f'abcdefg{number}', 'LOT-1', 2, label_generator.LABEL_SIZES[0])

    def setUp(self):
        """These tests exercise the real queue and uploads."""

    def test_entries_wait_offline_then_upload_once_with_a_checksum(self):
        with self.project_directory():
            Path('settings.ini').write_text('[serwer]\nadres = http://127.0.0.1:9\n', encoding='utf-8')
            self.queue('Kreda', 'Talk')
            self.assertEqual(len(print_log.pending()), 2)
            self.assertEqual(print_log.send_pending(timeout=2), 2)
            with self.receiver() as (address, received):
                Path('settings.ini').write_text(f'[serwer]\nadres = http://127.0.0.1:9\nadres_zapasowy = {address}\n', encoding='utf-8')
                self.assertEqual(print_log.send_pending(timeout=2), 0)
            self.assertEqual(print_log.pending(), [])
            self.assertEqual([entry['name'] for _, _, entry in received], ['Kreda', 'Talk'])
            path, checksum, entry = received[0]
            self.assertRegex(path, r'^/materials/label-prints/[0-9a-f-]{36}$')
            self.assertEqual(checksum, hashlib.sha256(json.dumps(entry, ensure_ascii=False).encode()).hexdigest())
            self.assertEqual({key: entry[key] for key in ('variant', 'printer', 'quantity', 'unit', 'labelDate', 'operator', 'lot', 'copies', 'labelSize')},
                             {'variant': 'paczki', 'printer': 'Zebra', 'quantity': '25', 'unit': 'kg', 'labelDate': '2026-12-11 09:00', 'operator': '', 'lot': 'LOT-1', 'copies': 2, 'labelSize': '100x60'})

    def test_a_refused_entry_is_set_aside_without_blocking_the_rest(self):
        with self.project_directory(), self.receiver(refuse=('Zła',)) as (address, received):
            Path('settings.ini').write_text(f'[serwer]\nadres = {address}\n', encoding='utf-8')
            self.queue('Zła', 'Dobra')
            self.assertEqual(print_log.send_pending(timeout=2), 0)
            self.assertEqual(len(received), 2)
            self.assertEqual(len(list(Path(print_log.QUEUE_DIR).glob('*.rejected'))), 1)

    def test_missing_server_address_keeps_entries_queued(self):
        with self.project_directory():
            self.queue('Kreda')
            with self.assertRaisesRegex(ValueError, 'Brak adresu serwera'):
                print_log.send_pending()
            self.assertEqual(len(print_log.pending()), 1)


class PrintRecordTests(GeneratorTestCase):
    def test_gui_records_each_printed_label_with_its_qr_id_and_copies(self):
        fake_app = PackModeTests.app()
        fake_app.copies_var.set('3'); fake_app.pack_count_var.set('2')
        fake_app.add_lots_var.set(True); fake_app.lots = [('LOT-A', '1'), ('LOT-B', '1')]
        with (
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf') as generate,
            patch.object(generator_gui, 'print_pdf'),
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=True, print_confirmed=True)
        ids = [call.kwargs['label_id'] for call in generate.call_args_list]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual([call.args for call in self.recorded.call_args_list], [
            ('packs', 'Zebra', 'Raw Material', '25', 'kg', generate.call_args_list[0].kwargs['date_override'], 'QC', ids[0], 'LOT-A', 3, label_generator.LABEL_SIZES[0]),
            ('packs', 'Zebra', 'Raw Material', '25', 'kg', generate.call_args_list[1].kwargs['date_override'], 'QC', ids[1], 'LOT-B', 3, label_generator.LABEL_SIZES[0]),
        ])
        self.uploaded.assert_called_once()

    def test_gui_records_only_the_copies_printed_before_an_error_and_nothing_for_pdfs(self):
        fake_app = FactoryModeTests.app('2026-11-12 08:00')
        fake_app.copies_var.set('3')
        with (
            patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf'),
            patch.object(generator_gui, 'print_pdf', side_effect=[None, RuntimeError('Brak papieru')]),
            patch.object(generator_gui.messagebox, 'showerror'),
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=True)
        self.assertEqual(self.recorded.call_args.args[0], 'production')
        self.assertEqual(self.recorded.call_args.args[9], 1)
        self.uploaded.assert_called_once()
        self.recorded.reset_mock()
        with (
            patch.object(generator_gui, 'factory_date_needs_warning', return_value=False),
            patch.object(generator_gui, 'generate_pdf', return_value='label.pdf'),
            patch.object(generator_gui.os, 'startfile', create=True),
            patch.object(generator_gui.subprocess, 'call'),
            patch.object(generator_gui, 'save_state'),
        ):
            generator_gui.App._process(fake_app, do_print=False)
        self.recorded.assert_not_called()

    def test_cli_records_printed_copies_and_uploads_at_the_end(self):
        with (
            patch.object(main, 'generate_pdf', return_value='label.pdf'),
            patch.object(main, '_send_to_printer', return_value=True),
            patch.object(main, 'save_state'),
        ):
            result = CliRunner().invoke(main.app, ['--name', 'Kreda', '--weight', '25', '--copies', '2', '--printer', 'Zebra'])
        self.assertEqual(result.exit_code, 0, result.output)
        args = self.recorded.call_args.args
        self.assertEqual((args[0], args[1], args[2], args[9]), ('cli', 'Zebra', 'Kreda', 2))
        self.cli_uploaded.assert_called_once()
