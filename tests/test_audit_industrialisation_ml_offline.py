from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pmu_geny.audit_ml import marche, relever_variables_modele
from pmu_geny.experience_classement_ml import ENRICHIES, VARIANTES, decoupage
from pmu_geny.maturite_ml import variables_observees
from pmu_geny.ml_v19 import save


def stamp(day, hour):
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


class AuditMLTests(unittest.TestCase):
    def test_couverture_inference_restreinte_au_schema_archive_et_par_contexte(self):
        groupes = {}
        doc = {'variables_modele': ['forme'], 'features_schema': 'v1', 'empreinte_modele': 'v1-hash',
               'entrees_modele': [{'features': {'forme': 0, 'depart_autostart': 1, 'ferrure': 1}},
                                  {'features': {'depart_autostart': 1}}, {'features': {'forme': 5}}]}
        course = {'discipline': 'TROT_ATTELE', 'distance_m': 2100}
        self.assertTrue(relever_variables_modele(groupes, doc, course))
        groupe, = groupes.values()
        auto = groupe['contextes']['TROT_ATTELE', 2100, 'AUTOSTART']
        self.assertEqual(auto['partants'], 2)
        self.assertEqual(auto['variables'], {'forme': {'zeros': 1, 'renseignees': 1, 'manquantes': 1}})
        inconnu = groupe['contextes']['TROT_ATTELE', 2100, 'INCONNU']
        self.assertEqual(inconnu['variables'], {'forme': {'renseignees': 1}})
        self.assertFalse(relever_variables_modele(groupes, {**doc, 'variables_modele': []}, course))

    def test_market_requires_every_horse_from_same_observation(self):
        with TemporaryDirectory() as folder:
            cache = Path(folder)
            key = '2026-11-29_R1C1'
            path = cache / 'cotes' / f'{key}.json'
            rows = [{'numero': n, 'cote': cote, 'heure_utc': stamp(29, 10).isoformat(),
                      'source': 'PMU_API_PARTICIPANTS'} for n, cote in ((1, 3), (2, 1), (3, 2))]
            save(path, {'chevaux': rows})
            self.assertEqual(marche(cache, key, stamp(29, 10), {1, 2, 3}), [2, 3, 1])
            rows[-1]['heure_utc'] = stamp(29, 11).isoformat()
            save(path, {'chevaux': rows})
            self.assertEqual(marche(cache, key, stamp(29, 10), {1, 2, 3}), [])

    def test_rolling_split_drops_unavailable_labels_for_the_whole_race(self):
        courses = {
            key: {'jour': observation.date().isoformat(), 'observation': observation, 'label': label}
            for key, observation, label in [
                ('train', stamp(20, 10), stamp(20, 12)),
                ('train_tardif', stamp(20, 10), stamp(21, 12)),
                ('validation', stamp(21, 10), stamp(21, 12)),
                ('validation_tardive', stamp(21, 10), stamp(22, 12)),
                ('test', stamp(22, 10), stamp(22, 12)),
            ]
        }
        with patch('pmu_geny.experience_classement_ml.MIN_COURSES_REJEU', 1):
            _, _, train, validation, test = next(decoupage(courses))
        self.assertEqual(train, [courses['train']])
        self.assertEqual(validation, [courses['validation']])
        self.assertEqual(test, [courses['test']])

    def test_rankers_and_ablations_use_only_allowlisted_features(self):
        self.assertFalse(variables_observees({'features': ['pmu_score_direct', 'cote_pmu']}))
        for fields in (*VARIANTES.values(), ENRICHIES):
            self.assertEqual(len(fields), len(set(fields)))
            self.assertFalse(any(token in f for f in fields
                                 for token in ('cote', 'rapport', 'marche', 'arrivee')))
