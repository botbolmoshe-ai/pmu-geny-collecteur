"""Planifier et attester les publications H-4/H-3/H-2, sans dépendance réseau."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from collections import defaultdict
import os
import re
from pathlib import Path
from dashboard.trot_analytics.dates import PARIS, instant_iso as instant

from .selection_metier_v20_4 import hippodrome_exclu, hors_perimetre_restreint

PHASES = {'H4': timedelta(hours=4), 'H3': timedelta(hours=3), 'H2': timedelta(hours=2)}
PHASES_LECTURE = (*PHASES, 'H1')
VERSION_JALONS = 'H3_H2_QUOTIDIENS'
DEBUT_JALON_H4 = date(2026, 12, 10)
PERIODE_CONTROLE = timedelta(minutes=5)
MARGE = timedelta(minutes=30)
BUDGET_MAX_RATTRAPAGE_MINUTES = 30
PAUSE_GLOBALE_GENY = timedelta(minutes=20)
AVIS_GENY_ETAT = "orchestration/avis_geny_futurs.json"


def lire(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def sauver(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    tmp.replace(path)


def courses_du_jour(cache, now):
    day = now.astimezone(PARIS).date().isoformat()
    return day, list(selection_predictive(lire(Path(cache)/'sources_pmu'/f'programme_{day}.json')).values())


STATUTS_PUBLIES = {'PUBLIE_A_TEMPS', 'PUBLIE_EN_RETARD'}


def course_annulee(course):
    return course.get('statut_pmu') in {'ANNULEE', 'COURSE_ANNULEE', 'REUNION_ANNULEE'}


def identite_course(course):
    """Caractéristiques indépendantes de l'heure annoncée dans le programme PMU."""
    fields = ('date', 'code', 'hippodrome', 'nom', 'discipline', 'distance_m')
    return {field: course[field] for field in fields} if all(course.get(f) for f in fields) else None


def inventaire_pmu(programme):
    return programme.get('inventaire_reunions', programme.get('programme', []))


VERSION_PERIMETRE = 'P1_P2_V1'


def selection_predictive(programme):
    """Le programme métier est la preuve d'appartenance, y compris pour les archives."""
    courses = programme.get('programme')
    if courses is None:
        courses = [c for c in inventaire_pmu(programme) if c.get('top3_attendu', True)]
    return {c['code']: c for c in courses
            if c.get('priorite_metier', 'P1') in {'P1', 'P2'} and not course_annulee(c)
            and not hippodrome_exclu(c.get('hippodrome')) and not hors_perimetre_restreint(c)}


def filtre_evaluation(cache):
    """Mettre en cache le périmètre daté durant une lecture de corpus ou de registre."""
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def selection(day):
        programme = lire(Path(cache)/'sources_pmu'/f'programme_{day}.json')
        return programme, selection_predictive(programme)

    def admissible(key, limite=None):
        day, _, code = key.partition('_')
        programme, courses = selection(day)
        if not programme:
            return True  # Anciennes archives sans programme durable.
        course = courses.get(code)
        if not course:
            return False
        limite = limite or instant(course.get('depart'))
        return not limite or statut_selection(programme, code, limite) == 'EXIGIBLE'

    return admissible


def document_programme(precedent, courses, inventaire, observation):
    selection = selection_predictive({'programme': courses})
    historique = precedent.get('perimetre_predictif', {}).get('revisions', [])

    def decisions(selection):
        return {code: {champ: c.get(champ) for champ in ('priorite_metier', 'motif_selection', 'depart')}
                for code, c in sorted(selection.items())}

    decision = decisions(selection)
    if not historique and precedent:
        historique = [{'observation_utc': precedent.get('date_controle_utc'), 'archive_anterieure': True,
                       'selection': decisions(selection_predictive(precedent))}]
    if not historique or historique[-1]['selection'] != decision:
        historique = [*historique, {'observation_utc': observation, 'selection': decision}]
    return {'date_controle_utc': observation, 'programme': courses, 'inventaire_reunions': inventaire,
            'courses_jalons': list(selection.values()),
            'perimetre_predictif': {'version': VERSION_PERIMETRE, 'revisions': historique}}


def statut_selection(programme, code, limite):
    """Qualifier une entrée observée après la limite à partir des révisions PMU."""
    revisions = programme.get('perimetre_predictif', {}).get('revisions', [])
    if not revisions:
        return 'EXIGIBLE'
    avant = [r for r in revisions if (stamp := instant(r.get('observation_utc'))) and stamp <= limite]
    if not avant:
        if revisions[0].get('archive_anterieure') and code in revisions[0]['selection']:
            return 'EXIGIBLE'
        return 'PROGRAMME_INITIAL_APRES_LIMITE'
    return 'EXIGIBLE' if code in avant[-1]['selection'] else 'SELECTION_MODIFIEE_APRES_LIMITE'


def reunions_du_jour(cache, day, *, programme=None, inventaire=None):
    if programme is None:
        programme = lire(Path(cache)/'sources_pmu'/f'programme_{day}.json')
    if inventaire is None:
        inventaire = inventaire_pmu(programme)
    selection = selection_predictive(programme)
    suivies = {code.split('C', 1)[0] for code in selection}
    for revision in programme.get('perimetre_predictif', {}).get('revisions', []):
        suivies.update(code.split('C', 1)[0] for code in revision['selection'])
    groupes = defaultdict(list)
    for course in inventaire:
        ident = re.fullmatch(r'(R[1-9]\d*)C[1-9]\d*', course.get('code', ''))
        if ident and not hippodrome_exclu(course.get('hippodrome')):
            groupes[ident[1]].append(course)
    for ident, courses in sorted(groupes.items()):
        maintenues = [c for c in courses if not course_annulee(c)]
        a_traiter = [c for c in courses if not hors_perimetre_restreint(c)]
        attendues = [{**selection[c['code']], **c} for c in maintenues
                     if c['code'] in selection and not hors_perimetre_restreint(c)]
        if not a_traiter:
            continue
        if ident not in suivies:
            continue
        departs = [instant(c.get('depart')) for c in maintenues]
        hippodromes = {c['hippodrome'].strip().casefold() for c in courses if c.get('hippodrome')}
        coherent = (bool(departs) and all(d and d.astimezone(PARIS).date().isoformat() == day for d in departs)
                    and len(hippodromes) <= 1
                    and len({c['code'] for c in courses}) == len(courses))
        yield {
            'reunion': f'{day}_{ident}', 'date': day, 'courses': a_traiter,
            'hippodrome': next((c['hippodrome'] for c in courses if c.get('hippodrome')), None),
            'attendues': attendues, 'coherente': coherent,
            'premier_depart': min(departs).astimezone(timezone.utc) if coherent else None,
            'dernier_depart': max(departs).astimezone(timezone.utc) if coherent else None,
        }


