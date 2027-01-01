"""Deux passages autonomes bornés. Aucun accès aux files historiques ni à Sheets."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import os
import re
from pathlib import Path
import time

from . import avis_geny, avis_zeturf, collecte_zeturf, geny_public
from .cadence_geny import journaliser_refus
from .echeances_production import (
    AVIS_GENY_ETAT, PARIS, PAUSE_GLOBALE_GENY, PHASES,
    echeances_en_fenetre, instant, inventaire_pmu, lire,
    pause_geny_active, profil_preparation_disponible, sauver, selection_predictive,
)
from .garde_avis import avant_depart, h2_certifie
from .liaison_chevaux_v22 import nom_geny_concordant, nom_normalise, separer_pays_pmu
from .rapprochement_v20_6 import norm
from .repertoires_geny import hippodrome_geny

ETAT = AVIS_GENY_ETAT
ANTICIPATION = {s: Path(f'orchestration/avis_j1_{s}.json') for s in ('geny', 'zeturf')}
REPRISE_J1_HEURE_PARIS = 18
FENETRES_AVIS = (('H3', PHASES['H3']), ('H4', PHASES['H4']), ('H10', timedelta(hours=10)))
PASSAGES_JOUR = {s: Path(f'orchestration/avis_jour_{s}.json') for s in ANTICIPATION}
QUOTA_GENY = 10
QUOTA_ZETURF = 10


def fenetre_avis(cache, now):
    jour = now.astimezone(PARIS).date().isoformat()
    doc = lire(cache / 'sources_pmu' / f'programme_{jour}.json')
    retenues = selection_predictive(doc)
    reference = instant(lire(cache / 'jalons/jours' / f'{jour}.json').get('reference_utc'))
    if reference is None:
        reference = min((d for c in retenues.values() if (d := instant(c.get('depart')))
                         and d.astimezone(PARIS).date().isoformat() == jour), default=None)
    h2 = echeances_en_fenetre(reference).get('H2') if reference else None
    if not h2 or now >= h2:
        return None, []
    phase = next((nom for nom, delai in FENETRES_AVIS if reference - delai <= now), None)
    if not phase:
        return None, []
    courses = []
    for c in sorted(retenues.values(), key=lambda c: c.get('depart') or ''):
        c = dict(c, date=jour, limite_avis_utc=h2.isoformat(), phase_avis=phase)
        depart = instant(c.get('depart'))
        if (depart and now < depart and depart.astimezone(PARIS).date().isoformat() == jour
                and c.get('discipline') in ('TROT_MONTE', 'TROT_ATTELE') and avis_ouvert(cache, c, now)):
            courses.append(c)
    return phase, courses


def programme(cache, now):
    return iter(fenetre_avis(cache, now)[1])


def avis_ouvert(cache, course, now):
    limite = instant(course.get('limite_avis_utc'))
    return (not limite or now < limite) and avant_depart(cache, course, now) and not h2_certifie(cache, course, now)


def source_en_pause(cache, source, now):
    if source == 'geny':
        pause = max(instant(lire(cache / ETAT).get('pause')) or now,
                    pause_geny_active(cache, now, prod={}, back={}) or now)
    else:
        pause = instant(lire(cache / collecte_zeturf.ETAT).get('pause_jusque')) or now
    return pause > now


def zeturf_non_visitees(cache, courses, debut):
    """Reprendre uniquement une rotation ZEturf partielle attestée."""
    debut = instant(debut)
    if debut is None:
        return []
    etat = lire(cache / collecte_zeturf.ETAT).get('courses', {})
    def visitee(c):
        tentative = instant(etat.get(f"{c['date']}_{c['code']}", {}).get('tentative_utc'))
        return tentative is not None and tentative >= debut
    # Sans preuve de passage réel, ne pas multiplier les déclenchements.
    return [c for c in courses if not visitee(c)] if any(map(visitee, courses)) else []


def releve_geny(essai):
    """Les anciens reçus individuels ont une reprise exactement une heure après la lecture."""
    releve = instant(essai.get('releve_utc'))
    if releve is None and isinstance(essai.get('termine'), bool):
        reprise = instant(essai.get('reprise'))
        if reprise:
            releve = reprise - timedelta(hours=1)
    return releve


def geny_rotation_partielle(cache, courses, debut, dernier_lot, now):
    """Reprendre seulement les fiches non lues dans cette phase, sur les créneaux existants.

    Une nouvelle tentative exige un progrès attesté depuis le dernier lot. Cela
    empêche les relances en boucle si le répertoire ou tous les liens sont absents.
    Les pauses fournisseur restent contrôlées par l'appelant.
    """
    debut, dernier_lot = instant(debut), instant(dernier_lot)
    if not courses or not debut or not dernier_lot or not debut <= dernier_lot < now:
        return []
    state = lire(cache / ETAT)
    if state.get('jour') != courses[0]['date']:
        return []
    essais = state.get('essais', {})
    progression = any((r := releve_geny(e)) and dernier_lot <= r <= now for e in essais.values())
    if not progression:
        return []
    suite = []
    for course in courses:
        engagement = f"{course['date']}_{course['code']}"
        depart = instant(course['depart'])
        partants = lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {})
        for numero, partant in partants.items():
            essai = essais.get(f'{engagement}_{numero}', {})
            r = releve_geny(essai)
            if (partant.get('statut_np') != 'PARTANT' or essai.get('termine')
                    or (r and r >= debut) or (instant(essai.get('reprise')) or now) > now):
                continue
            if not set(avis_geny.COLONNES).issubset(
                    avis_geny.champs_sheet(cache, engagement, numero, partant, depart, now)):
                suite.append({**course, 'continuation_geny_depuis': debut.isoformat()})
                break
    return suite


def preparation_jour(cache, source, now):
    """Passage initial par phase, puis reprise ciblée selon chaque source."""
    phase, courses = fenetre_avis(cache, now)
    if not courses:
        return None, [], {}
    jour = courses[0]['date']
    recu = lire(cache / PASSAGES_JOUR[source])
    passages = dict(recu.get('passages', {})) if recu.get('date_cible') == jour else {}
    if source_en_pause(cache, source, now):
        return None, [], {}
    if phase in passages:
        if source == 'geny':
            courses = geny_rotation_partielle(cache, courses, passages[phase],
                                              passages.get(f'{phase}_dernier_lot', passages[phase]), now)
        else:
            courses = zeturf_non_visitees(cache, courses, passages[phase])
        if not courses:
            return None, [], {}
    manquants = [c for c in courses if profil_preparation_disponible(cache, jour, c, now)
                 and commentaire_incomplet(cache, source, c, instant(c['depart']), now)]
    return phase, manquants, passages


def priorite_avis_geny(cache, now):
    """Réserver le prochain créneau ordinaire si des avis du jour sont éligibles.

    W02 ne doit pas consommer l'accès Geny juste avant ce créneau. Aucun
    changement de pause, de quota ou d'échéance ; la publication locale reste libre.
    """
    locale = now.astimezone(PARIS)
    if not 6 <= locale.hour < 23:
        return []
    slot = locale.replace(minute=15 if locale.minute < 30 else 45, second=0, microsecond=0)
    if slot <= locale < slot + timedelta(minutes=5):
        slot = locale
    elif slot < locale:
        slot += timedelta(minutes=30)
    if not 7 <= slot.hour < 23:
        return []
    _, courses, _ = preparation_jour(cache, 'geny', slot.astimezone(timezone.utc))
    return [c['code'] for c in courses]


def jour_confirme_sans_course(cache, now):
    """Un programme absent n'est pas une journée confirmée hors périmètre."""
    jour = now.astimezone(PARIS).date().isoformat()
    doc = lire(cache / 'sources_pmu' / f'programme_{jour}.json')
    stamp = instant(doc.get('date_controle_utc'))
    return (stamp is not None and stamp <= now and bool(inventaire_pmu(doc))
            and not selection_predictive(doc))


