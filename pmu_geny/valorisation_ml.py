"""Signaux pré-départ pour la valorisation des partants à Vincennes."""
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path
import re

from .echeances_production import PARIS, instant
from .formes_contextuelles_v32 import _classement, _discipline
from .statistiques_driver import _identite_statistique
from .selection_metier_v20_4 import normaliser_hippodrome
from .structure_geny import structurer

GROUPES = {
    'Tandem historique': ('duo_sorties', 'duo_victoires_pct', 'duo_podiums_pct'),
    'Même hippodrome et distance': ('parcours_sorties', 'parcours_victoires_pct', 'parcours_podiums_pct'),
    'Objectif et transition': ('objectif_course_annonce', 'course_transition_annoncee'),
    'Préparation longue attestée': ('preparation_longue_attestee',),
    'Confrontations à même distance': (
        'confrontations_classees', 'adversaires_devances', 'confrontations_gagnees_pct',
    ),
}
CHAMPS = tuple(champ for champs in GROUPES.values() for champ in champs)


def _bilan(prefixe, rangs):
    if not rangs:
        return {}
    return {
        f'{prefixe}_sorties': len(rangs),
        f'{prefixe}_victoires_pct': sum(rang == 1 for rang in rangs) / len(rangs),
        f'{prefixe}_podiums_pct': sum(1 <= rang <= 3 for rang in rangs) / len(rangs),
    }


def historique(course, profil, performances, observation):
    from .ml_v19 import numeric

    date_course = instant(course['depart']).astimezone(PARIS).date()
    jour_releve = observation.astimezone(PARIS).date()
    debut = (date_course - timedelta(days=365)).isoformat()
    fin = min(jour_releve, date_course).isoformat()
    discipline = _discipline(course.get('discipline'))
    site = normaliser_hippodrome(course.get('hippodrome'))
    distance = numeric(course.get('distance_m'))
    driver = _identite_statistique(profil.get('driver_jockey'))
    dates = Counter(row.get('date') for row in performances)
    duo, parcours = [], []
    for row in performances:
        jour = row.get('date') or ''
        classement = str(row.get('classement', '')).strip()
        if (not debut <= jour < fin or dates[jour] != 1
                or _discipline(row.get('discipline')) != discipline or _classement(classement) is None):
            continue
        place = re.match(r'^[1-9][0-9]*', classement)
        rang = int(place[0]) if place else 0
        if site and normaliser_hippodrome(row.get('hippodrome')) == site and distance is not None and distance == numeric(row.get('distance_m')):
            parcours.append(rang)
        label = row.get('driver_geny') or structurer(row.get('texte_source')).get('driver_geny')
        if driver and _identite_statistique(label) == driver:
            duo.append(rang)
    return {**_bilan('duo', duo), **_bilan('parcours', parcours)}


def confrontations(cache, course, ids_partants, observation):
    from .ml_v19 import load, numeric

    if len(ids_partants) < 2:
        return {}
    distance = numeric(course.get('distance_m'))
    debut = (observation.astimezone(PARIS).date() - timedelta(days=365)).isoformat()
    rencontres, victoires = Counter(), Counter()
    devances = defaultdict(set)
    for path in (Path(cache) / 'sorties_pmu').glob('????-??-??_R*C*.json'):
        if path.stem[:10] < debut:
            continue
        doc = load(path, {}) or {}
        depart = instant(doc.get('depart'))
        if (doc.get('course') != path.stem or not depart or depart >= observation
                or not doc.get('source', '').startswith('https://online.turfinfo.api.pmu.fr/')
                or _discipline(doc.get('discipline')) != _discipline(course.get('discipline'))):
            continue
        classes = {}
        for row in doc.get('sorties', []):
            ident = row.get('id_pmu')
            preuve = instant(row.get('verifie_utc'))
            rang = row.get('rang')
            if (ident in ids_partants and isinstance(rang, int) and rang > 0
                    and preuve and depart < preuve <= observation and numeric(row.get('distance_m')) == distance):
                classes[ident] = rang
        for ident, rang in classes.items():
            for adversaire, autre_rang in classes.items():
                if ident != adversaire and rang != autre_rang:
                    rencontres[ident] += 1
                    if rang < autre_rang:
                        victoires[ident] += 1
                        devances[ident].add(adversaire)
    return {ident: {'confrontations_classees': total,
                    'adversaires_devances': len(devances[ident]),
                    'confrontations_gagnees_pct': victoires[ident] / total}
            for ident, total in rencontres.items()}


def intention_course(cache, cle, course, numero, nom, avis_zeturf, observation):
    from .avis_zeturf import BRUIT, COMMENTAIRE
    from .experience_interactions_ml import intention, textes_avant_course

    textes = (*textes_avant_course(cache, cle, observation,
                                   {'depart': course['depart'], 'numero': numero, 'nom': nom}),
              *(avis_zeturf[champ] for champ in (COMMENTAIRE, BRUIT) if champ in avis_zeturf))
    etat, source = intention(textes)
    if source != 'ENTOURAGE_ATTRIBUE':
        return {}
    from .rapprochement_v20_6 import norm

    objectif = etat == 'OBJECTIF_COURSE'
    champs = {'objectif_course_annonce': int(objectif),
              'course_transition_annoncee': int(etat == 'TRANSITION')}
    if objectif and any(
        intention((texte,)) == ('OBJECTIF_COURSE', 'ENTOURAGE_ATTRIBUE')
        and re.search(r'\b(?:longue preparation|prepare depuis (?:plusieurs|des) (?:semaines|mois))\b', norm(texte))
        for texte in textes
    ):
        champs['preparation_longue_attestee'] = 1
    return champs
