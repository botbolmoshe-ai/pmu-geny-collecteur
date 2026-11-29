"""Exécuter les obligations PMU sous le verrou de production."""
from datetime import datetime, timedelta, timezone

from .auto_v18 import run
from .echeances_production import PARIS, lire, planifier, sauver
from .rapprochement_reunions import suivre_rapprochements


def executer(cache, plan_path, clock=lambda: datetime.now(timezone.utc)):
    plan = lire(plan_path)
    now = clock()
    mode = plan['mode']
    global_du = plan.get('global_du', mode == 'GLOBAL')

    def preparer():
        diagnostic = run(cache, plan['date_preparation'], [], 0, now=clock(),
                         clock=clock, preparation_seule=True)
        suivre_rapprochements(cache, clock())
        if diagnostic['statut'] == 'ERREUR_COLLECTE' or diagnostic['partants_a_reprendre']:
            raise RuntimeError('PREPARATION_PMU_A_REPRENDRE')

    if mode == 'PREPARATION_JOUR' or (mode == 'RAPPROCHEMENT' and not global_du):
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

    # Les modalités de calcul et de publication globales restent actives lorsque
    # le programme actualisé révèle des jalons. Ceux-ci passent en tête du calcul.
    if global_du:
        plan['mode'] = 'GLOBAL'
        sauver(plan_path, plan)

    def actualiser():
        current = clock()
        suivre_rapprochements(cache, current)
        fresh = planifier(cache, current)
        obligations = {r['reunion']: r for r in plan['rapprochements_dus']}
        obligations.update({r['reunion']: r for r in fresh['rapprochements_dus']})
        effective_mode = ('RAPPROCHEMENT' if not global_du and not fresh['selection'] and obligations
                          else plan['mode'])
        sauver(plan_path, {**plan, 'mode': effective_mode, 'selection': fresh['selection'],
                           'jalons_dus': fresh['jalons_dus'], 'erreurs': fresh['erreurs'],
                           'prochain_jalon_utc': fresh['prochain_jalon_utc'],
                           'prochain_rapprochement_utc': fresh['prochain_rapprochement_utc'],
                           'prochain_besoin_utc': fresh['prochain_besoin_utc'],
                           'rapprochements_dus': list(obligations.values())})
        return fresh['selection']

    today = now.astimezone(PARIS).date()
    run(cache, today.isoformat(), [] if global_du else plan['selection'], 0,
        max_discoveries=0, now=now, selection_complete=True, clock=clock,
        priorites=plan['selection'], production=True, prioritaire=mode == 'JALONS' and not global_du,
        actualiser_plan=actualiser)
    if global_du:
        tomorrow = today + timedelta(days=1)
        run(cache, tomorrow.isoformat(), [], 0, max_discoveries=0, now=clock(),
            selection_complete=True, clock=clock, production=True)