def commentaire_incomplet(cache, source, course, depart, now):
    engagement = f"{course['date']}_{course['code']}"
    profils = lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {})
    partants = [(n, p) for n, p in profils.items() if p.get('statut_np') == 'PARTANT']
    if not partants or any(p.get('statut_np') not in ('PARTANT', 'NON_PARTANT') for p in profils.values()):
        return True
    if source == 'geny':
        return any(not set(avis_geny.COLONNES).issubset(
            avis_geny.champs_sheet(cache, engagement, n, p, depart, now)) for n, p in partants)
    releves = avis_zeturf.observations(cache, engagement, depart, now)
    return any(avis_zeturf.COMMENTAIRE not in avis_zeturf.champs_partant(releves, n, p.get('nom') or '')
               for n, p in partants)


def soiree_apres_courses(cache, now):
    # Le créneau d'avis existant devient utile pour J+1 quand les courses
    # retenues du jour sont toutes parties. Aucun nouveau passage programmé.
    locale = now.astimezone(PARIS)
    if locale.hour < REPRISE_J1_HEURE_PARIS:
        return False
    jour = locale.date().isoformat()
    doc = lire(cache / 'sources_pmu' / f'programme_{jour}.json')
    stamp = instant(doc.get('date_controle_utc'))
    retenues = selection_predictive(doc)
    return bool(stamp and stamp <= now and retenues and all(
        c.get('date') == jour and (d := instant(c.get('depart'))) and d <= now
        for c in retenues.values()))


