"""File durable par cheval : collecte, checkpoint distant, Sheets, suivant.

La complétude décrit une capture datée, jamais une carrière définitivement finie.
Les mises à jour n'écrivent aucun fichier de pronostic, résultat ou entraînement.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dashboard.trot_analytics.dates import PARIS

from .planification_v20_2 import HORIZON_PREPARATION
from .cadence_geny import CadenceGeny, INTERVALLE_REPRISE, REFUS, TIMEOUT_COLLECTE, journaliser_refus
from .controle_historique import classifier, preuve_ecart_unitaire, preuve_tolerance_valide
from .echeances_production import creneau_nocturne_geny as nuit_collecte
from .echeances_production import creneau_w02
from .liaison_chevaux_v22 import nom_geny_concordant, nom_normalise

UTC = timezone.utc
QUEUE = Path('collecte_incrementale/etat.json')


class PublicationsSheetsAReprendre(RuntimeError):
    def __init__(self, state):
        self.state = state
        super().__init__(f"PUBLICATIONS_SHEETS_A_REPRENDRE : {state['publication_cycle']['erreurs_sync']}")


def lire(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {} if default is None else default
    # Un état corrompu doit arrêter le job, jamais réinitialiser la file.


def ecrire(path, doc):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def instant(value):
    try:
        date = datetime.fromisoformat(value)
        return date.astimezone(UTC) if date.tzinfo else None
    except (ValueError, TypeError):
        return None


def retirer_anciens_reports_fixes(horse):
    """Retirer les anciennes attentes identifiables, pas les refus ni les quotas."""
    retry_sync = instant(horse.get('prochaine_sync_utc'))
    derniere_sync = instant(horse.get('sync_utc'))
    details = horse.get('sync_details', {}).get('Historique chevaux', {})
    if (retry_sync and derniere_sync and not horse.get('erreur')
            and details.get('lignes_ajoutees') == 0 and not details.get('cellules_actualisees')
            and timedelta(0) <= retry_sync - derniere_sync - timedelta(hours=6) <= timedelta(minutes=5)):
        horse.pop('prochaine_sync_utc', None)

    retry = instant(horse.get('prochain_essai_utc'))
    echec = horse.get('dernier_echec_collecte') or {}
    motif = str(echec.get('statut') or '')
    stamp = instant(echec.get('utc'))
    capture = instant(horse.get('historique_complet_au_utc'))
    if not retry:
        return
    if stamp and any(term in motif for term in ('403','429','REFUS','COOLDOWN','CADENCE','NON_AUTORISEE')):
        if not capture or stamp >= capture:
            return
    if stamp and abs(retry - stamp - timedelta(hours=6)) < timedelta(seconds=1):
        horse.pop('prochain_essai_utc', None)
    if capture and (not stamp or stamp < capture):
        operation = horse.get('motif_actualisation')
        delai = {'FERRURES_HISTORIQUES_A_COMPLETER': timedelta(hours=2),
                 'PUBLICATION_GENY_EN_ATTENTE': timedelta(hours=6)}.get(operation)
        if delai and timedelta(0) <= retry - capture - delai <= timedelta(minutes=5):
            horse.pop('prochain_essai_utc', None)


def capture_valide(cache, ident):
    doc = lire(cache/'historiques'/ident/'historique_geny.json')
    return doc if doc and classifier(doc)[0] == 'COMPLET' else None


FRAICHEUR_HISTORIQUE = timedelta(hours=72)
REVISION_CIBLEE = timedelta(hours=24)
MOTIFS_CIBLES = {'PUBLICATION_GENY_EN_ATTENTE', 'NOUVELLE_COURSE_OFFICIELLE',
                 'FERRURES_HISTORIQUES_A_COMPLETER', 'ECART_SORTIE_PMU_GENY'}


def actualisation_requise(horse, now):
    complete = instant(horse.get('historique_complet_au_utc'))
    if not complete or complete > now:
        return 'HISTORIQUE_ABSENT_OU_NON_DATE'
    race = instant(horse.get('derniere_course_officielle_utc'))
    couverture = horse.get('couverture_derniere_sortie_pmu')
    pmu_relu = couverture == 'RELUE_SHEETS'
    if race and couverture == 'ECART' and (race > complete or now - complete >= REVISION_CIBLEE):
        return 'ECART_SORTIE_PMU_GENY'
    if race and couverture not in {'RELUE_SHEETS', 'A_PUBLIER_PMU'}:
        if horse.get('derniere_performance_date', '') < race.astimezone(PARIS).date().isoformat():
            if race > complete or now - complete >= REVISION_CIBLEE:
                return 'PUBLICATION_GENY_EN_ATTENTE'
        elif race > complete:
            return 'NOUVELLE_COURSE_OFFICIELLE'
    if horse.get('ferrures_manquantes', 0) and now - complete >= REVISION_CIBLEE:
        return 'FERRURES_HISTORIQUES_A_COMPLETER'
    if pmu_relu or couverture == 'A_PUBLIER_PMU':
        return ''
    if horse.get('verification_periodique', True) and now - complete >= FRAICHEUR_HISTORIQUE:
        return 'VERIFICATION_PERIODIQUE'
    return ''


def depart_dans_horizon(depart, now):
    return bool(depart and now < depart and
                0 <= (depart.astimezone(PARIS).date() - now.astimezone(PARIS).date()).days <= HORIZON_PREPARATION)


def historique_interrogeable(horse, now):
    complete = instant(horse.get('historique_complet_au_utc'))
    if not complete or complete > now:
        return True
    return (depart_dans_horizon(instant(horse.get('depart_a_venir_utc')), now)
            and (now - complete >= FRAICHEUR_HISTORIQUE
                 or actualisation_requise(horse, now) in MOTIFS_CIBLES))


def identite_proche_sans_lien(horse, now, *, limite_jours=1):
    from .historique_individuel import recherche_bloquee_avant_navigation

    depart = instant(horse.get('depart_a_venir_utc'))
    return (depart_dans_horizon(depart, now)
            and (depart.astimezone(PARIS).date() - now.astimezone(PARIS).date()).days <= limite_jours
            and horse.get('motif_actualisation') == 'HISTORIQUE_ABSENT_OU_NON_DATE'
            and horse.get('sync') != 'A_FAIRE'
            and recherche_bloquee_avant_navigation(horse))


def dates_identites_en_attente(cache, now):
    """Réserver le répertoire aux historiques absents, J/J+1 avant J+2/J+3."""
    file = lire(Path(cache) / QUEUE)
    dates = {
        instant(cheval['depart_a_venir_utc']).astimezone(PARIS).date()
        for cheval in file.get('chevaux', {}).values()
        if identite_proche_sans_lien(cheval, now, limite_jours=HORIZON_PREPARATION)
    }
    demain = now.astimezone(PARIS).date() + timedelta(days=1)
    prioritaires = {date for date in dates if date <= demain}
    return {date.isoformat() for date in prioritaires or dates}


def priorite_engagement(horse,now,*,manquant):
    engagement=str(horse.get('engagement_prioritaire') or horse.get('engagement',''))
    day=engagement[:10] if re.fullmatch(r'\d{4}-\d{2}-\d{2}_R\d+C\d+',engagement) else ''
    future=bool(day and day>=now.astimezone(PARIS).date().isoformat())
    if nuit_collecte(now):
        # Pendant la collecte nocturne, J+1 passe avant les courses du jour deja disputees.
        tomorrow=(now.astimezone(PARIS).date()+timedelta(days=1)).isoformat()
        if manquant and day==tomorrow:return 0
        if manquant and future:return 1
        if manquant and day:return 2
        if future:return 3
        return 4
    return 0 if future else 1


def course_geny_connue(cache,engagement,*,observation=None,lire_archive=None):
    """Rapprocher un engagement à partir des seules preuves déjà sauvegardées."""
    cache=Path(cache)
    lire_archive = lire if lire_archive is None else lire_archive
    match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})_R(\d+)C(\d+)',engagement)
    if not match:return ''
    day=match[1];code='R'+match[2]+'C'+match[3]
    course=lire_archive(cache/'orchestration'/f'{day}.json').get('courses',{}).get(code,{})
    cid=lire_archive(cache/'orchestration/correspondances_geny.json').get(engagement) or course.get('identifiant_geny') or ''
    mapping=course.get('rapprochement_geny',{})
    if not cid and mapping.get('statut')=='CORRESPONDANCE_CONFIRMEE' and mapping.get('geny_id'):
        cid='GENY-'+str(mapping['geny_id'])
    if not cid:
        index=lire_archive(cache/'sources_geny'/f'index_{day}.json')
        if index.get('statut')=='OK':
            from .rapprochement_v20_6 import rapprocher
            decision=rapprocher({**course,'date':day,'num_reunion':int(match[2]),
                                 'num_course':int(match[3])},index.get('courses',[]))
            if decision.get('statut')=='CORRESPONDANCE_CONFIRMEE':
                cid='GENY-'+str(decision['geny_id'])
    if not cid:
        from .identites_chevaux import course_verifiee
        cid = course_verifiee(engagement, observation=observation)
    return cid if re.fullmatch(r'GENY-\d+',str(cid)) else ''


def alimenter(cache, now, *, sauvegarder=True, engagements=None, associations=None):
    """PMU est la liste de référence ; les manifests ne servent qu'à l'identité Geny."""
    cache = Path(cache)
    state = lire(cache/QUEUE, {'version': 1, 'chevaux': {}})
    if state.get('version') != 1 or not isinstance(state.get('chevaux'), dict):
        raise ValueError('FILE_INCREMENTALE_INCOMPATIBLE')
    for horse in state['chevaux'].values():
        retirer_anciens_reports_fixes(horse)
        horse.pop('publication_pmu_archivee', None)
    from collections import Counter
    from functools import lru_cache
    from .echeances_production import inventaire_pmu
    from .selection_metier_v20_4 import hippodrome_exclu, hors_perimetre_restreint

    @lru_cache(maxsize=None)
    def exclus(jour):
        programme = lire(cache/'sources_pmu'/f'programme_{jour}.json')
        return {c['code'] for c in [*inventaire_pmu(programme), *programme.get('programme', ())]
                if c.get('code') and (hippodrome_exclu(c.get('hippodrome')) or hors_perimetre_restreint(c))}

    from .identites_chevaux import IndexGeny, TentativesGeny, source_identifiant
    from .sorties_pmu import lire_sorties_pour_collecte, couverture_collecte, preuve_archive_pour_partant
    index = IndexGeny(cache)
    tentatives = TentativesGeny(cache, now)
    prochains_departs = {}
    for path in sorted((cache/'partants_actuels').glob('????-??-??_R*C*.json')):
        code = path.stem
        day = datetime.fromisoformat(code[:10]).date()
        # Reprise du passé récent et préparation des engagements à venir.
        today = now.astimezone(PARIS).date()
        if engagements is not None:
            if code not in engagements:
                continue
        elif not today-timedelta(days=7) <= day <= today+timedelta(days=HORIZON_PREPARATION):
            continue
        participants = lire(path).get('chevaux', {})
        counts = Counter(nom_normalise(h.get('nom')) for h in participants.values())
        date, rncn = code.split('_')
        course = lire(cache/'orchestration'/f'{date}.json').get('courses', {}).get(rncn, {})
        if rncn in exclus(date) or hippodrome_exclu(course.get('hippodrome')):
            continue
        from .geny_public import liens_course
        reperes = liens_course(cache, code, course, now)
        cid = course_geny_connue(cache,code)
        manifest = lire(cache/'manifestes'/f'{cid}.json') if cid else {}
        blocks = manifest.get('courses') or []
        by_number = {str(h['numero']): h for h in blocks[0].get('partants', [])} if len(blocks) == 1 else {}
        official = lire(cache/'arrivees'/f'{code}.json')
        departure = instant(course.get('depart'))
        arrivee_officielle = official.get('arrivee') and departure and departure < now
        sorties = lire_sorties_pour_collecte(cache, code, now, departure) if arrivee_officielle else {}
        for number, participant in participants.items():
            name = participant.get('nom', '')
            if not name or participant.get('statut_np') == 'NON_PARTANT':
                continue
            context_key = code+'_'+str(number)
            mapped = by_number.get(str(number), {})
            if nom_normalise(mapped.get('nom')) != nom_normalise(name):
                mapped = {}
            count = counts[nom_normalise(name)]
            age = str(participant.get('age_ans', ''))
            year = day.year - int(age) if age.isdigit() else None
            pmu_id = participant.get('id_pmu')
            link, method = index.resoudre(name, cid, number, nom_repris=count > 1, annee=year, id_pmu=pmu_id)
            fiche = reperes.get(str(number))
            if (fiche and method != 'NOM_AMBIGU' and participant.get('statut_np') == 'PARTANT' and count == 1
                    and nom_geny_concordant(name, fiche)
                    and (not cid or cid == 'GENY-' + fiche['course'])
                    and (not link or link.get('id') == fiche['id'])
                    and (not mapped.get('id') or str(mapped['id']) == fiche['id'])):
                link, method = fiche, 'REPERTOIRE_GENY'
            ident = link.get('id', '')
            if not ident and method != 'NOM_AMBIGU' and count == 1:
                # Les anciens manifestes de la course peuvent manquer d'URL.
                ident = str(mapped.get('id') or '')
            key = ident or context_key
            if associations is not None:
                associations[context_key] = key
            horse = state['chevaux'].setdefault(key, {'nom': name, 'sync': 'SANS_MODIFICATION'})
            if ident and context_key in state['chevaux'] and key != context_key:
                old = state['chevaux'].pop(context_key)
                for field in ('prochain_essai_utc', 'prochaine_sync_utc'):
                    if field == 'prochain_essai_utc' and old.get('recherche_identite_geny') and link:
                        continue
                    deadline = instant(old.get(field))
                    current = instant(horse.get(field))
                    if deadline and (current is None or deadline > current):
                        horse[field] = old[field]
            horse.update(nom=name, numero=number, engagement=code, vu_utc=now.isoformat())
            if not official.get('arrivee') and depart_dans_horizon(departure, now):
                prochains_departs[key] = min(prochains_departs.get(key, departure), departure)
            depart_a_venir = prochains_departs.get(key)
            horse['depart_a_venir_utc'] = depart_a_venir.isoformat() if depart_a_venir else None
            if pmu_id:
                horse['id_pmu'] = pmu_id
            horse['verification_periodique'] = not bool(official.get('arrivee'))
            if re.fullmatch(r'GENY-\d+', str(cid)):
                horse['course_url'] = 'https://www.geny.com/course/'+cid[5:]+'/partants-pronostics'
            if not horse.get('geny') and horse.get('course_url'):
                from .liens_geny_course import pour_cheval
                lien_course = pour_cheval(cache, code, number, name, now, horse['course_url'])
                if lien_course and (not ident or ident == lien_course['id']):
                    horse['geny'] = lien_course
            if ident:
                horse['id'] = ident
                doc = capture_valide(cache, ident)
                # Date de la capture source, jamais date de migration ou mtime du fichier.
                if doc:
                    horse['historique_complet_au_utc'] = doc.get('extrait_utc')
                    horse['format_structure_geny'] = bool(doc['performances'] and doc['performances'][0].get('course_geny'))
                    horse['derniere_performance_date'] = max((r.get('date', '') for r in doc['performances']), default='')
                    horse['nombre_performances'] = len(doc['performances'])
                    horse['nombre_annonce_geny'] = doc['nombre_annonce_geny']
                    from .ferrures_geny import manquantes
                    horse['ferrures_manquantes']=manquantes(doc)
                    horse['collecte'] = 'COMPLET'
                else:
                    horse.pop('historique_complet_au_utc', None)
                    horse['collecte'] = 'A_REPRENDRE'
                if link:
                    horse['geny'] = link
                elif source_identifiant(ident, mapped.get('url_geny')) == 'geny':
                    horse['geny'] = {'id': ident, 'nom': name, 'url_geny': mapped['url_geny']}
                elif doc and doc.get('source_url'):
                    horse['geny'] = {'id': ident, 'nom': name, 'url_geny': doc['source_url']}
            if arrivee_officielle:
                previous = instant(horse.get('derniere_course_officielle_utc'))
                # Réexaminer la même course quand W01 l'a publiée après le dernier passage.
                if (not previous or departure > previous or
                        (departure == previous and horse.get('derniere_course_officielle') in (None, code))):
                    horse['derniere_course_officielle_utc'] = departure.isoformat()
                    horse['derniere_course_officielle'] = code
                    horse['couverture_derniere_sortie_pmu'] = couverture_collecte(
                        cache, code, sorties.get(str(number)), participant, ident, now)
            horse['rapprochement_geny'] = method
            horse['annee_naissance_pmu'] = year
            horse['recherche_geny_par_nom'] = bool(not horse.get('id') and not horse.get('geny'))
            if horse['recherche_geny_par_nom']:
                tentative = tentatives.retrouver(code, number, name, pmu_id)
                retry = instant(tentative.get('reprise_utc'))
                if retry and retry > (instant(horse.get('prochain_essai_utc')) or now):
                    horse['prochain_essai_utc'] = retry.isoformat()
            elif ident and link:
                ancienne = horse.pop('recherche_identite_geny', {}) or {}
                if (ancienne.get('motif') == 'RECHERCHE_GENY_NON_AUTORISEE'
                        and ancienne.get('reprise_utc') == horse.get('prochain_essai_utc')):
                    horse.pop('prochain_essai_utc', None)
            horse['motif_actualisation'] = actualisation_requise(horse, now)
            if horse.get('collecte') == 'EN_COURS':
                horse['collecte'] = 'A_REPRENDRE'
    index_archives_pmu = {}
    for horse in state['chevaux'].values():
        if horse.get('vu_utc') != now.isoformat():
            continue
        preuve = preuve_archive_pour_partant(cache, horse, now, index_archives_pmu)
        if not preuve:
            continue
        if preuve[2] == 'A_PUBLIER_PMU':
            # Une sortie officielle prouvée doit être publiée par W01, pas relue chez Geny.
            # Conserver le motif actuel pour que proposer_reprise_partants alimente la file.
            horse['publication_pmu_archivee'] = preuve[1]
            continue
        if preuve[2] not in {'RELUE_SHEETS', 'ECART'}:
            continue
        horse['derniere_course_officielle'], _, horse['couverture_derniere_sortie_pmu'] = preuve
        horse['motif_actualisation'] = actualisation_requise(horse, now)
    if sauvegarder:ecrire(cache/QUEUE, state)
    return state


def materialiser_manifestes(cache, state):
    """Reconstruire hors réseau les manifests une fois toutes les identités établies.

    Les non-partants déjà connus sont conservés ; aucun identifiant n'est inventé.
    Un manifeste incomplet n'est jamais publié.
    """
    correspondences = lire(cache/'orchestration/correspondances_geny.json')
    journal = lire(cache/'etat_persistant.json', {'chevaux': {}}).get('chevaux', {})
    known = {}
    for ident, meta in journal.items():
        known.setdefault(nom_normalise(meta.get('nom')), []).append(str(ident))
    for engagement, cid in correspondences.items():
        if not re.fullmatch(r'GENY-\d+', str(cid)):
            continue
        target = cache/'manifestes'/f'{cid}.json'
        if target.exists():
            continue
        participants = lire(cache/'partants_actuels'/f'{engagement}.json').get('chevaux', {})
        horses = []
        for number, participant in participants.items():
            name = participant.get('nom', '')
            ids = known.get(nom_normalise(name), [])
            if len(ids) != 1:
                break
            ident = ids[0]
            doc = capture_valide(cache, ident)
            if not doc or not doc.get('source_url'):
                break
            horses.append({'id': ident, 'nom': name, 'numero': int(number),
                           'url_geny': doc['source_url']})
        if participants and len(horses) == len(participants):
            ecrire(target, {'courses': [{'course_id': cid,
                'source_course_geny': 'https://www.geny.com/course/'+cid[5:]+'/partants-pronostics',
                'nombre_partants_attendu': len(horses), 'partants': horses}]})


def nouvelle_source_course_apres_recherche_bloquee(horse):
    """Reprendre dès qu'une preuve permet une collecte sans recherche nominative."""
    from .identites_chevaux import source_identifiant

    echec = horse.get('dernier_echec_collecte') or {}
    if echec.get('statut') != 'RECHERCHE_GENY_NON_AUTORISEE':
        return False
    fiche = horse.get('geny') or {}
    if source_identifiant(fiche.get('id'), fiche.get('url_geny')) == 'geny':
        return nom_geny_concordant(horse.get('nom'), fiche)
    url = horse.get('course_url')
    return bool(url and horse.get('numero') and not horse.get('course_geny_deja_lue')
                and url != echec.get('course_url_essayee'))


