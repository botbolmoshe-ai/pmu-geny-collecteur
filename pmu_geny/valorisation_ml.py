"""Signaux pré-départ pour la valorisation des partants du périmètre PMU."""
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


def index_confrontations(cache, observation):
    """Lire les sorties une fois par passage, sans requête ni stockage supplémentaire."""
    from .ml_v19 import load, numeric

    debut = (observation.astimezone(PARIS).date() - timedelta(days=365)).isoformat()
    index = defaultdict(list)
    for path in (Path(cache) / 'sorties_pmu').glob('????-??-??_R*C*.json'):
        if path.stem[:10] < debut:
            continue
        doc = load(path, {}) or {}
        depart = instant(doc.get('depart'))
        discipline = _discipline(doc.get('discipline'))
        if (doc.get('course') != path.stem or not depart or not discipline
                or not doc.get('source', '').startswith('https://online.turfinfo.api.pmu.fr/')):
            continue
        par_distance = defaultdict(dict)
        for row in doc.get('sorties', []):
            ident = row.get('id_pmu')
            preuve = instant(row.get('verifie_utc'))
            rang = row.get('rang')
            distance = numeric(row.get('distance_m'))
            if ident and isinstance(rang, int) and rang > 0 and preuve and depart < preuve:
                par_distance[distance][ident] = (rang, preuve)
        for distance, classes in par_distance.items():
            entree = (path.stem, depart, classes)
            for ident in classes:
                index[discipline, distance, ident].append(entree)
    return index


def confrontations(cache, course, ids_partants, observation, *, index=None):
    from .ml_v19 import numeric

    if len(ids_partants) < 2:
        return {}
    if index is None:
        index = index_confrontations(cache, observation)
    distance = numeric(course.get('distance_m'))
    discipline = _discipline(course.get('discipline'))
    debut = (observation.astimezone(PARIS).date() - timedelta(days=365)).isoformat()
    rencontres, victoires = Counter(), Counter()
    devances = defaultdict(set)
    vues = set()
    for ident in ids_partants:
        for cle, depart, releve in index.get((discipline, distance, ident), ()):
            if cle in vues or cle[:10] < debut or depart >= observation:
                continue
            vues.add(cle)
            classes = {participant: rang for participant, (rang, preuve) in releve.items()
                       if participant in ids_partants and preuve <= observation}
            for participant, rang in classes.items():
                for adversaire, autre_rang in classes.items():
                    if participant != adversaire and rang != autre_rang:
                        rencontres[participant] += 1
                        if rang < autre_rang:
                            victoires[participant] += 1
                            devances[participant].add(adversaire)
    return {ident: {'confrontations_classees': total,
                    'adversaires_devances': len(devances[ident]),
                    'confrontations_gagnees_pct': victoires[ident] / total}
            for ident, total in rencontres.items()}


