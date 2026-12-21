from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pmu_geny.rejeu_confirmations_geny import rejouer
from pmu_geny.sorties_pmu import CONFIRME, ecrire, projeter


class ConfirmationDistanceTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        self.race = '2026-12-06_R10C3'
        self.key = f'PMU|{self.race}|PMU-15'
        self.url = 'https://online.turfinfo.api.pmu.fr/rest/client/1/programme/06122026/R10/C3/participants'
        self.course = {'course': self.race, 'date': '2026-12-06', 'hippodrome': 'Nantes',
                       'discipline': 'TROT_ATTELE', 'depart': '2026-12-06T15:00:00+00:00',
                       'verifie_utc': '2026-12-06T16:00:00+00:00', 'source': self.url,
                       'nombre_partants_effectifs': 15}
        self.horse = {'cle': self.key, 'nom': 'Test', 'id_pmu': 'PMU-15', 'id_geny': '123',
                      'methode_identite': 'ID_PMU_VERIFIE', 'numero': 15,
                      'rang': 5, 'statut': None, 'distance_m': 3025}
        self.perf = {'date': self.course['date'], 'hippodrome': 'Nantes', 'discipline': 'Attelé',
                     'distance_m': '3000', 'classement': '5', 'ferrure': 'PA'}
        self.profile = {'date': self.course['date'], 'course': 'R10C3',
                        'source': 'PMU_API_PARTICIPANTS', 'chevaux': {'15': {
                            'nom': 'Test', 'id_pmu': 'PMU-15', 'depart_trot': {
                                'recul_m': 25, 'source': 'PMU_API_PARTICIPANTS',
                                'champ_recul': 'handicapDistance', 'url': self.url,
                                'capture_utc': '2026-12-06T14:00:00+00:00'}}}}
        self.profile_path = self.cache / 'partants_actuels' / f'{self.race}.json'
        ecrire(self.profile_path, self.profile)
        ecrire(self.cache / 'sorties_pmu' / f'{self.race}.json', {**self.course, 'sorties': [self.horse]})
        self.doc_path = self.cache / 'historiques/123/historique_geny.json'
        self.doc = {'source_url': 'https://www.geny.com/cheval/123-test', 'nom': 'Test',
                    'extrait_utc': '2026-12-07T10:00:00+00:00', 'performances': [self.perf]}
        ecrire(self.doc_path, self.doc)
        mock = patch('pmu_geny.sync_google_sheets.course_info', return_value={**self.course, 'distance_m': 3000})
        mock.start()
        self.addCleanup(mock.stop)

    def test_alias_mauquenchy_ne_fusionne_pas_les_sites_de_rouen(self):
        from pmu_geny.selection_metier_v20_4 import normaliser_hippodrome
        self.assertEqual(normaliser_hippodrome('Rouen-Mauquenchy'),
                         normaliser_hippodrome('Hippodrome de Mauquenchy'))
        self.assertNotEqual(normaliser_hippodrome('Rouen-Mauquenchy'),
                            normaliser_hippodrome('Rouen'))

    def test_rejeu_confirmable_sans_ecriture_puis_application_idempotente(self):
        self.assertEqual(rejouer(self.cache)['confirmations'], {self.key: 'Test'})
        self.assertFalse((self.cache / 'sorties_pmu_geny').exists())
        self.assertEqual(rejouer(self.cache, appliquer=True)['confirmations'], {self.key: 'Test'})
        historique = {'geny': {**self.perf, 'identifiant_cheval': '123'}}
        row = projeter(self.cache, [{**self.course, **self.horse}], historique)[self.key]
        self.assertEqual((row['statut_verification'], row['distance_m'], row['ferrure']),
                         (CONFIRME, 3025, 'PA'))
        self.assertEqual(historique, {})
        self.assertEqual(rejouer(self.cache, appliquer=True)['confirmations'], {})

    def test_rejeu_refuse_distance_non_prouvee_et_divergence_de_resultat(self):
        self.profile['chevaux']['15']['depart_trot']['recul_m'] = 50
        ecrire(self.profile_path, self.profile)
        self.assertEqual(rejouer(self.cache)['confirmations'], {})
        self.profile['chevaux']['15']['depart_trot']['recul_m'] = 25
        ecrire(self.profile_path, self.profile)
        self.perf['classement'] = '6'
        ecrire(self.doc_path, self.doc)
        self.assertEqual(rejouer(self.cache)['confirmations'], {})