def echeances_publication(state, now, attempts):
    """Classer les captures publiables de J/J+1 avant le stock historique."""
    echeances = []
    jour = now.astimezone(PARIS).date()
    for key, horse in state.get('chevaux', {}).items():
        if horse.get('sync') != 'A_FAIRE' or attempts.get(('SYNC', key), 0):
            continue
        retry = instant(horse.get('prochaine_sync_utc'))
        if retry and now < retry:
            continue
        depart = instant(horse.get('depart_a_venir_utc'))
        engagement = horse.get('engagement_prioritaire') or horse.get('engagement') or ''
        day = depart.astimezone(PARIS).date().isoformat() if depart and depart > now else engagement[:10]
        if depart and depart <= now:
            day = ''
        proche = jour.isoformat() <= day <= (jour + timedelta(days=HORIZON_PREPARATION)).isoformat()
        echeances.append((not proche, day if proche else '',
                          depart.isoformat() if proche and depart else '', key))
    return echeances


def relecture_incidents_due(horse):
    """Une seule reprise des échecs de lecture corrigés, sans toucher aux refus réseau."""
    if (horse.get('lecture_incidents_v2') or horse.get('historique_complet_au_utc')
            or horse.get('rapprochement_geny') != 'REPERTOIRE_GENY'):
        return False
    echec = horse.get('dernier_echec_collecte') or {}
    if echec:
        return (echec.get('erreur') == 'HISTORIQUE_NON_VALIDE'
                and any(m == 'PERFORMANCE_NON_VERIFIEE' or m.startswith('LIGNES_IDENTIQUES_REPETEES:')
                        for m in echec.get('motifs', [])))
    return any(m.startswith('NB_COURSES_DIFFERENT:') for m in horse.get('motifs_incompletude', []))


