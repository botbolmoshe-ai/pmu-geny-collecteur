"""Tandems carrière du registre, reconstruits avec la seule preuve pré-départ."""
from collections import defaultdict
from datetime import date
import re

from .echeances_production import PARIS, instant
from .formes_contextuelles_v32 import ECHELLE, _classement, _discipline
from .profils_partants import LIENS_VERIFIES
from .preuve_historique import pmu_avant_decision
from .selection_metier_v20_4 import normaliser_hippodrome
from .statistiques_driver import _identite_statistique
from .structure_geny import structurer

CARRIERE = ('tandem_c_sorties', 'tandem_c_victoires_pct', 'tandem_c_podiums_pct',
            'tandem_c_leader_victoires', 'tandem_c_leader_podiums')
PARCOURS = ('tandem_c_parcours_sorties', 'tandem_c_parcours_podiums_pct')
CONTEXTE = ('tandem_c_ecart_age_dernier_podium', 'tandem_c_podiums_age_proche_pct',
            'tandem_c_forme_podiums_120j', 'tandem_c_forme_sorties_120j')
CHAMPS = CARRIERE + PARCOURS + CONTEXTE
BONUS_MAX = 0.15


def _distance(value):
    s = str(value or '').replace(' ', '').replace('\u202f', '').replace('\xa0', '')
    return int(s) if re.fullmatch(r'[1-9]\d{2,4}', s) else None


def _bilan(sorties):
    return len(sorties), sum(r == 1 for r, _, _ in sorties), sum(1 <= r <= 3 for r, _, _ in sorties)


