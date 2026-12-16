"""Ne pas perdre une sortie parce que le cheval partait en avance."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from pmu_geny import geny_public as gp


class AvanceGeny(unittest.TestCase):
    def test_distance_negative_justifiee_par_les_deux_chronos(self):
        course = {'distance': 2725}
        temoignage = {'recul': -25, 'chrono': '00:01:19,500', 'tempsTotal': '00:03:34,640'}
        self.assertEqual(gp.distance_historique(course, temoignage), '2700')
        for change in (
            {'chrono': None}, {'chrono': 'garbage'}, {'tempsTotal': '00:03:36,640'},
            {'recul': -2725}, {'recul': True}, {'recul': -4},
        ):
            with self.subTest(change=change):
                self.assertEqual(gp.distance_historique(course, {**temoignage, **change}), '')
        self.assertEqual(gp.distance_historique(course, {'recul': 25}), '2750')
        self.assertEqual(gp.distance_historique(course, {}), '2725')

    def test_la_sortie_reste_complete_sans_modifier_classement_ni_ferrure(self):
        cheval = {'id': 42, 'nom': 'Test', 'url_geny': 'fixture'}
        part = dict(id=1, cheval=cheval, rang=2, recul=-25, chrono='00:01:19,500',
                    tempsTotal='00:03:34,640', redKm="1'19''5", deferre='DD',
                    course={'id': 1147283, 'dateHeureCourse': '2020-06-21T11:30:00',
                            'specialite': 'ATTELE', 'distance': 2725, 'nomPrix': 'Prix témoin'},
                    reunion={'dateReunion': '2020-06-21'},
                    hippodrome={'nom': 'Graignes'})
        now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        for total, statut in (('00:03:34,640', 'COMPLET'), ('00:03:36,640', 'PARTIEL_HISTORIQUE')):
            temoin = {**part, 'tempsTotal': total}
            with patch.object(gp, 'requetes', return_value=[([], dict(cheval=cheval, performances=[temoin], nbPerformances=1))]):
                if statut == 'PARTIEL_HISTORIQUE':
                    with self.assertRaisesRegex(ValueError, 'AUCUNE_PERFORMANCE'):
                        gp.historique('', cheval, now)
                    continue
                doc = gp.historique('', cheval, now)
            self.assertEqual(gp.classifier(doc)[0], statut)
            if statut == 'COMPLET':
                row, = doc['performances']
                self.assertEqual((row['distance_m'], row['classement'], row['ferrure'], row['chrono']),
                                 ('2700', '2', 'D4', "1'19''5"))
