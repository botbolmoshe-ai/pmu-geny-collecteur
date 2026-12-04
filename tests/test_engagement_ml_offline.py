from datetime import datetime
import unittest

from pmu_geny.engagement_ml import calculer


class EngagementMLTest(unittest.TestCase):
    def setUp(self):
        self.course = {
            'depart': '2026-12-04T18:00:00+01:00',
            'nombre_declares': 4,
            'parametres_pmu': {'conditions': "Pour 4 ans, n’ayant pas gagné 54.000."},
        }
        self.releve = datetime.fromisoformat('2026-12-04T17:00:00+01:00')
        self.profils = {n: {'statut_np': 'PARTANT', 'gains_euros': g}
                        for n, g in enumerate((53000, 53000, 40000, 45000), start=1)}
        self.profils[4]['statut_np'] = 'NON_PARTANT'

    def test_plafond_rangs_et_effectif(self):
        calc = calculer(self.course, self.profils, self.releve)
        self.assertNotIn(4, calc)
        self.assertEqual(calc[1], {'marge_plafond_gains_eur': 1000, 'rang_gains_lot': 1,
                                   'effectif_partants_releve': 3})
        self.assertEqual(calc[2]['rang_gains_lot'], 1)
        self.assertEqual(calc[3]['rang_gains_lot'], 3)
        self.assertEqual(calculer(self.course, self.profils, self.releve.replace(hour=18)), {})

    def test_absences_et_statuts_inconnus(self):
        self.profils[2].pop('gains_euros')
        calc = calculer(self.course, self.profils, self.releve)
        self.assertNotIn('rang_gains_lot', calc[1])
        self.assertEqual(calc[1]['effectif_partants_releve'], 3)
        self.profils[4]['statut_np'] = 'NP_NON_VERIFIE'
        calc = calculer(self.course, self.profils, self.releve)
        self.assertEqual(calc[1], {'marge_plafond_gains_eur': 1000})
        self.course['parametres_pmu']['conditions'] += " 5 ans n’ayant pas gagné 100.000."
        self.assertEqual(calculer(self.course, self.profils, self.releve)[1], {})
