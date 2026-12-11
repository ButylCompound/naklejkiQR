import typer
import json
import os
import subprocess
import sys
from enum import Enum
from typing import List, Optional

import print_log
from label_generator import LABEL_SIZES, LatexError, TemplateError, generate_pdf, new_label_id
from label_utils import factory_date_needs_warning, normalize_label_date, validate_label_input, validate_lot_allocations
from name_lists import NameLists

CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0

# Force UTF-8 output on Windows to prevent console crash with Polish diacritics
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except AttributeError:
        pass

app = typer.Typer()
STATE_FILE = "state.json"


class Mode(str, Enum):
    production = "production"
    office = "office"
    packs = "packs"


class LabelSize(str, Enum):
    small = "100x60"
    large = "100x150"

def safe_print(text, err=False):
    try:
        typer.echo(text, err=err)
    except UnicodeEncodeError:
        typer.echo(str(text).encode('ascii', 'replace').decode('ascii'), err=err)


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"last_product_name": ""}

def load_lists():
    lists = NameLists()
    try:
        lists.refresh()
    except Exception as error:
        safe_print(lists.status(error), err=True)
    return lists

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)

@app.command()
def create(
    weight: str = typer.Option(..., "--weight", "-w", help="Weight of the product/pallet (e.g., 500)"),
    product_name: str = typer.Option(None, "--name", "-n", help="Product name (defaults to last used)"),
    copies: int = typer.Option(1, "--copies", "-c", help="Number of copies to print"),
    print_job: bool = typer.Option(True, "--print/--no-print", help="Whether to send to printer automatically"),
    printer_name: str = typer.Option("Zebra ZD421", "--printer", "-p", help="Windows printer name for SumatraPDF"),
    date_override: str = typer.Option(None, "--date", "-d", help="Manual date override (e.g., '2023-10-25 12:00:00')"),
    operator: str = typer.Option(None, "--operator", "-o", help="Operator initials (defaults to last used)"),
    template_file: Optional[str] = typer.Option(None, "--template", "-t", help="Template file (defaults to the standard or lot template)"),
    unit: str = typer.Option("kg", "--unit", "-u", help="Unit of measure ('kg' or 'szt.')"),
    mode: Mode = typer.Option(Mode.office, "--mode", help="Production, office or packs"),
    size: LabelSize = typer.Option(LabelSize.small, "--size", help="Sticker size in millimetres"),
    pack_count: Optional[int] = typer.Option(None, "--packs", help="Number of packs; required in packs mode"),
    lots: List[str] = typer.Option(None, "--lot", help="Lot allocation as LOT:COUNT; repeat for each lot"),
):
    """
    Generate and print product or pack QR labels.
    """
    state = load_state()
    
    if not product_name:
        product_name = state.get("last_product_name")
        if not product_name:
            safe_print("Error: No product name provided and no previous name saved.", err=True)
            raise typer.Exit(code=1)
    
    if operator is None:
        operator = state.get("last_operator", "")

    if copies < 1:
        safe_print("Error: Number of copies must be at least 1.", err=True)
        raise typer.Exit(code=1)

    try:
        if mode == Mode.production:
            if not date_override or not date_override.strip():
                raise ValueError('Date and time are required in production mode.')
            if not operator.strip():
                raise ValueError('Operator initials are required in production mode.')
            if size != LabelSize.small:
                raise ValueError('Production mode uses 100x60 mm stickers.')
        if mode != Mode.packs and (pack_count is not None or lots):
            raise ValueError('--packs and --lot require --mode packs.')
        if mode == Mode.packs and (pack_count is None or pack_count < 1):
            raise ValueError('Packs mode requires --packs with a positive integer.')
        product_name, weight, unit, operator = validate_label_input(
            product_name,
            weight,
            unit,
            operator,
        )
        label_date = normalize_label_date(date_override.strip() if date_override else None)
        if mode == Mode.production:
            lists = load_lists()
            listed = NameLists.find(product_name, lists.products + lists.materials)
            if listed is None and not typer.confirm(f'"{product_name}" is not on the product or material list. Continue?'):
                raise typer.Exit(code=1)
            product_name = listed or product_name
        elif mode == Mode.packs:
            listed = NameLists.find(product_name, load_lists().materials)
            if listed is None:
                raise ValueError(f'"{product_name}" is not on the material list.')
            product_name = listed
        label_names = [product_name] * (pack_count if mode == Mode.packs else 1)
        pack_lots = [None] * len(label_names)
        if lots:
            rows = []
            for value in lots:
                if ':' not in value:
                    raise ValueError('Each --lot must use LOT:COUNT, for example LOT-A:3.')
                rows.append(value.rsplit(':', 1))
            allocations = validate_lot_allocations(rows, pack_count)
            pack_lots = [lot for lot, count in allocations for _ in range(count)]
        if mode == Mode.production and factory_date_needs_warning(label_date):
            if not typer.confirm(f'Date {label_date[:10]} is neither today nor yesterday. Continue?'):
                raise typer.Exit(code=1)

        label_size = LABEL_SIZES[0] if size == LabelSize.small else LABEL_SIZES[1]
        for number, (label_name, lot_number) in enumerate(zip(label_names, pack_lots), 1):
            label_id = new_label_id()
            pdf_path = generate_pdf(
                label_name,
                weight,
                operator=operator,
                date_override=label_date,
                unit=unit,
                template_file=template_file or ('sticker_template_lots.tex' if lot_number else 'sticker_template.tex'),
                output_stem=f'output_pack_{number:03d}' if mode == Mode.packs else 'output',
                label_size=label_size,
                label_id=label_id,
                **({'lot_number': lot_number} if lot_number is not None else {}),
            )
            safe_print(f'PDF successfully generated: {pdf_path}')
            if print_job:
                safe_print(f"Sending {copies} copies to printer '{printer_name}'...")
                printed = 0
                try:
                    for _ in range(copies):
                        if not _send_to_printer(pdf_path, printer_name):
                            raise typer.Exit(code=1)
                        printed += 1
                finally:
                    if printed:
                        print_log.record('cli', printer_name, label_name, weight, unit, label_date, operator, label_id, lot_number, printed, label_size)
    except (ValueError, TemplateError, LatexError) as error:
        safe_print(f"Error: {error}", err=True)
        raise typer.Exit(code=1)
    finally:
        if print_job:
            _upload_prints()

    state["last_product_name"] = product_name
    state["last_operator"] = operator
    save_state(state)


