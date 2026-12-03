import pandas as pd
from collections import Counter, defaultdict
from contextlib import closing
import re
import math
import unicodedata


PALLET_EXCEL_COLUMNS = (
    'Nazwa handlowa',
    'ilość na palecie',
    'Stan',
    'Data',
    'Godzina końca palety',
)
QUANTITY_COLUMNS = ('Ilość', 'Ilość (szt./kg)', 'Waga (kg)', 'Waga', 'ilość', 'ilosc')


def require_columns(dataframe, columns, source):
    missing = [column for column in columns if column not in dataframe.columns]
    if missing:
        raise RuntimeError(f"{source} nie zawiera wymaganych kolumn: {', '.join(missing)}")


def find_quantity_column(dataframe, source):
    for candidate in QUANTITY_COLUMNS:
        if candidate in dataframe.columns:
            return candidate
    for column in dataframe.columns:
        if any(term in str(column).lower() for term in ('ilość', 'ilosc', 'waga', 'szt', 'kg')):
            return column
    raise RuntimeError(f"{source} nie zawiera kolumny z ilością lub wagą")


def parse_number(value, source):
    if pd.isna(value) or value is None:
        raise RuntimeError(f"Nieprawidłowa ilość w {source}: wartość jest pusta")
    try:
        if isinstance(value, (int, float)):
            result = float(value)
        else:
            text = re.sub(r'[ \u00a0\u202f]+', ' ', str(value).strip())
            match = re.fullmatch(r'([+-]?(?:[0-9][0-9., ]*|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(?:[^\W\d_]+\.?)?', text)
            if not match:
                raise ValueError()
            mantissa, exponent = re.fullmatch(r'([^eE]+)([eE][+-]?[0-9]+)?', match[1].strip()).groups()
            if ' ' in mantissa:
                if not re.fullmatch(r'[+-]?[0-9]{1,3}(?: [0-9]{3})+(?:[.,][0-9]+)?', mantissa):
                    raise ValueError()
                mantissa = mantissa.replace(' ', '')
            if ',' in mantissa and '.' in mantissa:
                decimal = ',' if mantissa.rfind(',') > mantissa.rfind('.') else '.'
                separator = '.' if decimal == ',' else ','
                integer, fraction = mantissa.rsplit(decimal, 1)
                if not fraction.isdigit() or not re.fullmatch(r'[+-]?[0-9]{1,3}(?:' + re.escape(separator) + r'[0-9]{3})+', integer):
                    raise ValueError()
                mantissa = integer.replace(separator, '') + '.' + fraction
            elif mantissa.count(',') > 1 or mantissa.count('.') > 1:
                separator = ',' if ',' in mantissa else '.'
                if not re.fullmatch(r'[+-]?[0-9]{1,3}(?:' + re.escape(separator) + r'[0-9]{3})+', mantissa):
                    raise ValueError()
                mantissa = mantissa.replace(separator, '')
            else:
                if not re.fullmatch(r'[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)', mantissa):
                    raise ValueError()
                mantissa = mantissa.replace(',', '.')
            result = float(mantissa + (exponent or ''))
        if not math.isfinite(result):
            raise ValueError()
        return result
    except (ValueError, OverflowError):
        raise RuntimeError(f"Nieprawidłowa ilość w {source}: {value!r}") from None


def normalize_unit(value):
    if pd.isna(value):
        return ''
    unit = str(value).strip()
    return {'kg': 'kg', 'szt': 'szt.', 'szt.': 'szt.'}.get(unit.lower(), unit)


def scan_unit(row, quantity_column):
    unit = normalize_unit(row.get('Jednostka', ''))
    if not unit:
        suffix = re.search(r'([^\W\d_]+\.?)\s*$', str(row[quantity_column]).strip())
        unit = normalize_unit(suffix[1]) if suffix else ''
    if not unit and 'kg' in quantity_column.lower():
        unit = 'kg'
    return unit


def read_csv_report(csv_path):
    try:
        report = pd.read_csv(csv_path, sep=';', dtype={'ID': str})
        report['ID'] = report['ID'].fillna('') if 'ID' in report else ''
        return report
    except Exception as error:
        raise RuntimeError(f"Błąd podczas wczytywania pliku CSV ({csv_path}): {error}") from error


