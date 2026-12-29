"""Read-only performance: compare stored selections, never fabricate forecasts."""
from collections import Counter, defaultdict
from datetime import datetime, timezone

METHODS = ('Cotes', 'Direct', 'ML')
PREFIXES = {'Direct': 'TOP3 direct', 'ML': 'TOP3 ML'}

def stamp(v):
    try:
        d = datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        return d if d.tzinfo else None
    except (ValueError, TypeError):
        return None

def trio(v):
    try:
        ns = tuple(int(x.strip()) for x in str(v).split(','))
        return ns if len(ns) == len(set(ns)) == 3 and min(ns) > 0 else ()
    except (ValueError, TypeError):
        return ()

def number(v):
    try:
        return float(str(v).replace(',', '.'))
    except (ValueError, TypeError):
        return None

def evaluate(results, courses, start, end, hip='Tous', jalon='Tous', now=None, *, disciplines=('TROT_ATTELE',)):
    now = now or datetime.now(timezone.utc)
    by_key = defaultdict(list)
    for row in courses:
        by_key[row.get('Clé course (technique)')].append(row)
    results = list(results)
    counts = Counter(r.get('Clé course (technique)') for r in results)
    out = []
    for r in results:
        key = r.get('Clé course (technique)')
        if not key or counts[key] != 1 or r.get('Évaluation · État') != 'EVALUE':
            continue
        day = key.split('|')[0]
        if not start <= day <= end or (hip != 'Tous' and r.get('Hippodrome') != hip):
            continue
        if jalon != 'Tous' and r.get('Jalon comparé') != jalon:
            continue
        group = by_key.get(key, [])
        if not group or len({x.get('Discipline') for x in group}) != 1 or group[0].get('Discipline') not in disciplines:
            continue
        depart, arrival = stamp(r.get('Départ (Paris)')), stamp(r.get('Arrivée · Vérifiée UTC'))
        actual = trio(r.get('Arrivée · N° officiels'))
        if not actual or not depart or not arrival or not depart < arrival <= now or r.get('État de l’arrivée PMU') != 'ARRIVEE_OFFICIELLE':
            continue
        winner = actual[0]
        podium = set(actual)
        item = {'vainqueur': winner, 'selections': {}, 'date': day, 'course': r.get('Course R/C'), 'hip': r.get('Hippodrome'), 'jalon': r.get('Jalon comparé'), 'arrivee': r.get('Arrivée · N° officiels')}
        for method, prefix in PREFIXES.items():
            selected = trio(r.get(prefix+' · Chevaux'))
            at = stamp(r.get(prefix+' · Heure calcul UTC'))
            hits = number(r.get(prefix+' · Chevaux à l’arrivée (0–3)'))
            matching = number(r.get(prefix+' · Matching (%)'))
            if selected and at and at < depart and hits == len(podium.intersection(selected)) and (matching is None or abs(matching-hits*100/3)<.03):
                if method == 'ML' and 'ENTRAINE' not in str(r.get('ML · Statut','')):
                    continue
                item[method] = int(hits)
                item['selections'][method] = selected
        # Cotes: latest stored predeparture selection; not necessarily same H-3/H-2 timestamp.
        picked = [x for x in group if str(x.get('Cotes · Sélection','')).upper() == 'OUI']
        try:
            ranks = {int(x['Cotes · Rang']) for x in picked}
            nums = {int(x['N°']) for x in picked}
            stamps = {stamp(x.get('Cotes · Relevé UTC')) for x in picked}
            calculated = {stamp(x.get('TOP3 cotes · Calcul UTC')) for x in picked}
            if (len(picked)==3 and ranks=={1,2,3} and len(nums)==3 and min(nums)>0
                    and len(stamps)==len(calculated)==1 and None not in stamps|calculated
                    and max(stamps)<=min(calculated)<depart
                    and all(x.get('Non-partant (NP)') != 'NON_PARTANT' for x in picked)):
                item['Cotes'] = len(nums & podium)
                item['selections']['Cotes'] = tuple(
                    int(x['N°']) for x in sorted(picked, key=lambda x: int(x['Cotes · Rang']))
                )
        except (ValueError, TypeError, KeyError):
            pass
        out.append(item)
    return sorted(out, key=lambda x:(x['date'],x['hip'] or '',x['course'] or ''))

def metrics(rows, method):
    hits = [r[method] for r in rows if method in r]
    n = len(hits)
    return {'n': n, 'mean': sum(hits)/n if n else None,
            'two': 100*sum(h>=2 for h in hits)/n if n else None,
            'three': 100*hits.count(3)/n if n else None,
            'distribution': [hits.count(i) for i in range(4)]}

def common(rows, methods):
    return [r for r in rows if all(m in r for m in methods)]


def winner_metrics(rows, method):
    comparisons = [(r['vainqueur'], r['selections'][method])
                   for r in rows if method in r['selections']]
    return {
        'n': len(comparisons),
        'first': sum(winner == selection[0] for winner, selection in comparisons),
        'top3': sum(winner in selection for winner, selection in comparisons),
    }