DEBUT_COLLECTE_GENY_JOUR = 6
FIN_COLLECTE_GENY_JOUR = 24
FIN_PRIORITE_GENY_JOUR = 23


def creneau_nocturne(now):
    return not DEBUT_COLLECTE_GENY_JOUR <= now.astimezone(PARIS).hour < 21


def creneau_w02(now):
    return DEBUT_COLLECTE_GENY_JOUR <= now.astimezone(PARIS).hour < FIN_COLLECTE_GENY_JOUR


def creneau_nocturne_geny(now):
    return not DEBUT_COLLECTE_GENY_JOUR <= now.astimezone(PARIS).hour < FIN_PRIORITE_GENY_JOUR


def hors_fenetre_jalons(now):
    return not 7 <= now.astimezone(PARIS).hour < 23


def echeances_en_fenetre(first):
    jour = first.astimezone(PARIS).date()
    echeances = {phase: first - offset for phase, offset in PHASES.items()
                 if phase != 'H4' or jour >= DEBUT_JALON_H4}
    return {phase: deadline for phase, deadline in echeances.items()
            if not hors_fenetre_jalons(deadline)}


def phase_ulterieure_publiee(preuves, phase):
    return any(PHASES[autre] < PHASES[phase] and preuves.get(autre, {}).get('statut') in STATUTS_PUBLIES
               for autre in PHASES)


FRAICHEUR_PREPARATION_NOCTURNE = timedelta(hours=24)
PERIODE_PROGRAMME_JOUR = timedelta(minutes=30)
PERIODE_CYCLE_GLOBAL = timedelta(minutes=45)


def profil_preparation_disponible(cache, date, course, now):
    depart = instant(course.get('depart'))
    if not depart or depart <= now:
        return True
    profil = lire(cache / 'partants_actuels' / f"{date}_{course['code']}.json")
    capture = instant(profil.get('capture_utc'))
    chevaux = profil.get('chevaux', {})
    declares = course.get('nombre_declares')
    return bool(capture and timedelta(0) <= now - capture <= FRAICHEUR_PREPARATION_NOCTURNE
                and chevaux and (not declares or len(chevaux) == int(declares)))


def fichier_j1(date):
    return Path('qualite/preparations_j1') / f'{date}.json'


