"""Comparer les parseurs sur les documents archivés, hors évaluation de modèle."""
from collections import Counter
from functools import lru_cache

from .criteres_ml import historique_qualifie, programme_qualifie
from .departs_trot import mode_pmu
from .echeances_production import instant
from .evaluation_geny import indexer_captures
from .ml_v19 import SCHEMAS_CAPTURES_PMU, load


def diagnostic(cache, arrete):
    @lru_cache(maxsize=None)
    def programme(jour):
        doc = load(cache / 'sources_pmu' / f'programme_{jour}.json', {})
        stamp = instant(doc.get('date_controle_utc'))
        if not stamp or stamp > arrete:
            return {}
        return {r['code']: r for r in doc.get('programme', [])}

    courses = [course for path in (cache / 'sources_pmu').glob('programme_*.json')
               for course in programme(path.stem.removeprefix('programme_')).values()]
    raw = Counter()
    for c in courses:
        parsed = programme_qualifie(c)
        raw['courses'] += 1
        raw['autostart_ancien'] += mode_pmu(c)[0] == 'Autostart'
        raw['autostart_qualifie'] += parsed['mode'] == 'Autostart'
        raw['parcours_explicite'] += parsed['piste'] is not None
        raw['classe_explicite'] += bool(parsed['niveau'] and parsed['niveau'][0] == 'classe')
        raw['groupe_explicite'] += bool(parsed['niveau'] and parsed['niveau'][0] == 'groupe')

    observations = []
    for path in sorted((cache / 'ml/instantanes').glob('*.json')):
        doc = load(path, {}) or {}
        obs = instant(doc.get('observation_utc'))
        captured = instant(doc.get('capture_utc'))
        depart = instant(doc.get('depart'))
        if (doc.get('features_schema') not in SCHEMAS_CAPTURES_PMU or doc.get('source') != 'PMU_API_PARTICIPANTS'
                or doc.get('np_non_verifies') or not all((obs, captured, depart))
                or not obs <= captured < depart or captured > arrete):
            continue
        course = programme(doc['date']).get(doc['code'], {})
        if not course:
            continue
        # La date de départ et la discipline viennent de la capture. Le programme
        # durable fournit uniquement le libellé du site pour diagnostiquer le mapping.
        for row in doc['chevaux']:
            stamp = instant(row.get('historique_extrait_utc'))
            ident = row.get('cheval_id')
            if stamp and stamp <= obs and isinstance(ident, str) and ident.isdecimal():
                observations.append((course, row, ident, stamp, obs, doc['depart']))
    archives = indexer_captures(cache, {ident for _, _, ident, *_ in observations})
    histos = Counter()
    for course, row, ident, stamp, obs, depart in observations:
        features = row['features']
        preuve = archives.get((ident, stamp, row.get('source_historique')))
        if not preuve or features.get('discipline_montee') not in (0, 1):
            continue
        info = {**course, 'depart': depart, 'discipline': 'm' if features['discipline_montee'] else 'a'}
        champs, etats = historique_qualifie(info, {'cheval_id': ident, 'historique': preuve,
                                    'methode': row.get('methode_liaison')}, obs)
        if not etats:
            continue
        histos['partants_apparies'] += 1
        for original, corrige in [('aptitude_hippodrome', 'aptitude_hippodrome_normalisee'),
                                  ('disqualifications_120j', 'disqualifications_120j_documentees')]:
            avant, apres = features.get(original), champs.get(corrige)
            histos[original + '_renseigne'] += avant is not None
            histos[corrige + '_renseigne'] += apres is not None
            histos[corrige + '_valeur_modifiee'] += avant is not None and apres is not None and avant != apres
    return {'usage': 'DIAGNOSTIC_PARSEURS_HORS_PREVISION_ET_APPRENTISSAGE',
            'programme': dict(raw), 'geny_relectures_identiques': dict(histos)}
