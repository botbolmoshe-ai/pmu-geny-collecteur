"""Une arrivée officielle et sa copie provisoire ne sont pas deux sorties."""
from copy import deepcopy
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from pmu_geny import geny_public as gp


class DoublonsGeny(unittest.TestCase):
    def test_trois_doublons_et_controles_negatifs(self):
        for offic, provis, rang in ((1685580, 1685463, 8), (1685581, 1685465, 3),
                                     (1685586, 1685464, 3)):
            cheval = {'id': 42, 'nom': 'Test', 'url_geny': 'fixture'}
            officiel = dict(
                id=3, cheval=cheval, rang=rang, etatParticipation='PARTANT',
                course=dict(id=offic, dateHeureCourse='2026-09-21T12:30:00',
                            nomPrix='Prix témoin', etatCourse='ARRIVEE_OFFICIELLE',
                            specialite='ATTELE', distance=2675),
                reunion=dict(id=1, dateReunion='2026-09-21',
                             nomReunion='Le Mont-Saint-Michel', etatReunion='ARRIVEE_OFFICIELLE'),
                hippodrome={'nom': 'Le Mont-Saint-Michel'}, jockey={'nom': 'Driver'},
                deferre='DD', redKm='1’18’’0')
            etat = 'ARRIVEE_DEFINITIVE_EN_ATTENTE_VALIDATION'
            copie = deepcopy(officiel)
            copie.update(id=7, tempsTotal='00:03:30')
            copie['course'].update(id=provis, etatCourse=etat)
            copie['reunion'].update(id=2, nomReunion='XX', etatReunion=etat)
            autre = deepcopy(officiel)
            autre['course'].update(id=9876, nomPrix='Autre course', dateHeureCourse='2026-09-21T14:00:00')
            now = datetime(2026, 12, 16, tzinfo=timezone.utc)

            def lire(lignes, annonce):
                data = dict(cheval=cheval, nbPerformances=annonce, performances=lignes)
                with patch.object(gp, 'requetes', return_value=[([], data)]):
                    return gp.historique('', cheval, now)

            with self.subTest(course=offic):
                doc = lire([copie, autre, officiel], 3)
                self.assertEqual(gp.classifier(doc), ('COMPLET', []))
                self.assertEqual((doc['nombre_annonce_geny_brut'], doc['nombre_annonce_geny']), (3, 2))
                self.assertEqual(doc['doublons_geny_verifies'], [
                    {'course_geny': provis, 'course_officielle_geny': offic, 'date': '2026-09-21'}])
                self.assertEqual({r['course_geny'] for r in doc['performances']}, {offic, 9876})
                self.assertEqual({(r['classement'], r['chrono'], r['ferrure']) for r in doc['performances']},
                                 {(str(rang), '1’18’’0', 'D4')})
                doc = lire([copie, autre, officiel], 4)
                self.assertEqual(gp.classifier(doc)[0], 'PARTIEL_HISTORIQUE')
                self.assertNotIn('doublons_geny_verifies', doc)
                for champ, conflit in (('redKm', '1’19’’0'), ('deferre', 'FF'),
                                       ('jockey', {'nom': 'Autre driver'})):
                    doute = dict(copie, **{champ: conflit})
                    doc = lire([doute, autre, officiel], 3)
                    self.assertEqual(gp.classifier(doc)[0], 'PARTIEL_HISTORIQUE')
                    self.assertNotIn('doublons_geny_verifies', doc)
