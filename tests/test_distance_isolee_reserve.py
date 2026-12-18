import copy
import unittest

from pmu_geny.controle_historique import classifier, preuve_ecart_unitaire


class DistanceIsoleeTests(unittest.TestCase):
    def setUp(self):
        self.doc = {
            'identifiant_cheval': '12345',
            'extrait_utc': '2026-12-18T07:00:00+00:00',
            'nombre_annonce_geny': 2,
            'nombre_extrait': 1,
            'performances': [{'course_geny': '100', 'date': '2026-12-04',
                              'hippodrome': 'Vincennes', 'discipline': 'Attelé',
                              'distance_m': '2700', 'classement': '2'}],
            'performances_isolees': [{'course_geny': '101', 'date': '2026-12-01T12:00:00+01:00',
                                     'motif': 'DISTANCE_NON_VERIFIEE', 'rang': 4}],
        }

    def test_seconde_capture_identique_sans_inventer_distance(self):
        self.assertEqual(classifier(self.doc)[0], 'PARTIEL_HISTORIQUE')
        preuve = preuve_ecart_unitaire(self.doc)
        self.assertIsNotNone(preuve)
        nouveau = copy.deepcopy(self.doc)
        nouveau['tolerance_ecart_unitaire'] = {
            'premiere_capture_utc': preuve['capture_utc'], 'empreinte': preuve['empreinte'],
        }
        self.assertEqual(classifier(nouveau)[0], 'PARTIEL_HISTORIQUE')
        nouveau['extrait_utc'] = '2026-12-18T08:00:00+00:00'
        self.assertEqual(classifier(nouveau)[0], 'COMPLET')
        self.assertEqual(nouveau['performances'], self.doc['performances'])
        nouveau['performances_isolees'][0]['rang'] = 5
        self.assertEqual(classifier(nouveau)[0], 'PARTIEL_HISTORIQUE')

    def test_refuse_course_future_ambigue_sans_rang_ou_ecart_multiple(self):
        for changement in ({'date': '2026-12-20T12:00:00+01:00'}, {'course_geny': '100'},
                           {'course_geny': ''}, {'rang': 0}, {'incident': 'AUTRE'}):
            with self.subTest(changement=changement):
                doc = copy.deepcopy(self.doc)
                doc['performances_isolees'][0].update(changement)
                self.assertIsNone(preuve_ecart_unitaire(doc))
        doc = copy.deepcopy(self.doc)
        doc['nombre_annonce_geny'] = 3
        doc['performances_isolees'].append({**doc['performances_isolees'][0], 'course_geny': '102'})
        self.assertIsNone(preuve_ecart_unitaire(doc, autoriser_deux=True))