def _upload_prints():
    """Send queued print records; unsent ones wait for the next run of any generator in this folder."""
    try:
        waiting = print_log.send_pending(timeout=5)
    except (ValueError, OSError) as error:
        safe_print(f'Print log not sent: {error}', err=True)
        return
    if waiting:
        safe_print(f'{waiting} print record(s) could not be sent yet; they stay queued.', err=True)


def _send_to_printer(pdf_path, printer_name):
    if os.name == 'nt':
        return _print_windows(pdf_path, printer_name)
    if 'microsoft' in os.uname().release.lower():
        return _print_wsl(pdf_path, printer_name)
    safe_print('Error: Auto-printing is only configured for Windows/WSL with SumatraPDF.', err=True)
    return False

def _print_windows(pdf_path, printer_name):
    import glob
    sumatra_paths = glob.glob("SumatraPDF*.exe")
    sumatra_path = sumatra_paths[0] if sumatra_paths else "SumatraPDF.exe"
    
    print_cmd = [sumatra_path, "-print-settings", "shrink,disable-auto-rotation", "-print-to", printer_name, "-silent", pdf_path]
    try:
        subprocess.run(print_cmd, check=True, creationflags=CREATE_NO_WINDOW)
        safe_print("Print job sent successfully!")
        return True
    except FileNotFoundError:
        safe_print("Error: SumatraPDF.exe not found. Please place it in this directory or add it to PATH.", err=True)
        return False
    except Exception as e:
        safe_print(f"Failed to print: {e}", err=True)
        return False

def _print_wsl(pdf_path, printer_name):
    safe_print("WSL Environment Detected.")
    try:
        # Convert WSL path to Windows path for SumatraPDF
        win_path_result = subprocess.run(["wslpath", "-w", pdf_path], capture_output=True, text=True, check=True, creationflags=CREATE_NO_WINDOW)
        win_pdf_path = win_path_result.stdout.strip()
        
        print_cmd = ["SumatraPDF.exe", "-print-settings", "shrink,disable-auto-rotation", "-print-to", printer_name, "-silent", win_pdf_path]
        subprocess.run(print_cmd, check=True, creationflags=CREATE_NO_WINDOW)
        safe_print("Print job sent successfully from WSL!")
        return True
    except FileNotFoundError:
        safe_print("Error: 'SumatraPDF.exe' not found. It must be accessible from WSL (e.g. in your Windows PATH).", err=True)
        return False
    except Exception as e:
        safe_print(f"Failed to print from WSL: {e}", err=True)
        return False

if __name__ == "__main__":
    app()
