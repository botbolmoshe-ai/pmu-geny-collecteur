import unittest
from datetime import datetime

from pmu_geny.identite_driver import identite_driver
from pmu_geny.signaux_geny import candidat_classement, signaux


class SignauxGenyTests(unittest.TestCase):
    def setUp(self):
        self.observation = datetime.fromisoformat('2026-11-14T10:00:00+01:00')
        self.course = {'depart': '2026-11-14T14:00:00+01:00', 'discipline': 'Monté',
                       'hippodrome': 'Vincennes', 'distance_m': 2175, 'allocation_eur': 46000,
                       'parametres_pmu': {'parcours': 'Grande piste', 'typeDepart': 'Autostart'}}
        self.history = {'extrait_utc': '2026-11-14T08:00:00+01:00',
                        'source_url': 'https://www.geny.com/cheval/123',
                        'performances': [
                            self.performance('2026-11-01', 1),
                            self.performance('2026-11-02', 2),
                            self.performance('2026-11-14', 1),
                        ]}
        self.link = {'cheval_id': '123', 'methode': 'NOM_EXACT_UNIQUE', 'historique': self.history}

    def performance(self, day, rank):
        return {'date': day, 'classement': str(rank), 'discipline': 'Monté',
                'hippodrome': 'Vincennes', 'distance_m': 2175,
                'texte_source': f"{day[-2:]}/11/26 | Vincennes | Monté | 2 175 | GP | G | Auto | Dur | "
                                f"Crse D | 46 000 € | A. Gendrot | 1'13''0 | 6.5 | {rank} | e"}

    def test_signals_use_only_proven_earlier_rows(self):
        actual = signaux(self.course, {'driver_jockey': 'A Gendrot'}, self.link, self.observation)
        self.assertEqual(actual, {
            'geny_forme_parcours': 4.25, 'geny_forme_autostart': 4.25,
            'geny_forme_tandem': 4.25, 'geny_chrono_parcours': 73.0, 'geny_forme_niveau': 4.25,
        })

    def test_initiales_et_nom_complet_restent_distincts(self):
        rochard = identite_driver('B. Rochard')
        self.assertEqual(rochard, ('initiales', ('b',), ('rochard',)))
        self.assertEqual(rochard, identite_driver('B.ROCHARD'))
        self.assertNotEqual(rochard, identite_driver('Brochard'))
        self.assertNotEqual(rochard, identite_driver('A. Rochard'))
        self.assertNotEqual(rochard, identite_driver('Benjamin Rochard'))
        self.assertNotEqual(identite_driver('Benoît Rochard'), identite_driver('Benjamin Rochard'))
        self.assertEqual(identite_driver('J.-M. Bazire'), identite_driver('J.M.BAZIRE'))
        self.assertEqual(identite_driver('Mlle C. Da Costa'), identite_driver('C. DA COSTA (T)'))
        self.assertIsNone(identite_driver('BROCHARD'))

    def test_tandem_refuse_les_rapprochements_sans_preuve(self):
        for sortie in self.history['performances']:
            sortie['texte_source'] = sortie['texte_source'].replace('A. Gendrot', 'B. Rochard')
        for driver in ('Brochard', 'A. Rochard', 'Benjamin Rochard'):
            with self.subTest(driver=driver):
                actual = signaux(self.course, {'driver_jockey': driver}, self.link, self.observation)
                self.assertNotIn('geny_forme_tandem', actual)
                self.assertIn('geny_forme_parcours', actual)
        actual = signaux(self.course, {'driver_jockey': 'B. ROCHARD'}, self.link, self.observation)
        self.assertEqual(actual['geny_forme_tandem'], 4.25)

    def test_future_capture_and_ambiguous_dates_are_excluded(self):
        self.history['extrait_utc'] = '2026-11-14T11:00:00+01:00'
        self.assertEqual(signaux(self.course, {}, self.link, self.observation), {})
        self.history['extrait_utc'] = '2026-11-14T08:00:00+01:00'
        self.history['performances'].append(self.performance('2026-11-02', 4))
        self.assertEqual(signaux(self.course, {}, self.link, self.observation), {})

    def test_candidate_never_scores_an_unranked_runner(self):
        ranking = [(1, 2.5), (2, 2), (3, 1.9), (4, 1.8)]
        self.assertIsNone(candidat_classement(ranking, {5: {'geny_forme_parcours': 5}}))
        self.assertEqual(candidat_classement(ranking, {
            4: {'geny_forme_parcours': 5},
        })['top3'], [1, 4, 2])
