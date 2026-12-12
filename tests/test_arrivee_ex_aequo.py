import unittest

from pmu_geny.resultats_v18 import classement_podium, podium_programme


class TestArriveeExAequoFrontiere(unittest.TestCase):
    def test_troisiemes_ex_aequo_conserves_dans_les_deux_sources(self):
        programme = {'arriveeDefinitive': True,
                     'ordreArrivee': [[15], [10], [12, 5], [13]]}
        participants = [{'numero': n, 'rang': r}
                        for n, r in [(12, 3), (15, 1), (10, 2), (5, 3), (13, 5)]]
        self.assertEqual(podium_programme(programme), [15, 10, 5, 12])
        self.assertEqual(classement_podium(participants), [15, 10, 5, 12])

    def test_un_classement_incoherent_ou_provisoire_reste_non_verifie(self):
        self.assertEqual(podium_programme({'arriveeDefinitive': False,
                                          'ordreArrivee': [[15], [10], [5, 12]]}), [])
        self.assertEqual(podium_programme({'arriveeDefinitive': True,
                                          'ordreArrivee': [[15], [10], [5, 5]]}), [])
        self.assertEqual(classement_podium([{'numero': n, 'rang': r}
                                          for n, r in [(15, 1), (10, 3), (5, 3), (12, 3)]]), [])
        self.assertEqual(podium_programme({'arriveeDefinitive': True,
                                          'ordreArrivee': [[15], [10]]}), [])