def evaluer(course, profil, lien, observation, *, preparation=None, transition_deja_comptee=False):
    doc = lien.get('historique') or {}
    capture = instant(doc.get('extrait_utc'))
    depart = instant(course.get('depart'))
    discipline = _discipline(course.get('discipline'))
    actuel = _identite_statistique(profil.get('driver_jockey'))
    if (not actuel or not discipline or not depart or not observation or not observation.tzinfo
            or not capture or not capture <= observation < depart
            or not lien.get('cheval_id') or lien.get('methode') not in LIENS_VERIFIES
            or str(doc.get('identifiant_cheval') or lien['cheval_id']) != str(lien['cheval_id'])
            or not str(doc.get('source_url') or '').startswith(('https://www.geny.com/', 'https://geny.com/'))
            or (doc.get('statut') != 'COMPLET'
                and not (doc.get('statut') in ('PARTIEL', 'PARTIEL_HISTORIQUE')
                         and doc.get('identite_verifiee') is True))):
        return {}
    limite = min(observation, depart).astimezone(PARIS).date()
    jour_capture = capture.astimezone(PARIS).date()
    regroupes = defaultdict(set)
    forme_pmu = defaultdict(set)
    for ligne in doc.get('performances') or ():
        if not isinstance(ligne, dict) or _discipline(ligne.get('discipline')) != discipline:
            continue
        try:
            jour = date.fromisoformat(ligne.get('date'))
        except (ValueError, TypeError):
            continue
        if jour >= limite or (jour > jour_capture and not ligne.get('course_pmu')):
            continue
        classement = str(ligne.get('classement') or '').strip()
        if _classement(classement) is None:
            continue
        place = re.match(r'^\d+', classement)
        rang = int(place[0]) if place else 0
        label = ligne.get('driver_geny') or structurer(ligne.get('texte_source')).get('driver_geny')
        conducteur = _identite_statistique(label)
        lieu = normaliser_hippodrome(ligne.get('hippodrome'))
        metres = _distance(ligne.get('distance_m'))
        if ligne.get('course_pmu'):
            # Une sortie PMU attestée renseigne la forme, pas ici le tandem.
            if pmu_avant_decision(ligne, jour, observation):
                forme_pmu[jour, lieu, metres].add(rang)
            continue
        regroupes[jour, lieu, metres].add((conducteur, rang))
    par_driver = defaultdict(list)
    dates_driver = defaultdict(list)
    forme = []
    for (jour, lieu, metres), preuves in regroupes.items():
        if len(preuves) != 1:
            continue  # Ni double comptage ni résultat choisi arbitrairement.
        conducteur, rang = next(iter(preuves))
        forme.append((jour, rang))
        if conducteur:
            par_driver[conducteur].append((rang, lieu, metres))
            dates_driver[conducteur].append((jour, rang))
    for cle, preuves in forme_pmu.items():
        if cle not in regroupes and len(preuves) == 1:
            forme.append((cle[0], next(iter(preuves))))
    if actuel not in par_driver:
        return {}  # Inconnu n'est pas zéro.
    bilans = {driver: _bilan(sorties) for driver, sorties in par_driver.items()}
    n, v, p = bilans[actuel]
    def premier(index):
        scores = {k: (b[index], b[3-index], b[index]/b[0]) for k, b in bilans.items()}
        meilleur = max(scores.values())
        return int(meilleur[0] > 0 and scores[actuel] == meilleur)
    site = normaliser_hippodrome(course.get('hippodrome'))
    metres = _distance(course.get('distance_m'))
    contexte = [s for s in par_driver[actuel] if site and metres and s[1:] == (site, metres)]
    nc, _, pc = _bilan(contexte)
    autres_n = sum(b[0] for k, b in bilans.items() if k != actuel)
    autres_p = sum(b[2] for k, b in bilans.items() if k != actuel)
    features = dict(zip(CARRIERE, (n, v/n, p/n, premier(1), premier(2))))
    if nc:
        features.update(zip(PARCOURS, (nc, pc/nc)))
    # Test Direct : avantage du driver en course sur les autres, lissé par l'effectif.
    # Aucune pénalité en cas de donnée absente, ni bonus pour un succès isolé.
    bonus = 0.0
    if n >= 3 and p >= 2 and autres_n >= 3 and (premier(1) or premier(2)):
        ecart = max(0.0, p/n - autres_p/autres_n)
        bonus = min(BONUS_MAX, ecart * n/(n+5) * (0.35 if nc >= 2 and pc >= 2 else 0.25))
    # L'âge en soi n'est jamais un malus. On compare l'âge actuel au
    # stade de carrière des résultats attestés avec ce même driver.
    age = profil.get('age_ans')
    podiums_dates = [jour for jour, rang in dates_driver[actuel] if 1 <= rang <= 3]
    facteur_age = 1.0
    age_dernier_podium = None
    if type(age) is int and age > 0 and podiums_dates:
        ecart_age = limite.year - max(podiums_dates).year
        if age - ecart_age >= 2:
            age_dernier_podium = age - ecart_age
            features['tandem_c_ecart_age_dernier_podium'] = ecart_age
            age_proche = [rang for jour, rang in dates_driver[actuel] if limite.year - jour.year <= 1]
            if age_proche:
                features['tandem_c_podiums_age_proche_pct'] = sum(1 <= r <= 3 for r in age_proche)/len(age_proche)
            if ecart_age > 1:
                facteur_age = 0.6

    # Les résultats récents et le repos sont des indices, pas un état de santé.
    # Une capture ancienne ou deux résultats non vérifiables ne font pas un malus.
    facteur_forme = 1.0
    repos = None
    if forme and (limite - jour_capture).days <= 30:
        repos = (limite - max(jour for jour, _ in forme)).days
        recents = [rang for jour, rang in forme if (limite - jour).days <= 120]
        features['tandem_c_forme_sorties_120j'] = len(recents)
        if len(recents) >= 2:
            taux = sum(1 <= r <= 3 for r in recents)/len(recents)
            features['tandem_c_forme_podiums_120j'] = taux
            if taux < 0.25:
                facteur_forme = 0.75
        elif repos >= 120 and preparation != 'OBJECTIF_COURSE':
            facteur_forme = 0.75  # Une rentrée réduit la confiance dans le bonus seul.
    facteur_preparation = 0.8 if preparation == 'TRANSITION' and not transition_deja_comptee else 1.0

    return {'variables': features, 'bonus_direct': round(bonus, 4),
            'bonus_direct_age_forme': round(bonus * facteur_age * facteur_forme * facteur_preparation, 4),
            **({'preparation_attestee': preparation} if preparation else {}),
            'age_dernier_podium_tandem': age_dernier_podium,
            'jours_depuis_derniere_sortie_documentee': repos, 'sorties': n,
            'victoires': v, 'podiums': p, 'sorties_parcours': nc, 'podiums_parcours': pc,
            'capture_historique_utc': capture.isoformat()}


def candidat_direct(classement, priorites, *, age_forme=False):
    """Le classement candidat reste séparé du TOP3 effectivement publié."""
    observes = sum(bool(h.get('tandem_carriere')) for h in classement)
    if not observes:
        return {}
    cle = 'bonus_direct_age_forme' if age_forme else 'bonus_direct'
    def score(h):
        bonus = h.get('tandem_carriere', {}).get(cle, 0)
        return min(ECHELLE, round(h['score_direct'] + bonus, 4))
    ordonnes = sorted(classement, key=lambda h: (-score(h), -priorites.get(h['numero'], 0), h['numero']))
    return {'top3': [h['numero'] for h in ordonnes[:3]], 'partants_documentes': observes,
            'bonus_max': BONUS_MAX, 'promotion_production': False}
