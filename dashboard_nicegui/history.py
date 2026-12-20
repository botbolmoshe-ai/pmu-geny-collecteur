"""Read-only historical performance filters, independent of NiceGUI."""
import re
import unicodedata
from datetime import datetime
from functools import lru_cache

FIELDS = {
    'Date': ('date_course_historique', 'Date historique', 'Date'),
    'Cheval': ('Cheval', 'cheval'),
    'Hippodrome': ('Hippodrome', 'hippodrome'),
    'Driver': ('Geny · Driver / Jockey', 'driver_geny', 'Driver / Jockey', 'driver_jockey'),
    'Classement': ('classement', 'Classement'),
    'Discipline': ('Discipline', 'discipline'),
    'Distance (m)': ('Distance (m)', 'distance_m'),
    'Ferrure': ('Ferrure', 'Ferrure · Course du jour', 'ferrure'),
    'Chrono': ('chrono', 'Chrono', 'Geny · Chrono (s/km)'),
    'Cote historique': ('Geny · Cote historique', 'cote_geny_historique'),
    'Allocation (€)': ('Geny · Allocation (€)', 'allocation_geny_eur'),
}

@lru_cache(maxsize=16384)
def norm(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', str(value or '').casefold()) if not unicodedata.combining(c)).split())

@lru_cache(maxsize=16384)
def date_key(value):
    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d/%m/%Y %H:%M', '%d/%m/%y'):
        try:
            return datetime.strptime(str(value).strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return ''

def normalize_rows(rows):
    return [{field: next((str(row[k]) for k in aliases if row.get(k) not in ('', None)), '') for field, aliases in FIELDS.items()} for row in rows]

def rank_number(value):
    match = re.fullmatch(r'(\d+)(?:er|e|eme)?', norm(value))
    return int(match[1]) if match and int(match[1]) > 0 else None

def rank_matches(value, selected):
    if selected == 'Tous':
        return True
    n = rank_number(value)
    if selected == 'Top 3':
        return n is not None and n <= 3
    if selected == 'Top 5':
        return n is not None and n <= 5
    return norm(value) == norm(selected)

def filter_rows(rows, start='', end='', horse='', driver='', hip='Tous', rank='Tous'):
    result = []
    for row in rows:
        day = date_key(row['Date'])
        if (start or end) and (not day or (start and day < start) or (end and day > end)):
            continue
        if norm(horse) not in norm(row['Cheval']) or norm(driver) not in norm(row['Driver']):
            continue
        if hip != 'Tous' and norm(hip) != norm(row['Hippodrome']):
            continue
        if not rank_matches(row['Classement'], rank):
            continue
        result.append(row)
    return sorted(result, key=lambda row: date_key(row['Date']), reverse=True)

def column_a1(index):
    label = ''
    while index >= 0:
        index, rest = divmod(index, 26)
        label = chr(65 + rest) + label
        index -= 1
    return label


def row_blocks(rows, max_gap=4):
    """Regrouper des lignes proches, sans requête par performance."""
    blocks = []
    for row in sorted(set(rows)):
        if not blocks or row - blocks[-1][1] > max_gap:
            blocks.append((row, row))
        else:
            blocks[-1] = (blocks[-1][0], row)
    return blocks
