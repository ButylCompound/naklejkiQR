# NaklejkiQR

This application generates QR label PDFs with LaTeX and prints them through SumatraPDF on Windows or CUPS on Linux. It provides production, office and numbered-pack GUIs, plus a CLI supporting all three modes.

Each generated label includes a random 8-character URL-safe ID in its QR payload: `name | quantity unit | date | initials | ID`. Initials may be empty. The ID does not appear as printed text; copies of a label share its ID, while generating another label draws a new ID without checking past IDs.

## Requirements
*   **Python 3.8+**
*   **python3-tk**: Required for the GUI on Linux/WSL (`sudo apt install python3-tk`).
*   **pdflatex**: Must be installed and available in your system's PATH. (On Windows, install [MiKTeX](https://miktex.org/); on WSL/Linux, run `sudo apt install texlive-latex-base`).
*   **SumatraPDF**: Used for printing silently on Windows. Download [SumatraPDF.exe](https://www.sumatrapdfreader.org/download-free-pdf-viewer) and place it in this folder, or add it to your Windows PATH.

## Installation
1.  (Optional) Create a virtual environment: `python -m venv .venv` and activate it.
2.  Install dependencies: `pip install -r requirements.txt`

## Usage

You can use either the Graphical User Interface (GUI) or the Command Line Interface (CLI).

### Graphical interfaces

| Version | Launcher | Python entry point | Date and time | Initials | Sticker size |
| --- | --- | --- | --- | --- | --- |
| Production | `run.bat` | `gui.py` | Required; dates outside today/yesterday require confirmation | Required, 2–3 characters | Fixed 100 × 60 mm; no selector |
| Office | `run_office.bat` | `gui_office.py` | Blank uses the system time when generating labels | Optional | 100 × 60 mm or 100 × 150 mm |
| Packs | `run_packs.bat` | `gui_packs.py` | Same as office | Optional | Same as office |

The Windows launchers set up and activate `.venv` before starting the chosen GUI. You can also run the Python entry point directly.

The office and pack versions remember the selected size. Production always uses 100 × 60 mm and preserves the saved office size preference. The larger format rotates the design by 90° and scales it to 150%, centered on the label. Saved PDFs use the selected page size. Print jobs request that size through SumatraPDF without changing Windows printer defaults; the Zebra driver must accept it. Load the matching label roll before printing.

If the form is taller than the window, a vertical scrollbar appears. Use the scrollbar or mouse wheel to reach the remaining controls. Tabbing to a field also scrolls it into view.

### Numbered Packs Interface

For raw-material deliveries consisting of multiple packs, run:

```bash
python gui_packs.py
```

On Windows, double-click `run_packs.bat`. This version adds a pack-count field and creates labels named `Product (1)` through `Product (n)`. The selected label size applies to every pack, both when printing and when saving PDFs. The copies value applies to every pack, so 12 packs and 6 copies produce 72 stickers. The build script creates this version as `GeneratorNaklejek_Paczki.exe`.

Check **Dodaj numery partii** and click **Numery partii…** to enter a lot number and pack count for each lot. The sum must match **Liczba opakowań**; otherwise the app asks you to correct it. **Zatwierdź i drukuj** saves the table and prints, while **Zapisz** saves it for later printing or PDF generation. Pack numbering continues across lots. For example, lots with 3 and 9 packs, with 6 copies each, still produce 72 stickers.

With lots enabled, `sticker_template_lots.tex` adds **Nr partii** between the product name and quantity. Smaller product and quantity text and tighter spacing make room for the new row; the logo retains its original size and position. Both label sizes work. The QR payload gains a sixth field: `name | quantity unit | date | initials | ID | lot`. Labels without lots retain the five-field format. The Android reader must be updated separately to accept the sixth field. Lot entries are kept only while the window is open.

### Command Line Interface (CLI)
Run the CLI application using Python:

```bash
# Office rules apply by default: optional date and initials
python main.py --weight 500 --name "Product XYZ"

# Production rules: date and initials are required; size is fixed
python main.py --mode production --name "Product XYZ" --weight 500 --date "2026-11-12 08:30" --operator QC

# Large office label, with empty initials
python main.py --mode office --name "Product XYZ" --weight 500 --size 100x150 --operator ""

# 12 packs across two lots, 6 copies per pack (72 stickers)
python main.py --mode packs --name "Material" --weight 25 --packs 12 --copies 6 --lot "LOT-A:3" --lot "LOT-B:9" --size 100x150

# Run without printing (just generates the PDF for testing)
python main.py --weight 500 --no-print
```

### Options:
*   `--weight`, `-w`: Required quantity shown on the label.
*   `--name`, `-n`: The product name. If omitted, the last used product name is pulled from `state.json`.
*   `--unit`, `-u`: Unit shown on the label (defaults to `kg`).
*   `--mode`: `production`, `office` (default), or `packs`. Production also asks for confirmation for dates outside today/yesterday.
*   `--size`: `100x60` (default) or `100x150`; production accepts only `100x60`.
*   `--date`, `-d`: Date and time, required for production. Blank uses the system time in office and pack modes.
*   `--operator`, `-o`: Initials, required for production. If omitted, the last used initials are reused; pass `--operator ""` to leave them empty in office/pack modes.
*   `--copies`, `-c`: Copies per label or pack (default 1).
*   `--packs`: Positive pack count, required with `--mode packs`. Packs are numbered from `(1)` through `(n)`.
*   `--lot`: `LOT:COUNT`, repeated per lot. Optional in pack mode; counts must sum to `--packs`. The lot template is selected automatically.
*   `--template`, `-t`: Optional custom LaTeX template.
*   `--printer`, `-p`: The exact name of your Zebra printer as registered in Windows (defaults to "Zebra ZD421").
*   `--print` / `--no-print`: Whether to automatically send the PDF to the printer.

Pack mode uses one date/time for the whole batch and generates `output_pack_001.pdf` through `output_pack_NNN.pdf`. Each pack gets a new QR ID; copies of that pack share the ID. Without `--lot`, the standard template is used. `--no-print` generates the same PDFs without sending print jobs.

### Debian production package

On Debian, run `sh build_deb.sh` to create `dist/generator-naklejek-produkcja.deb`.
Install it with:

```bash
sudo apt install ./dist/generator-naklejek-produkcja.deb
```

The package installs the production GUI and its Python, LaTeX and CUPS dependencies.
Open **Generator naklejek — Produkcja** from the applications menu, or run
`generator-naklejek`. Settings and generated files live in
`~/.local/share/generator-naklejek` (or `$XDG_DATA_HOME/generator-naklejek`).

Configure the USB Zebra printer in CUPS before starting the app. The app lists
CUPS printer queues and submits PDF labels with a 100 × 60 mm paper size,
without scaling or rotation. Printer configuration and a physical test print
are required on each new host.

### Building Windows executables

Run `build.bat` after setting up the environment with a launcher. The script creates these four executables in `dist`:

* `GeneratorNaklejek_Produkcja.exe`
* `GeneratorNaklejek_Biuro.exe`
* `GeneratorNaklejek_Paczki.exe`
* `GeneratorNaklejek_CLI.exe`

Both templates, `logo.png` and SumatraPDF are copied alongside them. The build preserves saved settings and generated PDFs in `dist`, and removes the old `GeneratorNaklejek.exe` build.

## Adding a Logo
Replace `logo.png` to change the logo used by both label templates. For thermal
printing, use a lossless 1-bit black-and-white PNG so dark-gray artwork does not
turn into a dithered pattern. The original `logo.jpg` remains as a source image.

## Tests

On Windows, run `run_tests.bat`. The suite does not send jobs to a printer. If `pdflatex.exe` is in `PATH`, it also compiles a real label with Polish letters and LaTeX special characters.
