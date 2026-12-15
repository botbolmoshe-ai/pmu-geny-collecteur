"""Vues de consultation calculées depuis pmu-data et les preuves de publication."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import math
import re

from dashboard.trot_analytics.correspondance_geny import AMBIGUE, CHAMP, CONFIRMEE, NON_EFFECTUEE
from dashboard.trot_analytics.dates import (
    DATE_PATTERN, DATETIME_DISPLAY, DATETIME_PATTERN, EPOCH, PARIS, nombre_paris, vers_nombre,
)
from .perimetre_production import perimetre_du_jour
from .echeances_production import (
    DEBUT_COLLECTE_GENY_JOUR, FIN_COLLECTE_GENY_JOUR, FIN_PRIORITE_GENY_JOUR, PERIODE_CONTROLE, PHASES, creneau_nocturne, etat_cooldown_geny, fichier_j1, instant, jalons_du_jour, lire, planifier, reunions_du_jour,
)
from .retrospective_production import SUIVI_RECETTE, fichier
from .rapprochement_reunions import ATTENTES, hippodrome_concordant, rapprochement_termine, suivi_reunion

from .incidents_preparation import ONGLET as INCIDENTS, lignes as lignes_incidents

SUPERVISION = 'PMU_DATA'
REFERENTIEL = 'Referentiel_pmu_data'
PROVENANCE = 'https://github.com/botbolmoshe-ai/pmu-geny-collecteur/blob/pmu-data/'
CHECKPOINT = 'orchestration/production_etat.json'
CONTROLE = 'qualite/dernier_controle_production.json'
INCREMENTAL = 'collecte_incrementale/etat.json'
RATTRAPAGE = 'rattrapage_historiques/bilan.json'
MAPPING = 'orchestration/correspondances_geny.json'
SUIVI_COURSES = 'rattrapage_historiques/resolution_identites_courses.json'
TICKS_PMU = frozenset(range(6 * 60, 24 * 60, PERIODE_CONTROLE // timedelta(minutes=1)))
TICKS_PMU_JOUR = frozenset(tick for tick in TICKS_PMU if DEBUT_COLLECTE_GENY_JOUR * 60 <= tick < 21 * 60)
TICKS_GENY_02 = frozenset(range(DEBUT_COLLECTE_GENY_JOUR * 60 + 5, FIN_COLLECTE_GENY_JOUR * 60, 30))
TICKS_GENY_03 = frozenset(range(0, DEBUT_COLLECTE_GENY_JOUR * 60, 20))

SUPERVISION_HEADERS = (
    'Traitement', 'Indicateur', 'État', 'Dernière preuve (Paris)', 'Prochaine échéance (Paris)',
    'Mesure', 'Âge (min)', 'Cause / reprise', 'Définition', 'Source pmu-data',
)
REFERENTIEL_HEADERS = (
    'Type', 'Clé', 'Date course', 'Course PMU', 'Nom PMU', 'ID PMU', 'Nom Geny', 'ID Geny',
    'URL Geny', 'Correspondance', 'Historique courant', 'Performances relues',
    'Dernière recherche (Paris)', 'Dernière collecte (Paris)', 'Prochaine reprise (Paris)',
    'Motif / action', 'Preuve', 'Source pmu-data',
    'Périmètre PMU', 'Programme observé (Paris)', 'Partants préparés (Paris)',
    'Prévision publiée (Paris)', 'Jalons figés', 'Résultat relu (Paris)', 'Jalon évalué', 'Écarts PMU',
)
REFERENTIEL_DATES = {12, 13, 14, 19, 20, 21, 23}


def prochain_tick(now, horaires, *, debut=None):
    debut = max(now, debut or now).astimezone(timezone.utc)
    cursor = debut.replace(second=0, microsecond=0)
    while True:
        if cursor >= debut:
            local = cursor.astimezone(PARIS)
            if local.hour * 60 + local.minute in horaires:
                return cursor.isoformat()
        cursor += timedelta(minutes=1)


def preuves_rapprochements_archivees(cache, now):
    """Retrouver la dernière preuve antérieure aux nouveaux checkpoints."""
    rapprochement, arrivee = (None, ''), (None, '')
    for path in (cache/'rapprochements').glob('????-??-??_R*.json'):
        record = lire(path)
        publication = instant(record.get('publication_sheets_utc'))
        if not publication or publication > now:
            continue
        if not rapprochement[0] or publication > rapprochement[0]:
            rapprochement = publication, str(path.relative_to(cache))
        date = path.stem.split('_')[0]
        for code, result in record.get('courses', {}).items():
            if result.get('statut') != 'ARRIVEE_OFFICIELLE':
                continue
            source = f'arrivees/{date}_{code}.json'
            preuve = lire(cache/source)
            checked = instant(preuve.get('verifie_utc'))
            if (preuve.get('source') == 'PMU_API_PARTICIPANTS' and checked and checked <= publication
                    and result.get('podium') and result['podium'] == preuve.get('podium_definitif_pmu')
                    and (not arrivee[0] or checked > arrivee[0])):
                arrivee = checked, source
    return rapprochement, arrivee


def lignes_supervision(cache, now):
    state = lire(cache/CHECKPOINT)
    report = lire(cache/CONTROLE)
    increment = lire(cache/INCREMENTAL)
    backlog = lire(cache/RATTRAPAGE)
    plan = planifier(cache, now)
    cooldown = etat_cooldown_geny(cache, now, prod=increment)
    rows = [list(SUPERVISION_HEADERS)]

    def add(domaine, indicateur, statut, source, definition, *, last=None, next_at=None,
            mesure='', motif=''):
        stamp = instant(last)
        if stamp and stamp > now:
            statut = 'Horodatage futur'
            motif = 'Comparer la preuve UTC à l’instant de lecture du registre. ' + motif
        age = int((now-stamp).total_seconds()//60) if stamp else ''
        rows.append([domaine, indicateur, statut, nombre_paris(last) if stamp else '',
                     nombre_paris(next_at) if instant(next_at) else '', mesure, age, motif,
                     definition, PROVENANCE + source])

    add('Supervision', 'Dernière actualisation de la vue', 'Calculée', CONTROLE,
        'Instant de calcul des états et des âges affichés dans cet onglet.', last=now)
    tick = prochain_tick(now, TICKS_PMU)
    global_at = instant(state.get('dernier_global_publie_utc'))
    nuit = creneau_nocturne(now)
    global_status = ('Créneau de jour fermé' if nuit else 'À reprendre' if report.get('global', {}).get('statut') == 'A_REPRENDRE'
                     else 'En retard' if global_at and now-global_at >= timedelta(minutes=35)
                     else 'À exécuter' if plan['global_du'] else 'À jour')
    add('PMU', 'Cycle global J/J+1', global_status, CHECKPOINT,
        'Relecture Sheets après acquisition des deux programmes au cours du même cycle.',
        last=state.get('dernier_global_publie_utc'),
        next_at=prochain_tick(
            now, TICKS_PMU_JOUR,
            debut=now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0) + timedelta(minutes=30)
            if not nuit and not plan['global_du'] else now),
        motif='Reprise au prochain tick PMU éligible.' if global_status in ('À reprendre', 'En retard') else '')
    local_day = now.astimezone(PARIS).date()
    for offset, periode in ((0, 'J'), (1, 'J+1')):
        path = f'sources_pmu/programme_{local_day+timedelta(days=offset)}.json'
        programme = lire(cache/path)
        capture = instant(programme.get('date_controle_utc'))
        statut = ('À acquérir' if not capture else 'À rafraîchir'
                  if offset == 0 and not nuit and now-capture >= timedelta(minutes=30) else 'Acquis')
        add('PMU', f'Programme {periode}', statut, path,
            'Dernière acquisition du programme et nombre de courses retenues pour la sélection P1/P2.',
            last=capture, next_at=tick if offset == 0 else None,
            mesure=len(programme.get('programme', [])) if capture else '')
    demain = local_day + timedelta(days=1)
    preuve_j1 = fichier_j1(demain)
    preparation = lire(cache / preuve_j1)
    if preparation:
        add('PMU', 'Préparation J+1 relue', 'Relue' if preparation.get('publication_complete') else 'À reprendre',
            str(preuve_j1), 'Dernier contrôle du programme et des partants du lendemain.',
            last=preparation.get('controle_utc'),
            mesure=preparation.get('sheets', {}).get('partants_relus', ''),
            motif=' · '.join(preparation.get('motifs', {})))
    day = local_day.isoformat()
    perimetre = list(perimetre_du_jour(cache, day, now))
    attendues = [row for row in perimetre if row['attendue']]
    source = f'sources_pmu/programme_{day}.json'
    acquired = max((row['capture'] for row in perimetre if row['capture']), default=None)
    if acquired:
        add('PMU', 'Courses découvertes J', 'Inventoriées', source,
            'Courses du programme PMU, toutes disciplines et réunions confondues.',
            last=acquired, mesure=sum(row['decouverte'] for row in perimetre))
        add('PMU', 'Courses attendues aux jalons J', 'Périmètre réconcilié', source,
            'Courses P1/P2 issues du programme métier PMU.',
            last=acquired, mesure=len(attendues))
        for label, field, path, definition in (
            ('Courses préparées J', 'preparation', 'partants_actuels/',
             'Partants PMU observés avant le départ sur le périmètre attendu.'),
            ('Courses publiées Direct/ML J', 'publication', 'publications/',
             'Paire pré-départ relue dans Sheets sur le périmètre attendu.'),
            ('Courses évaluées Direct/ML J', 'evaluation', 'rapprochements/',
             'Paire de jalon comparée à une arrivée officielle et bilan relu dans Sheets.'),
        ):
            evaluees = [row for row in attendues if row[field]]
            dates = [row['resultat_relu'] if field == 'evaluation' else row[field] for row in evaluees]
            add('PMU', label, 'Complet' if len(evaluees) == len(attendues) else 'Partiel', path,
                definition, last=max(dates, default=None), mesure=f'{len(evaluees)} / {len(attendues)}')
        for phase in ('H3', 'H2'):
            exigibles = [row for row in attendues if phase in row['jalons_exigibles']]
            preuves = [row for row in exigibles if phase in row['figees']]
            manques = Counter(motif for row in attendues for motif in row['motifs']
                              if motif.startswith(phase + '_'))
            add('Prévisions', f'Courses figées H-{phase[1:]} J',
                'Complet' if len(preuves) == len(exigibles) else 'Partiel', 'jalons/',
                'Courses avec une paire de prévisions figée et attestée pour ce jalon.',
                last=max((row['figees'][phase] for row in preuves), default=None),
                mesure=f'{len(preuves)} / {len(exigibles)}',
                motif=' · '.join(f'{motif} ({n})' for motif, n in sorted(manques.items())))
    reference, courses, archive = jalons_du_jour(cache, day)
    for phase, offset in PHASES.items():
        deadline = reference - offset if reference and courses else None
        preuve = archive.get('jalons', {}).get(phase, {})
        exigences = [row for row in attendues if phase in row['jalons_exigibles']]
        certifiees = sum(phase in row['figees'] for row in exigences)
        statut = {'PUBLIE_A_TEMPS': 'Relu dans les 5 min', 'PUBLIE_EN_RETARD': 'Relu en retard',
                  'MANQUE': 'Manqué', 'INCOMPLET': 'Partiel'}.get(preuve.get('statut'))
        if not statut:
            statut = ('Aucun jalon planifié' if not deadline else
                      'Prévu' if now < deadline else 'À reprendre')
        add('Prévisions', f'Jalon quotidien H-{phase[1:]}', statut, f'jalons/jours/{day}.json',
            'Échéance déterminée par le premier départ P1/P2 de la journée de Paris. Paires relues dans Sheets.',
            last=preuve.get('publication_utc'), next_at=deadline,
            mesure=f"{certifiees} / {len(exigences)}")
    rapprochements = plan['rapprochements_dus']
    rapprochement = (state.get('dernier_rapprochement_publie_utc'), CHECKPOINT)
    arrivee = (state.get('derniere_arrivee_verifiee_utc'), CHECKPOINT)
    if not rapprochement[0] or not arrivee[0]:
        dernier_rapprochement, derniere_arrivee = preuves_rapprochements_archivees(cache, now)
        if not rapprochement[0] and dernier_rapprochement[0]:
            rapprochement = dernier_rapprochement
        if not arrivee[0] and derniere_arrivee[0]:
            arrivee = derniere_arrivee
    add('Résultats', 'Rapprochements H+30', 'À rapprocher' if rapprochements else 'À surveiller', rapprochement[1],
        'Nombre de réunions à traiter. Échéance 30 minutes après le dernier départ de chaque réunion.',
        last=rapprochement[0],
        next_at=tick if rapprochements else plan['prochain_rapprochement_utc'], mesure=len(rapprochements))
    dates = {day, (local_day - timedelta(days=1)).isoformat()}
    dates.update(key.split('_', 1)[0] for key in lire(cache/ATTENTES))
    for date in sorted(dates, reverse=True):
        for reunion in reunions_du_jour(cache, date):
            key = reunion['reunion']
            path = f'rapprochements/{key}.json'
            record = lire(cache/path)
            suivi = suivi_reunion(reunion, record)
            due = instant(suivi['echeance'])
            complete = rapprochement_termine(key, record, reunion['courses'])
            retard = suivi['retard_declenchement_secondes']
            statut = ('Certifié' if complete else 'Programme incohérent' if not due else
                      'Prévu' if now < due else 'À rapprocher' if not record else
                      'À relire dans Sheets' if not suivi['publication_sheets_utc'] else 'Arrivées partielles')
            if not hippodrome_concordant(record, suivi['hippodrome']):
                statut = 'Hippodrome divergent'
            elif ((retard is not None and retard > PERIODE_CONTROLE.total_seconds())
                  or (retard is None and due and now > due + PERIODE_CONTROLE)):
                statut += ' · hors délai'
            reprise = instant(suivi['prochaine_reprise_utc'])
            prochaine = max(reprise, instant(tick)) if reprise else tick
            debut = instant(suivi['dernier_demarrage_utc'])
            fin = instant(suivi['fin_utc'])
            details = []
            if debut:
                details.append('Tentative ' + debut.astimezone(PARIS).strftime('%d/%m %H:%M:%S'))
            if fin:
                details.append('Rapproché ' + fin.astimezone(PARIS).strftime('%d/%m %H:%M:%S'))
            if suivi['arrivees_a_reprendre']:
                details.append('Arrivées manquantes ' + ', '.join(suivi['arrivees_a_reprendre']))
            if not complete and not record.get('inventaire_pmu_verifie') and record:
                details.append('Inventaire PMU à vérifier')
            add('Résultats', ' · '.join(filter(None, (key, suivi['hippodrome']))), statut,
                path if record else f'sources_pmu/programme_{date}.json',
                'Écart en secondes entre H+30 (dernier départ de la réunion) et le premier démarrage.',
                last=suivi['publication_sheets_utc'] or suivi['premiere_lecture_sheets_utc'],
                next_at=None if complete else prochaine if due and now >= due else due,
                mesure=round(retard, 3) if retard is not None else '', motif=' · '.join(details))
            if due:
                add('Résultats', f'{key} · H+30', 'Échéance', path if record else f'sources_pmu/programme_{date}.json',
                    'Échéance de rapprochement de la réunion, à H+30.', next_at=due)
    add('Résultats', 'Arrivée officielle', 'Vérifiée' if arrivee[0] else 'Preuve attendue',
        arrivee[1], 'Dernière observation PMU d’un podium relu dans les résultats Sheets.',
        last=arrivee[0])
    add('Sheets', 'Publication PMU', 'Relue' if report.get('publication_reussie') else 'À vérifier',
        CHECKPOINT, 'Dernière relecture d’une publication métier PMU, y compris ciblée.',
        last=state.get('derniere_publication_pmu_utc'), next_at=tick)
    status = Counter(error.get('motif', 'Motif non renseigné') for error in report.get('erreurs', []))
    add('Supervision', 'Contrôle PMU', 'Écart détecté' if status else 'Contrôle enregistré' if report else 'Non observé',
        CONTROLE, 'Anomalies détectées lors du dernier contrôle de production.',
        last=report.get('controle_utc'), mesure=sum(status.values()),
        motif=' · '.join(f'{motif} ({n})' for motif, n in sorted(status.items())))
    journal = fichier(local_day)
    cycles = lire(cache / journal).get('cycles', {})
    if cycles:
        run, cycle = max(cycles.items(), key=lambda item: item[1]['fin_utc'])
        debut = instant(cycle.get('debut_job_utc'))
        plan_utc = instant(cycle['plan_utc'])
        lecture = instant(cycle.get('lecture_sheets_utc'))
        certification = instant(cycle.get('certification_utc'))
        fin = instant(cycle['fin_utc'])
        attente = cycle.get('attente_job_secondes')
        durees = (
            ('file Actions', attente),
            ('job jusqu’au bilan', (fin - debut).total_seconds() if debut else None),
            ('plan jusqu’à relecture', (lecture - plan_utc).total_seconds() if lecture and plan_utc else None),
            ('relecture jusqu’à certification', (certification - lecture).total_seconds() if lecture and certification else None),
        )
        mesures = ' · '.join(f'{label} {valeur:.0f} s' for label, valeur in durees if valeur is not None and valeur >= 0)
        if mesures:
            add('Supervision', 'Temps du dernier cycle PMU', cycle['mode'], str(journal),
                'Temps observés depuis la création Actions, le démarrage du job et les preuves Sheets.',
                last=fin, mesure=mesures, motif=f'Exécution {run.split(".", 1)[0]}')
    veille = fichier(local_day - timedelta(days=1))
    retrospect = lire(cache/veille)
    if retrospect.get('cloture_utc'):
        add('Supervision', 'Rétrospective de la veille', retrospect['statut'], str(veille),
            'Obligations, relectures, écarts et reprises documentés par exécution.',
            last=retrospect['cloture_utc'], mesure=len(retrospect.get('courses', {})),
            motif=' · '.join(retrospect.get('alertes', [])))
    recette = lire(cache / SUIVI_RECETTE)
    if recette:
        arret = recette.get('statut') == 'ARRETEE'
        add('Supervision', 'Recette réelle de sept journées', 'Arrêtée' if arret else recette['statut'],
            str(SUIVI_RECETTE), 'Bilan de la fenêtre de recette du 1er au 7 décembre 2026.',
            last=recette.get('arret_utc'), mesure='' if arret else f"{recette['conformes']} / {recette['attendus']}")
    incident = cooldown.get('dernier_incident') or {}
    add('Geny', 'Accès à la source', 'En pause' if cooldown['actif'] else 'Disponible pour la reprise',
        'etat_persistant.json', 'Dernier refus observé et fin du délai commun de suspension.',
        last=incident.get('utc'), next_at=cooldown['echeance_utc'] if cooldown['actif'] else None,
        mesure=str(incident.get('code', '')), motif='Respecter le délai de reprise Geny.' if cooldown['actif'] else '')
    for domain, path, queue in (('Geny incrémental', INCREMENTAL, increment), ('Geny rattrapage', RATTRAPAGE, backlog)):
        cycle, bilan = queue.get('collecte_cycle') or {}, queue.get('bilan') or {}
        reprise = instant(cooldown['echeance_utc']) if cooldown['actif'] else None
        horaires = TICKS_GENY_02 if path == INCREMENTAL else TICKS_GENY_03
        prochain = prochain_tick(now, horaires, debut=reprise)
        acquisition_statut = ('Progression' if cycle.get('carrieres_completes_distinctes') else
                             'Aucune carrière complète' if cycle else 'Non observée')
        add(domain, 'Carrières acquises', acquisition_statut, path,
            'Carrières distinctes complètes validées pendant le dernier passage.',
            last=queue.get('derniere_acquisition_validee_utc'),
            mesure=cycle.get('carrieres_completes_distinctes', ''),
            next_at=prochain,
            motif=queue.get('motif_ordonnancement') or queue.get('motif_fin_passage', ''))
        publication = queue.get('publication_cycle') or {}
        dernier_passage = instant(cycle.get('controle_utc'))
        derniere_publication = instant(publication.get('controle_utc'))
        if ('performances_ajoutees_et_confirmees_sheets' in cycle and dernier_passage
                and (not derniere_publication or dernier_passage >= derniere_publication)):
            publication = cycle
        publication_statut = ('Erreur de synchronisation' if publication.get('erreurs_sync') else
                              'Relue' if publication.get('chevaux_confirmes_sheets') else
                              'Aucune publication confirmée' if publication else 'Non observée')
        add(domain, 'Performances publiées', publication_statut, path,
            'Performances ajoutées et confirmées pendant le dernier passage de publication.',
            last=publication.get('controle_utc'), mesure=publication.get('performances_ajoutees_et_confirmees_sheets', ''),
            motif=f"Synchronisations en attente : {bilan['synchronisations_en_attente']}"
            if 'synchronisations_en_attente' in bilan else '')
        add(domain, 'Indicateurs Sheets', queue.get('sync_kpi', 'Non observé'), path,
            'Statut et dernière synchronisation des KPI de la file.',
            last=queue.get('sync_kpi_utc'))
        add(domain, 'Requêtes Geny', 'Mesuré' if 'requetes_http_geny' in cycle else 'Non mesuré', path,
            'Requêtes réseau Geny observées lors du dernier passage, hors réponses servies du cache HTTP.',
            last=cycle.get('controle_utc'), mesure=cycle.get('requetes_http_geny', ''))
    nuit_jour = local_day - timedelta(days=now.astimezone(PARIS).hour < FIN_PRIORITE_GENY_JOUR)
    for offset in range(3):
        for periode, reference_date in (('jour', local_day), ('nuit', nuit_jour)):
            date = reference_date - timedelta(days=offset)
            chemins = (f'collecte_incrementale/passages/{date}.json', f'rattrapage_historiques/passages/{date}.json')
            passages = [p for chemin in chemins for p in lire(cache / chemin).values() if p['periode'] == periode]
            if passages:
                ids = {ident for passage in passages for ident in passage['carrieres_completes']}
                lignes = sum(p['lignes_relues'] for p in passages)
                dernier = max(passages, key=lambda p: p['controle_utc'])
                mesure = f'{len(ids)} carrières / {lignes} lignes'
                if all('requetes_http_geny' in p and 'duree_acces_geny_secondes' in p
                       and 'chevaux_relus' in p for p in passages):
                    relus = {ident for passage in passages for ident in passage['chevaux_relus']}
                    requetes = sum(p['requetes_http_geny'] for p in passages)
                    duree = sum(p['duree_acces_geny_secondes'] for p in passages)
                    mesure += f' · {len(relus)} chevaux relus / {requetes} requêtes / {duree:.1f} s Geny'
                add('Geny', f'Progression {periode} · {date}', 'Progression' if ids or lignes else 'Aucune progression',
                    chemins[0] if (cache / chemins[0]).exists() else chemins[1],
                    'Carrières distinctes sauvegardées et nouvelles lignes relues. Coût affiché si tous les passages '
                    'documentent les requêtes observées et la durée d’accès Geny.',
                    last=dernier['controle_utc'], mesure=mesure, motif=dernier['motif'])
    for date, couverture in increment.get('preparation_prochaines_courses', {}).get('couverture_par_jour', {}).items():
        if date not in {str(local_day), str(demain)}:
            continue
        add('Geny', f'Couverture des partants · {date}', 'Mesurée', INCREMENTAL,
            'Partants encore à courir dont la carrière complète est disponible dans PMU_DATA.',
            last=increment['preparation_prochaines_courses'].get('controle_utc'),
            mesure=f"{couverture['historiques_complets']} / {couverture['partants']}")
    bilan = backlog.get('bilan') or {}
    total = bilan.get('cibles_inventoriees')
    add('Geny rattrapage', 'Inventaire global', backlog.get('phase_reprise', 'Non observé'), RATTRAPAGE,
        'Cibles complétées / cibles de l’inventaire. Plusieurs contextes peuvent désigner un même cheval.',
        last=backlog.get('maj_utc'), mesure=f"{bilan['cibles_completees']} / {total}" if total else '',
        motif=backlog.get('motif_fin_passage', ''))
    return rows


def lignes_referentiel(cache, history, now, *, chevaux_existants=None):
    from .historiques_incrementaux import course_geny_connue
    from .identites_chevaux import courses_verifiees, preuve_resolution_valide
    from .liaison_chevaux_v22 import nom_normalise
    from .rattrapage_historiques import QUEUE, cle_contexte, engagement_canonique
    from .reconciliation_historiques import ReconciliationHistoriques

    mapping = lire(cache/MAPPING)
    suivi = lire(cache/SUIVI_COURSES).get('courses', {})
    preuves = {p['engagement']: p for p in courses_verifiees()}
    rows = [list(REFERENTIEL_HEADERS)]
    courses = {}
    for path in sorted((cache/'orchestration').glob('????-??-??.json')):
        courses.update({f'{path.stem}_{code}': course
                        for code, course in lire(path).get('courses', {}).items()})
    perimetre = {row['cle']: row for file in (cache/'sources_pmu').glob('programme_????-??-??.json')
                 for row in perimetre_du_jour(cache, file.stem.removeprefix('programme_'), now)}
    for engagement in sorted(mapping.keys() | courses.keys() | suivi.keys() | preuves.keys() | perimetre.keys()):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}_R\d+C\d+', engagement):
            continue
        day, code = engagement.split('_')
        course = courses.get(engagement, {})
        decision = course.get('rapprochement_geny') or {}
        production = perimetre.get(engagement, {})
        info = production.get('course', {})
        cid = (course_geny_connue(cache, engagement).removeprefix('GENY-')
               if course or engagement in mapping or engagement in preuves or engagement in suivi else '')
        manifeste = lire(cache/'manifestes'/f'GENY-{cid}.json') if cid else {}
        proof = preuves.get(engagement, {})
        recherche = suivi.get(engagement, {})
        statut = CONFIRMEE if cid else decision.get('statut') or NON_EFFECTUEE
        source = (MAPPING if engagement in mapping else SUIVI_COURSES if engagement in suivi
                  else f'orchestration/{day}.json')
        scope = ('P1/P2' if production.get('retenue') else 'JALONS_HORS_P1_P2'
                 if production.get('attendue') else 'PROGRAMME_PMU' if production.get('decouverte') else '')
        dates = [nombre_paris(production[field]) if production.get(field) else ''
                 for field in ('capture', 'preparation', 'publication', 'resultat_relu')]
        rows.append(['Course', 'course:'+engagement, vers_nombre('Date', day), code,
                     info.get('nom') or course.get('nom', ''),
                     '', '', cid, proof.get('source_url') or manifeste.get('course_url')
                     or (f'https://www.geny.com/course/{cid}/partants-pronostics' if cid else ''),
                     statut, '', '', nombre_paris(recherche['lecture_utc']) if instant(recherche.get('lecture_utc')) else '',
                     '', '', recherche.get('statut') or decision.get('motif', ''),
                     decision.get('methode') or ('Correspondance archivée' if cid else ''), PROVENANCE+source,
                     scope, *dates[:3], '/'.join(production.get('figees', {})), dates[3],
                     production.get('evaluation', ''), ' · '.join(production.get('motifs', []))])

    if chevaux_existants is not None:
        return [*rows, *chevaux_existants]
    diagnostic = ReconciliationHistoriques(cache, history, now=now)
    stock = lire(cache/QUEUE).get('chevaux', {})
    observations = [(horse, str(QUEUE)) for horse in stock.values()]
    observations.extend((horse, INCREMENTAL) for horse in lire(cache/INCREMENTAL).get('chevaux', {}).values())
    for path in sorted((cache/'sources_geny/identites').glob('*.json')):
        proof = lire(path)
        if preuve_resolution_valide(proof):
            observations.append(({
                'nom': proof['nom_attendu'], 'id_pmu': proof.get('id_pmu'),
                'geny': proof['geny'], 'engagement': proof.get('engagement'), 'numero': proof.get('numero'),
                'resolution_utc': proof.get('resolution_utc'),
            }, str(path.relative_to(cache))))
    chevaux = {}
    for horse, source in observations:
        name = horse.get('nom')
        if not nom_normalise(name):
            continue
        engagement = engagement_canonique(horse.get('engagement'))
        number = str(horse.get('numero') or '')
        pmu_id = str(horse.get('_id_pmu_correspondance') or horse.get('id_pmu') or '')
        if not horse.get(CHAMP):
            horse = {**horse, **diagnostic.stock_entry(horse)}
            pmu_id = str(horse.get('_id_pmu_correspondance') or pmu_id)
        gid = horse.get('_id_geny_correspondance') or ''
        link = diagnostic.index.noms[nom_normalise(name)].get(gid, {})
        if gid and not link:
            candidate, _ = diagnostic.index.resoudre(name, id_pmu=pmu_id or None)
            if candidate.get('id') == gid:
                link = candidate
        tentative = diagnostic.tentatives.retrouver(engagement, number, name, pmu_id)
        search = max(filter(None, (instant(tentative.get('utc')), instant(horse.get('resolution_utc')))), default=None)
        acquisition = instant(horse.get('historique_maj_utc'))
        retry = instant(tentative.get('reprise_utc') or horse.get('prochain_essai_utc') or horse.get('prochaine_sync_utc'))
        echec = horse.get('dernier_echec_collecte') or {}
        statut_historique = horse.get('historique_statut', 'HISTO_NON_COLLECTE')
        motif_file = tentative.get('motif') or echec.get('statut') or horse.get('motif_actualisation', '')
        motif_historique = (diagnostic.historique(gid)[3]
                            if gid and statut_historique in {'HISTO_PARTIEL_GENY', 'HISTO_PUBLICATION_EN_ATTENTE'}
                            else '')
        key = 'geny:'+gid if gid else 'pmu:'+pmu_id if pmu_id else cle_contexte(horse)
        day, _, code = engagement.partition('_')
        row = ['Cheval', key, vers_nombre('Date', day) if code else '', code, name, pmu_id,
               link.get('nom', ''), gid, link.get('url_geny', ''), horse.get(CHAMP) or NON_EFFECTUEE,
               statut_historique,
               horse.get('historique_nb_courses_datees', 0), nombre_paris(search) if search else '',
               nombre_paris(acquisition) if acquisition else '', nombre_paris(retry) if retry else '',
               '\n'.join(filter(None, (motif_historique, motif_file))),
               link.get('preuve', ''), PROVENANCE+source]
        score = (row[9] == CONFIRMEE, bool(pmu_id), search or datetime.min.replace(tzinfo=timezone.utc),
                 bool(link), bool(code))
        previous = chevaux.get(key)
        if not previous or score > previous[0]:
            chevaux[key] = (score, row)
    confirmed_ids = {row[5] for _, row in chevaux.values() if row[7] and row[5]}
    rows.extend(row for key, (_, row) in sorted(chevaux.items())
                if not (key.startswith('pmu:') and row[5] in confirmed_ids and row[9] != AMBIGUE))
    return rows


def _format_date(sheet_id, col, kind, pattern, start=1, stop=None):
    cells = {'sheetId': sheet_id, 'startRowIndex': start,
             'startColumnIndex': col, 'endColumnIndex': col+1}
    if stop is not None:
        cells['endRowIndex'] = stop
    return {'repeatCell': {'range': cells,
        'cell': {'userEnteredFormat': {'numberFormat': {'type': kind, 'pattern': pattern}}},
        'fields': 'userEnteredFormat.numberFormat'}}


def _style(name, sheet_id, cols, timestamps):
    cell_range = {'sheetId': sheet_id, 'startColumnIndex': 0, 'endColumnIndex': cols}
    header = {**cell_range, 'startRowIndex': 0, 'endRowIndex': 1}
    requests = [
        {'repeatCell': {'range': header, 'cell': {'userEnteredFormat': {
            'backgroundColor': {'red': .08, 'green': .24, 'blue': .31},
            'textFormat': {'foregroundColor': {'red': 1, 'green': 1, 'blue': 1}, 'bold': True},
            'verticalAlignment': 'MIDDLE', 'wrapStrategy': 'WRAP'}}, 'fields': 'userEnteredFormat'}},
        {'updateDimensionProperties': {'range': {'sheetId': sheet_id, 'dimension': 'ROWS',
            'startIndex': 0, 'endIndex': 1}, 'properties': {'pixelSize': 42}, 'fields': 'pixelSize'}},
        {'addFilterView': {'filter': {'title': {SUPERVISION: 'Tous les indicateurs', REFERENTIEL: 'Toutes les correspondances',
                      INCIDENTS: 'Tous les incidents'}[name],
                                    'range': cell_range}}},
    ]
    if name == REFERENTIEL:
        requests.extend({'addFilterView': {'filter': {'title': title, 'range': cell_range, 'filterSpecs': [
            {'columnIndex': 0, 'filterCriteria': {'hiddenValues': [hide]}}]}}}
            for title, hide in (('Courses PMU–Geny', 'Cheval'), ('Chevaux PMU–Geny', 'Course')))
    for col in range(cols):
        kind = ('DATE', DATE_PATTERN) if name == REFERENTIEL and col == 2 else (
            ('DATE_TIME', DATETIME_PATTERN) if col in timestamps else None)
        col_range = {'sheetId': sheet_id, 'startColumnIndex': col, 'endColumnIndex': col+1}
        if kind:
            requests.append(_format_date(sheet_id, col, *kind))
        width = ((135, 205, 170, 165, 175, 105, 85, 270, 335, 190) if name == SUPERVISION else
                 (85, 155, 105, 100, 200, 105, 205, 100, 205, 230, 240, 110, 170, 170, 170, 270, 170, 190,
                  160, 175, 175, 175, 125, 175, 125, 350))[col]
        if name == INCIDENTS:
            width = (155, 90, 150, 135, 170, 340, 125, 320, 155)[col]
        requests.append({'updateDimensionProperties': {'range': {'sheetId': sheet_id, 'dimension': 'COLUMNS',
            'startIndex': col, 'endIndex': col+1}, 'properties': {'pixelSize': width}, 'fields': 'pixelSize'}})
    return requests


def _verifier_affichage_supervision(engine, props, rows, timestamps):
    from .moteur_sheets import ErreurSynchronisation
    from .sync_google_sheets import lire_feuille_complete

    def ecarts():
        formatted = lire_feuille_complete(engine.session, engine.base, SUPERVISION, props,
                                          render_option='FORMATTED_VALUE')
        corrections = []
        for i, row in enumerate(rows[1:], start=1):
            actual = formatted[i] if i < len(formatted) else []
            for col in sorted(timestamps):
                value = row[col] if col < len(row) else ''
                if type(value) not in (int, float):
                    continue
                expected = (EPOCH + timedelta(seconds=round(value*86400))).strftime(DATETIME_DISPLAY)
                if col >= len(actual) or actual[col] != expected:
                    corrections.append(_format_date(props['sheetId'], col, 'DATE_TIME',
                                                     DATETIME_PATTERN, i, i+1))
        return corrections

    corrections = ecarts()
    if corrections:
        engine.check(engine.session.post(engine.base+':batchUpdate', json={'requests': corrections}, timeout=30))
        if ecarts():
            raise ErreurSynchronisation(f'Horodatages Paris mal affichés dans {SUPERVISION}')


def _publier_vue(engine, name, rows, props, timestamps, *, previous=None):
    from .moteur_sheets import ErreurSynchronisation
    from .sync_google_sheets import colname, lire_feuille_complete

    width = len(rows[0])
    rows = [['' if value is None else value for value in row] for row in rows]
    if props is None:
        used_ids = {item['sheetId'] for item in engine.metadata().values()}
        sheet_id = next(i for i in range(1, len(used_ids)+2) if i not in used_ids)
        props = {'sheetId': sheet_id, 'title': name, 'gridProperties': {
            'rowCount': max(50, len(rows)), 'columnCount': width, 'frozenRowCount': 1,
            'frozenColumnCount': 2, 'hideGridlines': True}}
        engine.check(engine.session.post(engine.base+':batchUpdate', json={'requests': [
            {'addSheet': {'properties': props}}, *_style(name, sheet_id, width, timestamps),
        ]}, timeout=30))
        previous = []
    else:
        if previous is None:
            previous = lire_feuille_complete(engine.session, engine.base, name, props, raw_dates=True)
        anciens_entetes = list(REFERENTIEL_HEADERS[:18])
        if previous and (previous[0] != rows[0]
                         and not (name == REFERENTIEL and previous[0] == anciens_entetes)
                         or any(len(row) > width for row in previous)):
            raise ErreurSynchronisation(f'En-têtes inattendus dans {name}')
    sheet_id = props['sheetId']
    structure = []
    height = props['gridProperties']['rowCount']
    grid_width = props['gridProperties']['columnCount']
    if width > grid_width:
        structure.append({'appendDimension': {'sheetId': sheet_id, 'dimension': 'COLUMNS',
                                              'length': width-grid_width}})
        props['gridProperties']['columnCount'] = width
    if name == REFERENTIEL and previous and previous[0] == list(REFERENTIEL_HEADERS[:18]):
        structure.extend(_format_date(sheet_id, col, 'DATE_TIME', DATETIME_PATTERN)
                         for col in sorted(timestamps) if col >= 18)
    if len(rows) > height:
        structure.insert(0, {'appendDimension': {'sheetId': sheet_id, 'dimension': 'ROWS',
                                                 'length': len(rows)-height}})
        if name == REFERENTIEL:
            structure.append(_format_date(sheet_id, 2, 'DATE', DATE_PATTERN, height, len(rows)))
            structure.extend(_format_date(sheet_id, col, 'DATE_TIME', DATETIME_PATTERN, height, len(rows))
                             for col in sorted(timestamps))
        props['gridProperties']['rowCount'] = len(rows)
    if structure:
        engine.check(engine.session.post(engine.base+':batchUpdate', json={'requests': structure}, timeout=30))

    def equal(a, b):
        return all(x == y or (type(x) in (int, float) and type(y) in (int, float)
                              and math.isclose(x, y, rel_tol=0, abs_tol=1e-10))
                   for x, y in zip(a+['']*(width-len(a)), b+['']*(width-len(b))))

    n = max(len(previous), len(rows))
    data = []
    for start in range(0, n, 300):
        stop = min(start+300, n)
        before = [previous[i] if i < len(previous) else [] for i in range(start, stop)]
        after = [rows[i] if i < len(rows) else ['']*width for i in range(start, stop)]
        if any(not equal(a, b) for a, b in zip(before, after)):
            if name == REFERENTIEL:
                after = [row + [''] * (width - len(row)) for row in after]
            data.append({'range': f"'{name}'!A{start+1}:{colname(width)}{stop}", 'values': after})
    for start in range(0, len(data), 4):
        engine.check(engine.session.post(engine.base+'/values:batchUpdate',
            json={'valueInputOption': 'RAW', 'data': data[start:start+4]}, timeout=60))
    if data:
        final = lire_feuille_complete(engine.session, engine.base, name, props, raw_dates=True)
        if len(final) != len(rows) or any(not equal(a, b) for a, b in zip(rows, final)):
            raise ErreurSynchronisation(f'Relecture de {name} différente de la projection')
    if name == SUPERVISION:
        _verifier_affichage_supervision(engine, props, rows, timestamps)
    print(f'SUPERVISION_SHEETS onglet={name} lignes_verifiees={len(rows)-1} plages_ecrites={len(data)}', flush=True)


def synchroniser(engine, *, avec_referentiel, supervision_seule=False, now=None):
    from .moteur_sheets import ErreurSynchronisation, verrou_local
    from .sync_google_sheets import SHEET_TABS, lire_feuille_complete

    from requests import RequestException

    now = now or datetime.now(timezone.utc)
    with verrou_local(engine.spreadsheet):
        tables = engine.metadata()
        _publier_vue(engine, SUPERVISION, lignes_supervision(engine.cache, now), tables.get(SUPERVISION), {3, 4})
        try:
            _publier_vue(engine, INCIDENTS, lignes_incidents(engine.cache, now), tables.get(INCIDENTS), set())
        except (ErreurSynchronisation, RequestException, OSError, ValueError) as exc:
            print(f'::warning::Onglet incidents à reprendre au prochain passage : {type(exc).__name__}', flush=True)
        if supervision_seule:
            return
        if avec_referentiel or REFERENTIEL not in tables:
            history = tables.get(SHEET_TABS[1])
            if not history:
                raise ErreurSynchronisation('Historique source absent du registre')
            published = engine._lire_historique_courant(history)
            publier_referentiel(engine, published, tables.get(REFERENTIEL), now)
        else:
            props = tables[REFERENTIEL]
            previous = lire_feuille_complete(engine.session, engine.base, REFERENTIEL, props, raw_dates=True)
            chevaux = [row for row in previous[1:] if row and row[0] == 'Cheval']
            rows = lignes_referentiel(engine.cache, None, now, chevaux_existants=chevaux)
            _publier_vue(engine, REFERENTIEL, rows, props, REFERENTIEL_DATES, previous=previous)


def publier_referentiel(engine, published, properties, now=None):
    rows = lignes_referentiel(engine.cache, published, now or datetime.now(timezone.utc))
    _publier_vue(engine, REFERENTIEL, rows, properties, REFERENTIEL_DATES)
