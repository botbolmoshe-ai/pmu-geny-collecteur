"""Compiler aussi le Python intégré aux workflows, avant la production."""
import os
import re
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml


class WorkflowSyntaxTests(unittest.TestCase):
    def test_python_embarque_compile_sans_execution(self):
        total = 0
        for path in (Path(__file__).resolve().parents[1] / '.github/workflows').glob('*.yml'):
            workflow = yaml.safe_load(path.read_text())
            for job in workflow.get('jobs', {}).values():
                for step in job.get('steps', []):
                    script = step.get('run', '')
                    for match in re.finditer(r"python - <<'(\w+)'\n(.*?)^\1$", script, re.M | re.S):
                        with self.subTest(workflow=path.name, step=step.get('name')):
                            compile(match[2], str(path), 'exec')
                        total += 1
        self.assertGreaterEqual(total, 3, 'Les blocs Python de production doivent être contrôlés')

    def test_collecte_locale_sans_navigateur_au_niveau_de_l_etape_actions(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/historiques-incrementaux.yml'
        steps = yaml.safe_load(path.read_text())['jobs']['historiques']['steps']
        script = next(step['run'] for step in steps if 'GENY_AUTORISE' in step.get('env', {}))
        python_mock = 'date() { echo 12; }\npython() { echo "$*"; }\n'
        for geny in ('false', 'true'):
            with self.subTest(geny=geny):
                output = subprocess.check_output(
                    ['bash', '-e', '-c', python_mock + script], text=True,
                    env={**os.environ, 'GENY_AUTORISE': geny, 'MAX_MINUTES': '7'})
                self.assertIn('pmu_geny.historiques_incrementaux', output)
                self.assertNotIn('rattrapage_historiques', output)
                self.assertEqual('--local' in output.split(), geny == 'false')

    def lancer_w03_simule(self, script, budget, max_minutes):
        mock = """python() {
          if [[ "$1" == -c ]]; then echo "$PMU_BUDGET";
          elif [[ "$2" == pmu_geny.resume_w03 ]]; then cat;
          else echo "$*"; fi;
        }
        """
        with TemporaryDirectory() as directory:
            output = subprocess.check_output(
                ['bash', '-e', '-c', mock + script], text=True, cwd=directory,
                env={**os.environ, 'PMU_BUDGET': budget, 'MAX_MINUTES': max_minutes,
                     'WF03_MANUEL': 'false', 'PILOTE_FERRURES': 'false',
                     'ACTUALISER_INVENTAIRE': 'false', 'RECONCILIER_IDENTITES': 'false',
                     'ARCHIVES_DIAGNOSTICS': ''})
            self.assertEqual(output, '')
            return (Path(directory) / 'resultats/rattrapage/diagnostics.log').read_text()

    def test_rattrapage_automatique_reverifie_la_marge_avant_geny(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/rattrapage-historiques.yml'
        config = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertIn('schedule', config['on'])
        steps = config['jobs']['rattrapage']['steps']
        script = next(step['run'] for step in steps if step.get('name', '').startswith('Inventorier'))
        for budget in ('3', '0'):
            with self.subTest(budget=budget):
                output = self.lancer_w03_simule(script, budget, '7')
                if budget == '3':
                    self.assertIn('--max-minutes 3 --publier --dedie --nocturne', output)
                else:
                    self.assertNotIn('rattrapage_historiques', output)
                    self.assertIn('RATTRAPAGE_DIFFERE_HORS_CRENEAU_W03', output)

    def test_planning_geny_separe_le_jour_et_la_nuit(self):
        from pmu_geny.supervision_sheets import TICKS_GENY_02, TICKS_GENY_03

        workflows = Path(__file__).resolve().parents[1] / '.github/workflows'
        diurne, nocturne = [], []
        for numero, fichier, job, budget, timeout in (
                ('02', 'historiques-incrementaux.yml', 'historiques', '30', '45'),
                ('03', 'rattrapage-historiques.yml', 'rattrapage', '30', '45')):
            config = yaml.load((workflows / fichier).read_text(), Loader=yaml.BaseLoader)
            self.assertEqual(config['on']['workflow_dispatch']['inputs']['max_minutes']['default'], budget)
            self.assertIn(timeout, config['jobs'][job]['timeout-minutes'])
            self.assertEqual(config['env'].get('GENY_INTERVALLE_NORMAL_SECONDES'),
                             '20' if numero == '02' else None)
            for schedule in config['on']['schedule']:
                self.assertEqual(schedule['timezone'], 'Europe/Paris')
                minutes, heures, jour, mois, semaine = schedule['cron'].split()
                self.assertEqual((jour, mois, semaine), ('*', '*', '*'))
                if numero == '02':
                    debut, fin = map(int, heures.split('-')) if '-' in heures else (int(heures), int(heures))
                    diurne.extend(h * 60 + m for h in range(debut, fin + 1)
                                  for m in map(int, minutes.split(',')))
                else:
                    self.assertEqual((minutes, heures), ('*/20', '0-5'))
                    nocturne.extend(h * 60 + m for h in range(6)
                                    for m in range(0, 60, 20))
        self.assertEqual(sorted(diurne), list(range(6 * 60 + 5, 24 * 60, 30)))
        self.assertEqual(len(nocturne), 18)
        self.assertEqual(TICKS_GENY_02, set(diurne))
        self.assertEqual(TICKS_GENY_03, set(nocturne))

    def test_w01_reserve_la_fenetre_00h_06h_et_termine_avant_minuit(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/pmu-v16.yml'
        config = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual([tick['cron'] for tick in config['on']['schedule']],
                         ['*/5 6-22 * * *', '0,5,10,15,20 23 * * *', '25,30,35,40,45,50,55 23 * * *'])
        job = config['jobs']['traiter-course']
        self.assertIn('&& 4 || 35', job['timeout-minutes'])
        guard = job['steps'][0]['run']
        for heure, court, active in (('0000', 'true', False), ('0559', 'false', False),
                                     ('0600', 'false', True), ('2324', 'false', True),
                                     ('2325', 'false', False), ('2355', 'true', True),
                                     ('2356', 'true', False)):
            with self.subTest(heure=heure):
                result = subprocess.check_output(
                    ['bash', '-e', '-c', 'date() { echo "$HEURE"; }\n' + guard],
                    text=True, env={**os.environ, 'HEURE': heure, 'PASSAGE_COURT': court, 'GITHUB_OUTPUT': '/dev/stdout'})
                self.assertEqual('active=true' in result, active)

    def test_workflows_publics_et_fuseau_paris(self):
        workflows = Path(__file__).resolve().parents[1] / '.github/workflows'
        configs = [yaml.load(path.read_text(), Loader=yaml.BaseLoader) for path in workflows.glob('*.yml')]
        self.assertEqual({config['name'] for config in configs}, {
            '01 — PMU Production', '02 — Geny Collecte incrémentale', '03 — Geny Rattrapage global',
            '04 — Validation moteur PMU', '05 — Validation TROT Analytics', 'Validation ML trot attelé',
        })
        for config in configs:
            self.assertEqual(config['env']['TZ'], 'Europe/Paris')
            for schedule in config['on'].get('schedule', []):
                self.assertEqual(schedule['timezone'], 'Europe/Paris')

    def test_declenchements_sous_le_verrou_et_sans_doublon(self):
        root = Path(__file__).resolve().parents[1] / '.github/workflows'
        historique = yaml.safe_load((root / 'historiques-incrementaux.yml').read_text())
        pmu = yaml.safe_load((root / 'pmu-v16.yml').read_text())
        fond = yaml.safe_load((root / 'rattrapage-historiques.yml').read_text())
        production = pmu['jobs']['traiter-course']
        self.assertIn('&& 4 || 35', production['timeout-minutes'])
        collecte = next(step for step in production['steps']
                         if step.get('name') == 'Collecter depuis la file incrementale persistante')
        self.assertRegex(collecte['run'], r'--max-minutes 25\b')
        collecter = historique['jobs']['historiques']
        publier = historique['jobs']['publication']
        self.assertIn("github.event_name == 'schedule' && 'pmu-w03-nocturne'", fond['concurrency']['group'])
        self.assertEqual(historique['concurrency']['group'], 'pmu-geny-acquisition')
        self.assertIn('pmu-geny-acquisition', pmu['concurrency']['group'])
        self.assertEqual(pmu['jobs']['traiter-course']['concurrency'], publier['concurrency'])
        self.assertIn("github.event_name == 'schedule' && format('w03-publication-{0}'",
                      fond['jobs']['rattrapage']['concurrency']['group'])
        self.assertEqual(publier['concurrency']['group'], 'pmu-donnees-production')
        self.assertIn('geny-lecture-', collecter['concurrency']['group'])
        self.assertIn('pmu-donnees-production', collecter['concurrency']['group'])
        self.assertIn("GENY_ACQUISITION_INDEPENDANTE != 'false'", collecter['concurrency']['group'])
        self.assertIn("GENY_ACQUISITION_INDEPENDANTE != 'false'", collecter['env']['ACQUISITION_INDEPENDANTE'])
        self.assertEqual(publier['needs'], 'historiques')
        acquisition = next(s for s in collecter['steps'] if '--acquisition-seule' in s.get('run', ''))
        self.assertNotIn('GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON', acquisition['env'])
        self.assertTrue(any('--publication-seule' in step.get('run', '') for step in publier['steps']))
        self.assertEqual(historique['jobs']['historiques']['permissions']['actions'], 'write')
        self.assertEqual(pmu['permissions']['actions'], 'write')
        secours = next(step for step in historique['jobs']['historiques']['steps']
                       if step.get('name', '').startswith('Demander un cycle'))
        self.assertIn("steps.plan.outputs.secours_pmu == 'true'", secours['if'])
        recensement = historique['jobs']['recensement']
        secours_recensement = next(step for step in recensement['steps']
                                  if step.get('name', '').startswith('Demander un cycle'))
        self.assertIn("steps.collecte.outputs.secours_pmu == 'true'", secours_recensement['if'])
        self.assertIn("github.ref == 'refs/heads/main'", secours_recensement['if'])
        self.assertEqual(recensement['permissions']['actions'], 'write')
        self.assertEqual(secours['run'], secours_recensement['run'])
        self.assertEqual(recensement['concurrency'], publier['concurrency'])
        maj_referentiel = next(step for step in recensement['steps']
                              if step.get('env', {}).get('PMU_SUPERVISION_ONLY') == 'referentiel')
        self.assertGreater(recensement['steps'].index(maj_referentiel),
                           recensement['steps'].index(secours_recensement))
        self.assertIn("steps.collecte.outputs.priorite_pmu != 'true'", maj_referentiel['if'])
        self.assertIn('needs.historiques.outputs.recensement_date', recensement['if'])
        self.assertEqual(recensement['needs'], ['historiques', 'publication'])
        self.assertIn('inputs.publication_seule', publier['if'])
        self.assertNotIn('reprendre_recensement', historique['jobs'])
        self.assertIn({'cron': '5,35 6-22 * * *', 'timezone': 'Europe/Paris'},
                      historique.get('on', historique.get(True))['schedule'])
        script_secours = Path(__file__).resolve().parents[1] / secours['run'].removeprefix('bash ')
        for config in (historique, fond, pmu):
            scripts = [s.get('run', '') for job in config['jobs'].values() for s in job['steps']]
            self.assertFalse(any(re.search(r'workflow run (rattrapage-historiques|historiques-incrementaux)\.yml', run)
                                 for run in scripts))
        self.assertFalse(any('demander_secours_pmu' in s.get('run', '')
                             for s in fond['jobs']['rattrapage']['steps']))
        commandes = '''gh() {
          if [[ "$1" == api ]]; then printf '%s' "$RUN_ACTIF"; else echo "$*"; fi
        }
        '''
        for actif in ('', '123'):
            with self.subTest(actif=actif):
                stdout = subprocess.check_output(
                    ['bash', '-e', '-c', commandes + script_secours.read_text()], text=True,
                    env={**os.environ, 'RUN_ACTIF': actif, 'GITHUB_REPOSITORY': 'exemple/pmu'})
                self.assertEqual(stdout.count('workflow run pmu-v16.yml'), int(not actif))

    def test_collecte_planifiee_retardee_ne_change_pas_de_creneau(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/historiques-incrementaux.yml'
        steps = yaml.safe_load(path.read_text())['jobs']['historiques']['steps']
        script = next(step['run'] for step in steps if step.get('id') == 'plan')
        commandes = 'date() { echo "$HEURE_PARIS"; }\npython() { echo "$*"; }\n'
        for heure, execute in (('06', True), ('07', True), ('21', True), ('22', True), ('23', True)):
            with self.subTest(heure=heure):
                stdout = subprocess.check_output(
                    ['bash', '-e', '-c', commandes + script], text=True,
                    env={**os.environ, 'HEURE_PARIS': heure, 'ACQUISITION_INDEPENDANTE': 'false'})
                self.assertEqual('--collecte' in stdout, execute)
                self.assertEqual('WF02_HORS_CRENEAU_06H_00H' in stdout, not execute)

    def test_rattrapage_dedie_valide_budget_et_selectionne_le_mode_selon_paris(self):
        path = Path(__file__).resolve().parents[1] / '.github/workflows/rattrapage-historiques.yml'
        steps = yaml.safe_load(path.read_text())['jobs']['rattrapage']['steps']
        check = steps[0]['run']
        for value, expected in (('1', 0), ('15', 0), ('20', 0), ('30', 0), ('0', 2), ('31', 2), ('2.5', 2)):
            with self.subTest(budget=value):
                result = subprocess.run(['bash', '-e', '-c', check], text=True, capture_output=True,
                                        env={**os.environ, 'MAX_MINUTES': value})
                self.assertEqual(result.returncode, expected)
        script = next(step['run'] for step in steps if step.get('name', '').startswith('Inventorier'))
        for heure, nocturne in (('05', True), ('06', False), ('22', False), ('00', True)):
            with self.subTest(heure=heure):
                output = self.lancer_w03_simule(script, '15' if nocturne else '0', '20')
                if not nocturne:
                    self.assertIn('RATTRAPAGE_DIFFERE_HORS_CRENEAU_W03', output)
                    continue
                command = next(line for line in output.splitlines() if line.startswith('-m '))
                self.assertIn('--dedie', command.split())
                self.assertIn('--max-minutes 15', command)
                self.assertEqual('--nocturne' in command.split(), nocturne)
