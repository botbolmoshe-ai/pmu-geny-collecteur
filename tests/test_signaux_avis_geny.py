import unittest

from pmu_geny.signaux_avis_geny import AVIS_FEATURES, STATUT_FEATURES, priorite_direct, variables
from pmu_geny.ml_v19 import ACTIVE_FEATURES


class SignauxAvisGenyTests(unittest.TestCase):
    def test_absence_d_avis_distincte_d_un_avis_neutre(self):
        self.assertEqual(variables({}), {})
        self.assertEqual(priorite_direct({}), 0)
        note = variables({'statut_geny_avis': 'Outsider', 'avis_geny_synthetise': 'Court régulièrement.'})
        self.assertEqual(note['avis_geny_outsider'], 1)
        self.assertEqual(note['avis_geny_risque_faute'], 0)

    def test_mentions_explicites_et_exclusion_du_modele_actif(self):
        note = variables({'statut_geny_avis': 'Favori', 'avis_geny_synthetise':
                          'Une question de sagesse. A déjà brillé sur ce parcours.'})
        self.assertEqual(note['avis_geny_favori'], 1)
        self.assertEqual(note['avis_geny_risque_faute'], 1)
        self.assertEqual(note['avis_geny_aptitude_parcours'], 1)
        self.assertTrue(set(STATUT_FEATURES + AVIS_FEATURES).isdisjoint(ACTIVE_FEATURES))