def confrontations_geny(course, profils, association, observation):
    """Candidat non actif : identifiants de courses Geny des carrières déjà liées.

    Aucun accès supplémentaire. Ne fusionne pas les compteurs PMU et Geny :
    la même confrontation peut être présente dans les deux sources.
    """
    from .ml_v19 import numeric
    from .liaison_chevaux_v22 import nom_geny_concordant

    discipline = _discipline(course.get('discipline'))
    distance = numeric(course.get('distance_m'))
    fin = observation.astimezone(PARIS).date()
    debut = (fin - timedelta(days=365)).isoformat()
    debut_24m = (fin - timedelta(days=730)).isoformat()
    fin = fin.isoformat()
    if not discipline:
        return {}
    partants = {n: (profil, association.get(str(n), {})) for n, profil in profils.items()
                if profil.get('statut_np') == 'PARTANT'}
    ids = Counter(str(link.get('cheval_id') or '') for _, link in partants.values())
    courses = {'12m': defaultdict(dict), '24m': defaultdict(dict)}
    for n, (profil, link) in partants.items():
        ident = str(link.get('cheval_id') or '')
        hist = link.get('historique') or {}
        stamp = instant(hist.get('extrait_utc'))
        url = str(hist.get('source_url') or '')
        if (not ident.isdigit() or ids[ident] != 1
                or str(hist.get('identifiant_cheval')) != ident
                or hist.get('complet') is not True or not stamp or stamp > observation
                or not re.match(r'^https://(?:www\.)?geny\.com/cheval/' + re.escape(ident) + r'(?:-|/|$)', url)
                or not nom_geny_concordant(profil.get('nom'), hist)):
            continue
        par_course = {'12m': defaultdict(set), '24m': defaultdict(set)}
        for perf in hist.get('performances', []):
            if not isinstance(perf, dict):
                continue
            cid = str(perf.get('course_geny') or '')
            jour = str(perf.get('date') or '')
            lieu = normaliser_hippodrome(perf.get('hippodrome'))
            dis = _discipline(perf.get('discipline'))
            dist = numeric(perf.get('distance_m'))
            rang = re.fullmatch(r'([1-9][0-9]?)(?:er|e|eme|ème)?',
                                str(perf.get('classement') or '').strip(), re.I)
            if (cid.isdigit() and rang and lieu and dis == discipline and dist and dist > 0
                    and re.fullmatch(r'\d{4}-\d{2}-\d{2}', jour) and debut_24m <= jour < fin):
                valeur = (jour, lieu, dis, dist, int(rang[1]))
                par_course['24m'][cid].add(valeur)
                if jour >= debut:
                    par_course['12m'][cid].add(valeur)
        for fenetre, par_cid in par_course.items():
            for cid, valeurs in par_cid.items():
                if len(valeurs) == 1:
                    courses[fenetre][cid][n] = next(iter(valeurs))
    bilans = defaultdict(dict)
    for fenetre, suffixe in (('12m', ''), ('24m', '_24m')):
        for releve in courses[fenetre].values():
            if len(releve) < 2 or len({v[:3] for v in releve.values()}) != 1:
                continue
            for n, a in releve.items():
                for m, b in releve.items():
                    if n == m or a[-1] == b[-1]:
                        continue
                    contextes = ('all',)
                    if distance and max(abs(a[3] - distance), abs(b[3] - distance)) <= 600:
                        contextes += ('near',)
                        if a[3] == b[3] == distance:
                            contextes += ('exact',)
                    for contexte in contextes:
                        contexte += suffixe
                        total, wins, adversaires = bilans[n].setdefault(contexte, [0, 0, set()])
                        bilans[n][contexte] = [total + 1, wins + int(a[-1] < b[-1]), adversaires | {m}]
    return {n: {contexte: {'rencontres': total, 'devances': wins,
                           'adversaires_distincts': len(adversaires),
                           'taux_lisse': (wins + 1) / (total + 2)}
                for contexte, (total, wins, adversaires) in compteurs.items()}
            for n, compteurs in bilans.items()}


def intention_course(cache, cle, course, numero, nom, avis_zeturf, observation):
    from .avis_zeturf import BRUIT, COMMENTAIRE
    from .experience_interactions_ml import textes_avant_course
    from .preparation_course import intention

    textes = (*textes_avant_course(cache, cle, observation,
                                   {'depart': course['depart'], 'numero': numero, 'nom': nom}),
              *(avis_zeturf[champ] for champ in (COMMENTAIRE, BRUIT) if champ in avis_zeturf))
    etat, source = intention(textes)
    if source == 'MENTION_EDITORIALE':
        # Les mentions ne sont pas des déclarations vérifiées de l'entraîneur.
        # Conserver séparément pour mesure prospective, sans modifier le modèle actif.
        return {'objectif_course_mention_editoriale': int(etat == 'OBJECTIF_COURSE'),
                'transition_course_mention_editoriale': int(etat == 'TRANSITION')}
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
