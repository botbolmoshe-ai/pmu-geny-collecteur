from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from pmu_geny import historiques_incrementaux as inc
from pmu_geny import echeances_production as echeances
from pmu_geny import recensement_historiques as recensement


class RecensementTests(unittest.TestCase):
    def test_relecture_sheets_reprise_sans_nouvelle_collecte(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            jour = '2026-11-27'
            contexte = f'{jour}_R1C7_1'
            inc.ecrire(cache/'sources_pmu'/f'programme_{jour}.json', {'programme': [
                {'code': 'R1C7', 'hippodrome': 'Paris-Vincennes', 'nombre_declares': 1}]})
            inc.ecrire(cache/'partants_actuels'/f'{jour}_R1C7.json', {
                'chevaux': {'1': {'nom': 'Premier', 'statut_np': 'PARTANT'}},
            })
            essais = []

            def collect(horse, _):
                essais.append(horse['nom'])
                return {'complet': True}

            def accepter(_, horse, __, *, origine):
                horse.update(id='12345', collecte='COMPLET', sync='A_FAIRE',
                             historique_complet_au_utc=datetime.now(timezone.utc).isoformat())

            def publier(_):
                return {'Historique chevaux': {'controle': {'statut': 'VALIDE'}, 'lignes_ajoutees': 2}}

            def panne(_):
                raise TimeoutError('Relecture indisponible')

            options = {'max_minutes': None, 'perimetre': (jour, 'Vincennes'), 'collect': collect}
            with patch.object(inc, 'accepter', accepter):
                reporte = inc.run(cache, **options, sync=panne)
                self.assertEqual(reporte['motif_fin_passage'], 'PUBLICATION_DIFFEREE')
                self.assertEqual(reporte['chevaux'][contexte]['statut'], 'PUBLICATION_A_REPRENDRE')
                attente = inc.run(cache, **options, sync=publier)
                self.assertEqual(attente['motif_fin_passage'], 'PUBLICATION_DIFFEREE')
                etat = inc.lire(cache/inc.QUEUE)
                etat['chevaux']['12345']['prochaine_sync_utc'] = '2026-01-01T00:00:00+00:00'
                inc.ecrire(cache/inc.QUEUE, etat)
                final = inc.run(cache, **options, sync=publier)
                ligne = final['chevaux'][contexte]
                self.assertEqual(ligne['statut'], 'PUBLIE')
                self.assertEqual(ligne['performances_ajoutees'], 2)
                self.assertNotIn('motif', ligne)
                self.assertEqual(essais, ['Premier'])

    def test_reprise_ne_demande_le_secours_que_pour_une_tache_due(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            sortie = cache/'actions'
            maintenant = datetime(2026, 11, 28, 18, 36, tzinfo=timezone.utc)
            obligation = echeances.obligation_j1(cache, maintenant)
            inc.ecrire(cache/echeances.fichier_j1(obligation['date']), {
                'creneau': obligation['creneau'], 'controle_utc': maintenant.isoformat(),
                'publication_complete': True,
            })
            args = ['historiques_incrementaux', '--cache', temp, '--date-courses', '2026-11-27',
                    '--hippodrome', 'Vincennes', '--publier']
            env = {'GITHUB_OUTPUT': str(sortie), 'GOOGLE_SHEETS_ID': 'test',
                   'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON': '{}'}
            with patch.object(sys, 'argv', args), patch.dict(os.environ, env), \
                    patch.object(inc, 'datetime', wraps=datetime) as horloge, \
                    patch.object(inc, 'run', return_value={'bilan': {},
                                     'motif_fin_passage': 'ECHEANCE_PMU_PRIORITAIRE'}):
                horloge.now.return_value = maintenant
                for age, secours in ((46, 'true'), (31, 'false'), (4, 'false')):
                    with self.subTest(age=age):
                        inc.ecrire(cache/'orchestration/production_etat.json', {
                            'dernier_global_publie_utc': (maintenant-timedelta(minutes=age)).isoformat()})
                        inc.ecrire(cache/'sources_pmu/programme_2026-11-28.json', {
                            'date_controle_utc': maintenant.isoformat()})
                        self.assertEqual(echeances.besoin_pmu(cache, maintenant),
                                         'ECHEANCE_PMU_PRIORITAIRE' if secours == 'true' else None)
                        sortie.write_text('')
                        inc.main()
                        self.assertIn(f'secours_pmu={secours}\n', sortie.read_text())
                        self.assertIn('reprise_utc=2026-11-28T18:51:00+00:00\n', sortie.read_text())

    def test_cron_selectionne_un_checkpoint_du_et_ignore_un_recensement_termine(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            now = datetime(2026, 11, 28, 22, 0, tzinfo=timezone.utc)
            directory = cache/'collecte_incrementale/recensements'
            base = {'chevaux': {'cheval': {'statut': 'A_PUBLIER'}},
                    'controle_utc': (now - timedelta(minutes=20)).isoformat()}
            inc.ecrire(directory/'echeance-future.json', {
                **base, 'motif_fin_passage': 'COOLDOWN',
                'reprise_utc': (now + timedelta(minutes=10)).isoformat()})
            inc.ecrire(directory/'termine.json', {**base, 'motif_fin_passage': 'RECENSEMENT_TERMINE'})
            self.assertEqual(recensement.prochain_recensement(cache, now), {})
            inc.ecrire(directory/'interrompu.json', {**base, 'date_courses': '2026-11-27',
                       'hippodrome': 'VINCENNES', 'archive_execution': '1234'})
            self.assertEqual(recensement.prochain_recensement(cache, now)['archive_execution'], '1234')

    def test_recense_les_courses_eligibles_sorties_du_programme_actif(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            jour = '2026-11-27'
            course = {'code': 'R1C7', 'hippodrome': 'Paris-Vincennes',
                      'nombre_declares': 1, 'top3_attendu': True}
            inc.ecrire(cache/'sources_pmu'/f'programme_{jour}.json', {
                'programme': [{**course, 'code': 'R1C8'}],
                'courses_jalons': [course,
                                  {**course, 'code': 'R1C8', 'statut_pmu': 'COURSE_ANNULEE'},
                                  {**course, 'code': 'R1C9', 'top3_attendu': False}],
            })
            inc.ecrire(cache/'partants_actuels'/f'{jour}_R1C7.json', {
                'chevaux': {'1': {'nom': 'Premier', 'statut_np': 'PARTANT'}},
            })
            _, suivi = recensement.ouvrir(cache, jour, 'Vincennes')
            self.assertEqual(suivi['courses'], ['R1C7'])
            self.assertEqual(set(suivi['chevaux']), {f'{jour}_R1C7_1'})

    def test_examine_le_perimetre_et_reprend_apres_pause_sans_rejouer(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            jour = '2026-10-01'
            inc.ecrire(cache/'sources_pmu'/f'programme_{jour}.json', {'programme': [
                {'code': 'R1C1', 'hippodrome': 'Paris-Vincennes', 'nombre_declares': 3},
                {'code': 'R2C1', 'hippodrome': 'Autre', 'nombre_declares': 1},
            ]})
            inc.ecrire(cache/'partants_actuels'/f'{jour}_R1C1.json', {'chevaux': {
                '1': {'nom': 'Premier', 'statut_np': 'PARTANT'},
                '2': {'nom': 'Deuxieme', 'statut_np': 'PARTANT'},
                '3': {'nom': 'Retire', 'statut_np': 'NON_PARTANT'},
            }})
            hors_perimetre = f'{jour}_R2C1_1'
            inc.ecrire(cache/inc.QUEUE, {'version': 1, 'chevaux': {
                hors_perimetre: {'nom': 'Autre', 'sync': 'A_FAIRE'},
            }})
            essais = []

            def collecte(horse, _):
                essais.append(horse['nom'])
                if horse['nom'] == 'Premier':
                    return {'statut': 'ACCES_LIMITE_429'}
                return {'complet': True}

            def accepter(_, horse, __, *, origine):
                horse.update(id='12345', collecte='COMPLET', sync='A_FAIRE',
                             historique_complet_au_utc=datetime.now(timezone.utc).isoformat())

            def sync(_):
                return {'Historique chevaux': {'controle': {'statut': 'VALIDE'}, 'lignes_ajoutees': 2}}

            options = {'max_minutes': None, 'perimetre': (jour, 'Vincennes'), 'collect': collecte, 'sync': sync}
            with patch.object(inc, 'accepter', accepter):
                premier = inc.run(cache, **options)
                self.assertEqual(premier['motif_fin_passage'], 'COOLDOWN')
                self.assertEqual(premier['chevaux'][f'{jour}_R1C1_1']['motif'], 'ACCES_LIMITE_429')
                self.assertEqual(premier['bilan']['statuts'],
                                 {'REFUS_GENY': 1, 'A_EXAMINER': 1, 'NON_PARTANT': 1})
                etat = inc.lire(cache/inc.QUEUE)
                etat.pop('prochain_acces_geny_utc')
                inc.ecrire(cache/inc.QUEUE, etat)
                inc.ecrire(cache/'etat_persistant.json', {'dernier_blocage_geny': {
                    'code': '429', 'utc': (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()}})
                deuxieme = inc.run(cache, **options)
                self.assertEqual(deuxieme['motif_fin_passage'], 'RECENSEMENT_TERMINE')
                self.assertEqual(deuxieme['bilan']['statuts'], {'REFUS_GENY': 1, 'PUBLIE': 1, 'NON_PARTANT': 1})
                self.assertEqual(deuxieme['chevaux'][f'{jour}_R1C1_2']['performances_ajoutees'], 2)
                self.assertEqual(inc.run(cache, **options)['bilan'], deuxieme['bilan'])
                self.assertEqual(essais, ['Premier', 'Deuxieme'])
                self.assertEqual(inc.lire(cache/inc.QUEUE)['chevaux'][hors_perimetre]['sync'], 'A_FAIRE')
                chemin, _ = recensement.ouvrir(cache, jour, 'Vincennes')
                self.assertTrue((cache/chemin).is_file())
