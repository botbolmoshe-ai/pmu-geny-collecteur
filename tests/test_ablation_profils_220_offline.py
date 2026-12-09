import unittest
from pmu_geny.experience_ml import modeles, tester_profils_ml


class TestAblationProfils220(unittest.TestCase):
    def test_comparaison_appariee_et_hybride(self):
        def rows(course):
            return [{'course': course, 'numero': n, 'y': int(n <= 3),
                     'features': {'discipline_montee': 0, 'pmu_score_direct': 5-n,
                                  'est_crack': int(n == 1), 'est_haut_potentiel': int(n == 2)}}
                    for n in range(1, 5)]
        model = modeles()['regression_logistique']
        train, validation, test = rows('train'), rows('validation'), rows('test')
        result = tester_profils_ml(model, train, validation, test)
        self.assertFalse(result['promotion_production'])
        self.assertNotIn('est_crack', result['champs_reference'])
        self.assertNotIn('est_haut_potentiel', result['champs_reference'])
        self.assertEqual(result['sans']['courses'], 1)
        self.assertEqual(result['hybride_forme_pmu_sans']['courses'], 1)
        variant = result['variantes']['est_crack+est_haut_potentiel']
        self.assertEqual(variant['ecart']['courses'], 1)
        self.assertEqual(variant['hybride_forme_pmu']['ecart']['courses'], 1)
        for row in train:
            row['features'].pop('est_crack')
        result = tester_profils_ml(model, train, validation, test)
        self.assertEqual(result['variantes']['est_crack']['statut'], 'DONNEES_INSUFFISANTES')
        self.assertEqual(result['couverture']['train']['est_crack']['non_evalues'], 4)

    def test_absence_trot_attele(self):
        result = tester_profils_ml(modeles()['regression_logistique'], [], [], [])
        self.assertEqual(result['statut'], 'DONNEES_INSUFFISANTES')