# Compatibilité pour les consommateurs existants de la règle ZEturf.
soiree_zeturf_apres_courses = soiree_apres_courses


def preparation_j1(cache, source, now):
    """Passage ordonnancé initial, puis une reprise du soir si nécessaire."""
    soir = soiree_apres_courses(cache, now)
    if not jour_confirme_sans_course(cache, now) and not soir:
        return []
    if source_en_pause(cache, source, now):
        return []
    locale = now.astimezone(PARIS)
    demain = locale.date() + timedelta(days=1)
    date = demain.isoformat()
    recu = lire(cache / ANTICIPATION[source])
    reprise = recu.get('date_cible') == date
    continuation_zeturf = False
    continuation_geny = False
    if reprise:
        premier = instant(recu.get('controle_utc'))
        if (recu.get('reprise_soir_utc') or locale.hour < REPRISE_J1_HEURE_PARIS
                or not premier or premier >= now or premier.astimezone(PARIS).date() != locale.date()
                or premier.astimezone(PARIS).hour >= REPRISE_J1_HEURE_PARIS):
            if not premier or premier >= now:
                return []
            if source == 'geny':
                if locale.hour < REPRISE_J1_HEURE_PARIS or premier.astimezone(PARIS).date() != locale.date():
                    return []
                continuation_geny = True
            else:
                continuation_zeturf = True
    doc = lire(cache / 'sources_pmu' / f'programme_{date}.json')
    stamp = instant(doc.get('date_controle_utc'))
    if not stamp or stamp > now:
        return []
    valides = []
    for c in selection_predictive(doc).values():
        depart = instant(c.get('depart'))
        if (c.get('date') == date and depart and now < depart
                and depart.astimezone(PARIS).date() == demain
                and c.get('discipline') in ('TROT_MONTE', 'TROT_ATTELE')
                and avant_depart(cache, c, now) and not h2_certifie(cache, c, now)
                and profil_preparation_disponible(cache, date, c, now)
                and (not (reprise or soir) or commentaire_incomplet(cache, source, c, depart, now))):
            valides.append({**c, 'reprise_avis_j1': True} if reprise else c)
    if continuation_geny:
        debut = recu.get('reprise_soir_utc') or recu.get('controle_utc')
        valides = geny_rotation_partielle(cache, valides, debut,
                                         recu.get('continuation_geny_utc') or debut, now)
        valides = [{**c, 'continuation_avis_j1': True} for c in valides]
    if continuation_zeturf:
        # Le reçu reste celui de la rotation en cours, non celui du prochain lot.
        debut = recu.get('reprise_soir_utc') or recu.get('controle_utc')
        # La preuve de visite doit aussi inclure les courses devenues complètes.
        rotation = [c for c in selection_predictive(doc).values()
                    if c.get('date') == date and c.get('code') in
                    (recu.get('courses_reprise_soir') or recu.get('courses_a_verifier') or [])]
        a_visiter = {c['code'] for c in zeturf_non_visitees(cache, rotation, debut)}
        valides = [{**c, 'continuation_avis_j1': True} for c in valides if c['code'] in a_visiter]
    return sorted(valides, key=lambda c: instant(c['depart']))


