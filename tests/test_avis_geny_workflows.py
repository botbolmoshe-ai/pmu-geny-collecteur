from datetime import datetime, timezone
import unittest
from unittest.mock import Mock

from pmu_geny.historiques_incrementaux import prochaine_tache
from pmu_geny.moteur_sheets import SynchroniseurSheets


class AvisGenyWorkflowTests(unittest.TestCase):
    def test_w02_ignore_les_anciens_marqueurs_avis(self):
        now = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
        cheval = dict(vu_utc=now.isoformat(), engagement='2026-12-03_R1C1',
                      geny={'id': '12345'}, avis_geny_a_collecter='STATUT_A_LIRE',
                      avis_geny_course_a_lire='https://www.geny.com/course/1234/partants-pronostics')
        state = dict(chevaux={'12345': cheval}, passage_utc=now.isoformat())
        self.assertEqual(prochaine_tache(state, now, {}), (None, 'TERMINE'))
        cheval['motif_actualisation'] = 'HISTORIQUE_ABSENT_OU_NON_DATE'
        self.assertEqual(prochaine_tache(state, now, {}), ('12345', 'COLLECTE'))


    def test_w02_transmet_uniquement_identite_et_avis_valides(self):
        engine = Mock()
        tab = 'Courses & Prévisions'
        avis = {'course_key': '2026-12-04|VINCENNES|R1C4', 'numero': '14', 'cheval': 'Exemple',
                'statut_geny_avis': 'Outsider', 'avis_geny_synthetise': 'Un avis'}
        engine.source.return_value = {tab: {'valide': avis | {'ml_rang': 1},
                                           'partiel': dict(avis, numero='15', avis_geny_synthetise=''),
                                           'absent': dict(avis, statut_geny_avis='', avis_geny_synthetise='')}}
        SynchroniseurSheets.synchroniser_correspondances(engine, include_kpi=True,
                                                          reprises=True, avis_geny=True)
        args, kwargs = engine.synchroniser_tables.call_args
        partiel = {field: value for field, value in (avis | {'numero': '15'}).items()
                   if field != 'avis_geny_synthetise'}
        self.assertEqual(args[0], {tab: {'valide': avis, 'partiel': partiel}})
        self.assertTrue(kwargs['reconcilier'])
