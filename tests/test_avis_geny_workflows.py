from datetime import datetime, timezone
import unittest
from unittest.mock import Mock

from pmu_geny.historiques_incrementaux import prochaine_tache
from pmu_geny.moteur_sheets import SynchroniseurSheets


class AvisGenyWorkflowTests(unittest.TestCase):
    def test_avis_eligible_meme_si_carriere_complete(self):
        now = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
        common = dict(engagement='2026-12-04_R1C1', vu_utc=now.isoformat(),
                      depart_a_venir_utc='2026-12-04T17:23:00+00:00',
                      preparation_pmu_ok=True, geny={'id': '12345'})
        history = common | {'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE'}
        state = {'passage_utc': now.isoformat(), 'politique_collecte': 'PROCHAINS_DEPARTS_SEULEMENT',
                 'chevaux': {'avis': common | {'avis_geny_a_collecter': True}, 'histo': history}}
        self.assertEqual(prochaine_tache(state, now, {}, phase='acquisition', inclure_avis=True),
                         ('histo', 'COLLECTE'))
        del state['chevaux']['histo']
        self.assertEqual(prochaine_tache(state, now, {}, phase='acquisition', inclure_avis=True),
                         ('avis', 'AVIS'))
        self.assertEqual(prochaine_tache(state, now, {}, phase='acquisition'), (None, 'TERMINE'))
        self.assertEqual(prochaine_tache(state, now, {('COLLECTE', 'avis'): 1},
                                         phase='acquisition', inclure_avis=True), (None, 'TERMINE'))
        state['prochain_acces_geny_utc'] = '2026-12-03T19:00:00+00:00'
        self.assertEqual(prochaine_tache(state, now, {}, phase='acquisition', inclure_avis=True),
                         (None, 'COOLDOWN'))

    def test_w02_visite_les_fiches_inconnues_avant_de_relire_les_avis_du_meme_jour(self):
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
        common = {'geny': {'id': '12345'}}
        state = {'chevaux': {
            'commentaire_j': common | {'avis_geny_a_collecter': 'COMMENTAIRE_MANQUANT',
                                       'depart_a_venir_utc': '2026-12-04T20:00:00+00:00'},
            'commentaire': common | {'avis_geny_a_collecter': 'COMMENTAIRE_MANQUANT',
                                     'depart_a_venir_utc': '2026-12-05T12:23:00+00:00'},
            'statut_a_revoir': common | {'avis_geny_a_collecter': 'STATUT_A_REVERIFIER',
                                         'depart_a_venir_utc': '2026-12-05T12:30:00+00:00'},
            'premiere_lecture': common | {'avis_geny_a_collecter': 'STATUT_A_LIRE',
                                           'depart_a_venir_utc': '2026-12-05T15:00:00+00:00'},
        }}
        tentatives = {}
        for cle in ('commentaire_j', 'premiere_lecture', 'statut_a_revoir', 'commentaire'):
            with self.subTest(cle=cle):
                self.assertEqual(prochaine_tache(state, now, tentatives, phase='acquisition',
                                                  inclure_avis=True), (cle, 'AVIS'))
                tentatives['AVIS', cle] = 1

    def test_w02_combine_les_avis_et_la_carriere_quand_les_deux_sont_dus(self):
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
        cheval = {
            'engagement': '2026-12-05_R1C1', 'vu_utc': now.isoformat(),
            'depart_a_venir_utc': '2026-12-05T12:23:00+00:00',
            'preparation_pmu_ok': True, 'geny': {'id': '12345'},
            'motif_actualisation': 'VERIFICATION_PERIODIQUE', 'avis_geny_a_collecter': 'STATUT_A_LIRE',
        }
        state = {'passage_utc': now.isoformat(), 'politique_collecte': 'PROCHAINS_DEPARTS_SEULEMENT',
                 'chevaux': {'a': cheval}}
        opts = {'phase': 'acquisition', 'inclure_avis': True}
        self.assertEqual(prochaine_tache(state, now, {}, **opts), ('a', 'COLLECTE'))
        self.assertEqual(prochaine_tache(state, now, {('COLLECTE', 'a'): 1}, **opts), (None, 'TERMINE'))
        cheval['prochain_essai_utc'] = '2026-12-05T16:00:00+00:00'
        self.assertEqual(prochaine_tache(state, now, {}, **opts), ('a', 'AVIS'))

    def test_w02_termine_les_fiches_du_jour_avant_les_pages_de_demain(self):
        now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
        state = {'chevaux': {
            'jour': {'geny': {'id': '12345'}, 'avis_geny_a_collecter': 'STATUT_A_LIRE',
                     'engagement': '2026-12-04_R1C1', 'depart_a_venir_utc': '2026-12-04T20:00:00+00:00'},
            'demain': {'avis_geny_course_a_lire': 'https://www.geny.com/course/1702994/partants-pronostics',
                       'engagement': '2026-12-05_R1C1', 'depart_a_venir_utc': '2026-12-05T12:23:00+00:00'},
        }}
        opts = {'phase': 'acquisition', 'inclure_avis': True}
        self.assertEqual(prochaine_tache(state, now, {}, **opts), ('jour', 'AVIS'))
        self.assertEqual(prochaine_tache(state, now, {('AVIS', 'jour'): 1}, **opts), ('demain', 'AVIS_COURSE'))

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

    def test_passage_cible_mutualise_la_lecture_et_ensuite_fait_le_complement(self):
        now = datetime(2026, 12, 5, 15, tzinfo=timezone.utc)
        engagement = '2026-12-06_R1C1'
        cheval = {'engagement': engagement, 'depart_a_venir_utc': '2026-12-06T14:00:00+00:00',
                  'avis_geny_a_collecter': 'STATUT_A_LIRE',
                  'avis_geny_course_a_lire': 'https://www.geny.com/course/1702994/partants-pronostics',
                  'geny': {'id': '12345'}}
        state = {'chevaux': {'a': cheval, 'b': cheval.copy()}}
        options = dict(phase='acquisition', inclure_avis=True, cible_avis=('2026-12-06', 'Vincennes'))
        self.assertEqual(prochaine_tache(state, now, {}, **options), ('a', 'AVIS_COURSE'))
        self.assertEqual(prochaine_tache(state, now, {('AVIS_COURSE', engagement): 1}, **options), ('a', 'AVIS'))
