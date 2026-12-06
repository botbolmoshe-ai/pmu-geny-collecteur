"""Reprendre les avis manquants du registre sous le verrou W03."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import re
from pathlib import Path
import subprocess
import tempfile
import time

from dashboard.trot_analytics.dates import PARIS
from . import avis_geny as avis
from . import historiques_incrementaux as inc
from . import publier_avis_geny as sheets
from .cadence_geny import CadenceGeny, INTERVALLE_REPRISE, REFUS
from .echeances_production import instant, lire, pause_geny_active, sauver, selection_predictive
from .liaison_chevaux_v22 import nom_normalise
from .sync_google_sheets import course_key, identite_cle_registre

ETAT = Path('rattrapage_avis_geny/etat.json')
CHAMPS = dict(zip(avis.COLONNES, ('statut_geny', 'avis_synthetise')))
COLONNES_SHEETS = dict(zip(CHAMPS, (sheets.STATUT, sheets.AVIS)))
LECTURES_VALIDEES = {'SOURCE_STRUCTUREE', 'SOURCE_CARTOUCHE', 'SOURCE_COLLECTIVE'}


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


def collecter(cache, cibles, etat, limite, stop, checkpoint):
    from .identites_chevaux import IndexGeny
    from .liens_geny_course import pour_cheval

    tentatives = etat['tentatives']
    cadence = CadenceGeny(cache)
    index = IndexGeny(cache)
    passage = set()
    maintenant = lambda: datetime.now(timezone.utc)
    today = maintenant().astimezone(PARIS).date()
    demain = str(today + timedelta(days=1))
    urls = {}
    liens = etat.setdefault('liens_courses', {})
    numeros = {}
    for engagement, numero in cibles:
        numeros.setdefault(engagement, []).append(numero)

    ordre = sorted(cibles, key=lambda cle: (
        0 if str(today) <= cle[0][:10] <= demain else 1,
        cibles[cle]['depart_a_venir_utc'], int(cle[1])))

    with tempfile.TemporaryDirectory(prefix='pmu-w03-avis-') as profil:
        while not stop() and not pause_geny_active(cache, maintenant()):
            now = maintenant()
            delai = cadence.delai(now)
            restant = limite - time.monotonic()
            if restant < max(45, delai + 45) or delai > INTERVALLE_REPRISE:
                return
            if delai:
                time.sleep(min(delai, 5))
                continue
            tache = None
            for engagement, numero in ordre:
                cible = cibles[engagement, numero]
                valeurs, absences = preuves(cache, cible, now)
                statut_sheets = sheets.valide(sheets.STATUT, cible['sheet'][avis.COLONNES[0]])
                if all(champ in valeurs or champ in absences or
                       (champ == avis.COLONNES[0] and statut_sheets) for champ in CHAMPS):
                    continue
                if engagement not in urls:
                    cid = inc.course_geny_connue(cache, engagement)
                    urls[engagement] = f'https://www.geny.com/course/{cid[5:]}/partants-pronostics' if cid else ''
                url = urls[engagement]
                cle_fiche = f'{engagement}_{numero}'
                for cle in (engagement, cle_fiche):
                    essai = tentatives.get(cle, {})
                    reprise = instant(essai.get('reprise_utc'))
                    if cle in passage or (reprise and now < reprise):
                        continue
                    if cle == engagement:
                        if url:
                            tache = {**cible, 'course_url': url, 'avis_geny_course': True,
                                     'numeros_eligibles': numeros[engagement]}
                        else:
                            continue
                    else:
                        cid = 'GENY-' + url.split('/')[4] if url else None
                        liens_course = liens.get(engagement, {})
                        lien = (liens_course.get('chevaux', {}).get(numero)
                                if liens_course.get('url') == url else None)
                        if lien and nom_normalise(lien.get('nom')) != nom_normalise(cible['nom']):
                            lien = None
                        if not lien and url:
                            lien = pour_cheval(cache, engagement, numero, cible['nom'], now, url)
                        if not lien:
                            lien, _ = index.resoudre(cible['nom'], cid, numero,
                                                     nom_repris=True, id_pmu=cible['id_pmu'])
                        if not lien:
                            tentatives[cle] = {'resultat': 'IDENTITE_GENY_NON_RESOLUE'}
                            passage.add(cle)
                            continue
                        tache = {**cible, 'geny': lien, 'avis_geny_seul': True}
                        if cid and now >= instant(cible['depart_a_venir_utc']):
                            tache['avis_geny_course_id'] = cid[5:]
                    break
                if tache:
                    break
            if not tache:
                return
            passage.add(cle)
            cadence.reserver(now)
            checkpoint()
            dossier = Path('resultats/rattrapage/avis') / cle / str(time.time_ns())
            rapport = {}
            try:
                rapport = inc.executer_enfant(tache, dossier, profil=profil,
                                              timeout=max(1, min(inc.TIMEOUT_COLLECTE, limite - time.monotonic())))
            except (subprocess.SubprocessError, OSError):
                rapport = {'statut': 'ERREUR_COLLECTE'}
            mesure = lire(dossier / 'http_geny.json')
            fin = maintenant()
            refus = mesure.get('refus') or REFUS.get(rapport.get('statut'))
            try:
                if refus:
                    inc.suspendre_geny(cache, etat, fin, refus, mesure.get('reprise_au_plus_tot_utc'))
                elif tache.get('avis_geny_course'):
                    avis.capturer_course(cache, tache, rapport, retrospectif=True)
                    if rapport.get('liens_avis'):
                        liens[tache['engagement']] = {'url': tache['course_url'], 'chevaux': rapport['liens_avis']}
                else:
                    avis.capturer(cache, tache, rapport, retrospectif=True)
            except (OSError, ValueError):
                rapport['statut'] = 'ERREUR_EXTRACTION'
            resultat = ('REFUS_' + refus if refus else rapport.get('avis_geny_lu') or
                        (rapport.get('statut') if rapport.get('statut') not in ('OK', None) else
                         'SOURCE_NON_INTERPRETABLE'))
            cadence.terminer(fin, valide=resultat in LECTURES_VALIDEES, refus=bool(refus))
            tentatives[cle] = {'resultat': resultat, 'utc': fin.isoformat(),
                               'reprise_utc': (fin + timedelta(hours=2 if fin < instant(
                                   tache['depart_a_venir_utc']) else 24)).isoformat()}
            checkpoint()


def passage(cache, engine, *, limite, stop, archives=(), persister=None):
    from .moteur_sheets import verrou_local
    from .persistance_production import publier
    from .rejouer_avis_geny import rejouer

    etat = lire(cache / ETAT)
    etat.setdefault('tentatives', {})
    now = datetime.now(timezone.utc)
    if persister is None:
        persister = lambda: publier(cache, chemins=(ETAT.parent, avis.DOSSIER, 'etat_persistant.json'),
                                    message='PMU : checkpoint du rattrapage des avis Geny')

    def checkpoint():
        sauver(cache / ETAT, etat)
        persister()

    _, colonnes = sheets.lire_registre(engine)
    cibles, motifs = inventaire(cache, colonnes)
    avant, _, besoins = bilan(cache, cibles, etat['tentatives'], now)
    if besoins and archives:
        rejouer(cache, archives, eligibles=set(besoins))
    if besoins:
        collecter(cache, cibles, etat, limite, stop, checkpoint)
    _, lignes, _ = bilan(cache, cibles, etat['tentatives'], datetime.now(timezone.utc))
    etat['cellules_relues'] = 0
    etat['publication'] = 'A_REPRENDRE' if lignes else 'AUCUNE_ECRITURE_DUE'
    checkpoint()
    if lignes and not stop():
        with verrou_local(engine.spreadsheet):
            etat['cellules_relues'] = sheets.publier(engine, lignes[:100], complement=True)
            _, colonnes = sheets.lire_registre(engine)
        cibles, motifs = inventaire(cache, colonnes)
        etat['publication'] = 'RELUE'
    apres, attente, _ = bilan(cache, cibles, etat['tentatives'], datetime.now(timezone.utc))
    etat.update(controle_utc=now.isoformat(), avant=avant, apres=apres, motifs_inventaire=motifs,
                partants_a_publier=len(attente))
    if attente:
        etat['publication'] = 'A_REPRENDRE'
    checkpoint()
    print('BILAN_RATTRAPAGE_AVIS ' + json.dumps({k: v for k, v in etat.items() if k not in {'tentatives', 'liens_courses'}},
                                             ensure_ascii=False), flush=True)
