"""Comparer les partants publiés dans Sheets à la préparation W02."""
from collections import Counter, defaultdict

from . import historiques_incrementaux as inc
from .echeances_production import course_annulee, inventaire_pmu, selection_predictive
from .liaison_chevaux_v22 import nom_normalise
from .preparation_prochaines import courses_preparees


def lire_snapshot(path):
    """Une lecture facultative de supervision peut être indisponible."""
    try:
        doc = inc.lire(path)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def controler(cache, rows, day, now):
    program = lire_snapshot(cache / 'sources_pmu' / f'programme_{day}.json')
    inventaire = {c['code']: c for c in inventaire_pmu(program) if not course_annulee(c)}
    perimetre = courses_preparees(program, selection_predictive(program))
    state = lire_snapshot(cache / inc.QUEUE)
    file_lisible = isinstance(state.get('chevaux'), dict)
    engagements = defaultdict(list)
    for horse in (state['chevaux'].values() if file_lisible else ()):
        if not isinstance(horse, dict):
            continue
        for course in {horse.get('engagement'), horse.get('engagement_prioritaire')} - {None, ''}:
            engagements[course, str(horse.get('numero')), nom_normalise(horse.get('nom'))].append(horse)
    bilan = defaultdict(Counter)
    for row in rows:
        if row.get('date_course') != day or row.get('non_partant') != 'PARTANT':
            continue
        code = row.get('rncn')
        if not code or not row.get('numero') or not nom_normalise(row.get('cheval')):
            bilan[code or '?']['Ligne Sheets incomplète'] += 1
            continue
        matches = engagements[f'{day}_{code}', str(row['numero']), nom_normalise(row['cheval'])]
        if code not in perimetre:
            statut = 'Hors périmètre W02' if code in inventaire else 'Course non attestée dans le programme'
        elif not file_lisible:
            statut = 'File W02 non vérifiable'
        elif not matches:
            statut = 'Absent de la file W02'
        elif len(matches) > 1:
            statut = 'Association W02 ambiguë'
        else:
            horse = matches[0]
            retry = inc.instant(horse.get('prochain_essai_utc'))
            echec = horse.get('dernier_echec_collecte') or {}
            if horse.get('sync') == 'A_FAIRE':
                statut = 'Publication en attente'
            elif horse.get('historique_complet_au_utc'):
                statut = 'Historique complet en file'
            elif retry and retry > now:
                statut = echec.get('statut') or 'Collecte différée'
            else:
                statut = 'En file, historique incomplet'
        bilan[code][statut] += 1
    return dict(bilan)
