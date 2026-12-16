"""Exécuter les obligations PMU sous le verrou de production."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .auto_v18 import run
from .echeances_production import MARGE, PARIS, PERIODE_CONTROLE, instant, lire, planifier, sauver
from .planification_v20_2 import HORIZON_PREPARATION
from .rapprochement_reunions import suivre_rapprochements


def suite_jalon_due(cache, plan, now):
    """Enchaîner une autre obligation après progrès attesté, sans boucle du même jalon."""
    phase = next(iter(plan.get('jalons_dus', [])), {}).get('phase')
    if plan.get('mode') != 'JALONS' or not phase:
        return False
    controle = lire(cache/'qualite/dernier_controle_production.json')
    quotidien = controle.get('jalons_quotidiens', {}).get('jalons', {}).get(phase, {})
    publication = instant(quotidien.get('publication_utc'))
    started = instant(plan.get('plan_utc'))
    if not publication or not started or not started <= publication <= now:
        return False
    fresh = planifier(cache, now)
    suivant = next(iter(fresh['jalons_dus']), {}).get('phase')
    if suivant:
        return phase == 'H3' and suivant == 'H2'
    prochain = instant(fresh['prochain_jalon_utc'])
    return fresh['executer'] and (not prochain or prochain > now + PERIODE_CONTROLE)


def executer(cache, plan_path, clock=lambda: datetime.now(timezone.utc)):
    plan = lire(plan_path)
    now = clock()
    mode = plan['mode']
    if mode == 'PREPARATION_J1':
        obligation = plan['preparation_j1']
        date = obligation['date']
        diagnostic = lire(cache/'sources_pmu'/f'diagnostic_{date}.json')
        capture = instant(diagnostic.get('horodatage_utc'))
        if not (capture and instant(obligation['creneau']) <= capture <= now
                and diagnostic.get('statut') == 'COURSES_DISPONIBLES'
                and diagnostic.get('partants_a_reprendre') == []):
            run(cache, date, [], 0, now=now, clock=clock,
                preparation_seule=True, actualiser_partants=True)
        suivre_rapprochements(cache, clock())
        return None
    if mode == 'BILAN':
        return None
    if mode == 'RAPPROCHEMENT':
        # L'échéance des résultats prime sur les captures J/J+1.
        return None
    global_du = mode != 'JALONS' and plan.get('global_du', mode == 'GLOBAL')

    def preparer():
        diagnostic = run(cache, plan['date_preparation'], [], 0, now=clock(),
                         clock=clock, preparation_seule=True)
        suivre_rapprochements(cache, clock())
        if diagnostic['statut'] == 'ERREUR_COLLECTE' or diagnostic['partants_a_reprendre']:
            print('::warning::PREPARATION_PMU_A_REPRENDRE', flush=True)

    if mode == 'PREPARATION_JOUR':
        if plan.get('date_preparation'):
            preparer()
        fresh = planifier(cache, clock())
        if not fresh['jalons_dus'] and not fresh['rapprochements_dus']:
            return None
        plan = {**fresh, 'global_du': global_du}
        mode = 'JALONS' if fresh['jalons_dus'] else 'RAPPROCHEMENT'
        plan['mode'] = mode
        sauver(plan_path, plan)
        if mode == 'RAPPROCHEMENT' and not global_du:
            return None

    # Un global peut révéler un jalon en rafraîchissant le programme J.
    if global_du:
        from .sorties_pmu import proposer_reprise_partants, reprendre_archives

        if ajouts := reprendre_archives(cache, clock()):
            print(f'SORTIES_PMU_RECONSTRUITES {ajouts}', flush=True)
        if reprises := proposer_reprise_partants(cache, clock()):
            print(f'SORTIES_PMU_PARTANTS_REPRISE {reprises}', flush=True)
        plan['mode'] = 'GLOBAL'
        sauver(plan_path, plan)

    reprises = set()
    tentatives_path = cache/'jalons/tentatives'/f"{plan['date']}.json"
    tentatives = lire(tentatives_path)

    def actualiser():
        current = clock()
        suivre_rapprochements(cache, current)
        fresh = planifier(cache, current)
        for item in fresh['jalons_dus']:
            tentative = tentatives.get(item['course'], {})
            capture = instant(tentative.get('capture_utc'))
            if (tentative.get('phase') == item['phase'] and tentative.get('echeance') == item['echeance']
                    and capture and timedelta(0) <= current - capture <= MARGE - PERIODE_CONTROLE
                    and _versions_calcul(cache, item['course'], item['depart']) == tentative.get('versions')):
                item['tentative_utc'] = tentative['demarrage_utc']
                reprises.add(item['course'].split('_', 1)[1])
        obligations = {r['reunion']: r for r in plan['rapprochements_dus']}
        obligations.update({r['reunion']: r for r in fresh['rapprochements_dus']})
        effective_mode = ('JALONS' if fresh['selection'] else plan['mode'] if global_du else
                          'RAPPROCHEMENT' if obligations else 'PREPARATION_JOUR')
        sauver(plan_path, {**plan, 'mode': effective_mode, 'selection': fresh['selection'],
                           'jalons_dus': fresh['jalons_dus'], 'erreurs': fresh['erreurs'],
                           'reference_jalons_utc': fresh['reference_jalons_utc'],
                           'prochain_jalon_utc': fresh['prochain_jalon_utc'],
                           'prochain_rapprochement_utc': fresh['prochain_rapprochement_utc'],
                           'prochain_besoin_utc': fresh['prochain_besoin_utc'],
                           'rapprochements_dus': list(obligations.values())})
        return fresh['selection']

    today = now.astimezone(PARIS).date()
    run(cache, today.isoformat(), [] if global_du else plan['selection'], 0,
        max_discoveries=0, now=now, selection_complete=True, clock=clock,
        priorites=plan['selection'], production=True, prioritaire=mode == 'JALONS' and not global_du,
        actualiser_plan=actualiser, reprises_jalons=reprises, anticipation=global_du)
    effectif = lire(plan_path)
    if effectif['mode'] == 'JALONS':
        for item in effectif['jalons_dus']:
            key = item['course']
            if 'tentative_utc' in item:
                continue
            versions = _versions_calcul(cache, key, item['depart'])
            capture = instant(lire(cache/'partants_actuels'/f'{key}.json').get('capture_utc'))
            debut = instant(effectif['plan_utc'])
            if capture and capture >= debut and versions and all(instant(s) >= debut for s in versions):
                tentatives[key] = {'phase': item['phase'], 'echeance': item['echeance'],
                                   'demarrage_utc': effectif['plan_utc'],
                                   'capture_utc': capture.isoformat(), 'versions': versions}
        if tentatives:
            sauver(tentatives_path, tentatives)
    if effectif['mode'] == 'GLOBAL':
        limite = clock() + timedelta(minutes=5)

        def continuer():
            courant = clock()
            if courant >= limite:
                return False
            prochain = planifier(cache, courant)
            obligations = (instant(prochain.get(cle)) for cle in
                           ('prochain_jalon_utc', 'prochain_rapprochement_utc'))
            return (not prochain['jalons_dus'] and not prochain['rapprochements_dus']
                    and all(not heure or heure > courant + PERIODE_CONTROLE for heure in obligations))

        for offset in range(1, HORIZON_PREPARATION + 1):
            if not continuer():
                break
            jour = today + timedelta(days=offset)
            run(cache, jour.isoformat(), [], 0, max_discoveries=0, now=clock(),
                selection_complete=True, clock=clock, production=True, anticipation=True,
                continuer=continuer)
        suivre_rapprochements(cache, clock())


def suite_rapprochement_due(cache, plan, now):
    controle = lire(cache/'qualite/dernier_controle_production.json')
    if controle.get('plan', {}).get('plan_utc') != plan.get('plan_utc'):
        return False
    if not any(r.get('lecture_confirmee') for r in controle.get('rapprochements', [])):
        return False
    fresh = planifier(cache, now)
    return (fresh['executer'] and not fresh['rapprochements_dus']
            and fresh['mode'] in {'GLOBAL', 'JALONS', 'PREPARATION_JOUR', 'PREPARATION_J1'})


def _versions_calcul(cache, key, depart):
    versions = [lire(cache/'pronostics'/f'{key}_{suffix}.json') for suffix in ('direct', 'ml_latest')]
    if all(len(doc.get('top3', [])) == 3 and instant(doc.get('calcul_utc'))
           and instant(doc.get('depart')) == instant(depart) for doc in versions):
        return [doc['calcul_utc'] for doc in versions]
    return []


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    suite = parser.add_mutually_exclusive_group(required=True)
    suite.add_argument('--suite-jalon', action='store_true')
    suite.add_argument('--suite-rapprochement', action='store_true')
    args = parser.parse_args()
    verifier = suite_jalon_due if args.suite_jalon else suite_rapprochement_due
    raise SystemExit(not verifier(Path('cache_pmu'), lire('resultats/plan_production.json'),
                                  datetime.now(timezone.utc)))