def prochaine_tache(state, now, attempts, *, phase=None, manquants_seulement=False):
    if phase != 'acquisition' and (echeances := echeances_publication(state, now, attempts)):
        return min(echeances)[-1], 'SYNC'
    if phase == 'publication':
        return None, 'PUBLICATIONS_DUES_TRAITEES'
    cooldown = instant(state.get('prochain_acces_geny_utc'))
    if cooldown and now < cooldown:
        return None, 'COOLDOWN'
    candidates = []
    urgent_sans_lien = False
    for key, h in state['chevaux'].items():
        if not h.get('motif_actualisation') or h.get('sync') == 'A_FAIRE':
            continue
        if (h.get('motif_actualisation') == 'PUBLICATION_GENY_EN_ATTENTE'
                and h.get('publication_pmu_archivee')):
            continue
        missing = h['motif_actualisation'] == 'HISTORIQUE_ABSENT_OU_NON_DATE'
        depart = instant(h.get('depart_a_venir_utc'))
        if (manquants_seulement and not missing) or not historique_interrogeable(h, now):
            continue
        if state.get('politique_collecte')=='PROCHAINS_DEPARTS_SEULEMENT':
            if not depart_dans_horizon(depart, now) or not h.get('preparation_pmu_ok'):continue
        # Uniquement chevaux revus dans les entrées de ce passage, pas toute la carrière.
        if h.get('vu_utc') != state.get('passage_utc'):
            continue
        if missing and not urgent_sans_lien:
            urgent_sans_lien = identite_proche_sans_lien(h, now)
        retry = instant(h.get('prochain_essai_utc'))
        if attempts.get(('COLLECTE', key), 0) >= 1:
            continue
        if retry and now < retry and not (
            state.get('politique_collecte') == 'PROCHAINS_DEPARTS_SEULEMENT'
            and (nouvelle_source_course_apres_recherche_bloquee(h)
                 or (phase == 'acquisition' and relecture_incidents_due(h)))
        ):
            continue
        if not (h.get('geny') or h.get('course_url') or h.get('recherche_geny_par_nom')):
            h['collecte'] = 'LIEN_GENY_A_RESOUDRE'
            continue
        enrichment = h.get('motif_actualisation') == 'FERRURES_HISTORIQUES_A_COMPLETER'
        if state.get('politique_collecte') == 'PROCHAINS_DEPARTS_SEULEMENT':
            # Une carrière absente bloque la préparation, une révision du stock non.
            # L'heure de départ départage les dossiers de même priorité.
            motif = h['motif_actualisation']
            rang = 0 if missing else 1 if motif in MOTIFS_CIBLES else 2
            order = (rang, depart, not bool(h.get('geny')), enrichment, key)
        else:
            order = (enrichment, priorite_engagement(h, now, manquant=missing), h['engagement'], key)
        candidates.append((order,key))
    if urgent_sans_lien and state.get('politique_collecte') == 'PROCHAINS_DEPARTS_SEULEMENT':
        # Les carrières déjà exploitables ne consomment pas le créneau de
        # recherche des liens manquants de J/J+1. Une vraie lacune confirmée reste éligible.
        candidats_disponibles = [(ordre, cle) for ordre, cle in candidates
                                 if state['chevaux'][cle].get('motif_actualisation') in {
                                     'HISTORIQUE_ABSENT_OU_NON_DATE', 'ECART_SORTIE_PMU_GENY'}]
        if not candidats_disponibles:
            return None, 'IDENTITES_J_J1_PRIORITAIRES'
        candidates = candidats_disponibles
    if candidates:
        return min(candidates)[1], 'COLLECTE'
    return None, 'TERMINE'


def charger_file_publication(cache):
    state = lire(cache/QUEUE, {'version': 1, 'chevaux': {}})
    if state.get('version') != 1 or not isinstance(state.get('chevaux'), dict):
        raise ValueError('FILE_INCREMENTALE_INCOMPATIBLE')
    for horse in state['chevaux'].values():
        retirer_anciens_reports_fixes(horse)
    return state


def publications_dues(state, now):
    return (state.get('sync_kpi') == 'A_REPRENDRE'
            or prochaine_tache(state, now, {}, phase='publication')[0] is not None)


def executer_enfant(horse, out, *, profil=None, timeout=TIMEOUT_COLLECTE):
    out.mkdir(parents=True, exist_ok=True)
    task = out/'tache.json'
    ecrire(task, horse)
    command = [sys.executable, '-m', 'pmu_geny.historique_individuel',
               '--tache', str(task), '--sortie', str(out)]
    if profil:
        command += ['--profil', profil]
    if os.getenv('PMU_LOG_COLLECTE'):
        with (out/'execution.log').open('w', encoding='utf-8') as journal:
            subprocess.run(command, check=True, timeout=timeout, stdout=journal, stderr=subprocess.STDOUT)
    else:
        subprocess.run(command, check=True, timeout=timeout)
    return lire(out/'resultat.json')


def memoriser_resolution(horse, report, out, *, cache=None):
    """Une résolution de lien n'est jamais une validation de carrière."""
    if cache is not None:
        from .liens_geny_course import memoriser
        memoriser(cache,horse,out)
    from .identites_chevaux import preuve_resolution_valide, source_identifiant
    proof=lire(out/'resolution_geny.json')
    geny=report.get('geny') or proof.get('geny') or {}
    ident=str(geny.get('id',''))
    if (source_identifiant(ident,geny.get('url_geny'))!='geny'
            or not re.fullmatch(r'\d{4,15}',ident)
            or not nom_geny_concordant(horse.get('nom'), geny)
            or horse.get('id') and str(horse['id'])!=ident):return
    if not report.get('geny') and (proof.get('engagement')!=horse.get('engagement')
            or proof.get('numero')!=str(horse.get('numero',''))):return
    horse['geny']=geny
    if (cache is not None and preuve_resolution_valide(proof) and proof.get('geny') == geny
            and proof.get('engagement') == horse.get('engagement')
            and proof.get('numero') == str(horse.get('numero', ''))):
        identity_key = nom_normalise(geny['nom'])
        if proof.get('id_pmu'):
            identity_key += ':' + str(proof['id_pmu'])
        digest = hashlib.sha256(identity_key.encode()).hexdigest()[:16]
        path = cache/'sources_geny/identites'/f'{ident}-{digest}.json'
        stored = lire(path)
        if not stored or len(geny.get('homonymes', [])) > len(stored['geny'].get('homonymes', [])):
            ecrire(path, proof)
        horse.update(id=ident, preuve_identite=proof['preuve'])
        if geny.get('homonymes'):
            horse['rapprochement_geny'] = 'NOM_AMBIGU'


def conserver_lignes_archivees(anciennes, nouvelles, *, conserver_format=False):
    """Réutiliser les données validées uniquement pour une sortie reconnue sans ambiguïté."""
    from .sorties_pmu import conditions, contexte_sortie, resultat_geny

    def par_signature(lignes):
        index = {}
        for ligne in lignes:
            date, lieu = contexte_sortie(ligne)
            discipline, distance = conditions(ligne)
            rang = resultat_geny(ligne)
            if all((date, lieu, discipline, distance, rang)):
                chrono = str(ligne.get('chrono') or '').strip().casefold()
                cle = date, lieu, discipline, distance, rang, chrono
                index[cle] = ligne if cle not in index else None
        return index

    recentes = par_signature(nouvelles)
    for cle, ancienne in par_signature(anciennes).items():
        recente = recentes.get(cle)
        if not ancienne or not recente:
            continue
        # Conserver le libellé déjà publié pour un alias prouvé par la clé locale.
        recente['hippodrome'] = ancienne['hippodrome']
        if conserver_format and not ancienne.get('course_geny'):
            # Une sortie ancienne conserve sa présentation déjà publiée.
            champs_a_enrichir = {'ferrure', 'ferrure_source', 'ferrure_qualification', 'depart_trot'}
            recente.update({k: v for k, v in ancienne.items() if k not in champs_a_enrichir})
        if ancienne.get('ferrure') and (ancienne['ferrure'] != recente.get('ferrure')
                                       or recente.get('ferrure_qualification') == 'CONFLIT'):
            # Un désaccord de ferrure n'annule pas la collecte du cheval.
            for champ in ('ferrure', 'ferrure_source', 'ferrure_qualification'):
                recente.pop(champ, None)
                if champ in ancienne:
                    recente[champ] = ancienne[champ]
        if ancienne.get('depart_trot') and not recente.get('depart_trot'):
            recente['depart_trot'] = ancienne['depart_trot']


def traiter_ecart_unitaire(cache, horse, report, *, collecte_independante, stock_w03=False, partant_w02=False):
    """La première lecture conserve une empreinte, la seconde peut publier."""
    if report.get('statut') not in ('PARTIEL_HISTORIQUE', 'PARTIEL_A_CONTROLER'):
        return report, None

    def differe(motif, preuve=None):
        return {**report, 'diagnostic_tolerance_ecart': motif}, preuve

    if not collecte_independante:
        return differe('LECTURE_NON_INDEPENDANTE')
    if report.get('identite_verifiee') is not True:
        return differe('IDENTITE_NON_VERIFIEE')
    if not report.get('dossier'):
        return differe('CAPTURE_ABSENTE')
    ident = str((report.get('geny') or {}).get('id') or '')
    chemin = Path(report['dossier']) / 'historique_geny.json'
    doc = lire(chemin)
    if not doc:
        return differe('CAPTURE_ABSENTE')
    diagnostic = []
    preuve = preuve_ecart_unitaire(doc, diagnostic=diagnostic, autoriser_deux=stock_w03 or partant_w02)
    residuel = not preuve and (stock_w03 or partant_w02)
    if residuel:
        preuve = preuve_ecart_unitaire(doc, residuel=True)
    if not preuve:
        return differe(', '.join(diagnostic) or 'PREUVE_INVALIDE')
    if str(doc.get('identifiant_cheval')) != ident or (horse.get('id') and horse['id'] != ident):
        return differe('IDENTIFIANTS_NON_CONCORDANTS')
    from .identites_chevaux import source_identifiant
    if (source_identifiant(ident, doc.get('source_url')) != 'geny'
            or not nom_geny_concordant(horse.get('nom'), report['geny'])):
        return differe('SOURCE_OU_NOM_NON_CONCORDANT')
    previous = capture_valide(cache, ident)
    if previous and not previous.get('tolerance_ecart_unitaire'):
        return differe('CAPTURE_COMPLETE_DEJA_DISPONIBLE')
    premiere = (horse.get('dernier_echec_collecte') or {}).get('preuve_ecart_unitaire') or {}
    if premiere.get('empreinte') != preuve['empreinte']:
        return differe('EMPREINTE_MODIFIEE' if premiere else 'PREMIERE_PREUVE_CONSERVEE', preuve)
    doc['tolerance_ecart_unitaire'] = {
        'premiere_capture_utc': premiere.get('capture_utc'), 'empreinte': preuve['empreinte'],
    }
    ecart = doc['nombre_annonce_geny'] - doc['nombre_extrait']
    if ecart == 2 or residuel:
        doc['tolerance_ecart_unitaire'].update(
            ecart=ecart, origine='RATTRAPAGE_GLOBAL' if stock_w03 else 'COLLECTE_INCREMENTALE_PRODUCTION')
    if residuel:
        doc['tolerance_ecart_unitaire']['mode'] = 'ECART_RESIDUEL'
    if not preuve_tolerance_valide(doc):
        return differe('SECONDE_CAPTURE_NON_POSTERIEURE_OU_PREUVE_INVALIDE', premiere)
    doc.update(statut='COMPLET', complet=True)
    ecrire(chemin, doc)
    return {**report, 'complet': True, 'statut': 'COMPLET', 'motifs': ['HISTORIQUE_VALIDE_AVEC_RESERVE']}, None



