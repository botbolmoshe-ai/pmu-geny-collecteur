"""Contrôler la préparation du lendemain avec les preuves PMU et Sheets."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from dashboard.trot_analytics.dates import meme_date_sheets

from .echeances_production import course_annulee, fichier_j1, instant, lire, sauver
from .preparation_prochaines import evaluer


def courses_attendues(cache, date):
    programme = lire(cache / 'sources_pmu' / f'programme_{date}.json')
    return {c['code']: c for c in programme.get('programme', []) if not course_annulee(c)}


def relire_partants(cache, date, rows):
    codes = courses_attendues(cache, date)
    attendus = {
        (code, str(numero)): cheval
        for code in codes
        for numero, cheval in lire(cache / 'partants_actuels' / f'{date}_{code}.json').get('chevaux', {}).items()
    }
    relus = {}
    doublons = set()
    for row in rows:
        if not meme_date_sheets('date_course', row.get('date_course'), date):
            continue
        key = (row.get('rncn'), str(row.get('numero') or ''))
        if key in relus:
            doublons.add(key)
        relus[key] = row
    concordants = {key for key, cheval in attendus.items()
                   if key in relus and key not in doublons
                   and relus[key].get('cheval') == cheval.get('nom')
                   and relus[key].get('non_partant') == cheval.get('statut_np')
                   and (relus[key].get('ferrure') or '') == (cheval.get('ferrure') or '')}
    return {
        'date': date,
        'courses_relues': len({code for code, _ in concordants}),
        'codes_relus': sorted({code for code, _ in concordants}),
        'partants_relus': len(concordants),
        'partants_a_relire': sorted(attendus.keys() - concordants),
        'partants_en_trop': sorted(relus.keys() - attendus.keys()),
        'doublons': sorted(doublons),
        'historiques_visibles': sum(float(relus[key].get('historique_nb_courses_datees') or 0) > 0
                                   for key in concordants if attendus[key].get('statut_np') != 'NON_PARTANT'),
    }


def controler(cache, obligation, now, preuve, *, streamlit=None):
    date = obligation['date']
    diagnostic = lire(cache / 'sources_pmu' / f'diagnostic_{date}.json')
    courses = courses_attendues(cache, date)
    controles = evaluer(cache, now, nocturne=True, date_cible=date)
    couverture = controles['couverture_par_jour'].get(date, {})
    attendus = sum(c.get('nombre_declares') or 0 for c in courses.values())
    captures = sum(len(lire(cache / 'partants_actuels' / f'{date}_{code}.json').get('chevaux', {}))
                   for code in courses)
    lecture = preuve.get('preparation_j1', {})
    motifs = Counter()
    capture_utc = instant(diagnostic.get('horodatage_utc'))
    if (diagnostic.get('statut') != 'COURSES_DISPONIBLES' or not courses
            or not capture_utc or not instant(obligation['creneau']) <= capture_utc <= now):
        motifs[diagnostic.get('statut') if diagnostic.get('statut') not in (None, 'COURSES_DISPONIBLES')
               else 'PROGRAMME_PMU_NON_CONFIRME'] += 1
    manquants = diagnostic.get('partants_a_reprendre', [])
    if manquants or captures != attendus or any(not c.get('nombre_declares') for c in courses.values()):
        motifs['PARTANTS_PMU_INCOMPLETS'] = max(1, len(manquants))
    if (lecture.get('date') != date or lecture.get('partants_relus') != attendus
            or any(lecture.get(k) for k in ('partants_a_relire', 'partants_en_trop', 'doublons'))):
        motifs['PUBLICATION_SHEETS_INCOMPLETE'] += 1
    publication_complete = not motifs
    for blocage in controles['blocages']:
        if blocage['course'].startswith(date) and blocage['motif'] in {
            'PROFIL_PMU_INCOMPLET', 'HISTORIQUE_ABSENT_OU_NON_DATE', 'PUBLICATION_HISTORIQUE_EN_ATTENTE',
        }:
            motifs[blocage['motif']] += 1
    if couverture.get('sans_historique_complet'):
        motifs['HISTORIQUE_GENY_NON_COMPLET'] = couverture['sans_historique_complet']
    if (obligation['controle_21h'] or obligation.get('manuel')) and streamlit is not True:
        motifs['STREAMLIT_NON_VERIFIE'] += 1
    return {
        'date': date, 'creneau': obligation['creneau'], 'controle_utc': now.isoformat(),
        'lecture_sheets_utc': preuve.get('lecture_utc') if publication_complete else None,
        'publication_complete': publication_complete, 'pret': not motifs, 'motifs': dict(motifs),
        'courses_attendues': len(courses), 'partants_attendus': attendus, 'partants_pmu': captures,
        'courses_pmu_a_reprendre': manquants, 'historiques': couverture,
        'sheets': lecture, 'streamlit': streamlit,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('cache_pmu'))
    parser.add_argument('--plan', type=Path, default=Path('resultats/plan_production.json'))
    parser.add_argument('--preuve', type=Path, default=Path('resultats/synchronisation/preuves_top3.json'))
    args = parser.parse_args()
    obligation = lire(args.plan)['preparation_j1']
    streamlit = os.getenv('PMU_STREAMLIT_J1')
    report = controler(args.cache, obligation, datetime.now(timezone.utc), lire(args.preuve),
                       streamlit=None if not streamlit or streamlit == 'skipped' else streamlit == 'success')
    path = args.cache / fichier_j1(report['date'])
    ancien = lire(path)
    if ancienne_publication := ancien.get('premiere_publication_utc'):
        report['premiere_publication_utc'] = ancienne_publication
    elif report['lecture_sheets_utc']:
        report['premiere_publication_utc'] = report['lecture_sheets_utc']
    precedent = ancien.get('controle_21h')
    if precedent or obligation['controle_21h']:
        report['controle_21h'] = precedent or dict(report)
    sauver(path, report)
    titre = f"Préparation du {report['date']}"
    synthese = (f"{report['courses_attendues']} courses attendues, {report['partants_pmu']}/{report['partants_attendus']} "
                f"inscrits PMU, {report['sheets'].get('partants_relus', 0)} relus dans Sheets, "
                f"{report['historiques'].get('historiques_complets', 0)}/{report['historiques'].get('partants', 0)} "
                f"historiques Geny complets. Motifs {report['motifs'] or 'aucun'}.")
    print('PREPARATION_J1 ' + json.dumps({k: v for k, v in report.items() if k != 'controle_21h'}, ensure_ascii=False))
    if summary := os.getenv('GITHUB_STEP_SUMMARY'):
        with open(summary, 'a', encoding='utf-8') as out:
            print(f'### {titre}\n\n{synthese}', file=out)
    if obligation['controle_21h'] and not report['pret'] and not precedent:
        print(f'::error title={titre} incomplète à 21 h::{synthese}', flush=True)
        raise SystemExit(2)


if __name__ == '__main__':
    main()
