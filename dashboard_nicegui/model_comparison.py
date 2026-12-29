"""Read-only projection of independently published H-2 models into course views."""
from collections import defaultdict
from datetime import datetime, time
import re
import unicodedata
from zoneinfo import ZoneInfo

PARIS = ZoneInfo('Europe/Paris')
MODELS = {
    'Gradient Boosting': ('ML Gradient Boosting', 'Podiums GB /3', 'Calcul LightGBM (Paris)', 'Statut'),
    'LightGBM': ('ML LightGBM', 'Podiums LightGBM /3', 'Calcul LightGBM (Paris)', 'Statut'),
    'Plackett-Luce': ('ML Plackett-Luce', 'Podiums Plackett-Luce /3', 'Calcul Plackett-Luce (Paris)', 'Statut Plackett-Luce'),
}
COLORS = {'Cotes': '#64748b', 'Direct': '#2563eb', 'ML': '#059669',
          'Gradient Boosting': '#d97706', 'LightGBM': '#9333ea', 'Plackett-Luce': '#db2777'}
LABELS = {'ML': 'ML actif (logistique)', **{name: 'ML ' + name for name in MODELS}}


def day(value):
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value), fmt).date().isoformat()
        except ValueError:
            pass
    return ''


def title(value):
    return ' '.join(re.findall('[A-Z0-9]+', unicodedata.normalize(
        'NFKD', str(value or '').replace('’', "'")).encode('ascii', 'ignore').decode().upper()))


def stamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt.astimezone(PARIS) if dt.tzinfo else None
    except (ValueError, TypeError):
        return None


def local_clock(value, date):
    try:
        t = time.fromisoformat(str(value))
        if t.tzinfo or not date:
            return None
        return datetime.combine(datetime.fromisoformat(date).date(), t, PARIS)
    except (ValueError, TypeError):
        return None


def trio(value):
    v = str(value or '').strip()
    if not re.fullmatch(r'\d+(?:\s*[,–—-]\s*\d+){2}', v):
        return ()
    nums = tuple(map(int, re.findall(r'\d+', v)))
    return nums if len(set(nums)) == 3 and min(nums) > 0 else ()


def comparison_index(rows):
    index = defaultdict(list)
    for row in rows:
        key = (day(row.get('Date')), str(row.get('Course') or '').strip().upper())
        if all(key):
            index[key].append(row)
    # Never choose between duplicate rows.
    return {key: items[0] for key, items in index.items() if len(items) == 1}


def predictions(group, index):
    """Match date, race, title, departure and numbers; never rerank a stored top 3."""
    if not group:
        return {}
    first = group[0]
    key = (day(first.get('Date')), str(first.get('Course R/C') or '').strip().upper())
    row = index.get(key)
    departure = stamp(first.get('Départ (Paris)'))
    if not row or not departure or not title(row.get('Prix')) or title(row.get('Prix')) != title(first.get('Course · Nom PMU')):
        return {}
    scheduled = local_clock(row.get('Départ (Paris)'), key[0])
    photo = local_clock(row.get('Photo H−2'), key[0])
    if not scheduled or not photo or departure.date().isoformat() != key[0]:
        return {}
    try:
        runners = {int(r['N°']): r for r in group}
    except (ValueError, TypeError, KeyError):
        return {}
    if len(runners) != len(group):
        return {}
    out = {}
    for model, (field, _, calc_field, status_field) in MODELS.items():
        numbers = trio(row.get(field))
        calc = local_clock(row.get(calc_field), key[0])
        status = str(row.get(status_field) or '').casefold()
        if (numbers and set(numbers) <= runners.keys() and calc
                and photo <= calc < min(scheduled, departure)):
            prospective = ('mesure prospective' in status and 'hors mesure' not in status
                           and 'tardif' not in status)
            out[model] = {'numbers': numbers, 'names': tuple(str(runners[n].get('Cheval') or '') for n in numbers),
                          'prospective': prospective, 'row': row}
    return out


def enrich_performance(eligible, courses, results, index):
    """Extend already evaluated official courses with verified prospective selections."""
    by_key = defaultdict(list)
    for row in courses:
        by_key[row.get('Clé course (technique)')].append(row)
    official = defaultdict(list)
    for row in results:
        official[row.get('Clé course (technique)')].append(row)
    keys = defaultdict(list)
    for key, group in by_key.items():
        first = group[0]
        keys[(day(first.get('Date')), first.get('Course R/C'), first.get('Hippodrome'))].append(key)
    out = []
    for original in eligible:
        item = {**original, 'selections': dict(original['selections'])}
        matched = keys[(item['date'], item['course'], item['hip'])]
        if len(matched) != 1 or len(official[matched[0]]) != 1 or item.get('jalon') != 'H-2':
            out.append(item)
            continue
        key = matched[0]
        actual = trio(item['arrivee'])
        for model, pick in predictions(by_key[key], index).items():
            if not pick['prospective'] or not actual:
                continue
            row = pick['row']
            stored = str(row.get('Arrivée officielle') or '').strip()
            if stored and trio(stored) != actual:
                continue
            hits = len(set(actual) & set(pick['numbers']))
            score = str(row.get(MODELS[model][1]) if row.get(MODELS[model][1]) is not None else '').strip()
            if score and score != str(hits):
                continue
            item[model] = hits
            item['selections'][model] = pick['numbers']
        out.append(item)
    return out


def samples(rows, methods, common_only=True):
    available = [m for m in methods if any(m in r for r in rows)]
    chosen = [r for r in rows if all(m in r for m in available)] if common_only and available else rows
    return available, chosen