def accepter(cache, horse, report, *, origine='COLLECTE_INCREMENTALE_PRODUCTION'):
    """Publier une capture Geny valide et versionner la précédente."""
    if not report.get('complet') or not report.get('identite_verifiee'):
        raise ValueError('HISTORIQUE_NON_VALIDE')
    ident = str(report['geny']['id'])
    if not re.fullmatch(r'\d{4,15}', ident) or horse.get('id') and ident != horse['id']:
        raise ValueError('IDENTIFIANT_NON_CONCORDANT')
    source = Path(report['dossier'])
    doc = lire(source/'historique_geny.json')
    from .identites_chevaux import source_identifiant
    if (str(doc.get('identifiant_cheval', ident)) != ident
            or source_identifiant(ident, doc.get('source_url')) != 'geny'
            or not nom_geny_concordant(horse.get('nom'), report['geny'])
            or doc.get('nom') and nom_normalise(doc['nom']) != nom_normalise(report['geny']['nom'])):
        raise ValueError('IDENTITE_CAPTURE_GENY_NON_CONCORDANTE')
    if classifier(doc)[0] != 'COMPLET' or not instant(doc.get('extrait_utc')):
        raise ValueError('CONTENU_OU_DATE_NON_VALIDE')
    if instant(doc['extrait_utc']) > datetime.now(UTC):
        raise ValueError('CAPTURE_DANS_LE_FUTUR')
    doc.update(statut='COMPLET', complet=True, champs_detail_valides=True)
    previous = capture_valide(cache, ident)
    if previous:
        if previous['performances'] and not doc['performances']:
            raise ValueError('CAPTURE_GENY_VIDE_POUR_CHEVAL_AYANT_COURU')
        oldtime = instant(previous.get('extrait_utc'))
        if oldtime and instant(doc['extrait_utc']) < oldtime:
            raise ValueError('CAPTURE_PLUS_ANCIENNE')
        # La nouvelle capture a déjà validé identité, date et complétude.
        # Les différences avec l'ancienne ne bloquent pas les nouvelles sorties.
        # Conserver la version intacte et réutiliser seulement les champs sûrs.
        captures = [dict(row) for row in doc['performances']]
        conserver_lignes_archivees(
            previous['performances'], doc['performances'],
            conserver_format=bool(captures and not doc.get('tolerance_ecart_unitaire')
                                  and all(row.get('course_geny') for row in captures)),
        )
        if classifier(doc)[0] != 'COMPLET':
            doc['performances'] = captures
        archive = cache/'historiques_versions'/ident/(hashlib.sha256(json.dumps(previous, sort_keys=True).encode()).hexdigest()+'.json')
        ecrire(archive, previous)
    destination = cache/'historiques'/ident
    from .ferrures_geny import couverture
    couverture(doc)
    ecrire(destination/'historique_geny.json', doc)
    # Regénérer le CSV depuis le JSON validé pour éviter un fichier désynchronisé.
    columns = ['date', 'hippodrome', 'discipline', 'distance_m', 'classement', 'chrono', 'texte_source','ferrure']
    with (destination/'historique_geny.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, delimiter=';', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(doc['performances'])
    stamp = doc['extrait_utc']
    horse.update(id=ident, geny=report['geny'], collecte='COMPLET', sync='A_FAIRE',
                 historique_complet_au_utc=stamp, derniere_verification_utc=stamp,
                 prochaine_verification_utc=(instant(stamp)+timedelta(hours=24)).isoformat(),
                 nombre_performances=len(doc['performances']), nombre_annonce_geny=doc['nombre_annonce_geny'],
                 motif_actualisation='', erreur='')
    # Une collecte validée annule le délai d'échec précédent. Une nouvelle
    # lacune de ferrure ou publication peut ensuite poser son propre délai.
    horse.pop('prochain_essai_utc',None)
    horse.pop('prochaine_sync_utc', None)
    if (horse.get('dernier_echec_collecte') or {}).get('preuve_ecart_unitaire'):
        horse.pop('dernier_echec_collecte', None)
    if doc.get('tolerance_ecart_unitaire'):
        horse['tolerance_ecart_unitaire'] = doc['tolerance_ecart_unitaire']
    else:
        horse.pop('tolerance_ecart_unitaire', None)
    horse['ferrures_manquantes']=doc['ferrures_manquantes']
    if doc['ferrures_manquantes']:
        horse['motif_actualisation']='FERRURES_HISTORIQUES_A_COMPLETER'
    horse['derniere_performance_date'] = max((r.get('date', '') for r in doc['performances']), default='')
    journal = lire(cache/'etat_persistant.json', {'version': 1, 'chevaux': {}})
    journal.setdefault('chevaux', {})[ident] = {**journal.get('chevaux', {}).get(ident, {}),
        'id': ident, 'nom': report['geny'].get('nom') or horse['nom'], 'statut': 'COMPLET',
        'motifs': ['HISTORIQUE_VALIDE_AVEC_RESERVE'] if doc.get('tolerance_ecart_unitaire') else [],
        'nombre_extrait': doc['nombre_extrait'], 'nombre_annonce_geny': doc['nombre_annonce_geny'],
        'maj_utc': stamp, 'historique_complet_au_utc': stamp,
        'prochaine_verification_utc': horse['prochaine_verification_utc'],
        'origine': origine}
    ecrire(cache/'etat_persistant.json', journal)
    return doc


def suspendre_geny(cache, state, stamp, code, reprise_serveur=None):
    from .echeances_production import PAUSE_GLOBALE_GENY, pause_geny_active
    deadline = stamp + PAUSE_GLOBALE_GENY
    current = pause_geny_active(cache, stamp)
    serveur = instant(reprise_serveur)
    reprise = max(deadline, current or deadline, serveur or deadline)
    state['prochain_acces_geny_utc'] = reprise.isoformat()
    journal = lire(cache/'etat_persistant.json', {'version': 1, 'chevaux': {}})
    journal['dernier_blocage_geny'] = {'utc': stamp.isoformat(), 'code': code}
    if serveur:
        journal['dernier_blocage_geny']['reprise_au_plus_tot_utc'] = reprise.isoformat()
    ecrire(cache/'etat_persistant.json', journal)


def checkpoint_distant(cache, *, queue=QUEUE, root=None):
    """Publier le delta de collecte et conserver les preuves des autres chaînes."""
    from .persistance_production import publier
    from .sorties_pmu import PREUVES

    paths = (queue, queue.parent / 'recensements', queue.parent / 'passages') if queue == QUEUE else (queue.parent,)
    return publier(cache, root, chemins=(*paths, 'historiques', 'historiques_partiels',
                                  'historiques_versions', 'manifestes', 'sources_geny/liens',
                                  'sources_geny/identites', 'etat_persistant.json', 'avis_geny_reemploi', PREUVES),
                   message='PMU : checkpoint collecte incrementale')


def reinscrire_publications(cache, state, identifiants):
    """Remettre les captures Geny validées dans la file de publication."""
    from .ferrures_geny import manquantes
    from .identites_chevaux import source_identifiant

    journal = lire(cache/'etat_persistant.json').get('chevaux', {})
    reinscrits = 0
    now = datetime.now(UTC)
    for ident in identifiants:
        doc = capture_valide(cache, ident)
        stamp = instant(doc.get('extrait_utc')) if doc else None
        if (not stamp or stamp > now
                or source_identifiant(ident, doc.get('source_url')) != 'geny'
                or str(doc.get('identifiant_cheval', ident)) != ident):
            continue
        name = doc.get('nom') or journal.get(ident, {}).get('nom')
        if not name:
            continue
        horse = state['chevaux'].setdefault(ident, {})
        reinscrits += int(horse.get('sync') != 'A_FAIRE')
        horse.update(id=ident, nom=horse.get('nom') or name,
                     geny={'id': ident, 'nom': name, 'url_geny': doc['source_url']},
                     collecte='COMPLET', sync='A_FAIRE', nombre_performances=len(doc['performances']),
                     ferrures_manquantes=manquantes(doc),
                     historique_complet_au_utc=doc['extrait_utc'])
    return reinscrits


def run(cache, *, max_minutes=15, max_chevaux=None, publier=False,
        collect=None, checkpoint=None, sync=None, mode='production', stop_requested=None,
        prochains_depart=False, creneau_reserve=None, nocturne=False, perimetre=None, archive_recensement=None,
        cadence_geny=None, phase=None, archive_execution=None, manquants_seulement=False, ferrures_seules=False):
    cache = Path(cache)
    now = datetime.now(UTC)
    reprise=None
    if mode=='rattrapage':
        from . import rattrapage_historiques as reprise
    elif mode!='production':
        raise ValueError('MODE_COLLECTE_INCONNU')
    if phase is not None and (reprise or perimetre or phase not in {'acquisition', 'publication'}):
        raise ValueError('PHASE_RESERVEE_A_LA_FILE_INCREMENTALE')
    acquisition_seule = phase == 'acquisition'
    publication_seule = phase == 'publication'
    if acquisition_seule and (publier or sync):
        raise ValueError('PUBLICATION_INCOMPATIBLE_AVEC_ACQUISITION_SEULE')
    queue=reprise.QUEUE if reprise else QUEUE
    associations = {}
    suivi = None
    journal_metier = None
    rejeu = {}
    if perimetre:
        from . import recensement_historiques as recensement
        chemin_suivi, suivi = recensement.ouvrir(cache, *perimetre)
        if archive_execution:
            suivi['archive_execution'] = archive_execution
        engagements = {f"{suivi['date_courses']}_{course}" for course in suivi['courses']}
        state = alimenter(cache, now, engagements=engagements, associations=associations)
        for contexte, ligne in suivi['chevaux'].items():
            ident = ligne.get('id_geny')
            cheval = state['chevaux'].get(ident)
            if cheval and nom_normalise(cheval.get('nom')) == nom_normalise(ligne['nom']):
                associations[contexte] = ident
        if archive_recensement:
            rejeu = recensement.captures_a_rejouer(archive_recensement, chemin_suivi, suivi, state, associations)
    elif publication_seule:
        state = charger_file_publication(cache)
        dernier_controle = instant(state.get('sync_kpi_utc'))
        if not publications_dues(state, now):
            if not publier or sync or (dernier_controle and now - dernier_controle < timedelta(hours=1)):
                motif = 'AUCUNE_PUBLICATION_DUE'
                attente = sum(h.get('sync') == 'A_FAIRE' for h in state['chevaux'].values())
                state['publication_cycle'] = {
                    'debut_utc': now.isoformat(), 'controle_utc': now.isoformat(),
                    'chevaux_confirmes_sheets': 0, 'performances_ajoutees_et_confirmees_sheets': 0,
                    'erreurs_sync': 0, 'motif_fin_passage': motif,
                    'statut_acquisition': 'HORS_PHASE', 'statut_sauvegarde': 'CAPTURES_RESTAUREES',
                    'statut_publication': 'EN_ATTENTE' if attente else 'AUCUNE_PUBLICATION_DUE',
                    'statut_reconciliation': state.get('sync_kpi', 'NON_EXECUTEE'),
                    'synchronisations_en_attente': attente,
                }
                if os.getenv('PMU_LOG_COLLECTE'):
                    from .journal_collecte import JournalCollecte
                    journal_metier = JournalCollecte(cache, state, now, phase=phase)
                    journal_metier.terminer(state, fin=now, sheets=(0, 0), motif=motif)
                return state
            state['sync_kpi'] = 'A_REPRENDRE'
    else:
        state = reprise.preparer(cache,now) if reprise else alimenter(cache, now)
    if not publication_seule:
        if prochains_depart and not reprise:
            from .preparation_prochaines import appliquer
            appliquer(cache,state,now,nocturne=nocturne, inclure_avis=True)
        elif not reprise:
            state.pop('politique_collecte', None)
        state['passage_utc'] = now.isoformat()
        state['priorite_collecte'] = ('STOCK_NOCTURNE' if reprise else 'DEPARTS_DU_JOUR_NOCTURNE') if nocturne else (
            'PARTANTS_SANS_HISTORIQUE_NUIT' if nuit_collecte(now) else 'ENGAGEMENTS_JOUR')
        state.pop('motif_fin_passage', None)
        state.pop('creneau_reserve', None)
        from .echeances_production import pause_geny_active
        states = {'back' if reprise else 'prod': state}
        pause = pause_geny_active(cache, now, **states)
        if pause:
            state['prochain_acces_geny_utc'] = pause.isoformat()
        else:
            state.pop('prochain_acces_geny_utc', None)
    if os.getenv('PMU_LOG_COLLECTE'):
        from .journal_collecte import JournalCollecte
        journal_metier = JournalCollecte(cache, state, now, phase=phase, suivi=suivi,
                                        associations=associations, rattrapage=bool(reprise))
    attempts, count, accepted, incompletes = {}, 0, 0, 0
    identites_differees = set()
    sheets_engine = None
    publie_par_lot = publier and sync is None and not reprise
    taille_lot = int(os.getenv('PMU_SHEETS_TAILLE_LOT', '8')) if publie_par_lot else 1
    if taille_lot < 1:
        raise ValueError('Taille de lot Sheets positive requise')
    captures_du_passage = set()
    sorties_par_cheval = None
    forcer_publication = False
    captures_completes = set()
    captures_avec_reserve = set()
    premiere_carriere_validee = None
    sync_confirmees = set()
    ajouts_sheets_confirmes, erreurs_sync = 0, 0
    erreur_reconciliation = None
    refus_geny = {'403': 0, '429': 0}
    refus_http = {'403': 0, '429': 0}
    from collections import Counter
    requetes_par_ressource = Counter()
    hits_cache_http = 0
    requetes_geny, attente_geny, duree_geny = 0, 0.0, 0.0
    if publication_seule:
        cadence_geny = False
    elif cadence_geny is None:
        cadence_geny = collect is None
    profil = None
    executor_reel = collect is None and not publication_seule
    if executor_reel:
        collect = executer_enfant
        from .historique_individuel import RECHERCHE_NON_AUTORISEE, recherche_bloquee_avant_navigation
    cadence = CadenceGeny(cache) if cadence_geny else None
    deadline = None if max_minutes is None else time.monotonic()+max_minutes*60
    motif = 'BUDGET_TEMPS_ATTEINT'
    def save(*, distant=True):
        state['maj_utc'] = datetime.now(UTC).isoformat()
        heures = max(1, (instant(state['maj_utc']) - now).total_seconds()) / 3600
        if publication_seule:
            attente = sum(h.get('sync') == 'A_FAIRE' for h in state['chevaux'].values())
            if erreurs_sync or erreur_reconciliation:
                statut_publication = 'EN_ECHEC'
            elif attente:
                statut_publication = 'EN_ATTENTE'
            elif sync_confirmees:
                statut_publication = 'CONFIRMEE'
            else:
                statut_publication = 'AUCUNE_PUBLICATION_DUE'
            state['publication_cycle'] = {
                'debut_utc': now.isoformat(), 'controle_utc': state['maj_utc'],
                'chevaux_confirmes_sheets': len(sync_confirmees),
                'performances_ajoutees_et_confirmees_sheets': ajouts_sheets_confirmes,
                'erreurs_sync': erreurs_sync,
                'motif_fin_passage': motif,
                'statut_acquisition': 'HORS_PHASE', 'statut_sauvegarde': 'CAPTURES_RESTAUREES',
                'statut_publication': statut_publication, 'synchronisations_en_attente': attente,
                'statut_reconciliation': state.get('sync_kpi', 'NON_EXECUTEE'),
            }
            if erreur_reconciliation:
                state['publication_cycle']['erreur_reconciliation'] = erreur_reconciliation
        else:
            state['collecte_cycle'] = {
                'debut_utc': state['passage_utc'], 'controle_utc': state['maj_utc'], 'source': 'Geny',
                'carrieres_completes_distinctes': len(captures_completes),
                'premiere_carriere_validee_secondes': premiere_carriere_validee,
                'captures_incompletes_rejetees': incompletes,
                'captures_avec_reserve': len(captures_avec_reserve),
                'chevaux_confirmes_sheets': len(sync_confirmees),
                'performances_ajoutees_et_confirmees_sheets': ajouts_sheets_confirmes,
                'requetes_http_geny': requetes_geny, 'requetes_geny_par_ressource': dict(requetes_par_ressource),
                'ressources_geny_servies_du_cache_http': hits_cache_http,
                'attente_inter_chevaux_secondes': round(attente_geny, 2),
                'intervalle_inter_chevaux_secondes': cadence.intervalle if cadence else None,
                'duree_acces_geny_secondes': round(duree_geny, 2),
                'refus_sans_validation': cadence.etat.get('incidents_sans_validation', 0) if cadence else 0,
                'carrieres_validees_par_heure_cycle': round(len(captures_completes) / heures, 2),
                'carrieres_publiees_par_heure_cycle': round(len(sync_confirmees) / heures, 2),
                'refus_geny': refus_geny, 'reponses_http_refusees_geny': refus_http,
                'chevaux_differes_sans_lien_geny': len(identites_differees),
                'prochain_acces_geny_utc': state.get('prochain_acces_geny_utc'),
            }
            if acquisition_seule:
                state['collecte_cycle'].update(
                    statut_acquisition=('AVEC_REJETS' if count > accepted else
                                        'VALIDEE' if count else 'AUCUNE_TENTATIVE'),
                    statut_sauvegarde='PERSISTEE_DANS_GIT' if distant else 'LOCALE',
                    statut_publication='EN_ATTENTE' if any(h.get('sync') == 'A_FAIRE'
                                                           for h in state['chevaux'].values()) else 'HORS_PHASE',
                )
            state.setdefault('bilan', {}).update(tentatives_collecte=count, captures_validees=accepted,
                captures_partielles=0, captures_incompletes_rejetees=incompletes, collectes_rejetees=count-accepted)
        if run_id := os.getenv('GITHUB_RUN_ID'):
            local = now.astimezone(PARIS)
            nuit = nuit_collecte(now)
            jour = local.date() - timedelta(days=nuit and local.hour < 7)
            path = cache / queue.parent / 'passages' / f'{jour}.json'
            passages = lire(path)
            key = f"{run_id}.{os.getenv('GITHUB_RUN_ATTEMPT', '1')}.{phase or ('recensement' if perimetre else 'groupe')}"
            passages[key] = {
                'periode': 'nuit' if nuit else 'jour',
                'debut_utc': now.isoformat(), 'controle_utc': state['maj_utc'],
                'carrieres_completes': sorted(captures_completes),
                'captures_incompletes_rejetees': incompletes,
                'captures_avec_reserve': len(captures_avec_reserve),
                'lignes_relues': ajouts_sheets_confirmes, 'motif': state.get('motif_fin_passage', motif),
                'chevaux_relus': sorted(sync_confirmees),
                'requetes_http_geny': requetes_geny,
                'duree_acces_geny_secondes': round(duree_geny, 2),
            }
            ecrire(path, passages)
        if reprise:
            previous = {field: state['bilan'].get(field) for field in (
                'contextes_distincts_sans_identifiant', 'noms_distincts_sans_identifiant',
                'identifiants_sans_carriere_complete')}
            current = reprise.bilan(state)
            if any(current[field] != value for field, value in previous.items()):
                state['sync_kpi'] = 'A_REPRENDRE'
        elif not publication_seule:
            materialiser_manifestes(cache, state)
        ecrire(cache/queue, state)
        if perimetre:
            suivi['controle_utc'] = state['maj_utc']
            suivi['bilan'] = recensement.bilan(suivi)
            suivi['motif_fin_passage'] = state.get('motif_fin_passage')
            suivi['prochain_acces_geny_utc'] = state.get('prochain_acces_geny_utc')
            ecrire(cache/chemin_suivi, suivi)
        if reprise:ecrire(cache/queue.parent/'bilan.json',reprise.rapport(state, cache=cache))
        if not distant:
            return
        try:
            if checkpoint:
                checkpoint(cache)
            elif publier or acquisition_seule:
                if reprise:checkpoint_distant(cache,queue=queue)
                else:checkpoint_distant(cache)
        except Exception:
            if acquisition_seule:
                state['collecte_cycle']['statut_sauvegarde'] = 'ECHEC'
                ecrire(cache/queue, state)
                print('BILAN_INCREMENTAL ' + json.dumps({'phase': phase, **state['collecte_cycle']}), flush=True)
            raise
    save(distant=not publication_seule)
    syncs = set()
    while deadline is None or time.monotonic() < deadline:
        reason=stop_requested() if stop_requested else None
        if reason:
            motif = str(reason)
            if not publication_seule:
                state['motif_fin_passage'] = motif
            break
        capture_archivee = None
        if rejeu:
            key = next(iter(rejeu))
            capture_archivee = rejeu.pop(key)
            action = 'COLLECTE'
        elif archive_recensement:
            key, action = recensement.tache(suivi, state, associations, True, syncs, datetime.now(UTC))
            if action != 'SYNC':
                state['motif_fin_passage'] = 'REVALIDATION_ARCHIVES_TERMINEE'
                break
        elif perimetre:
            maintenant = datetime.now(UTC)
            pause = pause_geny_active(cache, maintenant)
            differer = (captures_du_passage if not forcer_publication
                        and len(captures_du_passage) < taille_lot
                        and (deadline is None or time.monotonic() + 60 < deadline) else ())
            key, action = recensement.tache(suivi, state, associations, pause, syncs, maintenant,
                                            differer=differer)
            if key is None and differer:
                key, action = recensement.tache(suivi, state, associations, pause, syncs, maintenant)
            if pause:
                state['prochain_acces_geny_utc'] = pause.isoformat()
        elif reprise:
            key, action = reprise.prochaine_tache(
                state, datetime.now(UTC), attempts, ferrures_seules=ferrures_seules,
                historiques_manquants=not ferrures_seules, nocturne=nocturne)
        elif phase:
            key, action = prochaine_tache(state, datetime.now(UTC), attempts, phase=phase,
                                           manquants_seulement=manquants_seulement)
        else:
            key, action = prochaine_tache(state, datetime.now(UTC), attempts,
                                           manquants_seulement=manquants_seulement)
        if key is None:
            motif = action
            if not publication_seule:
                state['motif_fin_passage'] = action
            break
        acquisition = action == 'COLLECTE'
        if acquisition and max_chevaux is not None and count >= max_chevaux:
            state['motif_fin_passage'] = ('SYNCHRONISATION_SEULE' if max_chevaux == 0
                                         else 'MAX_CHEVAUX_ATTEINT')
            break
        horse = state['chevaux'][key]
        if (perimetre and action == 'COLLECTE' and not archive_recensement and horse.get('id')
                and (horse.get('sync') == 'A_FAIRE' or
                     (horse.get('collecte') == 'COMPLET' and not horse.get('motif_actualisation')))):
            for ligne in recensement.lignes_associees(suivi, associations, key, 'A_EXAMINER'):
                ligne.update(statut='A_PUBLIER', capture=horse.get('collecte'), id_geny=horse['id'],
                             capture_reutilisee=True)
            horse['sync'] = 'A_FAIRE'
            if publie_par_lot and not horse.get('prochaine_sync_utc'):
                captures_du_passage.add(key)
            save()
            continue
        if acquisition and not horse.get('geny') and horse.get('course_url'):
            from .liens_geny_course import pour_cheval

            link = pour_cheval(cache, horse['engagement'], horse['numero'],
                               horse['nom'], datetime.now(UTC), horse['course_url'])
            if link and (not horse.get('id') or str(horse['id']) == link['id']):
                horse['geny'] = {**link, 'preuve': 'COURSE_GENY_VERIFIEE'}
        recherche_bloquee = (action == 'COLLECTE' and executor_reel and not capture_archivee
                             and recherche_bloquee_avant_navigation(horse))
        if recherche_bloquee and acquisition_seule:
            from .identites_chevaux import memoriser_tentative

            maintenant = datetime.now(UTC)
            horse['prochain_essai_utc'] = (maintenant + timedelta(minutes=30)).isoformat()
            horse['dernier_echec_collecte'] = {'utc': maintenant.isoformat(), 'statut': RECHERCHE_NON_AUTORISEE}
            horse['collecte'] = 'A_REPRENDRE'
            memoriser_tentative(horse, {'statut': RECHERCHE_NON_AUTORISEE}, maintenant.isoformat(), acces=False)
            state['sync_kpi'] = 'A_REPRENDRE'
            identites_differees.add(key)
            continue
        if acquisition and cadence and not capture_archivee and not recherche_bloquee:
            delai = cadence.delai(datetime.now(UTC))
            if delai:
                if delai > INTERVALLE_REPRISE or (deadline is not None and time.monotonic() + delai >= deadline):
                    if perimetre and captures_du_passage:
                        forcer_publication = True
                        continue
                    state['motif_fin_passage'] = 'CADENCE_GENY_DIFFEREE'
                    break
                debut_attente = time.monotonic()
                time.sleep(min(delai, 10))
                attente_geny += time.monotonic() - debut_attente
                continue
        cle_tentative = key
        attempts[(action, cle_tentative)] = attempts.get((action, cle_tentative), 0)+1
        if acquisition:
            statut_initial = 'ECHEC_COLLECTE' if capture_archivee else 'A_EXAMINER'
            lignes = recensement.lignes_associees(suivi, associations, key, statut_initial) if perimetre else ()
            debut_tentative = datetime.now(UTC).isoformat()
            if reprise:
                stamp = datetime.now(UTC).isoformat()
                state.update(collecte_tentee_utc=stamp, sync_kpi='A_REPRENDRE')
                if creneau_reserve and creneau_reserve():
                    state.update(dernier_creneau_reserve_utc=stamp, creneau_reserve=True)
            if reprise:
                attempts[reprise.cle_travail_geny(horse)] = 1
            requete_reelle = not capture_archivee and not recherche_bloquee
            if cadence and requete_reelle:
                cadence.reserver(datetime.now(UTC))
                save()  # Réserver avant de lancer le processus réseau.
            horse['collecte'] = 'EN_COURS'
            # Le checkpoint précédent permet de reprendre une capture interrompue.
            save(distant=bool(reprise) and not cadence)
            # Une clé de contexte peut contenir « : », interdit dans un artefact Actions.
            out = Path('resultats/incremental') / key.replace(':', '_') / str(time.time_ns())
            report, mesure = {}, {}
            client_geny = "navigateur" if executor_reel else "collecteur_injecte"
            preuve_ecart = None
            refus, valide, fin_requete = None, False, None
            debut_requete = time.monotonic()
            try:
                try:
                    if recherche_bloquee:
                        report = {'statut': RECHERCHE_NON_AUTORISEE}
                    elif capture_archivee:
                        report = capture_archivee
                    elif executor_reel:
                        # Les archives DOM conservent leur format et leur contrôle anti-régression.
                        if (horse.get('geny') and not horse.get('lien_candidat')
                                and re.search(r'/cheval/\d+-', horse['geny'].get('url_geny', ''))
                                and (not horse.get('historique_complet_au_utc')
                                     or horse.get('format_structure_geny')
                                     or horse['geny'].get('preuve') == 'REPERTOIRE_GENY')):
                            from .geny_public import collecter
                            client_geny = 'http_direct'
                            horse['lecture_incidents_v2'] = True
                            report = collecter(horse, out, cache_avis=cache) if not reprise else collecter(horse, out)
                        else:
                            if profil is None:
                                profil = tempfile.TemporaryDirectory(prefix='pmu-geny-session-')
                            report = collect(horse, out, profil=profil.name)
                    else:
                        report = collect(horse, out)
                finally:
                    fin_requete = datetime.now(UTC)
                    if requete_reelle:
                        duree_geny += time.monotonic() - debut_requete
                        mesure = lire(out / 'http_geny.json')
                        cache_http = mesure.get('cache_http_par_ressource', {})
                        hits = sum(cache_http.values())
                        hits_cache_http += hits
                        requetes_geny += max(0, mesure.get('requetes', 0) - hits)
                        requetes_par_ressource.update(mesure.get('par_ressource', {}))
                        requetes_par_ressource.subtract(cache_http)
                        for code, nombre in mesure.get('reponses_refusees', {}).items():
                            refus_http[code] += nombre
                    refus = (mesure.get('refus') if requete_reelle else None) or REFUS.get(report.get('statut'))
                if refus and report.get('statut') not in REFUS:
                    report['statut'] = next(statut for statut, code in REFUS.items() if code == refus)
                if refus:
                    raise PermissionError(report['statut'])
                memoriser_resolution(horse,report,out,cache=cache)
                if (not reprise and requete_reelle and executor_reel and client_geny == 'navigateur'
                        and report.get('identite_verifiee') and report.get('dossier')):
                    # Réemploi : analyser la fiche déjà présente avant éventuel rejet de carrière.
                    diagnostic = Path(report['dossier']) / 'diagnostic_geny.html'
                    if diagnostic.is_file():
                        from .avis_reemploi import reutiliser
                        try:
                            capture = instant(report.get('fin_utc'))
                            if capture:
                                report['avis_reemploi'] = reutiliser(
                                    cache, horse, diagnostic.read_text(encoding='utf-8'),
                                    report.get('url_fiche') or '', capture, maintenant=datetime.now(UTC))
                        except Exception as exc:
                            report['avis_reemploi'] = f'ERREUR_AVIS: {type(exc).__name__}'
                if reprise and horse.get('preuve_identite'):
                    reprise.propager_identite(state,horse)
                if not report.get('complet'):
                    report, preuve_ecart = traiter_ecart_unitaire(
                        cache, horse, report, stock_w03=bool(reprise and not ferrures_seules),
                        partant_w02=bool(not reprise and not perimetre and prochains_depart and not nocturne
                                        and horse.get('motif_actualisation') == 'HISTORIQUE_ABSENT_OU_NON_DATE'),
                        collecte_independante=requete_reelle and
                        (not executor_reel or mesure.get('requetes', 0) >
                         sum(mesure.get('cache_http_par_ressource', {}).values())),
                    )
                if report.get('complet'):
                    last = (reprise.derniere_acquisition_validee(cache, state) if reprise else
                            state.get('derniere_acquisition_validee_utc'))
                    origine = 'RATTRAPAGE_GLOBAL' if reprise else 'COLLECTE_INCREMENTALE_PRODUCTION'
                    doc = accepter(cache, horse, report, origine=origine)
                    stamp = horse['historique_complet_au_utc']
                    horse['format_structure_geny'] = bool(doc and doc['performances'] and doc['performances'][0].get('course_geny'))
                    state['derniere_acquisition_validee_utc'] = max(
                        (value for value in (last, stamp) if instant(value)), key=instant)
                    accepted+=1
                    captures_completes.add(str(horse['id']))
                    if premiere_carriere_validee is None:
                        premiere_carriere_validee = round((datetime.now(UTC) - now).total_seconds(), 2)
                    valide = True
                    if doc and doc.get('tolerance_ecart_unitaire'):
                        captures_avec_reserve.add(str(horse['id']))
                        print('HISTORIQUE_VALIDE_AVEC_RESERVE', horse['id'],
                              f"{doc['nombre_extrait']}/{doc['nombre_annonce_geny']}", flush=True)
                else:
                    from .historiques_partiels import PARTIELS

                    if report.get('statut') in PARTIELS:
                        incompletes += 1
                        raise ValueError('CAPTURE_GENY_INCOMPLETE_NON_SAUVEGARDEE')
                    raise ValueError('HISTORIQUE_NON_VALIDE')
                ident = horse['id']
                if not reprise and doc:
                    from .sorties_pmu import par_cheval, rapprocher_geny

                    if sorties_par_cheval is None:
                        sorties_par_cheval = par_cheval(cache)
                    rapprocher_geny(cache, sorties_par_cheval.get(ident, ()), horse['geny'], doc,
                                   id_pmu=horse.get('id_pmu'))
                if not reprise and key != ident:
                    state['chevaux'][ident] = horse
                    del state['chevaux'][key]
                    if perimetre:
                        for contexte, assoc in associations.items():
                            if assoc == key:
                                associations[contexte] = ident
                    if journal_metier:
                        journal_metier.renommer(key, ident)
                    key = ident
                    attempts[('COLLECTE',key)]=1
                # Date de vérification != couverture : Geny peut publier la nouvelle course plus tard.
                race = instant(horse.get('derniere_course_officielle_utc')) if not reprise else None
                if (report.get('complet') and race
                        and horse.get('couverture_derniere_sortie_pmu') not in {'RELUE_SHEETS', 'A_PUBLIER_PMU'}
                        and horse.get('derniere_performance_date', '') < race.astimezone(PARIS).date().isoformat()):
                    doc = capture_valide(cache, ident)
                    horse['derniere_performance_date'] = max((r.get('date', '') for r in doc['performances']), default='')
                    if horse['derniere_performance_date'] < race.astimezone(PARIS).date().isoformat():
                        horse['motif_actualisation'] = 'PUBLICATION_GENY_EN_ATTENTE'
                        horse.pop('prochain_essai_utc', None)
            except Exception as exc:
                if isinstance(exc, subprocess.TimeoutExpired) and profil:
                    profil.cleanup()
                    profil = None
                echec_utc = datetime.now(UTC)
                horse.update(collecte='A_REPRENDRE', erreur=f'{type(exc).__name__}: {exc}')
                if refus or report.get('statut') == 'RECHERCHE_GENY_NON_AUTORISEE':
                    horse['prochain_essai_utc'] = (echec_utc + timedelta(minutes=30)).isoformat()
                else:
                    # Le verrou, la cadence et la déduplication du passage restent en vigueur.
                    horse.pop('prochain_essai_utc', None)
                    if reprise and nocturne and requete_reelle and not (
                            executor_reel and not mesure.get('requetes')):
                        reprise.noter_echec_nocturne(state, horse, echec_utc, report)
                horse['dernier_echec_collecte']={'utc':echec_utc.isoformat(),
                    'statut':report.get('statut') or type(exc).__name__,
                    'motifs':report.get('motifs',[]),'erreur':str(exc),
                    'identite_verifiee':report.get('identite_verifiee'),
                    'nombre_annonce_geny': report.get('nombre_annonce_geny'),
                    'nombre_extrait': report.get('nombre_extrait'),
                    'diagnostic':str(out/'resultat.json')}
                if preuve_ecart:
                    horse['dernier_echec_collecte']['preuve_ecart_unitaire'] = preuve_ecart
                if diagnostic_tolerance := report.get('diagnostic_tolerance_ecart'):
                    horse['dernier_echec_collecte']['diagnostic_tolerance_ecart'] = diagnostic_tolerance
                if requete_reelle and horse.get('course_url') and horse.get('numero'):
                    horse['dernier_echec_collecte']['course_url_essayee'] = horse['course_url']
                if refus:
                    refus_geny[refus] += 1
                    suspendre_geny(cache, state, fin_requete, refus, mesure.get('reprise_au_plus_tot_utc') if requete_reelle else None)
                    if requete_reelle:
                        route = report.get('url_fiche') or (horse.get('geny') or {}).get('url_geny') or horse.get('course_url') or ''
                        journaliser_refus(fin_requete, refus, flux='historiques', client=client_geny,
                                          route=route, mesure=mesure)
                # Le sous-processus peut s'arrêter après la preuve et avant son bilan.
                if not report or refus:
                    memoriser_resolution(horse,report,out,cache=cache)
                    if reprise and horse.get('preuve_identite'):
                        reprise.propager_identite(state,horse)
            finally:
                if not valide and not capture_archivee:
                    for nom in ('historique_geny.json', 'historique_geny.csv', 'diagnostic_geny.html'):
                        for fichier in out.rglob(nom):
                            fichier.unlink(missing_ok=True)
                if requete_reelle or recherche_bloquee:
                    state['sync_kpi'] = 'A_REPRENDRE'
                    from .identites_chevaux import memoriser_tentative
                    memoriser_tentative(horse, report, debut_tentative, acces=bool(mesure), refus=refus)
                if cadence and requete_reelle:
                    cadence.terminer(fin_requete, valide=valide, refus=bool(refus))
                    save()
            if reprise:
                attempts[reprise.cle_travail_geny(horse)] = 1
            count += 1
            for ligne in lignes:
                if capture_archivee:
                    ligne['revalidation_utc'] = debut_tentative
                else:
                    ligne['tentative_utc'] = debut_tentative
                ligne['id_geny'] = horse.get('id')
                if refus or horse.get('collecte') == 'A_REPRENDRE':
                    echec = horse['dernier_echec_collecte']
                    ligne.update(statut='REFUS_GENY' if refus else 'ECHEC_COLLECTE',
                                 motif=echec['erreur'], statut_extraction=echec['statut'])
                elif horse.get('sync') == 'A_FAIRE':
                    ligne.update(statut='A_PUBLIER', capture=horse.get('collecte'))
                else:
                    ligne.update(statut='DEJA_PUBLIE', capture=horse.get('collecte'))
            save()  # Publier les données AVANT toute écriture Sheets.
            if acquisition_seule or horse.get('sync') != 'A_FAIRE':
                if journal_metier:
                    journal_metier.suivre(key, horse)
                continue
            if perimetre and publie_par_lot:
                captures_du_passage.add(key)
                continue
        lot = [key]
        if publie_par_lot:
            maintenant = datetime.now(UTC)
            while len(lot) < taille_lot:
                if perimetre:
                    suivant, type_tache = recensement.tache(
                        suivi, state, associations, True, syncs.union(lot), maintenant)
                else:
                    exclusion = {**attempts, **{('SYNC', cle): 1 for cle in lot}}
                    suivant, type_tache = prochaine_tache(state, maintenant, exclusion, phase='publication')
                if type_tache != 'SYNC':
                    break
                lot.append(suivant)
        syncs.update(lot)
        captures_du_passage.difference_update(lot)
        forcer_publication = False
        if publier and sync is None and sheets_engine is None:
            from .moteur_sheets import SynchroniseurSheets
            sheets_engine = SynchroniseurSheets(cache, os.environ['GOOGLE_SHEETS_ID'])
        erreur_lot = None
        resultats_lot = {}
        if publie_par_lot:
            state['sync_kpi'] = 'A_REPRENDRE'
            try:
                resultats_lot = sheets_engine.synchroniser_lot([state['chevaux'][cle] for cle in lot])
            except Exception as exc:
                erreur_lot = exc
        incident_bloquant = None
        for key in lot:
            attempts[('SYNC', key)] = 1
            horse = state['chevaux'][key]
            try:
                if erreur_lot:
                    raise erreur_lot
                if publie_par_lot:
                    horse['sync_details'] = resultats_lot.get(str(horse.get('id') or key), {})
                elif sync:
                    horse['sync_details'] = sync(horse)
                elif publier:
                    state['sync_kpi'] = 'A_REPRENDRE'
                    horse['sync_details'] = sheets_engine.synchroniser_cheval(
                        horse, include_kpi=False, include_courses=False)
                else:
                    raise RuntimeError('SYNCHRONISATION_NON_CONFIGUREE')
                historique = horse.get('sync_details', {}).get('Historique chevaux', {})
                publication_provee = historique.get('controle', {}).get('statut') == 'VALIDE'
                sans_carriere = horse.get('collecte') == 'COMPLET' and horse.get('nombre_performances') == 0
                if sync is None and not publication_provee and not sans_carriere:
                    raise RuntimeError('RELECTURE_HISTORIQUE_SHEETS_NON_PROUVEE')
                if publication_provee:
                    sync_confirmees.add(str(horse.get('id') or key))
                    ajouts_sheets_confirmes += historique.get('lignes_ajoutees', 0)
                horse.update(sync='OK', sync_utc=datetime.now(UTC).isoformat(), erreur='')
                horse.pop('prochaine_sync_utc', None)
                if journal_metier:
                    journal_metier.suivre(key, horse, publication=True)
                if reprise and horse.get('collecte')=='COMPLET':reprise.valider_sync(state,horse)
                if perimetre:
                    for ligne in recensement.lignes_associees(
                            suivi, associations, key, *recensement.PUBLICATIONS_A_REPRENDRE):
                        preuve = historique.get('controle', {}).get('statut') == 'VALIDE'
                        if preuve:
                            ligne.pop('motif', None)
                        ligne.update(statut='PUBLIE' if preuve else 'IDENTIFIE_SANS_CARRIERE',
                                     publication_utc=horse['sync_utc'] if preuve else None,
                                     performances_ajoutees=historique.get('lignes_ajoutees', 0) if preuve else 0)
            except Exception as exc:
                erreurs_sync += 1
                horse.update(sync='A_FAIRE', erreur=f'{type(exc).__name__}: {exc}',
                             prochaine_sync_utc=(datetime.now(UTC)+timedelta(minutes=10)).isoformat())
                if journal_metier:
                    journal_metier.suivre(key, horse, echec_publication=True)
                if perimetre:
                    for ligne in recensement.lignes_associees(
                            suivi, associations, key, *recensement.PUBLICATIONS_A_REPRENDRE):
                        ligne.update(statut='PUBLICATION_A_REPRENDRE', motif=horse['erreur'],
                                     reprise_utc=horse['prochaine_sync_utc'])
                from .controle_sync_sheets import BlocageSynchronisation
                from .moteur_sheets import SynchronisationOccupee
                if not perimetre and isinstance(exc,(BlocageSynchronisation,SynchronisationOccupee)):
                    incident_bloquant = exc
        save()
        if incident_bloquant:
            if sheets_engine:
                sheets_engine.fermer()
            raise incident_bloquant
    if identites_differees:
        print(f'GENY_IDENTITES_DIFFEREES chevaux={len(identites_differees)}', flush=True)
    if not publication_seule:
        state.setdefault('motif_fin_passage', 'BUDGET_TEMPS_ATTEINT')
    if perimetre:
        suivi.update(motif_fin_passage=state['motif_fin_passage'],
                     prochain_acces_geny_utc=state.get('prochain_acces_geny_utc'))
        suivi['reprise_utc'] = recensement.date_reprise(suivi, datetime.now(UTC))
    if prochains_depart and not reprise:
        from .preparation_prochaines import appliquer
        appliquer(cache,state,datetime.now(UTC),nocturne=nocturne, inclure_avis=True)
    if not publication_seule:
        state['bilan'] = {'chevaux_suivis': len(state['chevaux']), 'tentatives_collecte': count,
                          'captures_validees': accepted, 'captures_partielles': 0,
                          'captures_incompletes_rejetees': incompletes, 'collectes_rejetees': count-accepted}
    state.setdefault('bilan', {}).update(
        synchronisations_en_attente=sum(h.get('sync') == 'A_FAIRE' for h in state['chevaux'].values()),
        actualisations_en_attente=sum(bool(h.get('motif_actualisation')) for h in state['chevaux'].values()))
    state['statut'] = ('PARTIEL_REPRENABLE' if state['bilan']['actualisations_en_attente'] or
                       state['bilan']['synchronisations_en_attente'] else 'A_JOUR')
    if reprise:
        state.update(controle_ordonnancement_utc=datetime.now(UTC).isoformat(),
                     motif_ordonnancement=state['motif_fin_passage'])
        reprise.preparer_noms_passes(cache, state, datetime.now(UTC))
        reprise.bilan(state)
        reprise.persister_etat(cache, state)
    priorite_pmu = (motif if publication_seule else state.get('motif_fin_passage')) == 'ECHEANCE_PMU_PRIORITAIRE'
    if priorite_pmu and sheets_engine is not None:
        sheets_engine.fermer()
    if publier and sync is None and not priorite_pmu and (
            sheets_engine is not None or state.get('sync_kpi') == 'A_REPRENDRE'):
        from .moteur_sheets import SynchroniseurSheets
        if sheets_engine is None:sheets_engine=SynchroniseurSheets(cache,os.environ['GOOGLE_SHEETS_ID'])
        try:
            if reprise:
                sheets_engine.synchroniser_correspondances()
                state['sync_kpi_details'] = sheets_engine.synchroniser_kpi()
            else:
                options = {'avis_geny': True} if any((cache / dossier).is_dir() for dossier in ('avis_geny', 'avis_geny_reemploi')) else {}
                controle = sheets_engine.synchroniser_correspondances(include_kpi=True, reprises=True, **options)
                a_reprendre = controle.pop('publications_a_reprendre', [])
                reinscrire_publications(cache, state, a_reprendre)
                for ident in set(a_reprendre) & sync_confirmees:
                    h = state['chevaux'].get(ident)
                    if h and h.get('sync') == 'A_FAIRE':
                        details = h.get('sync_details', {}).get('Historique chevaux', {})
                        if details.get('lignes_ajoutees') == 0 and not details.get('cellules_actualisees'):
                            print(f'::warning::Sheets : écart persistant sans modification pour {ident}, à reprendre au prochain passage normal.')
                publication_avis = controle.pop('Courses & Prévisions', {}).get('avis_geny')
                if publication_avis is not None:
                    controle['avis_geny'] = publication_avis
                state['sync_kpi_details'] = controle
            attente = sum(h.get('sync') == 'A_FAIRE' for h in state['chevaux'].values())
            state['bilan']['synchronisations_en_attente'] = attente
            if attente:
                state['statut'] = 'PARTIEL_REPRENABLE'
            state['sync_kpi']='OK'
            state['sync_kpi_utc']=datetime.now(UTC).isoformat()
        except Exception as exc:
            state['sync_kpi'] = 'A_REPRENDRE'
            if publication_seule:
                erreur_reconciliation = f'{type(exc).__name__}: {exc}'
                state['statut'] = 'PARTIEL_REPRENABLE'
            save()
            if publication_seule:
                print('BILAN_INCREMENTAL ' + json.dumps({'phase': phase, **state['publication_cycle']}), flush=True)
            raise
        finally:sheets_engine.fermer()
    save()
    if journal_metier:
        for key in captures_du_passage:
            journal_metier.suivre(key, state['chevaux'][key])
        sheets = (sheets_engine.session.lectures, sheets_engine.session.ecritures) if sheets_engine else (0, 0)
        journal_metier.terminer(state, fin=datetime.now(UTC), sheets=sheets,
                               motif=motif if publication_seule else state['motif_fin_passage'])
    if publication_seule and erreurs_sync:
        raise PublicationsSheetsAReprendre(state)
    return suivi if perimetre else state


def afficher_bilan_passage(phase, bilan):
    """Afficher les compteurs du passage dans les logs et le résumé Actions."""
    champs = (
        ('Tentatives de collecte', 'tentatives_collecte'),
        ('Requêtes HTTP Geny', 'requetes_http_geny'),
        ('Carrières complètes validées', 'carrieres_completes_distinctes'),
        ('Délai première carrière validée (s)', 'premiere_carriere_validee_secondes'),
        ('Dont carrières validées avec réserve', 'captures_avec_reserve'),
        ('Captures incomplètes écartées', 'captures_incompletes_rejetees'),
        ('Chevaux relus dans Sheets', 'chevaux_confirmes_sheets'),
        ('Nouvelles lignes confirmées dans Sheets', 'performances_ajoutees_et_confirmees_sheets'),
        ('Synchronisations en attente', 'synchronisations_en_attente'),
        ('Motif de fin', 'motif_fin_passage'),
    )
    titre = f'### W02 · {phase}'
    lignes = [titre, '', '| Indicateur | Valeur |', '| :-- | --: |']
    lignes.extend(f'| {libelle} | {bilan.get(champ, "—")} |' for libelle, champ in champs)
    rapport = '\n'.join(lignes)
    print(rapport, flush=True)
    if chemin := os.getenv('GITHUB_STEP_SUMMARY'):
        try:
            with open(chemin, 'a', encoding='utf-8') as flux:
                print(rapport, file=flux, end='\n\n')
        except OSError:
            print('::warning::Le résumé Actions W02 est indisponible.', flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cache', default='cache_pmu')
    parser.add_argument('--max-minutes', type=int, default=15)
    parser.add_argument('--max-chevaux', type=int)
    parser.add_argument('--publier', action='store_true')
    parser.add_argument('--nocturne', action='store_true')
    parser.add_argument('--local', action='store_true', help='Publications sans requête Geny')
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument('--acquisition-seule', action='store_true')
    phases.add_argument('--publication-seule', action='store_true')
    parser.add_argument('--date-courses')
    parser.add_argument('--hippodrome')
    parser.add_argument('--archive-recensement', type=Path)
    parser.add_argument('--archive-execution')
    args = parser.parse_args()
    if args.archive_recensement and not args.date_courses:
        parser.error('--archive-recensement exige le périmètre du recensement')
    if args.archive_execution and (not args.archive_recensement or not args.archive_execution.isdigit()):
        parser.error('--archive-execution exige un numéro de passage et des archives locales')
    if bool(args.date_courses) != bool(args.hippodrome):
        parser.error('--date-courses et --hippodrome doivent être fournis ensemble')
    if args.max_minutes < 1 or (args.max_chevaux is not None and args.max_chevaux < 1):
        parser.error('Bornes positives requises')
    if args.acquisition_seule or args.publication_seule:
        if args.date_courses or args.local or args.publier or (args.publication_seule and args.nocturne):
            parser.error('Phases indépendantes réservées à la collecte ou à la publication incrémentale')
        if args.publication_seule and not all(os.environ.get(k) for k in
                                             ('GOOGLE_SHEETS_ID', 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON')):
            raise SystemExit('Secrets Sheets absents : publication à reprendre')
        phase = 'publication' if args.publication_seule else 'acquisition'
        from .echeances_production import motif_pause_collecte_nocturne, protection_jalons

        def garder_echeance():
            maintenant = datetime.now(UTC)
            if args.nocturne:
                return motif_pause_collecte_nocturne(args.cache, maintenant)
            if args.acquisition_seule and not creneau_w02(maintenant):
                return 'WF02_HORS_CRENEAU_06H_00H'
            return 'ECHEANCE_PMU_PRIORITAIRE' if protection_jalons(args.cache, maintenant) else None

        erreur = None
        try:
            state = run(Path(args.cache), max_minutes=args.max_minutes, max_chevaux=args.max_chevaux,
                        publier=args.publication_seule, prochains_depart=args.acquisition_seule, phase=phase,
                        nocturne=args.nocturne, manquants_seulement=args.nocturne,
                        stop_requested=garder_echeance)
        except PublicationsSheetsAReprendre as exc:
            state, erreur = exc.state, exc
        cycle = 'publication_cycle' if args.publication_seule else 'collecte_cycle'
        bilan = state.get('bilan', {})
        if args.publication_seule:
            champs = ('chevaux_suivis', 'synchronisations_en_attente', 'actualisations_en_attente')
            bilan = {champ: bilan[champ] for champ in champs if champ in bilan}
            bilan.update(tentatives_collecte=0, requetes_http_geny=0)
        if args.acquisition_seule:
            bilan = {**bilan, 'motif_fin_passage': state['motif_fin_passage'],
                     'couverture_par_jour': state['preparation_prochaines_courses']['couverture_par_jour'],
                     'couverture_avis_geny': state['preparation_prochaines_courses'].get('couverture_avis_geny', {})}
        bilan_phase = {'phase': phase, **bilan, **state.get(cycle, {})}
        afficher_bilan_passage(phase, bilan_phase)
        print('BILAN_INCREMENTAL ' + json.dumps(bilan_phase), flush=True)
        if args.acquisition_seule and not bilan.get('captures_validees') and (
                bilan.get('tentatives_collecte') or state.get('motif_fin_passage') == 'COOLDOWN'
                or state.get(cycle, {}).get('chevaux_differes_sans_lien_geny')):
            print('::warning::Aucune carrière complète validée. Voir le bilan des accès et identités.')
        if args.acquisition_seule and args.nocturne and state['motif_fin_passage'] == 'TERMINE':
            if output := os.getenv('GITHUB_OUTPUT'):
                with open(output, 'a', encoding='utf-8') as stream:
                    print('stock_libre=true', file=stream)
        if erreur:
            raise erreur
        return
    if args.date_courses and not args.publier:
        from .recensement_historiques import bilan, ouvrir
        _, suivi = ouvrir(Path(args.cache), args.date_courses, args.hippodrome)
        print(json.dumps(bilan(suivi), ensure_ascii=False))
        return
    if not args.publier:
        state = alimenter(Path(args.cache), datetime.now(UTC))
        print(json.dumps({'mode': 'INVENTAIRE_SANS_RESEAU', 'chevaux': len(state['chevaux'])}))
        return
    if not all(os.environ.get(k) for k in ('GOOGLE_SHEETS_ID', 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON')):
        raise SystemExit('Secrets Sheets absents : aucune collecte lancée')
    if args.date_courses:
        # Un recensement ne peut pas monopoliser le verrou de production.
        from .echeances_production import besoin_pmu, planifier
        from .recensement_historiques import date_reprise

        sortie_actions = os.getenv('GITHUB_OUTPUT')
        cache = Path(args.cache)
        suivi = run(cache, max_minutes=7, publier=True,
                    stop_requested=lambda: besoin_pmu(cache, datetime.now(UTC)),
                    perimetre=(args.date_courses, args.hippodrome),
                    archive_recensement=args.archive_recensement, archive_execution=args.archive_execution)
        print('BILAN_RECENSEMENT ' + json.dumps(suivi['bilan'], ensure_ascii=False))
        motif = suivi['motif_fin_passage']
        reprise = suivi.get('reprise_utc') or date_reprise(suivi, datetime.now(UTC))
        if sortie_actions:
            secours = (motif == 'ECHEANCE_PMU_PRIORITAIRE'
                       and planifier(cache, datetime.now(UTC))['secours_pmu'])
            with open(sortie_actions, 'a') as output:
                output.write(f"secours_pmu={str(secours).lower()}\n")
                output.write(f"priorite_pmu={str(motif == 'ECHEANCE_PMU_PRIORITAIRE').lower()}\n")
                if reprise:
                    output.write(f'reprise_utc={reprise}\n')
        return
    from .rattrapage_historiques import priorite_production
    from .echeances_production import besoin_pmu, motif_pause_collecte_nocturne
    cache = Path(args.cache)
    verifier_echeances = motif_pause_collecte_nocturne if args.nocturne else besoin_pmu
    state = run(cache, max_minutes=args.max_minutes, max_chevaux=0 if args.local else args.max_chevaux, publier=True,
                prochains_depart=True, nocturne=args.nocturne,
                stop_requested=lambda:(('WF02_HORS_CRENEAU_06H_00H'
                    if not args.nocturne and not creneau_w02(datetime.now(UTC)) else None)
                    or verifier_echeances(cache, datetime.now(UTC))
                    or (not nuit_collecte(datetime.now(UTC))
                        and priorite_production({'.github/workflows/pmu-v16.yml'}))))
    afficher_bilan_passage('collecte et publication', {
        **state['bilan'], **state['collecte_cycle'], 'motif_fin_passage': state['motif_fin_passage'],
    })
    print('BILAN_INCREMENTAL '+json.dumps({**state['bilan'],
        'motif_fin_passage':state['motif_fin_passage'],
        'couverture_par_jour':state['preparation_prochaines_courses']['couverture_par_jour'],
        'couverture_avis_geny':state['preparation_prochaines_courses'].get('couverture_avis_geny', {}),
        'collecte_cycle': state['collecte_cycle']}))


if __name__ == '__main__':
    main()
