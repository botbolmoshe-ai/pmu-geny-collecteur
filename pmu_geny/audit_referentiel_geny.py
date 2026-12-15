"""Contrôle du rapprochement PMU–Geny sur une copie de pmu-data, sans écriture."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path

from .echeances_production import instant
from .historiques_incrementaux import capture_valide, course_geny_connue, lire
from .identites_chevaux import IndexGeny
from .liaison_chevaux_v22 import nom_normalise


def auditer(cache, now, index=None):
    """Compter par identifiant PMU (ou par nom si l'ID manque), pas par engagement."""
    if index is None:
        index = IndexGeny(cache, observation=now)
    groups = defaultdict(list)
    for path in sorted((cache / 'partants_actuels').glob('????-??-??_R*C*.json')):
        doc = lire(path)
        stamp = instant(doc.get('capture_utc'))
        if doc.get('source') != 'PMU_API_PARTICIPANTS' or not stamp or stamp > now:
            continue
        cid = course_geny_connue(cache, path.stem, observation=now)
        chevaux = doc.get('chevaux', {})
        counts = Counter(nom_normalise(h.get('nom')) for h in chevaux.values())
        for numero, horse in chevaux.items():
            name = horse.get('nom', '')
            key = nom_normalise(name)
            if not key or horse.get('statut_np') == 'NON_PARTANT':
                continue
            age = str(horse.get('age_ans', ''))
            year = int(path.name[:4]) - int(age) if age.isdigit() else None
            pmu = horse.get('id_pmu')
            link, method = index.resoudre(name, cid, numero, nom_repris=counts[key] > 1, annee=year, id_pmu=pmu)
            groups[('PMU', str(pmu)) if pmu else ('NOM', key)].append((name, link.get('id'), method))

    resultat = {}
    captures = {}
    for key, observations in groups.items():
        noms = sorted({name for name, _, _ in observations})
        ids = {ident for _, ident, _ in observations if ident}
        conflict = len(ids) > 1 or any(method == 'NOM_AMBIGU' for _, _, method in observations)
        ident = next(iter(ids)) if len(ids) == 1 and not conflict else None
        if ident and ident not in captures:
            doc = capture_valide(cache, ident)
            stamp = instant((doc or {}).get('extrait_utc'))
            captures[ident] = ('AVEC_RESERVE' if doc.get('tolerance_ecart_unitaire') else 'COMPLET'
                               ) if stamp and stamp <= now else 'A_VERIFIER'
        resultat[':'.join(key)] = {
            'noms': noms, 'engagements': len(observations), 'id_geny': ident,
            'etat': 'AMBIGU' if conflict else captures.get(ident, 'NON_ASSOCIE'),
        }
    return resultat


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--observation', type=instant, default=datetime.now(timezone.utc))
    parser.add_argument('--details', action='store_true')
    args = parser.parse_args()
    rows = auditer(args.cache, args.observation)
    if not rows:
        parser.error('Aucun partant PMU archivé et daté dans le cache')
    result = {'chevaux': len(rows), 'etats': dict(Counter(r['etat'] for r in rows.values()))}
    if args.details:
        result['identites'] = rows
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
