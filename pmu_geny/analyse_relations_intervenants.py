"""Rejeu descriptif des relations PMU ; lecture seule, sans réseau ni score actif.

python -m pmu_geny.analyse_relations_intervenants --cache ... --arrete 2026-12-28T12:00:00+00:00
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path

from .relations_intervenants import Rapprochement, relations
from .liaison_chevaux_v22 import nom_normalise

FIELDS = ('driver_jockey', 'entraineur', 'proprietaire')
SAME = ('LIBELLE_IDENTIQUE', 'ALIAS_UNIQUE')


def instant(value):
    try:
        d = datetime.fromisoformat(value)
        return d if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def chiffres(c):
    n = c['sorties']
    return {**dict(c), 'taux_podium': c['podiums']/n if n else None,
            'taux_victoire': c['victoires']/n if n else None}


def compter(c, rang, podium):
    c['sorties'] += 1
    c['podiums'] += rang in podium
    c['victoires'] += rang == podium[0]


def audit(cache, arrete):
    archive = []
    programmes = {}
    rejets = Counter()
    for path in (cache/'partants_actuels').glob('*.json'):
        if '_' not in path.stem:
            continue
        jour, code = path.stem.split('_', 1)
        if jour not in programmes:
            p = load(cache/'sources_pmu'/f'programme_{jour}.json')
            programmes[jour] = {c['code']: c for c in p.get('inventaire_reunions', p.get('programme', []))
                                if c.get('code')}
        course = programmes[jour].get(code, {})
        if course.get('discipline') != 'TROT_ATTELE':
            continue
        p = load(path)
        a = load(cache/'arrivees'/path.name)
        capture, depart, arrivee = map(instant, (p.get('capture_utc'), course.get('depart'), a.get('verifie_utc')))
        podium = a.get('podium_definitif_pmu', [])
        if (p.get('date'), p.get('course'), a.get('date'), a.get('course')) != (jour, code, jour, code):
            rejets['identite_course'] += 1
            continue
        if not (capture and depart and arrivee and capture < depart < arrivee <= arrete):
            rejets['chronologie_non_attestee'] += 1
            continue
        if (p.get('source') != 'PMU_API_PARTICIPANTS' or a.get('source') != 'PMU_API_PARTICIPANTS'
                or not isinstance(podium, list) or len(podium) != 3 or len(set(podium)) != 3):
            rejets['podium_ou_source_non_atteste'] += 1
            continue
        if not isinstance(p.get('chevaux'), dict):
            rejets['liste_absente'] += 1
            continue
        archive.append((capture, path.stem, p, a))
    rapprochement = Rapprochement()
    globales = defaultdict(Counter)
    drivers = defaultdict(lambda: defaultdict(Counter))
    dossiers = set()
    for capture, course, p, a in sorted(archive):
        # Aucune information d'identité issue d'une observation future n'est utilisée.
        for h in p['chevaux'].values():
            for field in FIELDS:
                rapprochement.ajouter(h.get(field))
        for raw, h in p['chevaux'].items():
            if not raw.isdigit() or a.get('statuts_participation', {}).get(raw) != 'PARTANT':
                continue
            nom = nom_normalise(h.get('nom') or '')
            if not nom or nom != nom_normalise(a.get('noms_pmu', {}).get(raw) or ''):
                continue
            numero = int(raw)
            dossiers.add(course)
            for role, etat in relations(h, rapprochement).items():
                compter(globales[role, etat], numero, a['podium_definitif_pmu'])
                driver = rapprochement.cle(h.get('driver_jockey'))
                if driver and role == 'driver_entraineur':
                    if etat in SAME:
                        compter(drivers[driver]['meme'], numero, a['podium_definitif_pmu'])
                    elif etat == 'DISTINCT':
                        compter(drivers[driver]['distinct'], numero, a['podium_definitif_pmu'])
    comparaison = []
    for driver, roles in drivers.items():
        if min(roles['meme']['sorties'], roles['distinct']['sorties']) >= 5:
            comparaison.append({'libelle_normalise': ' '.join(driver[1]) if driver[0]=='complet' else
                                '.'.join(driver[1]) + '. ' + ' '.join(driver[2]),
                                **{k: chiffres(v) for k,v in roles.items()}})
    return {'arrete_utc': arrete.isoformat(), 'courses_lues': len(archive),
            'courses_exploitables': len(dossiers), 'rejets_course': dict(rejets),
            'relations': {role: {etat: chiffres(c) for (r, etat), c in globales.items() if r == role}
                          for role in sorted({r for r, _ in globales})},
            'drivers_avec_recul_des_deux_cotes': comparaison,
            'note': 'Statistique descriptive, libellés compatibles sans preuve civile. Aucun lien juridique inféré pour les entités.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--arrete', required=True, type=instant)
    args = parser.parse_args()
    if args.arrete is None:
        parser.error('Arrêté horodaté avec fuseau requis.')
    print(json.dumps(audit(args.cache, args.arrete), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