def reconcile_inventory(excel_path, csv_path, excel_sheet='palety', loose_matching=False):
    """
    Porównuje raport z inwentaryzacji (CSV) z danymi z systemu kontroli jakości (Excel).

    Przy loose_matching nazwy są porównywane bez wielkości liter i nadmiarowych spacji,
    a skany bez pary są dopasowywane po samej dacie naklejki i wadze (kategoria 'inna_nazwa').

    Zwraca słownik z wynikami:
    {
        'summary': {'total_expected', 'total_scanned', 'matched', 'renamed', 'missing', 'surplus'},
        'records': list of dicts:
            {'Lp', 'Alejka', 'ID', 'Produkt', 'Ilość', 'Data', 'Status', 'Kategoria'}
    }
    """
    try:
        # 1. Wczytanie danych z Excela
        df_ex = pd.read_excel(excel_path, sheet_name=excel_sheet)
        df_ex['Excel_Row'] = df_ex.index + 2
    except Exception as error:
        raise RuntimeError(f"Błąd podczas wczytywania pliku Excel ({excel_path}): {error}") from error

    df_csv = read_csv_report(csv_path)
    require_columns(df_ex, PALLET_EXCEL_COLUMNS, "Arkusz Excel 'palety'")
    require_columns(df_csv, ('Produkt', 'Data naklejki'), 'Raport CSV')

    # Czyszczenie Excela: odrzucamy puste wiersze oraz powtórzone wklejone nagłówki
    df_ex = df_ex.dropna(subset=['Nazwa handlowa', 'ilość na palecie'])
    df_ex = df_ex[df_ex['Nazwa handlowa'].astype(str).str.strip() != 'Nazwa handlowa']
    df_ex = df_ex[df_ex['ilość na palecie'].astype(str).str.strip() != 'ilość na palecie']
    
    # Normalizacja kolumny Stan i odfiltrowanie pozycji 'Wydana'
    df_ex['Stan_clean'] = df_ex['Stan'].astype(str).str.strip().str.lower()
    df_ex_expected = df_ex[df_ex['Stan_clean'] != 'wydana'].copy()

    # Szukanie kolumny z ilością/wagą w CSV (np. 'Ilość', 'Waga (kg)', 'Waga')
    ilosc_col = find_quantity_column(df_csv, 'Raport CSV')

    # Usunięcie stopki (wierszy typu 'Liczba palet;47') - zachowujemy tylko wiersze, gdzie Lp jest liczbą
    if 'Lp' in df_csv.columns:
        df_csv = df_csv[pd.to_numeric(df_csv['Lp'], errors='coerce').notna()]

    # Czyszczenie CSV: odrzucamy puste nazwy / ilości
    df_csv = df_csv.dropna(subset=['Produkt', ilosc_col])

    # Funkcje pomocnicze
    def format_qty(val):
        try:
            f = float(val)
            if f.is_integer():
                return int(f)
            return f
        except Exception:
            return val

    # Funkcje pomocnicze do budowania dokładnego znacznika czasu (YYYY-MM-DD HH:MM)
    def get_ex_dt(row):
        date_value = row.get('Data')
        date = pd.to_datetime(date_value, errors='coerce')
        if pd.isna(date):
            raise RuntimeError(f"Nieprawidłowa data w arkuszu Excel, wiersz {row['Excel_Row']}: {date_value!r}")
        d = date.strftime('%Y-%m-%d')
        t_val = row.get('Godzina końca palety')
        if pd.isna(t_val) or str(t_val).strip() in ('', 'nan'):
            t = '00:00'
        elif hasattr(t_val, 'strftime'):
            t = t_val.strftime('%H:%M')
        else:
            time = pd.to_datetime(str(t_val).strip(), errors='coerce')
            if pd.isna(time):
                raise RuntimeError(f"Nieprawidłowa godzina w arkuszu Excel, wiersz {row['Excel_Row']}: {t_val!r}")
            t = time.strftime('%H:%M')
        return f"{d} {t}".strip()

    def get_csv_dt(row):
        val = row.get('Data naklejki', '')
        dt = pd.to_datetime(val, format='%d.%m.%Y %H:%M', errors='coerce')
        if pd.isna(dt):
            dt = pd.to_datetime(val, format='%Y-%m-%d %H:%M:%S', errors='coerce')
        if pd.isna(dt):
            dt = pd.to_datetime(val, format='%Y-%m-%d %H:%M', errors='coerce')
        if pd.isna(dt):
            dt = pd.to_datetime(val, errors='coerce')
        if pd.isna(dt):
            row_number = row.name + 2
            raise RuntimeError(f"Nieprawidłowa data naklejki w raporcie CSV, wiersz {row_number}: {val!r}")
        return dt.strftime('%Y-%m-%d %H:%M')

    # Normalizacja kluczy do parowania (uwzględniająca dokładną godzinę i minutę oraz samą wartość liczbową)
    df_ex_expected['prod_norm'] = df_ex_expected['Nazwa handlowa'].astype(str).str.strip()
    df_ex_expected['waga_norm'] = df_ex_expected.apply(
        lambda row: parse_number(row['ilość na palecie'], f"arkuszu Excel, wiersz {row['Excel_Row']}"),
        axis=1,
    )
    df_ex_expected['date_norm'] = df_ex_expected.apply(get_ex_dt, axis=1)

    df_csv['prod_norm'] = df_csv['Produkt'].astype(str).str.strip()
    df_csv['waga_norm'] = df_csv.apply(
        lambda row: parse_number(row[ilosc_col], f"raporcie CSV, wiersz {row.name + 2}"),
        axis=1,
    )
    df_csv['date_norm'] = df_csv.apply(get_csv_dt, axis=1)

    ex_list = df_ex_expected.to_dict('records')
    csv_list = df_csv.to_dict('records')

    name_key = (lambda name: ' '.join(name.split()).casefold()) if loose_matching else (lambda name: name)

    def pair(key_of, csv_indices, ex_indices):
        pool = defaultdict(list)
        for idx in ex_indices:
            pool[key_of(ex_list[idx])].append(idx)
        return {ci: pool[key_of(csv_list[ci])].pop(0) for ci in csv_indices if pool.get(key_of(csv_list[ci]))}

    # Parowanie 1-do-1: najpierw po nazwie, wadze i dacie, potem (opcjonalnie) po samej wadze i dacie
    exact = pair(lambda r: (name_key(r['prod_norm']), r['waga_norm'], r['date_norm']), range(len(csv_list)), range(len(ex_list)))
    renamed = {}
    if loose_matching:
        used = set(exact.values())
        renamed = pair(
            lambda r: (r['waga_norm'], r['date_norm']),
            [ci for ci in range(len(csv_list)) if ci not in exact],
            [idx for idx in range(len(ex_list)) if idx not in used],
        )
    matched_ex_indices = set(exact.values()) | set(renamed.values())
    sticker_counts = Counter((r['waga_norm'], r['date_norm']) for r in csv_list)

    records = []

    # 1. Przetwarzanie skanów z magazynu (zgodne oraz nadwyżki)
    for ci, csv_r in enumerate(csv_list):
        alejka_val = str(csv_r.get('Alejka', '')).strip()
        if alejka_val.lower() == 'nan': alejka_val = ''
        prod_val = csv_r['prod_norm']
        if ci in exact:
            status, category = '🟢 Zgodna', 'zgodne'
        elif ci in renamed:
            status, category = '🟠 Zgodna – inna nazwa', 'inna_nazwa'
            prod_val = f"{prod_val} (arkusz: {ex_list[renamed[ci]]['prod_norm']})"
        elif sticker_counts[(csv_r['waga_norm'], csv_r['date_norm'])] > 1:
            status, category = '🟡 Nadwyżka – duplikat skanu', 'nadwyzka'
        else:
            # Zeskanowane na magazynie, ale brak w systemie lub status Wydana
            status, category = '🟡 Nadwyżka', 'nadwyzka'
        records.append({
            'Alejka': alejka_val,
            'ID': csv_r['ID'],
            'Produkt': prod_val,
            'Ilość': format_qty(csv_r['waga_norm']),
            'Data': csv_r['date_norm'],
            'Status': status,
            'Kategoria': category,
        })

    # 2. Przetwarzanie pozycji z Excela, które nie zostały zeskanowane (brakujące)
    for idx, ex_r in enumerate(ex_list):
        if idx not in matched_ex_indices:
            # Alejka oczekiwana według arkusza (kolumna 'alejka' z poprzedniej inwentaryzacji)
            alejka = ex_r.get('alejka')
            records.append({
                'Alejka': '' if pd.isna(alejka) else str(format_qty(alejka)).strip(),
                'Produkt': ex_r['prod_norm'],
                'ID': '',
                'Ilość': format_qty(ex_r['waga_norm']),
                'Data': ex_r['date_norm'],
                'Status': '🔴 Brak w skanach',
                'Kategoria': 'brakujace'
            })

    # Dodanie numeracji Lp
    for i, rec in enumerate(records, 1):
        rec['Lp'] = i

    # Podsumowanie statystyk
    summary = {
        'total_expected': len(ex_list),
        'total_scanned': len(csv_list),
        'matched': len(exact),
        'renamed': len(renamed),
        'missing': len(ex_list) - len(matched_ex_indices),
        'surplus': len(csv_list) - len(matched_ex_indices)
    }

    return {
        'summary': summary,
        'records': records
    }

