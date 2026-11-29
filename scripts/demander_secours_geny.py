"""Relayer un créneau 03 absent depuis le passage de publication existant."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess

from pmu_geny.echeances_production import (
    budget_collecte_nocturne, creneau_nocturne, instant, lire, pause_geny_active,
)
from pmu_geny.supervision_sheets import PARIS, TICKS_GENY_03

RATTRAPAGE = '.github/workflows/rattrapage-historiques.yml'
PRODUCTION = {RATTRAPAGE, '.github/workflows/pmu-v16.yml',
              '.github/workflows/historiques-incrementaux.yml'}


def creneau_a_reprendre(now):
    if not creneau_nocturne(now):
        return None
    # Laisser au cron un intervalle complet d'alternance pour arriver.
    tick = (now - timedelta(minutes=40)).replace(second=0, microsecond=0)
    while creneau_nocturne(tick):
        local = tick.astimezone(PARIS)
        if local.hour * 60 + local.minute in TICKS_GENY_03:
            return tick
        tick -= timedelta(minutes=1)
    return None


def execution_a_reprendre(runs, creneau, run_id):
    for run in runs:
        if str(run['id']) == run_id:
            continue
        if run['path'] in PRODUCTION and run['status'] != 'completed':
            return False
        if run['path'] == RATTRAPAGE and run['conclusion'] == 'success':
            if (created := instant(run['created_at'])) and created >= creneau:
                return False
    return True


def main():
    now = datetime.now(timezone.utc)
    creneau = creneau_a_reprendre(now)
    cache = Path('cache_pmu')
    if creneau is None or not budget_collecte_nocturne(cache, now) or pause_geny_active(cache, now):
        return
    if lire(cache / 'rattrapage_historiques/etat.json').get('statut') == 'TERMINE':
        return
    repo = os.environ['GITHUB_REPOSITORY']
    response = subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/actions/runs?branch=main&per_page=100'], text=True)
    if not execution_a_reprendre(json.loads(response)['workflow_runs'], creneau, os.environ['GITHUB_RUN_ID']):
        return
    subprocess.run(['gh', 'workflow', 'run', Path(RATTRAPAGE).name, '--repo', repo,
                    '--ref', 'main', '-f', 'secours_planifie=true'], check=True)
    print(f'SECOURS_GENY_DEMANDE creneau_utc={creneau.isoformat()}')


if __name__ == '__main__':
    main()
