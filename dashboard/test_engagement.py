import unittest

from trot_analytics.engagement import ecart_plafond, plafond_gains


class EngagementTests(unittest.TestCase):
    def test_plafond_dans_le_programme_du_prix_du_sap(self):
        conditions = ("68.000. - Attelé. - 2.100 mètres (G. P.) "
                      "Pour 8, 9 et 10 ans, n’ayant pas gagné 300.000. Sont seuls admis certains chevaux.")
        self.assertEqual(ecart_plafond(conditions, 298595), (300000, 298595, 1405))
        self.assertIsNone(ecart_plafond(conditions, 301000))
        self.assertIsNone(ecart_plafond(conditions, None))

    def test_recul_gain_periodique_et_plusieurs_plafonds(self):
        conditions = ("Recul de 25 m à 125.000. Pour 7 ans, n'ayant pas gagné 245 000 €. "
                      "Sont seuls admis les chevaux engagés.")
        self.assertEqual(plafond_gains(conditions), 245000)
        for ambiguous in (
                "Pour chevaux n'ayant pas gagné 100.000 depuis le 1er août.",
                "Pour mâles n'ayant pas gagné 100.000. Pour femelles n'ayant pas gagné 120.000.",
                "Recul de 25 m à 125.000.", "n’ayant pas gagné 1234.99 €.", None):
            with self.subTest(conditions=ambiguous):
                self.assertIsNone(plafond_gains(ambiguous))