def reconcile_raw_materials(excel_path, csv_path, excel_sheet='Stan magazynowy surowców'):
    def norm(s):
        # Normalizacja jest świadoma Unicode i składa polskie warianty nazw
        # (np. "ŁÓDŹ" oraz "LODZ") do porównywalnej postaci. Poprzednie
        # [a-z0-9] mogło zwrócić pusty tekst, a potem dzielić przez zero.
        decomposed = unicodedata.normalize('NFKD', str(s).casefold())
        decomposed = decomposed.translate(str.maketrans({'ł': 'l'}))
        return ''.join(ch for ch in decomposed if ch.isalnum())
        
    def format_qty(val):
        try:
            f = float(val)
            if f.is_integer(): return int(f)
            return f
        except Exception: return val

    import openpyxl
    try:
        with closing(openpyxl.load_workbook(excel_path, data_only=True, read_only=True)) as wb:
            ws = wb[excel_sheet]
            ex_items = {}
            for row in ws.iter_rows(min_row=3, min_col=1, max_col=2):
                cell_name = row[0]
                cell_qty = row[1]

                name = str(cell_name.value).strip()
                if name in ['Etykiety wierszy', '(puste)', '0', 'nan', 'Suma końcowa', 'None'] or not name:
                    continue

                # Ignorowanie nagłówków grup (Tabela Przestawna ustawia indent=0 dla grup, indent>0 dla pozycji)
                indent = cell_name.alignment.indent if cell_name.alignment else 0
                if indent == 0:
                    continue

                qty = parse_number(cell_qty.value, f"arkuszu Excel, wiersz {cell_name.row}")

                norm_name = norm(name) or name.casefold()
                if norm_name not in ex_items:
                    ex_items[norm_name] = {'Name': name, 'ExpectedQty': qty, 'ScannedByUnit': defaultdict(float), 'IDs': []}
                else:
                    ex_items[norm_name]['ExpectedQty'] += qty
    except Exception as error:
        raise RuntimeError(f"Błąd podczas wczytywania pliku Excel ({excel_path}): {error}") from error

    if not ex_items:
        raise RuntimeError(
            f"Arkusz Excel '{excel_sheet}' nie zawiera pozycji materiałowych w oczekiwanym układzie"
        )

    df_csv = read_csv_report(csv_path)
    require_columns(df_csv, ('Produkt',), 'Raport CSV')
    ilosc_col = find_quantity_column(df_csv, 'Raport CSV')

    # Usunięcie stopki (wierszy typu 'Liczba palet;47') - zachowujemy tylko wiersze, gdzie Lp jest liczbą
    if 'Lp' in df_csv.columns:
        df_csv = df_csv[pd.to_numeric(df_csv['Lp'], errors='coerce').notna()]

    # Czyszczenie CSV: odrzucamy puste nazwy
    df_csv = df_csv.dropna(subset=['Produkt'])

    import difflib

    def word_key(s):
        # Te same słowa w innej kolejności ("BB MCC 2S" i "MCC 2S BB") dają ten sam klucz
        return ''.join(sorted(norm(word) for word in str(s).split()))

    unmatched_scans = {}
    ambiguous_scans = {}
    totals_by_unit = defaultdict(float)

    def add_scan(target, row, quantity, unit):
        target['ScannedByUnit'][unit] += quantity
        if row['ID']:
            target['IDs'].append(row['ID'])

    def scan_group(groups, key, name):
        return groups.setdefault(key, {'Name': name, 'ExpectedQty': 0.0, 'ScannedByUnit': defaultdict(float), 'IDs': []})

    ex_by_words = {word_key(v['Name']): k for k, v in ex_items.items()}

    for _, row in df_csv.iterrows():
        name = str(row.get('Produkt', '')).strip()
        if not name or name == 'nan': continue
        qty = parse_number(row.get(ilosc_col), f"raporcie CSV, wiersz {row.name + 2}")
        unit = scan_unit(row, ilosc_col)
        totals_by_unit[unit] += qty

        # Numer opakowania z naklejki ("CROSIL (7)") nie jest częścią nazwy materiału
        name = re.sub(r'\s*\(\d+\)$', '', name)
        c_norm = norm(name) or name.casefold()

        # Dokładna zgodność ma zawsze pierwszeństwo przed dopasowaniem
        # przybliżonym. Inaczej krótsza nazwa mogła przegrać remis z dłuższą,
        # np. "P1M22 ..." z "P1M22 ... poza tolerancją".
        exact = c_norm if c_norm in ex_items else ex_by_words.get(word_key(name))
        if exact:
            add_scan(ex_items[exact], row, qty, unit)
            continue

        # Dopasowanie przybliżone: wspólne fragmenty o długości co najmniej 3 znaków muszą pokryć
        # co najmniej 80% krótszej nazwy. Luźne litery rozsiane po długiej nazwie się nie liczą.
        candidates = []
        for e_norm in ex_items:
            if len(c_norm) < 3 or len(e_norm) < 3:
                continue
            blocks = difflib.SequenceMatcher(None, c_norm, e_norm).get_matching_blocks()
            score = sum(b.size for b in blocks if b.size >= 3) / min(len(c_norm), len(e_norm))
            if score >= 0.80:
                candidates.append(((score, -abs(len(c_norm) - len(e_norm))), e_norm))

        candidates.sort(reverse=True)
        if not candidates:
            add_scan(scan_group(unmatched_scans, c_norm, name + ' (Brak w bazie)'), row, qty, unit)
        elif len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            # Remis: nazwa pasuje równie dobrze do kilku materiałów, więc nie zgadujemy
            names = ' / '.join(ex_items[e]['Name'] for rank, e in candidates if rank == candidates[0][0])
            add_scan(scan_group(ambiguous_scans, c_norm, f"{name} (pasuje do: {names})"), row, qty, unit)
        else:
            add_scan(ex_items[candidates[0][1]], row, qty, unit)

    records = []
    for name, item in {**ex_items, **unmatched_scans, **ambiguous_scans}.items():
        by_unit = item['ScannedByUnit']
        mixed = len(by_unit) > 1
        scanned = next(iter(by_unit.values()), 0.0)
        if not mixed and item['ExpectedQty'] == 0 and scanned == 0:
            continue

        if mixed:
            diff = ''
            status = '⚠ Różne jednostki — sprawdź w Excelu'
            category = 'weryfikacja'
            scanned = ', '.join(f"{format_qty(qty)} {unit or '(brak jednostki)'}" for unit, qty in by_unit.items())
        elif name in ambiguous_scans:
            diff = ''
            status, category = '⚠ Niejednoznaczna nazwa — sprawdź', 'weryfikacja'
        else:
            diff = scanned - item['ExpectedQty']
            if name in unmatched_scans:
                status, category = '🟡 Nadwyżka (Nieznane)', 'nadwyzka'
            elif abs(diff) < 0.01:
                status, category = '🟢 Zgodne', 'zgodne'
            elif diff < 0:
                status, category = '🔴 Braki', 'brakujace'
            else:
                status, category = '🟡 Nadwyżka', 'nadwyzka'

        records.append({
            'Produkt': item['Name'],
            'ID': ', '.join(dict.fromkeys(item['IDs'])),
            'Jednostka': ', '.join(unit or '(brak jednostki)' for unit in by_unit),
            'Oczekiwana Ilość': format_qty(item['ExpectedQty']),
            'Zeskanowana Ilość': format_qty(scanned),
            'Różnica': format_qty(diff),
            'Status': status,
            'Kategoria': category,
        })

    records.sort(key=lambda record: str(record['Produkt']).lower())
    for index, record in enumerate(records, 1):
        record['Lp'] = index

    total_scanned = (
        totals_by_unit.get('', 0.0) if not any(totals_by_unit)
        else ', '.join(f"{format_qty(qty)} {unit or '(brak jednostki)'}" for unit, qty in totals_by_unit.items())
    )
    summary = {
        'total_expected': sum(item['ExpectedQty'] for item in ex_items.values()),
        'total_scanned': total_scanned,
        'matched_groups': sum(record['Kategoria'] == 'zgodne' for record in records),
        'missing_groups': sum(record['Kategoria'] == 'brakujace' for record in records),
        'surplus_groups': sum(record['Kategoria'] == 'nadwyzka' for record in records),
        'review_groups': sum(record['Kategoria'] == 'weryfikacja' for record in records),
    }
    return {'summary': summary, 'records': records}