def route_collective(course, ident):
    """Adresse publique complète ; l’ID reste celui attesté par le répertoire."""
    date = course.get('date', '')
    piste = hippodrome_geny(course.get('hippodrome')).replace(' ', '-')
    prix = norm(course.get('nom') or '').replace(' ', '-')
    if (re.fullmatch(r'\d{4}-\d{2}-\d{2}', date)
            and re.fullmatch(r'\d{4,15}', ident)
            and all(re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', slug) for slug in (piste, prix))):
        return f'course/{ident}-{date}-{piste}-{prix}/partants-pronostics'
    return ''


def ordre_individuel_equilibre(candidats, effectifs, lus, connus):
    """Répartir les lectures entre courses, même si les précédentes étaient sans texte."""
    from collections import deque
    groupes = defaultdict(deque)
    for x in sorted(candidats, key=lambda x: (avis_geny.COLONNES[1] in connus[x[3]], x)):
        groupes[x[4]].append(x)
    rangs = defaultdict(int)
    while groupes:
        def cle(engagement):
            premier = groupes[engagement][0]
            proportion = (lus.get(engagement, 0) + rangs[engagement]) / max(1, effectifs.get(engagement, 1))
            return (premier[1], avis_geny.COLONNES[1] in connus[premier[3]], proportion, premier[2], engagement)
        engagement = min(groupes, key=cle)
        yield groupes[engagement].popleft()
        rangs[engagement] += 1
        if not groupes[engagement]:
            del groupes[engagement]


def nom_avis_geny(nom, fiche, partants, liens):
    """Correspondance locale à une course et à un numéro déjà attestés.

    Le répertoire Geny omet parfois le pays. N'autoriser un suffixe PMU
    reconnu que si sa base est unique des deux côtés et sans pays en conflit.
    La fiche structurée devra ensuite confirmer l'identifiant et la course.
    """
    if nom_geny_concordant(nom, fiche):
        return True
    base, pays = separer_pays_pmu(nom)
    cible = nom_normalise(base)
    return bool(pays and cible and not fiche.get('nationalite_geny')
                and cible == nom_normalise(fiche.get('nom'))
                and sum(nom_normalise(separer_pays_pmu(p.get('nom'))[0]) == cible
                        for p in partants.values()) == 1
                and sum(nom_normalise(separer_pays_pmu(f.get('nom'))[0]) == cible
                        for f in liens.values()) == 1)


def geny(cache, courses, clock, fetch=geny_public.charger, sleep=time.sleep, *, individuel_only=False):
    # Une seule lecture du répertoire, puis au plus QUOTA_GENY fiches avant départ.
    path = cache / ETAT
    state = lire(path)
    def eligible(course, at):
        return avis_ouvert(cache, course, at)

    now = clock()
    courses = [c for c in courses if eligible(c, now)]
    # Lire la pause commune sans charger les deux files de carrières.
    if not courses:
        return
    pause = max(instant(state.get('pause')) or now,
                pause_geny_active(cache, now, prod={}, back={}) or now)
    if pause > now:
        print('AVIS_GENY_PAUSE', pause.isoformat(), flush=True)
        return
    jour = courses[0]['date']
    reprise_j1 = bool(courses[0].get('reprise_avis_j1'))
    collectif_seul = not individuel_only and courses[0].get('phase_avis') == 'H10'
    if state.get('jour') != jour:
        state = {'jour': jour, 'essais': {}}
    essais = state['essais']
    collectifs = state.setdefault('collectifs', {})
    connus = {}
    effectifs, couverts, lus = {}, defaultdict(int), defaultdict(int)
    routes_indisponibles = state.setdefault('routes_collectives_indisponibles', {})

    def lire_page(route, *, collective=False):
        # TRACE_DIAGNOSTIC_GENY : mesure locale, aucune requête supplémentaire.
        debut = time.monotonic()
        html, meta = fetch(route)
        print('AVIS_GENY_HTTP', route, 'http', meta.get('http'),
              'verdict', meta.get('statut'), 'octets', meta.get('octets'),
              'ms', round((time.monotonic() - debut) * 1000),
              'curl', meta.get('curl'), 'transport', meta.get('cause_transport'), flush=True)
        if (collective and not html and not meta.get('refus')
                and not meta.get('reprise_au_plus_tot_utc')
                and meta.get('statut') in {'HTTP_301', 'HTTP_302', 'HTTP_307', 'HTTP_308', 'HTTP_404'}):
            if meta['statut'] in {'HTTP_301', 'HTTP_308'}:
                routes_indisponibles[route] = meta['statut']
                sauver(path, state)
            print('AVIS_GENY_ROUTE_COLLECTIVE_INDISPONIBLE', route, meta['statut'], flush=True)
            return None  # Cette adresse seulement ; ne pas assimiler à un refus.
        if not html:
            fin = clock()
            reprise = fin + timedelta(minutes=60 if meta.get('refus') else 15)
            serveur = instant(meta.get('reprise_au_plus_tot_utc')) or fin
            state.update(pause=max(reprise, serveur).isoformat(), motif=meta['statut'])
            if meta.get('refus'):
                # Conserver la temporisation propre aux avis, sans imposer
                # ses 60 minutes aux historiques hors consigne fournisseur.
                state['pause_partagee_utc'] = max(fin + PAUSE_GLOBALE_GENY, serveur).isoformat()
                journaliser_refus(fin, meta['refus'], flux='avis', client='http_direct', route=route, mesure=meta)
            sauver(path, state)
            print('::warning::Avis Geny différés', meta['statut'])
        return html

    # L'index historique est facultatif. Une panne de W02 ne bloque pas les avis.
    index = lire(cache / geny_public.DOSSIER / f'{jour}.json')
    stamp = instant(index.get('capture'))
    # Réutiliser également le dernier répertoire déjà lu par ce flux.
    # Seuls les liens attestés sont conservés dans son reçu existant, pas le HTML.
    # W02 reste l'unique propriétaire du fichier sources_geny/repertoires.
    index_avis = state.get('repertoire') or {}
    stamp_avis = instant(index_avis.get('capture'))
    if individuel_only and stamp_avis and stamp_avis <= now and (not stamp or stamp_avis > stamp):
        index, stamp = index_avis, stamp_avis
    # Le flux individuel utilise les mêmes preuves de lien que W02 :
    # une correspondance datée de moins de 12 h, puis vérification exacte
    # de l'identité, de la course et du partant avant tout enregistrement.
    # Ne pas jeter un répertoire encore exploitable juste avant la reprise J1.
    fraicheur = geny_public.FRAICHEUR_LIENS if individuel_only else timedelta(hours=2)
    frais = stamp and timedelta(0) <= now - stamp < fraicheur
    origine_index = 'ARCHIVE' if frais else 'LECTURE'
    if not frais:
        if not any(eligible(c, clock()) for c in courses):
            return
        html = lire_page('chevaux/' + jour)
        if not html:
            return
        try:
            index = {'liens': geny_public.repertoire(html, jour)}
        except (KeyError, ValueError, TypeError, AttributeError):
            index = {'liens': {}}
        if not index['liens']:
            print('AVIS_GENY_REPERTOIRE_SANS_LIENS', jour, flush=True)
            return
        if individuel_only:
            index['capture'] = clock().isoformat()
            state['repertoire'] = index
            sauver(path, state)
        sleep(10)
    candidats = []
    ecarts = Counter()  # TRACE_DIAGNOSTIC_GENY : motifs des exclusions existantes
    for c in courses:
        engagement = jour + '_' + c['code']
        depart = instant(c['depart'])
        liens = geny_public.liens_repertoire(index, c['hippodrome'], int(c['code'].split('C')[1]),
                                             depart.astimezone(PARIS).strftime('%H:%M:%S'))
        partants = lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {})
        if individuel_only:
            effectifs[engagement] = sum(p.get('statut_np') == 'PARTANT' for p in partants.values())
        for numero, p in partants.items():
            fiche = liens.get(numero)
            if not fiche or p.get('statut_np') != 'PARTANT' or not nom_avis_geny(p['nom'], fiche, partants, liens):
                ecarts['non_partant' if p.get('statut_np') != 'PARTANT' else
                       'lien_absent' if not fiche else 'nom_divergent'] += 1
                continue
            key = engagement + '_' + numero
            precedent = essais.get(key, {})
            # Les réponses sans commentaire consomment aussi une lecture.
            # Sans les compter, les premières courses monopolisent chaque reprise.
            if individuel_only and precedent:
                lus[engagement] += 1
            debut_rotation = instant(c.get('continuation_geny_depuis'))
            releve = releve_geny(precedent)
            if debut_rotation and releve and releve >= debut_rotation:
                ecarts['deja_lu_phase'] += 1
                if individuel_only and precedent.get('termine'):
                    couverts[engagement] += 1
                continue
            if (not reprise_j1 and precedent.get('termine')) or (instant(precedent.get('reprise')) or now) > now:
                ecarts['termine' if precedent.get('termine') else 'reprise_differee'] += 1
                if individuel_only and precedent.get('termine'):
                    couverts[engagement] += 1
                continue
            connus[key] = set(avis_geny.champs_sheet(cache, engagement, numero, p, depart, now))
            if individuel_only and avis_geny.COLONNES[1] in connus[key]:
                couverts[engagement] += 1
                if not precedent:
                    lus[engagement] += 1
            if all(champ in connus[key] for champ in avis_geny.COLONNES):
                ecarts['deja_complet'] += 1
                continue
            # La fiche générique porte la carrière, pas nécessairement la participation du jour.
            # L'identifiant de course est attesté par le répertoire (même cheval, numéro et départ).
            identifiant_course = str(fiche.get('course') or '')
            base = re.fullmatch(r'https://www\.geny\.com/(cheval/\d+-[a-z0-9-]+)', fiche.get('url_geny') or '')
            if not base or not re.fullmatch(r'\d{4,15}', identifiant_course):
                ecarts['route_invalide'] += 1
                continue
            route = f'{base[1]}/course/{identifiant_course}'
            priorite = {'P1': 0, 'P2': 1}.get(c.get('priorite_metier'), 2)
            candidats.append((bool(precedent), priorite, depart, key, engagement, numero, p, fiche, c, route))
    if individuel_only:
        print('AVIS_GENY_REPERTOIRE', origine_index, jour,
              'courses', len(courses), 'partants', sum(effectifs.values()),
              'candidats', len(candidats), 'deja_couverts', sum(couverts.values()),
              'ecarts', dict(sorted(ecarts.items())), 'lectures_anterieures', dict(sorted(lus.items())), flush=True)
    # Tenter une page de course à la place de plusieurs fiches, dans le même
    # budget et sans changer de client ni relancer après un refus.
    groupes = defaultdict(list)
    for candidat in candidats:
        groupes[candidat[4]].append(candidat)
    visites, complets = set(), set()
    requetes = 0

    def ouvrir(route, course, *, collective=False):
        nonlocal requetes
        if requetes:
            sleep(10)
        if not eligible(course, clock()):
            return '', False
        requetes += 1
        return lire_page(route, collective=collective), True

    ordre = sorted(candidats)
    # Couvrir plusieurs courses avant les fiches ; garder au moins quatre ouvertures
    # possibles pour les fiches si les pages collectives n'ont rien publié.
    collectives = sorted(ordre, key=lambda x: (
        bool(collectifs.get(x[4])), collectifs.get(x[4], ''), x[1], x[2]))
    for _, _, _, _, engagement, _, _, fiche, c, _ in ([] if individuel_only else collectives):
        if requetes >= (QUOTA_GENY if collectif_seul else 4):
            break
        groupe = groupes[engagement]
        course_id = str(fiche['course'])
        route_course = route_collective(c, course_id) if len(groupe) > 1 else ''
        if (route_course and route_course not in routes_indisponibles
                and engagement not in visites
                and all(str(item[7]['course']) == course_id for item in groupe)):
            visites.add(engagement)
            page, tente = ouvrir(route_course, c, collective=True)
            if tente and page == '':
                return
            if tente:
                collectifs[engagement] = clock().isoformat()
                sauver(path, state)
            if page:
                capture = clock()
                if not eligible(c, capture):
                    continue
                avis = avis_geny.extraire_course_structuree(
                    page, course_id=course_id, jour=jour, hippodrome=c['hippodrome'])
                if avis is None:
                    print('AVIS_GENY_COURSE_STRUCTURE_NON_RECONNUE', engagement, flush=True)
                elif not avis:
                    print('AVIS_GENY_COURSE_SANS_PRONOSTIC_INTERPRETABLE', engagement, flush=True)
                else:
                    print('AVIS_GENY_COURSE_PARTANTS_INTERPRETES', engagement, len(avis), flush=True)
                avis = avis or {}
                n = 0
                for _, _, _, cle, _, num, partant, lien, _, _ in groupe:
                    cheval, champs = avis.get(num, ({}, {}))
                    if (not champs or str(cheval.get('id')) != str(lien['id'])
                            or not nom_geny_concordant(partant['nom'], cheval)):
                        continue
                    avis_geny.enregistrer(cache, engagement, num, partant, champs,
                                          f'https://www.geny.com/{route_course}', capture,
                                          structure=False)
                    n += 1
                    connus[cle].update(champ for champ, texte in champs.items() if texte)
                    complet = all(champ in connus[cle] for champ in avis_geny.COLONNES)
                    if complet or (reprise_j1 and avis_geny.COLONNES[1] in connus[cle]):
                        complets.add(cle)
                    if complet:
                        essais[cle] = dict(termine=True, reprise=(capture + timedelta(hours=1)).isoformat())
                if n:
                    sauver(path, state)
                print('AVIS_GENY_COURSE', engagement, 'partants_avec_avis', n, flush=True)
    if collectif_seul:
        return
    # Les partants sans commentaire d'abord ; ne pas relire un duo statut + commentaire complet.
    ordre_fiches = (ordre_individuel_equilibre(ordre, effectifs, lus, connus) if individuel_only
                     else sorted(ordre, key=lambda x: avis_geny.COLONNES[1] in connus[x[3]]))
    for _, _, _, key, engagement, numero, p, fiche, c, route in ordre_fiches:
        if requetes >= QUOTA_GENY:
            break
        if key in complets:
            continue
        html, tente = ouvrir(route, c)
        if not tente:
            continue
        url = f'https://www.geny.com/{route}'
        fin = clock()
        if not html:
            return
        if not eligible(c, fin):
            continue
        nom_source = fiche['nom']
        suffixe = nom_normalise(nom_source) != nom_normalise(p['nom'])
        if suffixe:
            # Un cartouche seul ne suffit pas pour une identité avec suffixe.
            _, pays = separer_pays_pmu(p['nom'])
            valeurs = avis_geny.extraire_fiche_structuree(
                html, identifiant=fiche['id'], course_id=fiche['course'], jour=jour,
                hippodrome=c['hippodrome'], numero=numero, nom=nom_source,
                pays_attendu=pays)
            structure = valeurs is not None
        else:
            valeurs, structure = avis_geny.extraire_engagement(
                html, identifiant=fiche['id'], course_id=fiche['course'], jour=jour,
                code=c['code'], hippodrome=c['hippodrome'], numero=numero, nom=p['nom'])
        ajoute = False
        if valeurs is not None:
            ajoute = avis_geny.enregistrer(cache, engagement, numero, p, valeurs, url, fin, structure=structure)
        connus[key].update(champ for champ, texte in (valeurs or {}).items() if texte)
        essais[key] = dict(termine=all(champ in connus[key] for champ in avis_geny.COLONNES),
                           reprise=(fin + timedelta(hours=1)).isoformat(), releve_utc=fin.isoformat())
        sauver(path, state)
        verdict = ('ENGAGEMENT_NON_CONFIRMÉ' if valeurs is None else
                   'AVIS_LU' if valeurs else 'AUCUN_AVIS_DANS_LA_SOURCE')
        print('AVIS_GENY', key, verdict, len(valeurs or {}),
              'lecture', 'structure' if structure else 'cartouche',
              'statut', bool((valeurs or {}).get(avis_geny.COLONNES[0])),
              'commentaire', bool((valeurs or {}).get(avis_geny.COLONNES[1])),
              'enregistrement_modifie', bool(ajoute), flush=True)


def zeturf(cache, courses, clock, publier, sleep=time.sleep):
    precedents = lire(cache / collecte_zeturf.ETAT).get('courses', {})

    def priorite(course):
        engagement = f"{course['date']}_{course['code']}"
        precedent = precedents.get(engagement, {})
        # Les courses reçues ne sont pas forcément complètes : un bruit
        # d'écurie seul suffit à AVIS_RECUS. Tourner sur les plus anciennes
        # tentatives, sans affamer les partants d'une autre course.
        tentative = instant(precedent.get('tentative_utc'))
        deja_recu = bool(precedent.get('dernier_releve') or precedent.get('statut') == 'AVIS_RECUS')
        return (tentative is not None, tentative or datetime.min.replace(tzinfo=timezone.utc), deja_recu)

    total = 0
    for course in sorted(courses, key=priorite):
        if total >= QUOTA_ZETURF:
            break
        if total:
            sleep(5)
        now = clock()
        if not avis_ouvert(cache, course, now):
            continue
        statut = collecte_zeturf.collecter(cache, course, clock, publier=publier)
        print('ZETURF', course['code'], statut)
        if statut.split()[0] in {'SOURCE_EN_PAUSE', 'HTTP_403', 'HTTP_429'}:
            break
        if statut not in {'DEJA_RELEVE', 'HORS_PERIMETRE'}:
            total += 1


def main():
    from .persistance_production import publier
    parser = argparse.ArgumentParser()
    parser.add_argument('source', choices=['geny', 'zeturf'])
    source = parser.parse_args().source
    cache = Path('cache_pmu')
    def clock():
        return datetime.now(timezone.utc)
    maintenant = clock()
    anticipation = jour_confirme_sans_course(cache, maintenant)
    if anticipation:
        courses = preparation_j1(cache, source, maintenant)
    else:
        phase, courses, passages = preparation_jour(cache, source, maintenant)
        if not courses and soiree_apres_courses(cache, maintenant):
            courses = preparation_j1(cache, source, maintenant)
            anticipation = bool(courses)  # même reçu J+1, jamais un créneau de plus
    print('AVIS_AVANT_DEPART', source, 'courses_eligibles', len(courses), flush=True)
    if not courses:
        return
    if source == 'geny':
        chemins = (ETAT, avis_geny.DOSSIER)
    else:
        actif = os.getenv('ZETURF_COLLECTE_AUTORISEE') == 'true'
        if not actif and os.getenv('ZETURF_PILOTE_ACTIF') != 'true':
            return
        chemins = (collecte_zeturf.ETAT, collecte_zeturf.DOSSIER)
    if anticipation:
        receipt = ANTICIPATION[source]
        codes = [c['code'] for c in courses]
        if courses[0].get('continuation_avis_j1'):
            recu = lire(cache / receipt)
            etiquette = 'AVIS_ANTICIPES_J1_CONTINUATION'
            if source == 'geny':
                recu['continuation_geny_utc'] = maintenant.isoformat()
        elif courses[0].get('reprise_avis_j1'):
            recu = lire(cache / receipt)
            recu.update(reprise_soir_utc=maintenant.isoformat(), courses_reprise_soir=codes)
            etiquette = 'AVIS_ANTICIPES_J1_REPRISE_SOIR'
        else:
            recu = {'date_cible': courses[0]['date'], 'controle_utc': maintenant.isoformat(),
                    'courses_a_verifier': codes}
            etiquette = 'AVIS_ANTICIPES_J1'
        sauver(cache / receipt, recu)
        chemins = (*chemins, receipt)
        print(etiquette, source, courses[0]['date'], len(courses), flush=True)
    else:
        receipt = PASSAGES_JOUR[source]
        passages.setdefault(phase, maintenant.isoformat())
        if source == 'geny' and courses[0].get('continuation_geny_depuis'):
            passages[f'{phase}_dernier_lot'] = maintenant.isoformat()
        sauver(cache / receipt, {'date_cible': courses[0]['date'], 'passages': passages})
        chemins = (*chemins, receipt)
        print('AVIS_PHASE_JOUR', source, phase, len(courses), flush=True)
    try:
        if source == 'geny':
            # Pour les avis individuels, les pages collectives ne livrent pas les cribles.
            geny(cache, courses, clock, individuel_only=True)
        else:
            zeturf(cache, courses, clock, actif)
    except Exception:
        publier(cache, chemins=chemins, message='Avis avant départ : ' + source)
        raise
    publier(cache, chemins=chemins, message='Avis avant départ : ' + source)


if __name__ == '__main__':
    main()
