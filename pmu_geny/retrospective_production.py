"""Bilan quotidien des obligations à partir des preuves de production."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path

from .echeances_production import PARIS, PERIODE_CONTROLE, PHASES, echeances_en_fenetre, jalons_du_jour, fichier_j1, filtre_evaluation, instant, lire, reunions_du_jour, sauver
from .rapprochement_reunions import rapprochement_termine, suivi_reunion

DOSSIER = Path('qualite/retrospectives')
PREMIER_BILAN = date(2026, 11, 30)
SUIVI_RECETTE = DOSSIER / 'recette.json'


def fichier(jour):
    return DOSSIER / f'{jour}.json'


def bilan_a_produire(cache, jour, now):
    if jour < PREMIER_BILAN:
        return False
    bilan = lire(cache/fichier(jour))
    if not bilan.get('cloture_utc'):
        return True
    audit = bilan.get('verification_vues', {})
    stamp = instant(bilan.get('dernier_audit_utc'))
    tentatives = max(len(bilan.get('audits', {})), bilan.get('tentatives_audit', 0))
    return (not audit.get('streamlit') and tentatives < 3
            and (not stamp or now >= stamp + timedelta(hours=1)))


def enregistrer_courses_relues(cache, identifiant, record, run_id):
    path = cache/fichier(identifiant.split('_', 1)[0])
    bilan = lire(path)
    courses = bilan.get('courses', {})
    admissible = filtre_evaluation(cache)
    jour = identifiant.split('_', 1)[0]
    updates = {}
    for code, course in record.get('courses', {}).items():
        if course['statut'] != 'ARRIVEE_OFFICIELLE':
            continue
        lecture = course.get('lecture_sheets_utc') or record['publication_sheets_utc']
        if courses.get(code, {}).get('lecture_sheets_utc') == lecture:
            continue
        predictive = admissible(f'{jour}_{code}')
        scores = course.get('scores', {}) if predictive else {}
        updates[code] = {
            'reunion': identifiant, 'echeance': record.get('echeance'),
            'declenchement_utc': record.get('declenchement_utc'),
            'lecture_sheets_utc': lecture, 'rapproche_utc': course.get('rapproche_utc'),
            'statut': course['statut'], 'versions_evaluees': sorted(scores),
            'scores': {label: score['hits_top3'] for label, score in scores.items()},
            'top3_attendu': predictive and course.get('top3_attendu', False), 'run': run_id,
        }
    if updates:
        sauver(path, {**bilan, 'courses': {**courses, **updates}})


def enregistrer_cycle(cache, plan, now, *, run_id, tentative, source, etapes, horodatages=None):
    jour = plan['date']
    rapport = lire(cache/'qualite/dernier_controle_production.json')
    if rapport.get('plan', {}).get('plan_utc') != plan.get('plan_utc'):
        rapport = {}
    reprise = Counter(item.get('phase') for item in plan.get('jalons_dus', []) if item.get('tentative_utc'))
    phases = rapport.get('jalons_quotidiens', {}).get('jalons', {})
    limites = {item['phase'] for item in plan.get('jalons_dus', [])}
    cycle = {
        'source': source, 'plan_utc': plan['plan_utc'], 'fin_utc': now.isoformat(), 'mode': plan['mode'],
        'global_du': plan.get('global_du', False), 'global': rapport.get('global', {}),
        'jalons': {phase: phases.get(phase, {'statut': 'NON_PROUVE'}) for phase in sorted(limites)},
        'reprises_jalons': dict(reprise),
        'reprises_certifiees': sorted(course['course'] for course in rapport.get('courses', [])
            for item in plan.get('jalons_dus', []) if item['course'] == course['course']
            and item.get('tentative_utc') and course['jalons'].get(item['phase'], {}).get('publication_utc')),
        'rapprochements_attendus': [r['reunion'] for r in plan.get('rapprochements_dus', [])],
        'rapprochements_reportes': [r['reunion'] for r in plan.get('rapprochements_differes', [])],
        'rapprochements': rapport.get('rapprochements', []),
        'publication_reussie': rapport.get('publication_reussie'),
        'certification_utc': rapport.get('controle_utc'),
        'preparation_j1': None,
        'erreurs': dict(Counter(e['motif'] for e in rapport.get('erreurs', []))),
        'etapes': etapes,
    }
    preparation = plan.get('date_preparation')
    if preparation:
        diagnostic = lire(cache/'sources_pmu'/f'diagnostic_{preparation}.json')
        cycle['preparation'] = {champ: diagnostic.get(champ) for champ in ('date', 'statut', 'horodatage_utc')}
    if plan['mode'] == 'PREPARATION_J1':
        cycle['preparation_j1'] = lire(cache / fichier_j1(plan['preparation_j1']['date']))
    cycle.update(horodatages or {})
    registre = lire(cache/fichier(jour))
    registre.setdefault('cycles', {})[f'{run_id}.{tentative}'] = cycle
    sauver(cache/fichier(jour), registre)
    for reunion in cycle['rapprochements']:
        identifiant = reunion.get('reunion')
        if not identifiant or not reunion.get('lecture_confirmee') or not reunion.get('publication_sheets_utc'):
            continue
        jour_reunion = identifiant.split('_', 1)[0]
        record = lire(cache/'rapprochements'/f'{identifiant}.json')
        enregistrer_courses_relues(cache, identifiant, record, run_id)
        if lire(cache/fichier(jour_reunion)).get('cloture_utc'):
            cloturer(cache, jour_reunion, now)


def cloturer(cache, jour, now):
    path = cache/fichier(jour)
    bilan = lire(path)
    cycles = bilan.get('cycles', {})
    programme = lire(cache/'sources_pmu'/f'programme_{jour}.json')
    cert = lire(cache/'jalons/jours'/f'{jour}.json').get('jalons', {})
    alertes = []
    jalons = {}
    reference, _, _ = jalons_du_jour(cache, jour)
    phases = echeances_en_fenetre(reference) if reference else PHASES
    for phase in phases:
        preuve = cert.get(phase, {})
        statut = preuve.get('statut', 'NON_PROUVE')
        jalons[phase] = statut
        lecture, echeance = instant(preuve.get('publication_utc')), instant(preuve.get('echeance'))
        attendues = set(preuve.get('courses_attendues', []))
        observe = any(c['jalons'].get(phase, {}).get('publication_utc') == preuve.get('publication_utc')
                      and c['etapes'].get('persistance') == 'success' for c in cycles.values())
        if (statut != 'PUBLIE_A_TEMPS' or not lecture or not echeance
                or not echeance <= lecture <= echeance + PERIODE_CONTROLE or not observe
                or not attendues or attendues != set(preuve.get('courses_certifiees', []))):
            alertes.append(f'{phase}_HORS_TOLERANCE_OU_NON_PROUVE')
    reunions = list(reunions_du_jour(cache, jour))
    rapprochements = {}
    for reunion in reunions:
        key = reunion['reunion']
        record = lire(cache/'rapprochements'/f'{key}.json')
        suivi = suivi_reunion(reunion, record)
        rapprochements[key] = {**suivi, 'statut': record.get('statut', 'NON_PROUVE'),
            'officielles': sum(row['statut'] == 'ARRIVEE_OFFICIELLE' for row in record.get('courses', {}).values()),
            'attendues': len(reunion['courses']), 'a_reprendre': record.get('arrivees_a_reprendre', [])}
        if not rapprochement_termine(key, record, reunion['courses']):
            alertes.append(f'{key}_RAPPROCHEMENT_A_PROUVER')
        retard = suivi['retard_declenchement_secondes']
        if retard is None or not 0 <= retard <= PERIODE_CONTROLE.total_seconds():
            alertes.append(f'{key}_H30_HORS_TOLERANCE_OU_NON_PROUVE')
    if not programme or not reunions or not cycles:
        alertes.append('COUVERTURE_PRODUCTION_NON_PROUVEE')
    audits = bilan.get('audits', {})
    if (any(c['source'] != 'AUTOMATIQUE' for c in cycles.values())
            or any(a['source'] != 'AUTOMATIQUE' for a in audits.values())):
        alertes.append('INTERVENTION_MANUELLE_OU_ORIGINE_NON_PROUVEE')
    globaux = [c for c in cycles.values() if c['global'].get('statut') == 'PUBLIE']
    if not globaux:
        alertes.append('GLOBAL_J_J1_NON_PROUVE')
    if any('preparation_j1' in cycle for cycle in cycles.values()):
        lendemain = date.fromisoformat(jour) + timedelta(days=1)
        echeance = datetime.fromisoformat(f'{jour}T21:00:00').replace(tzinfo=PARIS)
        j1 = lire(cache / fichier_j1(lendemain))
        controle = j1.get('controle_21h', {})
        premiere = instant(j1.get('premiere_publication_utc'))
        if not (premiere and premiere <= echeance):
            alertes.append('J1_NON_PROUVE_AVANT_21H')
        if not (controle.get('publication_complete') and controle.get('streamlit')):
            alertes.append('CONTROLE_J1_21H_NON_PROUVE')
        bilan['preparation_j1'] = {
            'date': lendemain.isoformat(), 'premiere_publication_utc': j1.get('premiere_publication_utc'),
            'controle_21h': controle,
        }
    echecs = {}
    for key, cycle in cycles.items():
        motifs = dict(cycle['erreurs'])
        motifs.update({f'ETAPE_{nom.upper()}_EN_ECHEC': 1 for nom, statut in cycle['etapes'].items()
                       if statut == 'failure'})
        if motifs:
            echecs[key] = motifs
    preuve_vues = bilan.get('verification_vues', {})
    if (not all(preuve_vues.get(champ) for champ in ('sheets', 'streamlit', 'integrite'))
            or not any(audit_id.split('.', 1)[0] == preuve_vues.get('run') for audit_id in audits)):
        alertes.append('COHERENCE_SHEETS_STREAMLIT_OU_INTEGRITE_NON_PROUVEE')
    bilan.update(date=jour, cloture_utc=bilan.get('cloture_utc') or now.isoformat(),
                 jalons=jalons, rapprochements=rapprochements, globaux_certifies=len(globaux),
                 echecs_observes=echecs, alertes=alertes,
                 statut='ECARTS_OU_PREUVES_MANQUANTES' if alertes else 'CONFORME',
                 actions=['Examiner les étapes et relectures des exécutions signalées. Les absences de preuve restent ouvertes.']
                         if alertes or echecs else [])
    sauver(path, bilan)
    return bilan


def arreter_recette(cache, now):
    path = cache / SUIVI_RECETTE
    suivi = lire(path)
    if suivi.get('statut') == 'EN_COURS':
        sauver(path, {**suivi, 'statut': 'ARRETEE', 'arret_utc': now.isoformat()})


def main():
    cache = Path('cache_pmu')
    plan = lire('resultats/plan_production.json')
    now = datetime.now(timezone.utc)
    event = os.environ['GITHUB_EVENT_NAME']
    tentative = os.environ['GITHUB_RUN_ATTEMPT']
    auto = tentative == '1' and (event == 'schedule' or
           (event == 'workflow_dispatch' and (os.environ['GITHUB_ACTOR'] == 'github-actions[bot]' or
            os.getenv('PMU_MINUTEUR_EXTERNE') == 'true')))
    source = 'AUTOMATIQUE' if auto else 'MANUEL_OU_NON_ATTESTE'
    if plan['mode'] != 'BILAN':
        creation = instant(os.getenv('PMU_CREATION_RUN'))
        debut = instant(os.getenv('PMU_DEBUT_JOB'))
        preuves = lire('resultats/synchronisation/preuves_top3.json')
        lecture = instant(preuves.get('lecture_utc'))
        horodatages = {
            'origine_declenchement': ('EXTERNE_DECLARE' if event == 'workflow_dispatch' and os.getenv('PMU_MINUTEUR_EXTERNE') == 'true' else event),
            'creation_run_utc': creation.isoformat() if creation else None,
            'debut_job_utc': debut.isoformat() if debut else None,
            'attente_job_secondes': (debut - creation).total_seconds() if creation and debut and debut >= creation else None,
            'lecture_sheets_utc': lecture.isoformat() if lecture else None,
        }
        enregistrer_cycle(cache, plan, now, run_id=os.environ['GITHUB_RUN_ID'],
                          tentative=tentative, source=source, horodatages=horodatages,
                          etapes={champ: os.environ[f'PMU_BILAN_{champ.upper()}'] for champ in
                                  ('cycle', 'publication', 'certification', 'persistance')})
    if jour_bilan := plan.get('date_bilan'):
        path = cache/fichier(jour_bilan)
        bilan = lire(path)
        audit_id = f"{os.environ['GITHUB_RUN_ID']}.{tentative}"
        bilan.setdefault('audits', {})[audit_id] = {'source': source, 'controle_utc': now.isoformat()}
        bilan['dernier_audit_utc'] = now.isoformat()
        sauver(path, bilan)
        cloturer(cache, jour_bilan, now)
    arreter_recette(cache, now)


if __name__ == '__main__':
    main()
