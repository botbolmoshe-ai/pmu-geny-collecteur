from datetime import datetime
import unittest

from pmu_geny.engagement_ml import calculer, bonus_direct, marge_relative_archive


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
        self.assertEqual(calc[1], {'marge_plafond_gains_eur': 1000, 'marge_plafond_gains_relative': 1000/54000, 'rang_gains_lot': 1,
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
        self.assertEqual(calc[1], {'marge_plafond_gains_eur': 1000, 'marge_plafond_gains_relative': 1000/54000})
        self.course['parametres_pmu']['conditions'] += " 5 ans n’ayant pas gagné 100.000."
        self.assertEqual(calculer(self.course, self.profils, self.releve)[1], {})

    def test_bonus_borne_et_marges_archivees(self):
        marge = marge_relative_archive({'gains_euros': 48935, 'marge_plafond_gains_eur': 65})
        self.assertAlmostEqual(marge, 65/49000)
        self.assertGreater(bonus_direct(marge), 0.14)
        self.assertLessEqual(bonus_direct(marge), 0.15)
        self.assertEqual(bonus_direct(0.05), 0)
        self.assertEqual(bonus_direct(0.15), 0)
        self.assertEqual(bonus_direct(None), 0)
        self.assertIsNone(marge_relative_archive({'gains_euros': 48935}))
        self.assertIsNone(marge_relative_archive({'gains_euros': 48935, 'marge_plafond_gains_eur': -65}))

    def test_direct_et_ml_consommation_pre_depart(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from pmu_geny.ml_v19 import ACTIVE_FEATURES, load, pmu_rows
        from pmu_geny.top3_independants_v22 import calculer as calculer_direct
        course = {**self.course, 'date': '2026-12-04', 'code': 'R1C1',
                  'hippodrome': 'Vincennes', 'discipline': 'TROT_ATTELE', 'distance_m': 2700}
        raw = {'participants': [
            {'numPmu': n, 'nom': f'Cheval {n}', 'nonPartant': False,
             'gainsCarriere': gains, 'musique': '3a4a5a', 'age': 4}
            for n, gains in enumerate((53935, 43000, 38000, 35000), 1)]}
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            self.assertIn('marge_plafond_gains_relative', ACTIVE_FEATURES)
            self.assertEqual(calculer_direct(cache, course, raw, self.releve,
                                              inclure_cotes=False)['direct'], 'CALCULE_COMPLET')
            doc = load(cache/'pronostics/2026-12-04_R1C1_direct.json')
            h = next(x for x in doc['classement_complet'] if x['numero'] == 1)
            self.assertAlmostEqual(h['engagement_gains']['marge_plafond_gains_relative'], 65/54000)
            self.assertGreater(h['engagement_gains']['bonus_direct'], 0.14)
            status, rows, _ = pmu_rows(cache, course, raw, self.releve)
            self.assertEqual(status, 'OK')
            h = next(x for x in rows if x['numero'] == 1)
            self.assertAlmostEqual(h['features']['marge_plafond_gains_relative'], 65/54000)

    def test_fourchette_gains_alimente_le_ml(self):
        self.course['parametres_pmu']['conditions'] = "Ayant gagné au moins 35.000, mais pas 245.000."
        self.profils[1]['gains_euros'] = 244935
        self.profils[2]['gains_euros'] = 34999
        calc = calculer(self.course, self.profils, self.releve)
        self.assertEqual(calc[1]['marge_plafond_gains_eur'], 65)
        self.assertAlmostEqual(calc[1]['marge_plafond_gains_relative'], 65/245000)
        self.assertNotIn('marge_plafond_gains_relative', calc[2])
