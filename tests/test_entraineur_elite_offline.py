from datetime import datetime
import unittest

from pmu_geny.entraineur_elite import indicateurs, preuve_groupe_i


class TrainerEliteTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.fromisoformat('2026-12-27T18:00:00+00:00')
        self.race = {'date': '2026-12-27', 'code': 'R1C4',
                     'hippodrome': 'Vincennes', 'depart': '2026-12-27T14:00:00+00:00'}
        self.programme = {'date_controle_utc': '2026-12-27T16:00:00+00:00',
                          'programme': [{**self.race, 'discipline': 'TROT_ATTELE',
                          'parametres_pmu': {'conditions': 'PRIX A Groupe I Course Internationale 240.000. - Attelé.'}}]}
        self.capture = {**self.race, 'source': 'PMU_API_PARTICIPANTS',
                        'chevaux': [{'numero': i, 'cheval_id': str(i), 'nom': f'CHEVAL {i}'} for i in range(1, 5)]}
        self.arrivee = {'source': 'PMU_API_PARTICIPANTS', 'hippodrome': 'Vincennes',
                        'verifie_utc': '2026-12-27T16:00:00+00:00', 'podium_definitif_pmu': [1, 2, 3],
                        'arrivee': [{'numero': i, 'rang': i} for i in range(1, 4)],
                        'noms_pmu': {str(i): f'Cheval {i}' for i in range(1, 5)},
                        'statuts_participation': {str(i): 'PARTANT' for i in range(1, 5)},
                        'incidents_pmu': {'4': 'DISQUALIFIE'}}

    def proof(self):
        return preuve_groupe_i(self.programme, self.capture, self.arrivee, self.now)

    def test_podiums_and_non_podiums_excluding_target_horse(self):
        proof = self.proof()
        self.assertEqual(len(proof), 4)
        self.assertIsNone(proof[4]['rang'])
        self.assertEqual(proof[1]['discipline'], 'a')
        features = indicateurs([*proof.values(), {**proof[1], 'course': 'autre'}], '2', 'CHEVAL 2')
        self.assertEqual(features, {
            'entraineur_g1_sorties_observees': 4,
            'entraineur_g1_courses_observees': 2,
            'entraineur_g1_podiums_observes': 3,
            'entraineur_g1_victoires_observees': 2,
            'entraineur_g1_chevaux_distincts_podium': 2,
            'entraineur_g1_chevaux_distincts_victoire': 1})
        self.assertEqual(indicateurs([proof[1]], '1', 'CHEVAL 1'), {})

    def test_not_group_i_in_eligibility_conditions(self):
        self.programme['programme'][0]['parametres_pmu']['conditions'] = (
            'PRIX A Course D 46.000. - Attelé. Pour chevaux sans podium en Groupe I.')
        self.assertEqual(self.proof(), {})

    def test_incomplete_or_conflicting_proof(self):
        self.arrivee['noms_pmu']['1'] = 'Autre cheval'
        self.assertNotIn(1, self.proof())
        self.arrivee['podium_definitif_pmu'] = [2, 1, 3]
        self.assertEqual(self.proof(), {})

    def test_future_programme_and_result_are_not_used(self):
        self.programme['date_controle_utc'] = '2026-12-28T16:00:00+00:00'
        self.assertEqual(self.proof(), {})
        self.programme['date_controle_utc'] = '2026-12-27T16:00:00+00:00'
        self.arrivee['verifie_utc'] = '2026-12-28T16:00:00+00:00'
        self.assertEqual(self.proof(), {})
