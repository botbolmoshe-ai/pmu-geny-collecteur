import json
from datetime import datetime
import unittest
from unittest.mock import patch

from scripts import demander_secours_geny as secours


def instant(hour):
    return datetime.fromisoformat(f'2026-11-29T{hour}:00+00:00')


def run(run_id, path, status='completed', conclusion='success', created='20:41'):
    return {'id': run_id, 'path': path, 'status': status, 'conclusion': conclusion,
            'created_at': instant(created).isoformat()}


class SecoursGenyTests(unittest.TestCase):
    def test_le_cron_absent_peut_etre_rejoue_apres_une_alternance(self):
        self.assertIsNone(secours.creneau_a_reprendre(instant('20:10')))
        self.assertIsNone(secours.creneau_a_reprendre(instant('21:19')))
        self.assertEqual(secours.creneau_a_reprendre(instant('21:28')), instant('20:40'))
        self.assertIsNone(secours.creneau_a_reprendre(instant('06:01')))

    def test_ne_double_ni_un_run_03_reussi_ni_une_production_en_cours(self):
        creneau = instant('20:40')
        courante = run(1, '.github/workflows/historiques-incrementaux.yml', 'in_progress')
        for autre in (run(2, secours.RATTRAPAGE),
                      run(2, '.github/workflows/historiques-incrementaux.yml', 'queued', None),
                      run(2, '.github/workflows/pmu-v16.yml', 'in_progress', None)):
            with self.subTest(autre=autre):
                self.assertFalse(secours.execution_a_reprendre([courante, autre], creneau, '1'))
        for autre in (run(2, secours.RATTRAPAGE, created='20:35'),
                      run(2, secours.RATTRAPAGE, conclusion='failure')):
            with self.subTest(autre=autre):
                self.assertTrue(secours.execution_a_reprendre([courante, autre], creneau, '1'))

    def test_rejoue_avec_les_gardes_planifiees_et_le_budget_par_defaut(self):
        courante = run(1, '.github/workflows/historiques-incrementaux.yml', 'in_progress')
        with patch.dict('os.environ', {'GITHUB_REPOSITORY': 'exemple/pmu', 'GITHUB_RUN_ID': '1'}), \
             patch.object(secours, 'datetime') as horloge, \
             patch.object(secours, 'budget_collecte_nocturne', return_value=15), \
             patch.object(secours, 'pause_geny_active', return_value=None), \
             patch.object(secours, 'lire', return_value={'statut': 'PARTIEL_REPRENABLE'}), \
             patch.object(secours.subprocess, 'check_output', return_value=json.dumps({'workflow_runs': [courante]})), \
             patch.object(secours.subprocess, 'run') as dispatch:
            horloge.now.return_value = instant('21:28')
            secours.main()
        dispatch.assert_called_once_with(
            ['gh', 'workflow', 'run', 'rattrapage-historiques.yml', '--repo', 'exemple/pmu',
             '--ref', 'main', '-f', 'secours_planifie=true'], check=True)

    def test_une_echeance_pmu_ou_un_cooldown_interdit_le_relais(self):
        for budget, pause in ((0, None), (15, instant('21:55'))):
            with self.subTest(budget=budget), patch.object(secours, 'datetime') as horloge, \
                 patch.object(secours, 'budget_collecte_nocturne', return_value=budget), \
                 patch.object(secours, 'pause_geny_active', return_value=pause), \
                 patch.object(secours.subprocess, 'check_output') as actions:
                horloge.now.return_value = instant('21:28')
                secours.main()
                actions.assert_not_called()
