"""Classement LeTrot daté, local et descriptif ; aucune requête fournisseur."""
from collections import Counter
from datetime import timedelta
from .echeances_production import instant, lire
from .liaison_chevaux_v22 import nom_normalise

SOURCE = 'https://www.letrot.com/classements/chevaux'
FRAICHEUR = timedelta(days=14)


def charger(cache, observation):
    """Le dernier relevé complet connu à la date d'observation."""
    dossiers = []
    for path in (cache / 'crack_series').glob('????-??-??.json'):
        doc = lire(path)
        stamp = instant(doc.get('capture_utc'))
        rows = doc.get('chevaux')
        if (doc.get('source') != SOURCE or not stamp or stamp > observation
                or observation - stamp > FRAICHEUR or not isinstance(rows, list)
                or len(rows) != 100 or not all(isinstance(r, dict) for r in rows)):
            continue
        if not all(type(r.get('rang')) is int and type(r.get('points')) is int
                   and r['points'] > 0 and type(r.get('sorties')) is int and r['sorties'] > 0
                   and nom_normalise(r.get('nom')) for r in rows):
            continue
        if {r['rang'] for r in rows} != set(range(1, 101)):
            continue
        noms = Counter(nom_normalise(r['nom']) for r in rows)
        ids = Counter(str(r.get('id_geny') or '') for r in rows)
        index = {(str(r['id_geny']), nom_normalise(r['nom'])): {**r, 'capture_utc': doc['capture_utc']}
                 for r in rows if str(r.get('id_geny') or '').isdigit()
                 and ids[str(r['id_geny'])] == 1 and noms[nom_normalise(r['nom'])] == 1}
        dossiers.append((stamp, index))
    return max(dossiers, key=lambda x: x[0])[1] if dossiers else {}


def pour_cheval(classement, ident, nom):
    return classement.get((str(ident), nom_normalise(nom)))


def indice(row):
    if not row:
        return ''
    return (f"Crack Series LeTrot · rang {row['rang']}/100 · {row['points']} points "
            f"en {row['sorties']} sorties · 12 mois · relevé {row['capture_utc'][:10]} · {SOURCE}")
