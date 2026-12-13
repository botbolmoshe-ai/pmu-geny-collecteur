"""Audit hors ligne des anciennes observations. Aucune acquisition."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import re
from . import avis_geny as avis
from . import publier_avis_geny as sheets
from .echeances_production import instant, lire, selection_predictive
from .liaison_chevaux_v22 import nom_normalise
from .sync_google_sheets import course_key, identite_cle_registre
LECTURES_VALIDEES = {'SOURCE_STRUCTUREE', 'SOURCE_CARTOUCHE', 'SOURCE_COLLECTIVE'}

CHAMPS = dict(zip(avis.COLONNES, ('statut_geny', 'avis_synthetise')))
COLONNES_SHEETS = dict(zip(CHAMPS, (sheets.STATUT, sheets.AVIS)))


def inventaire(cache, colonnes):
    """Croiser chaque ligne existante avec le programme et le partant PMU."""
    @lru_cache(maxsize=None)
    def programme(jour):
        return selection_predictive(lire(cache / 'sources_pmu' / f'programme_{jour}.json'))

    @lru_cache(maxsize=None)
    def partants(engagement):
        return avis.partants_engagement(cache, engagement)

    def cellule(colonne, index):
        lignes = colonnes[colonne]
        return lignes[index][0] if index < len(lignes) and lignes[index] else ''

    lignes = [
        (str(cellule(sheets.CLE, i)), str(cellule(sheets.NUMERO, i)))
        for i in range(len(colonnes[sheets.CLE]))
    ]
    compte = Counter(lignes)
    cibles, motifs = {}, {}
    for i, (cle, numero) in enumerate(lignes):
        engagement = identite_cle_registre(cle)
        if not engagement:
            continue
        jour, code = engagement.split('_')
        raisons = motifs.setdefault(jour, Counter())
        course = programme(jour).get(code)
        if not course:
            raisons['HORS_SELECTION_OU_PROGRAMME_ABSENT'] += 1
            continue
        if compte[cle, numero] != 1:
            raisons['LIGNE_AMBIGUE'] += 1
            continue
        if not re.fullmatch(r'[1-9]\d?', numero):
            raisons['NUMERO_INVALIDE'] += 1
            continue
        depart = instant(course.get('depart'))
        if not depart or course_key(jour, course.get('hippodrome'), code) != cle:
            if course:
                raisons['ENGAGEMENT_NON_CONCORDANT'] += 1
            continue
        cheval = partants(engagement).get(numero, {})
        nom = nom_normalise(cheval.get('nom'))
        if not nom or nom != nom_normalise(cellule(sheets.CHEVAL, i)):
            raisons['PARTANT_NON_CONCORDANT'] += 1
            continue
        if cheval.get('statut_np') != 'PARTANT':
            raisons[cheval.get('statut_np') or 'STATUT_PMU_INCONNU'] += 1
            continue
        cibles[engagement, numero] = {
            'course_key': cle, 'numero': numero, 'nom': cheval['nom'], 'id_pmu': cheval.get('id_pmu'),
            'engagement': engagement, 'depart_a_venir_utc': depart.isoformat(), 'hippodrome_avis': course['hippodrome'],
            'sheet': {champ: cellule(colonne, i) for champ, colonne in COLONNES_SHEETS.items()},
        }
    return cibles, {jour: raisons for jour, raisons in motifs.items() if raisons}


def preuves(cache, cible, now):
    """Les observations post-course ne sont consultées que par W03."""
    engagement, numero = cible['engagement'], cible['numero']
    valeurs, absences = {}, {}
    for dossier in (avis.DOSSIER, avis.DOSSIER_RETROSPECTIF):
        doc = lire(cache / dossier / f'{engagement}_{numero}.json')
        if nom_normalise(doc.get('cheval')) != nom_normalise(cible['nom']):
            continue
        if doc.get('id_pmu') and cible.get('id_pmu') and doc['id_pmu'] != cible['id_pmu']:
            continue
        depart = instant(cible['depart_a_venir_utc'])
        controle = doc.get('controle') or {}
        stamp = instant(controle.get('capture_utc'))
        for champ, controle_champ in zip(CHAMPS, ('statut', 'commentaire')):
            preuve = (doc.get('preuves') or {}).get(champ, doc)
            capture = instant(preuve.get('capture_utc'))
            valeur = doc.get(champ)
            if (capture and capture <= now and (dossier != avis.DOSSIER or capture < depart)
                    and sheets.valide(COLONNES_SHEETS[champ], valeur)):
                valeurs.setdefault(champ, valeur)
            if stamp and stamp <= now and controle.get(controle_champ) == 'ABSENT_SOURCE':
                if stamp >= depart:
                    absences[champ] = 'absent_source'
                elif now < depart and now - stamp < timedelta(hours=2):
                    absences.setdefault(champ, 'non_publie_a_la_lecture')
    return valeurs, absences


def bilan(cache, cibles, tentatives, now):
    stats = {}
    lignes = []
    besoins = {}
    for cle, cible in cibles.items():
        jour = cle[0][:10]
        valeurs, absences = preuves(cache, cible, now)
        compte = stats.setdefault(jour, Counter())
        compte['partants'] += 1
        ligne = {'course_key': cible['course_key'], 'numero': cle[1], 'cheval': cible['nom']}
        manquants = []
        for champ, nom in zip(CHAMPS, ('statut', 'commentaire')):
            registre = sheets.valide(COLONNES_SHEETS[champ], cible['sheet'][champ])
            compte[nom + '_source'] += champ in valeurs
            if champ not in valeurs:
                compte[nom + '_absent_source'] += absences.get(champ) == 'absent_source'
                compte[nom + '_non_publie_a_la_lecture'] += absences.get(champ) == 'non_publie_a_la_lecture'
            if registre:
                compte['statut_sheets' if nom == 'statut' else 'synthese_sheets'] += 1
            elif champ in valeurs:
                ligne[CHAMPS[champ]] = valeurs[champ]
            if champ not in valeurs and not (champ == avis.COLONNES[0] and registre) and champ not in absences:
                manquants.append(champ)
        if len(ligne) > 3:
            lignes.append(ligne)
        if manquants:
            besoins[cle] = manquants
            essai = tentatives.get('_'.join(cle), {})
            motif = essai.get('resultat') or 'NON_LU'
            if motif in LECTURES_VALIDEES:
                motif = 'SOURCE_PARTIELLE'
            compte['reliquat_' + motif] += 1
    return stats, lignes, besoins