def obligation_j1(cache, now, date_forcee=None):
    local = now.astimezone(PARIS)
    demain = (local.date() + timedelta(days=1)).isoformat()
    if date_forcee:
        if date_forcee not in {local.date().isoformat(), demain}:
            raise ValueError('DATE_PREPARATION_J1_HORS_J_OU_J1')
        return {'date': date_forcee, 'creneau': now.isoformat(),
                'controle_21h': date_forcee != demain or local.hour >= 21, 'manuel': True}
    if 7 <= local.hour < 18:
        return None
    apres_minuit = local.hour < 7
    date = local.date().isoformat() if apres_minuit else demain
    soir = local - timedelta(days=apres_minuit)
    echeance = soir.replace(hour=21, minute=0, second=0, microsecond=0)
    debut = (local.replace(minute=local.minute // 30 * 30, second=0, microsecond=0)
             if local < echeance else echeance)
    precedent = lire(cache / fichier_j1(date))
    if apres_minuit and not precedent:
        programme = lire(cache / 'sources_pmu' / f'programme_{date}.json')
        capture = instant(programme.get('date_controle_utc'))
        if not capture or capture.astimezone(PARIS).date() != soir.date():
            return None  # La préparation nocturne normale acquiert alors le programme.
    creneau = instant(precedent.get('creneau'))
    essai = instant(precedent.get('controle_utc'))
    if creneau and essai and debut <= creneau <= essai <= now:
        if (local < echeance or (precedent.get('publication_complete') and precedent.get('streamlit'))
                or now - essai < PERIODE_PROGRAMME_JOUR):
            return None
    return {'date': date, 'creneau': debut.isoformat(), 'controle_21h': local >= echeance}


def preparation_nocturne(cache, now):
    local = now.astimezone(PARIS)
    date = (local.date() + timedelta(days=local.hour >= 21)).isoformat()
    sources = cache / 'sources_pmu'
    programme = lire(sources / f'programme_{date}.json')
    controle = instant(programme.get('date_controle_utc'))
    if (controle and timedelta(0) <= now - controle <= FRAICHEUR_PREPARATION_NOCTURNE
            and all(profil_preparation_disponible(cache, date, course, now)
                    for course in programme.get('programme', []))):
        return None
    diagnostic = lire(sources / f'diagnostic_{date}.json')
    dernier_essai = instant(diagnostic.get('horodatage_utc'))
    if dernier_essai and timedelta(0) <= now - dernier_essai < timedelta(hours=1):
        return None
    return date



def course_ouverte(cache, day, course, now):
    depart = instant(course.get('depart'))
    statut = course.get('statut_pmu') or ''
    if (depart is None or now >= depart or course_annulee(course)
            or hippodrome_exclu(course.get('hippodrome')) or hors_perimetre_restreint(course)
            or statut in {'DEPART_DONNE', 'COURSE_EN_COURS', 'FIN_COURSE'}
            or statut.startswith('ARRIVEE_')):
        return False
    arrivee = lire(cache/'arrivees'/f"{day}_{course['code']}.json")
    if not arrivee:
        return True
    verifie = instant(arrivee.get('verifie_utc'))
    return bool(verifie and now < verifie)


def jalons_du_jour(cache, day, reunions=None):
    cache = Path(cache)
    archive = lire(cache/'jalons/jours'/f'{day}.json')
    programme = lire(cache/'sources_pmu'/f'programme_{day}.json')
    departs = [
        depart.astimezone(timezone.utc)
        for course in selection_predictive({'programme': programme.get('programme', [])}).values()
        if (depart := instant(course.get('depart'))) and depart.astimezone(PARIS).date().isoformat() == day
    ]
    first = instant(archive.get('reference_utc')) or min(departs, default=None)
    reunions = list(reunions_du_jour(cache, day)) if reunions is None else reunions
    courses = {c['code']: c for r in reunions if r['coherente'] for c in r['attendues']}
    return first, courses, archive


def preuve_jalon(proof, first, phase):
    publication = instant(proof.get('publication_utc'))
    return (proof.get('version_jalons') == VERSION_JALONS and proof.get('statut') in STATUTS_PUBLIES
            and instant(proof.get('reference_utc')) == first
            and publication is not None and publication >= first - PHASES[phase])


def planifier_jalons(cache, day, now, reunions=None):
    needs, upcoming = [], []
    first, courses, archive = jalons_du_jour(cache, day, reunions)
    programme = lire(Path(cache)/'sources_pmu'/f'programme_{day}.json')
    if first:
        ouvertes = sorted((c for c in courses.values() if course_ouverte(cache, day, c, now)),
                          key=lambda c: (instant(c['depart']), c['code']))
        preuves = {c['code']: lire(cache/'jalons'/f"{day}_{c['code']}.json") for c in ouvertes}
        priorite_finale = (now >= first - PHASES['H2'] and (
            hors_fenetre_jalons(first - PHASES['H3']) or
            archive.get('jalons', {}).get('H3') or
            (ouvertes and instant(ouvertes[0]['depart']) <= now + PERIODE_CONTROLE)))
        echeances = echeances_en_fenetre(first)
        ordre = ('H2', 'H3', 'H4') if priorite_finale else PHASES
        for phase in ordre:
            if phase not in echeances:
                continue
            deadline = echeances[phase]
            restantes = [
                c for c in ouvertes
                if statut_selection(programme, c['code'], deadline) == 'EXIGIBLE'
                and preuves[c['code']].get(phase, {}).get('statut') not in STATUTS_PUBLIES
                and not phase_ulterieure_publiee(preuves[c['code']], phase)
            ]
            if not restantes:
                continue
            if now < deadline:
                upcoming.append(deadline)
            elif not needs:
                # Un passage par version. Le prochain contrôle reprend les échéances restantes.
                needs = [{'course': f"{day}_{c['code']}", 'phase': phase,
                          'echeance': deadline.isoformat(), 'reference_utc': first.isoformat(),
                          'depart': c['depart']}
                         for c in restantes]
            else:
                upcoming.append(deadline)
    return first, needs, upcoming


def protection_jalons(cache, now, *, marge=None):
    """Réserver les écritures PMU à l’approche des jalons et des rapprochements."""
    from .rapprochement_reunions import planifier_rapprochements

    cache = Path(cache)
    day = now.astimezone(PARIS).date().isoformat()
    _, jalons, upcoming = planifier_jalons(cache, day, now)
    planifier_rapprochements(cache, now, premieres_echeances=upcoming)
    marge = MARGE_COLLECTE if marge is None else marge
    return bool(jalons or (upcoming and min(upcoming) <= now + marge))


def planifier(cache, now, force=False, date_j1=None):
    if now.tzinfo is None:
        raise ValueError('Heure avec fuseau obligatoire')
    now = now.astimezone(timezone.utc)
    cache = Path(cache)
    previous = lire(cache/'orchestration/production_etat.json')
    last = instant(previous.get('dernier_global_publie_utc'))
    jour_local = now.astimezone(PARIS).date()
    day = jour_local.isoformat()
    nuit = creneau_nocturne(now)
    dernier_cycle = instant(previous.get('dernier_global_plan_utc')) or last
    origine = now.astimezone(PARIS).replace(hour=7, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    ouverture = origine - timedelta(hours=1)
    reprise_matin = ouverture <= now < origine
    slot = ouverture if reprise_matin else origine + ((now - origine) // PERIODE_CYCLE_GLOBAL) * PERIODE_CYCLE_GLOBAL
    global_due = not nuit and (force or not dernier_cycle or not slot <= dernier_cycle <= now)
    preparation = preparation_nocturne(cache, now) if nuit else None
    secours_programme = False
    if not nuit:
        programme = lire(cache/'sources_pmu'/f'programme_{day}.json')
        capture = instant(programme.get('date_controle_utc'))
        diagnostic = lire(cache/'sources_pmu'/f'diagnostic_{day}.json')
        essai = instant(diagnostic.get('horodatage_utc'))
        if ((not capture or not timedelta(0) <= now-capture < PERIODE_PROGRAMME_JOUR)
                and (not essai or not timedelta(0) <= now-essai < timedelta(minutes=5))):
            secours_programme = not capture or not timedelta(0) <= now-capture < MARGE
            if not global_due:
                preparation = day
    erreurs = []
    reunions = list(reunions_du_jour(cache, day))
    erreurs.extend({'reunion': r['reunion'], 'motif': 'PROGRAMME_REUNION_INCOHERENT'}
                   for r in reunions if not r['coherente'])
    first, needs, upcoming = planifier_jalons(cache, day, now, reunions)
    prochain_jalon = min(upcoming).isoformat() if upcoming else None
    if not nuit:
        upcoming.append(origine if reprise_matin else slot + PERIODE_CYCLE_GLOBAL)
    selection = list(dict.fromkeys(item['course'].split('_', 1)[1] for item in needs))
    from .rapprochement_reunions import planifier_rapprochements
    prochains_rapprochements = []
    results = planifier_rapprochements(cache, now, prochaines=prochains_rapprochements)
    upcoming.extend(prochains_rapprochements)
    from .retrospective_production import bilan_a_produire
    veille = jour_local - timedelta(days=1)
    bilan = (veille.isoformat() if not selection and
             (not upcoming or min(upcoming) > now + MARGE_COLLECTE) and
             bilan_a_produire(cache, veille, now) else None)
    j1 = obligation_j1(cache, now, date_j1)
    secours = bool(selection or results or j1 or (nuit and preparation) or secours_programme or global_due or bilan)
    return {'plan_utc':now.isoformat(), 'date':day, 'erreurs': erreurs, 'version_jalons':VERSION_JALONS,
            'executer':bool(global_due or selection or results or j1 or preparation or bilan),
            'mode': ('JALONS' if selection else 'RAPPROCHEMENT' if results else
                     'PREPARATION_J1' if j1 else 'PREPARATION_JOUR' if preparation else 'GLOBAL' if global_due else
                     'BILAN' if bilan else 'ATTENTE'),
            'date_preparation': preparation, 'preparation_j1': j1, 'date_bilan': bilan, 'global_du': global_due, 'secours_pmu': secours,
            'reference_jalons_utc': first.isoformat() if first else None,
            'selection':selection, 'prochain_jalon_utc':prochain_jalon, 'jalons_dus':needs, 'rapprochements_dus':results,
            'prochain_rapprochement_utc': min(prochains_rapprochements).isoformat() if prochains_rapprochements else None,
            'prochain_besoin_utc':min(upcoming).isoformat() if upcoming else None}


def besoin_pmu(cache, now):
    """Réserver le créneau avant une échéance, même si le cron est retardé."""
    if creneau_nocturne_geny(now):
        return motif_pause_collecte_nocturne(cache, now)
    plan = planifier(cache, now)
    if plan['secours_pmu'] or any(
            (prochain := instant(plan[field])) and prochain <= now + MARGE_COLLECTE
            for field in ('prochain_jalon_utc', 'prochain_rapprochement_utc')):
        return 'ECHEANCE_PMU_PRIORITAIRE'
    return None


# Sous-processus (240 s), cadence adaptative (60 s), sauvegarde et relais.
MARGE_COLLECTE = timedelta(minutes=8)


def attente_jalon(plan, now):
    prochains = [stamp for field in ('prochain_jalon_utc', 'prochain_rapprochement_utc')
                 if (stamp := instant(plan.get(field)))]
    prochain = min(prochains, default=None)
    if (prochain and not plan.get('jalons_dus') and not plan.get('rapprochements_dus')
            and timedelta(0) < prochain - now <= PERIODE_CONTROLE):
        return prochain - now
    return timedelta(0)


def limite_collecte_nocturne(cache, now):
    from .rapprochement_reunions import planifier_rapprochements

    cache = Path(cache)
    local = now.astimezone(PARIS)
    if not creneau_nocturne_geny(now):
        return timedelta(), 'HORS_CRENEAU_NOCTURNE'
    date_fin = local.date() + timedelta(days=int(local.hour >= FIN_PRIORITE_GENY_JOUR))
    fin = datetime.combine(date_fin, datetime.min.time(), PARIS).replace(hour=DEBUT_COLLECTE_GENY_JOUR)
    restant = fin.astimezone(timezone.utc) - now - MARGE_COLLECTE
    if restant <= timedelta():
        return timedelta(), 'HORS_CRENEAU_NOCTURNE'
    _, jalons, upcoming = planifier_jalons(cache, local.date().isoformat(), now)
    if jalons:
        return timedelta(), 'ECHEANCE_PMU_PRIORITAIRE'
    # Une reprise d'arrivée après une première tentative n'immobilise pas
    # Geny à chaque tick de cinq minutes. Le premier H+30 garde sa réserve.
    planifier_rapprochements(cache, now, premieres_echeances=upcoming)
    if upcoming:
        restant = min(restant, min(upcoming) - now - MARGE_COLLECTE)
    if restant <= timedelta():
        return timedelta(), 'ECHEANCE_PMU_PRIORITAIRE'
    return restant, None


def motif_pause_collecte_nocturne(cache, now):
    return limite_collecte_nocturne(cache, now)[1]


def budget_collecte_nocturne(cache, now):
    restant, _ = limite_collecte_nocturne(cache, now)
    return min(BUDGET_MAX_RATTRAPAGE_MINUTES, restant // timedelta(minutes=1))


def fin_creneau_w03(now):
    paris = now.astimezone(PARIS)
    if paris.hour < DEBUT_COLLECTE_GENY_JOUR:
        restant = timedelta(minutes=20 - paris.minute % 20,
                            seconds=-paris.second, microseconds=-paris.microsecond)
        return now.astimezone(timezone.utc) + restant
    return None


def budget_w03(now):
    """Limiter un passage automatique à la fenêtre et à son créneau de 20 min."""
    fin = fin_creneau_w03(now)
    return min(15, (fin - now) // timedelta(minutes=1)) if fin else 0


def etat_cooldown_geny(cache, now, *, prod=None, back=None):
    """Dater l'observation et conserver l'échéance, même après expiration."""
    cache = Path(cache)
    if prod is None:
        prod = lire(cache / 'collecte_incrementale/etat.json')
    if back is None:
        back = lire(cache / 'rattrapage_historiques/etat.json')
    journal = lire(cache / 'etat_persistant.json')
    incident = journal.get('dernier_blocage_geny') or {}
    blocked = instant(incident.get('utc'))
    pauses = [instant(state.get('prochain_acces_geny_utc')) for state in (prod, back)]
    if blocked:
        pauses.append(blocked + PAUSE_GLOBALE_GENY)
    # Cette échéance concerne un refus de la source, pas un report individuel.
    pauses.append(instant(incident.get('reprise_au_plus_tot_utc')))
    pauses.append(instant(lire(cache / AVIS_GENY_ETAT).get('pause_partagee_utc')))
    deadline = max((pause for pause in pauses if pause), default=None)
    active = bool(deadline and deadline > now)
    return {
        'controle_utc': now.isoformat(),
        'dernier_incident': incident if blocked else None,
        'echeance_utc': deadline.isoformat() if deadline else None,
        'actif': active,
        'etat': 'ACTIF' if active else 'EXPIRE' if deadline else 'ABSENT',
    }


def pause_geny_active(cache, now, *, prod=None, back=None):
    state = etat_cooldown_geny(cache, now, prod=prod, back=back)
    return instant(state['echeance_utc']) if state['actif'] else None


def navigateur_w03_utile(cache, now, *, manuel=False):
    """Autoriser l'installation si le navigateur peut encore servir pendant ce passage."""
    fin = fin_creneau_w03(now)
    reprise = pause_geny_active(cache, now)
    return manuel or not reprise or bool(fin and reprise < fin)


def attente_prochaine_reprise_w03(cache, now):
    """Attendre une pause proche, seulement si le créneau laisse un budget utile."""
    from math import ceil

    reprise = pause_geny_active(cache, now)
    if reprise and budget_w03(now) and budget_w03(reprise) >= 6:
        secondes = ceil((reprise - now).total_seconds())
        if secondes <= 8 * 60:
            return secondes
    return 0


def plan_collecte(cache, now, *, nocturne=False, independante=False):
    """Contrôle léger avant installation du navigateur et des dépendances."""
    cache = Path(cache)
    result = {'plan_utc': now.isoformat(), 'executer': True, 'geny': True,
              'mode': 'HISTORIQUES_NOCTURNES' if nocturne else 'HISTORIQUES'}
    cooldown = etat_cooldown_geny(cache, now)
    result['cooldown_geny'] = cooldown
    if cooldown['actif']:
        result.update(geny=False, prochain_acces_geny_utc=cooldown['echeance_utc'])
    motif = motif_pause_collecte_nocturne(cache, now) if nocturne else besoin_pmu(cache, now)
    if nocturne:
        result['secours_pmu'] = planifier(cache, now)['secours_pmu']
    if motif:
        secours = motif == 'ECHEANCE_PMU_PRIORITAIRE' and planifier(cache, now)['secours_pmu']
        if nocturne or not independante or protection_jalons(cache, now):
            return {**result, 'executer': False, 'motif': motif, 'geny': False, 'secours_pmu': secours}
        result['secours_pmu'] = secours
    if cooldown['actif']:
        prod = lire(cache / 'collecte_incrementale/etat.json')
        pending = prod.get('sync_kpi') == 'A_REPRENDRE' or any(
            h.get('sync') == 'A_FAIRE'
            and (not (retry := instant(h.get('prochaine_sync_utc'))) or retry <= now)
            for h in prod.get('chevaux', {}).values())
        return {**result, 'executer': nocturne or pending, 'motif': 'COOLDOWN_GENY_GLOBAL'}
    return result


def prevision_valide(doc, depart, now, ml=False, key=None):
    created = instant(doc.get('calcul_utc'))
    try:
        numbers = [int(h['numero']) for h in doc.get('top3', [])]
    except (KeyError, ValueError, TypeError):
        return False
    if (not created or not created <= now < depart or len(numbers) != 3 or len(set(numbers)) != 3
            or any(not 1<=n<=30 for n in numbers)):
        return False
    if instant(doc.get('depart')) != depart:
        return False
    if key and doc.get('date','')+'_'+doc.get('course','') != key:
        return False
    if ml and doc.get('statut') not in ('ML_EXPERIMENTAL_ENTRAINE_NON_CALIBRE','ML_ENTRAINE_NON_CALIBRE'):
        return False
    if ml and doc.get('experimental'):
        trained = instant(doc.get('entrainement_utc'))
        labelled = instant(doc.get('dernier_label_entrainement_utc'))
        if not trained or not labelled or not labelled <= trained <= created:
            return False
    return True


def preuves_sheets(rows, now, *, observations_verifiees=False):
    """Reconstituer les sélections effectivement lisibles dans le registre."""
    from dashboard.trot_analytics.dates import meme_date_sheets

    groups = defaultdict(list)
    for row in rows:
        day, code = row.get('date_course'), row.get('rncn')
        if day and code:
            groups[f'{day}_{code}'].append(row)
    proofs = {}
    for key, group in groups.items():
        try:
            numeros = [int(row['numero']) for row in group]
        except (KeyError, TypeError, ValueError):
            continue
        if len(numeros) != len(set(numeros)):
            continue
        for kind, rank, selected, version in (
            ('direct', 'top3_direct_rang', 'top3_direct_top3', 'top3_direct_utc'),
            ('ml', 'ml_rang', 'ml_top3', 'version_ml_utc'),
        ):
            picked = [row for row in group if row.get(selected) == 'OUI']
            if len(picked) != 3 or any(r.get('non_partant') != 'PARTANT' for r in picked):
                continue
            try:
                ranking = sorted((int(r[rank]), int(r['numero'])) for r in picked)
            except (KeyError, TypeError, ValueError):
                continue
            first_version = picked[0].get(version)
            if ([i for i, _ in ranking] == [1, 2, 3] and instant(first_version)
                    and all(meme_date_sheets(version, r.get(version), first_version) for r in picked[1:])):
                proofs.setdefault(key, {})[kind] = {'numeros': [n for _, n in ranking],
                                                     'calcul_utc': first_version}
    result = {'lecture_utc': now.isoformat(), 'courses': proofs}
    from .ipr import actif
    if observations_verifiees and actif():
        from .ipr_prospectif import donnees_sheets
        day = now.astimezone(PARIS).date().isoformat()
        result['ipr'] = donnees_sheets(row for row in rows if row.get('date_course', '') >= day)
    return result


def enregistrer_publication(cache, now, plan, publie, *, sheets=None):
    """Appeler après Sheets : une tentative ou un calcul seul ne vaut pas publication."""
    from dashboard.trot_analytics.dates import meme_date_sheets
    cache = Path(cache)
    report = {'controle_utc':now.isoformat(), 'publication_reussie':bool(publie),
              'plan':plan, 'courses':[], 'erreurs':list(plan.get('erreurs', []))}
    state_path = cache/'orchestration/production_etat.json'
    checkpoints = lire(state_path)
    mises_a_jour = {}

    def avancer(champ, valeur):
        previous = instant(mises_a_jour.get(champ, checkpoints.get(champ)))
        if valeur and valeur <= now and (not previous or previous > now or valeur > previous):
            mises_a_jour[champ] = valeur.astimezone(timezone.utc).isoformat()

    day = plan.get('date') or now.astimezone(PARIS).date().isoformat()
    reunions = list(reunions_du_jour(cache, day))
    first, attendues, archive = jalons_du_jour(cache, day, reunions)
    programme = lire(cache/'sources_pmu'/f'programme_{day}.json')
    phases_dues = {(item['course'], item['phase']): item for item in plan.get('jalons_dus', [])}
    observation = instant(sheets.get('lecture_utc')) if sheets else None
    publications = sheets.get('publications') if sheets else None
    observation_valide = bool(observation and observation <= now)
    courses_confirmees = observation_valide and (
        publie if publications is None else publications.get('Courses & Prévisions', False))
    resultats_confirmes = observation_valide and (
        publie if publications is None else publications.get('Résultats & Analyse', False))
    mode = plan.get('mode')
    if mode in ('GLOBAL', 'JALONS', 'RAPPROCHEMENT', 'PREPARATION_J1'):
        report['publication_reussie'] = bool(observation_valide and publie)
        if not report['publication_reussie']:
            report['erreurs'].append({'motif': 'PUBLICATION_SHEETS_NON_PROUVEE'})
    if courses_confirmees and mode in ('GLOBAL', 'JALONS'):
        courses = [c for r in reunions if r['coherente'] for c in r['attendues']]
        for c in courses:
            if plan.get('mode')=='JALONS' and c['code'] not in plan.get('selection',[c['code']]):
                continue
            depart = instant(c.get('depart'))
            if not observation or not course_ouverte(cache, day, c, observation):
                continue  # Aucune attestation de publication pré-départ rétrospective.
            key = day+'_'+c['code']
            profile = lire(cache/'partants_actuels'/f'{key}.json')
            captured = instant(profile.get('capture_utc'))
            try:
                eligible = {int(n) for n,h in profile.get('chevaux',{}).items() if h.get('statut_np')=='PARTANT'}
            except (ValueError,TypeError,AttributeError):
                report['erreurs'].append({'course':key,'motif':'PARTANTS_SCHEMA_INVALIDE'})
                continue
            proofs = {}
            docs = {}
            for kind, suffix in (('direct','direct'), ('ml','ml_latest')):
                path = cache/'pronostics'/f'{key}_{suffix}.json'
                doc = lire(path)
                if not doc and mode == 'GLOBAL':
                    continue  # Le cycle horaire peut précéder le jalon quotidien.
                valid = prevision_valide(doc, depart, observation, ml=kind=='ml', key=key)
                if (not valid or not captured or not timedelta(0)<=observation-captured<=MARGE
                        or not {int(h['numero']) for h in doc.get('top3',[])}.issubset(eligible)):
                    report['erreurs'].append({'course':key, 'mode':kind, 'motif':'TOP3_ABSENT_OU_INVALIDE'})
                    continue
                observed = sheets.get('courses', {}).get(key, {}).get(kind, {})
                numbers = [int(h['numero']) for h in doc['top3']]
                if (observed.get('numeros') != numbers
                        or not meme_date_sheets('calcul_utc', observed.get('calcul_utc'), doc['calcul_utc'])
                        or captured > observation or not instant(doc['calcul_utc']) <= observation < depart):
                    report['erreurs'].append({'course': key, 'mode': kind, 'motif': 'TOP3_NON_CONFIRME_SHEETS'})
                    continue
                docs[kind] = doc
                proofs[kind] = {'calcul_utc':doc['calcul_utc'], 'publication_utc':observation.isoformat(),
                    'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                    'fichier':str(path.relative_to(cache)), 'empreinte_modele':doc.get('empreinte_modele'),
                    'lecture_sheets_utc':observation.isoformat(), 'capture_partants_utc':captured.isoformat()}
                if identity := identite_course(c):
                    proofs[kind]['programme_pmu'] = {'identite': identity, 'depart': depart.isoformat()}
            if 'direct' in proofs:
                from .maturite_ml import certify_shadow
                certify_shadow(cache, key, proofs['direct'], observation)
                sauver(cache/'publications'/'direct'/f'{key}.json',
                       {'course': key, 'depart': depart.isoformat(), 'versions': {'direct': proofs['direct']}})
            if len(proofs) == 2:
                sauver(cache/'publications'/f'{key}.json',
                       {'course':key,'depart':depart.isoformat(),'versions':proofs})
            phases = lire(cache/'jalons'/f'{key}.json')
            for phase, attendue in (echeances_en_fenetre(first) if first else {}).items():
                if phases.get(phase, {}).get('statut') in STATUTS_PUBLIES:
                    continue
                item = phases_dues.get((key, phase))
                deadline = instant(item.get('echeance')) if item else None
                reference = instant(item.get('reference_utc')) if item else None
                debut = instant(item.get('tentative_utc', plan.get('plan_utc'))) if item else None
                if not (first and reference == first and debut and deadline == attendue
                        and deadline <= observation < depart
                        and statut_selection(programme, c['code'], deadline) == 'EXIGIBLE'):
                    continue
                selected = {}
                for kind, proof in proofs.items():
                    if instant(proof['calcul_utc']) < max(deadline, debut):
                        continue
                    stamp = instant(proof['calcul_utc']).astimezone(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
                    frozen = cache/'jalons'/key/f'{phase}_{kind}_{stamp}.json'
                    if not frozen.exists():
                        sauver(frozen, docs[kind])
                    frozen_doc = lire(frozen)
                    # Une copie présente reste immuable ; ne pas l'attribuer à un autre calcul.
                    if frozen_doc != docs[kind]:
                        continue
                    selected[kind] = {**proof, 'fichier':str(frozen.relative_to(cache)),
                                      'sha256':hashlib.sha256(frozen.read_bytes()).hexdigest()}
                complete = len(selected) == 2
                phases[phase] = {'echeance':deadline.isoformat(), 'controle_utc':now.isoformat(),
                    'reference_utc':first.isoformat(), 'demarrage_utc':debut.isoformat(), 'version_jalons':VERSION_JALONS,
                    'fin_calcul_utc':max((p['calcul_utc'] for p in selected.values()), default=None),
                    'publication_utc':observation.isoformat() if complete else None,
                    'statut':('PUBLIE_A_TEMPS' if observation<=deadline+PERIODE_CONTROLE else 'PUBLIE_EN_RETARD') if complete else 'INCOMPLET',
                    'retard_secondes':max(0, (observation-deadline).total_seconds()), 'versions':selected}
                if not complete:
                    report['erreurs'].append({'course':key,'phase':phase,'motif':'JALON_INCOMPLET'})
                elif observation>deadline+PERIODE_CONTROLE:
                    report['erreurs'].append({'course':key,'phase':phase,'motif':'JALON_PUBLIE_EN_RETARD'})
            if phases:
                sauver(cache/'jalons'/f'{key}.json', phases)
            report['courses'].append({'course':key, 'top3_direct_et_ml':len(proofs)==2, 'jalons':phases})
    if plan.get('mode') == 'GLOBAL':
        # Chaque programme doit avoir été acquis pendant ce cycle et avant la
        # relecture Sheets. Une publication ciblée ne certifie jamais le global.
        dates = [datetime.fromisoformat(day).date()+timedelta(days=n) for n in (0, 1)]
        captures = {str(d): instant(lire(cache/'sources_pmu'/f'programme_{d}.json').get('date_controle_utc'))
                    for d in dates}
        started = instant(plan.get('plan_utc'))
        confirme = bool(courses_confirmees and resultats_confirmes and started
                        and not sheets.get('erreurs_rapprochements') and all(
            stamp and started <= stamp <= observation and observation-stamp <= MARGE
            for stamp in captures.values()))
        report['global'] = {'statut': 'PUBLIE' if confirme else 'A_REPRENDRE',
                            'programmes': {d: stamp.isoformat() if stamp else None
                                           for d, stamp in captures.items()}}
        if confirme:
            avancer('dernier_global_publie_utc', observation)
            avancer('dernier_global_plan_utc', started)
        else:
            report['erreurs'].append({'motif': 'GLOBAL_J_J1_NON_PROUVE'})
    if courses_confirmees or resultats_confirmes:
        avancer('derniere_publication_pmu_utc', observation)
    report['rapprochements'] = []
    if plan.get('rapprochements_dus') and mode in ('RAPPROCHEMENT', 'GLOBAL', 'JALONS', 'PREPARATION_J1'):
        from .rapprochement_reunions import DELAI, hippodrome_concordant
        from .retrospective_production import enregistrer_courses_relues

        for item in plan.get('rapprochements_dus', []):
            path = cache/'rapprochements'/f"{item['reunion']}.json"
            record = lire(path)
            if not record:
                # Le programme PMU peut repousser le dernier départ après la
                # planification initiale. Le rapprochement est alors différé
                # légitimement : ne pas faire échouer la certification.
                current = next((r for r in reunions_du_jour(cache, item['date'])
                                if r['reunion'] == item['reunion']), None)
                if current and current['dernier_depart'] and now < current['dernier_depart'] + DELAI:
                    report['rapprochements'].append({
                        'reunion': item['reunion'], 'statut': 'DIFFERE_DEPART_REPORTE',
                        'prochaine_echeance_utc': (current['dernier_depart'] + DELAI).isoformat()})
                    continue
                report['erreurs'].append({'reunion': item['reunion'], 'motif': 'RAPPROCHEMENT_NON_DEMARRE'})
                continue
            if not hippodrome_concordant(record, item.get('hippodrome')):
                report['erreurs'].append({'reunion': item['reunion'], 'motif': 'HIPPODROME_ARCHIVE_DIVERGENT'})
                continue
            fin = instant(record.get('fin_utc'))
            relu = (resultats_confirmes and item['reunion'] in sheets.get('rapprochements_verifies', [])
                    and (not fin or fin <= observation))
            if not relu:
                detail = (sheets or {}).get('erreurs_rapprochements', {}).get(item['reunion'])
                report['erreurs'].append({'reunion': item['reunion'], 'motif': 'RAPPROCHEMENT_NON_CONFIRME_SHEETS',
                                          **({'detail': detail} if detail else {})})
            elif not record.get('publication_sheets_utc'):
                record['publication_sheets_utc'] = observation.isoformat()
                for course in record.get('courses', {}).values():
                    if course.get('statut') == 'ARRIVEE_OFFICIELLE':
                        course.setdefault('lecture_sheets_utc', observation.isoformat())
                        record['premiere_lecture_sheets_utc'] = (
                            record.get('premiere_lecture_sheets_utc') or observation.isoformat())
                # Le cycle persiste le certificat et sa rétrospective ensemble.
                enregistrer_courses_relues(cache, item['reunion'], record, os.getenv('GITHUB_RUN_ID'))
                sauver(path, record)
            retard = record.get('retard_declenchement_secondes')
            if retard is not None and retard > PERIODE_CONTROLE.total_seconds():
                report['erreurs'].append({'reunion': item['reunion'], 'motif': 'RAPPROCHEMENT_DEMARRE_EN_RETARD'})
            if record.get('statut') == 'INCOMPLET':
                report['erreurs'].append({'reunion': item['reunion'], 'motif': 'RAPPROCHEMENT_INCOMPLET'})
            if relu:
                avancer('dernier_rapprochement_publie_utc', observation)
                for code, course in record.get('courses', {}).items():
                    if course.get('statut') == 'ARRIVEE_OFFICIELLE':
                        arrival = lire(cache/'arrivees'/f"{item['date']}_{code}.json")
                        stamp = instant(arrival.get('verifie_utc'))
                        if stamp and stamp <= observation:
                            # Plusieurs arrivées peuvent être certifiées dans une même relecture.
                            current = instant(mises_a_jour.get('derniere_arrivee_verifiee_utc'))
                            avancer('derniere_arrivee_verifiee_utc', max(current or stamp, stamp))
            report['rapprochements'].append({
                'lecture_confirmee': bool(relu),
                **{field: record.get(field) for field in ('reunion', 'echeance', 'declenchement_utc', 'statut',
                                                         'arrivees_a_reprendre', 'publication_sheets_utc',
                                                         'premiere_lecture_sheets_utc', 'hippodrome', 'fin_utc',
                                                         'dernier_demarrage_utc', 'retard_declenchement_secondes',
                                                         'prochaine_reprise_utc')},
            })
    report['jalons_quotidiens'] = {}
    if first and attendues:
        phases = {}
        proofs = {code: lire(cache/'jalons'/f'{day}_{code}.json') for code in attendues}
        for phase, deadline in echeances_en_fenetre(first).items():
            if now < deadline:
                continue
            hors_echeance = {code: statut_selection(programme, code, deadline) for code in attendues}
            hors_echeance = {code: statut for code, statut in hors_echeance.items() if statut != 'EXIGIBLE'}
            exigibles = attendues.keys() - hors_echeance.keys()
            attestees = {code: proofs[code][phase] for code in exigibles
                         if preuve_jalon(proofs[code].get(phase, {}), first, phase)}
            dates = [instant(p['publication_utc']) for p in attestees.values()]
            manque = sorted(exigibles - attestees.keys())
            ouvertes = [code for code in manque if course_ouverte(cache, day, attendues[code], now)
                        and proofs[code].get(phase, {}).get('statut') not in STATUTS_PUBLIES
                        and not phase_ulterieure_publiee(proofs[code], phase)]
            complet = bool(exigibles) and not manque
            statut = ('PUBLIE_A_TEMPS' if max(dates) <= deadline+PERIODE_CONTROLE else 'PUBLIE_EN_RETARD'
                      ) if complet else 'INCOMPLET' if ouvertes else 'MANQUE' if exigibles else 'AUCUNE_COURSE_EXIGIBLE'
            phases[phase] = {
                'statut': statut, 'echeance': deadline.isoformat(),
                'courses_attendues': sorted(exigibles), 'courses_certifiees': sorted(attestees),
                'courses_eligibles_apres_echeance': hors_echeance,
                'courses_a_reprendre': ouvertes, 'courses_sans_preuve': manque,
                'publication_utc': max(dates).isoformat() if complet else None,
                'retard_secondes': max(0, (max(dates)-deadline).total_seconds()) if complet else None,
            }
            if complet:
                avancer('dernier_jalon_publie_utc', max(dates))
            elif any((f'{day}_{code}', phase) in phases_dues for code in manque):
                report['erreurs'].append({'date': day, 'phase': phase, 'motif': f'JALON_QUOTIDIEN_{statut}'})
        if phases:
            quotidien = {'date': day, 'version_jalons': VERSION_JALONS, 'jalons': phases}
            # La référence commune reste fixe dès la première preuve relue.
            if archive.get('reference_utc') or any(p['courses_certifiees'] for p in phases.values()):
                quotidien['reference_utc'] = first.isoformat()
            report['jalons_quotidiens'] = quotidien
            if quotidien != archive:
                sauver(cache/'jalons/jours'/f'{day}.json', quotidien)
    from .ipr import actif
    if actif():
        from .ipr_prospectif import certifier, mesurer
        try:
            if courses_confirmees:
                report['ipr_jalons_figes'] = certifier(cache, plan, sheets)
            bilan = mesurer(cache, now)
            sauver(cache/'ipr/bilan.json', bilan)
            print(f'IPR_BILAN courses_prospectives={bilan["depuis_activation"]}', flush=True)
        except Exception as exc:
            report['ipr_controle'] = 'INDISPONIBLE'
            print(f'::warning::Contrôle IPR indisponible ({type(exc).__name__})', flush=True)
    if mises_a_jour:
        sauver(state_path, {**checkpoints, **mises_a_jour})
    sauver(cache/'qualite/dernier_controle_production.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', default='cache_pmu')
    parser.add_argument('--plan', default='resultats/plan_production.json')
    controle = parser.add_mutually_exclusive_group()
    controle.add_argument('--anticiper-jalon', action='store_true')
    controle.add_argument('--attendre-jalon', action='store_true')
    parser.add_argument('--certifier', action='store_true')
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--collecte', action='store_true')
    parser.add_argument('--collecte-nocturne', action='store_true')
    parser.add_argument('--collecte-selon-heure', action='store_true')
    parser.add_argument('--collecte-independante', action='store_true')
    parser.add_argument('--preuve-sheets')
    parser.add_argument('--date-j1')
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    if args.certifier:
        result = enregistrer_publication(args.cache, now, lire(args.plan), os.getenv('PUBLICATION_REUSSIE')=='true',
                                            sheets=lire(args.preuve_sheets) if args.preuve_sheets else None)
    else:
        collecte = args.collecte or args.collecte_nocturne or args.collecte_selon_heure or args.collecte_independante
        nuit = creneau_nocturne(now)
        nocturne = args.collecte_nocturne or (args.collecte_selon_heure and creneau_nocturne_geny(now))
        if collecte:
            result = plan_collecte(args.cache, now, nocturne=nocturne, independante=args.collecte_independante)
        else:
            result = planifier(args.cache, now, force=os.getenv('FORCER_AUTO')=='true', date_j1=args.date_j1)
            attente = attente_jalon(result, now)
            if attente and args.anticiper_jalon:
                result.update(executer=True)
            if attente and args.attendre_jalon:
                from time import sleep
                print(f'JALON_IMMINENT attente_secondes={attente.total_seconds():.3f}', flush=True)
                sleep(attente.total_seconds())
                now = datetime.now(timezone.utc)
                result = planifier(args.cache, now)
                nuit = creneau_nocturne(now)
        if not collecte and (mode := os.getenv('MODE_PRODUCTION', 'auto')) != 'auto':
            autorise = not creneau_nocturne(now) or mode in {'decouvrir', 'collecter', 'consolider'}
            if mode in {'decouvrir', 'collecter'} and protection_jalons(args.cache, now):
                autorise = False
            result.update(executer=autorise, mode='MANUEL' if autorise else 'ATTENTE')
        sauver(args.plan, result)
        if os.getenv('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'],'a') as f:
                f.write('executer='+str(result['executer']).lower()+'\n')
                f.write('mode='+result['mode']+'\n')
                f.write('nocturne='+str(nocturne if collecte else nuit).lower()+'\n')
                if collecte:
                    f.write('geny='+str(result['geny']).lower()+'\n')
                    f.write('secours_pmu='+str(result.get('secours_pmu', False)).lower()+'\n')
    if args.certifier:
        from collections import Counter

        motifs = Counter(e['motif'] for e in result['erreurs'])
        print(f"CERTIFICATION {result['plan']['mode']} preuves_sheets={result['publication_reussie']}", flush=True)
        for motif, total in sorted(motifs.items()):
            niveau = 'warning' if motif.endswith('_EN_RETARD') else 'error'
            print(f'::{niveau}::{motif} ({total})', flush=True)
        if args.strict and (not result['publication_reussie'] or any(
                not motif.endswith('_EN_RETARD') for motif in motifs)):
            raise SystemExit(2)
    else:
        detail = result.get('motif', '')
        print(f"PLAN {result['mode']} executer={result['executer']} {detail}", flush=True)


if __name__ == '__main__':
    main()
