from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pmu_geny import historiques_incrementaux as inc
from pmu_geny.controle_historique import classifier, preuve_ecart_unitaire
from pmu_geny.reconciliation_historiques import ReconciliationHistoriques
from pmu_geny.sync_google_sheets import source_historique
from test_v26_incremental_offline import doc


class ToleranceGeny(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.now = datetime.now(timezone.utc)
        self.id = '123456'
        self.horse = {'id': self.id, 'nom': 'Test'}
        self.document = {**doc(self.now - timedelta(hours=2)),
                         'identifiant_cheval': self.id, 'nom': 'Test', 'nombre_annonce_geny': 2,
                         'statut': 'PARTIEL_HISTORIQUE'}
        self.geny = {'id': self.id, 'nom': 'Test', 'url_geny': self.document['source_url']}

    def report(self, out, document=None):
        inc.ecrire(out / 'historique_geny.json', document or self.document)
        return {'statut': 'PARTIEL_HISTORIQUE', 'complet': False, 'identite_verifiee': True,
                'geny': self.geny, 'dossier': str(out), 'nombre_annonce_geny': 2, 'nombre_extrait': 1}

    def test_deux_collectes_publient_uniquement_la_ligne_lue_avec_reserve(self):
        e = self.now.date().isoformat() + '_R1C1'
        inc.ecrire(self.cache/'partants_actuels'/f'{e}.json', {'chevaux': {'1': {'nom': 'Test'}}})
        inc.ecrire(self.cache/'orchestration/correspondances_geny.json', {e: 'GENY-1698061'})
        publier = Mock(return_value={})
        with patch.object(inc.time, 'sleep'):
            etat = inc.run(self.cache, collect=lambda h, out: self.report(out), sync=publier, max_chevaux=1)
            publier.assert_not_called()
            self.assertIsNone(inc.capture_valide(self.cache, self.id))
            self.assertFalse((self.cache/'historiques_partiels').exists())
            key, cheval = next(iter(etat['chevaux'].items()))
            self.assertEqual(cheval['collecte'], 'A_REPRENDRE')
            self.assertIn('preuve_ecart_unitaire', cheval['dernier_echec_collecte'])
            cheval['prochain_essai_utc'] = (self.now - timedelta(minutes=1)).isoformat()
            inc.ecrire(self.cache/inc.QUEUE, etat)
            suivant = {**self.document, 'extrait_utc': (self.now-timedelta(hours=1)).isoformat()}
            etat = inc.run(self.cache, collect=lambda h, out: self.report(out, suivant), sync=publier, max_chevaux=1)
        toleree = inc.capture_valide(self.cache, self.id)
        self.assertEqual(etat['bilan']['captures_validees'], 1)
        self.assertEqual(toleree['nombre_annonce_geny'], 2)
        self.assertEqual(toleree['nombre_extrait'], 1)
        self.assertEqual(toleree['performances'], self.document['performances'])
        rows = list(source_historique(self.cache, {self.id}).values())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['statut_verification'], 'EXTRACTION_GENY_AVEC_RESERVE')
        r = ReconciliationHistoriques(self.cache, rows, now=self.now)
        self.assertEqual(r.historique(self.id)[:2], ('HISTO_OK_AVEC_RESERVE', 1))
        ligne = {**self.document['performances'][0], 'date': (self.now-timedelta(days=12)).date().isoformat(),
                 'classement': 'Dai', 'texte_source': 'disqualification explicite Geny'}
        extrait = {**self.document, 'performances': [*self.document['performances'], ligne],
                   'nombre_extrait': 2, 'extrait_utc': self.now.isoformat(), 'statut': 'COMPLET'}
        # Une extraction redevenue exhaustive ne passe pas par la tolérance.
        vrai_rapport = self.report(self.cache/'complete', extrait)
        vrai_rapport.update(complet=True, statut='COMPLET')
        cheval = etat['chevaux'][self.id]
        complet = inc.accepter(self.cache, cheval, vrai_rapport)
        self.assertNotIn('tolerance_ecart_unitaire', cheval)
        self.assertNotIn('tolerance_ecart_unitaire', complet)
        self.assertEqual({r['statut_verification'] for r in source_historique(self.cache).values()},
                         {'EXTRACTION_GENY'})


    def test_meme_capture_reutilisee_ou_ecart_change_pas_de_promotion(self):
        preuve = preuve_ecart_unitaire(self.document)
        self.horse['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
        nouveau = (self.now - timedelta(hours=1)).isoformat()
        for change, nouvelle in (({}, True), ({'extrait_utc': nouveau}, False),
                                  ({'extrait_utc': nouveau, 'nombre_annonce_geny': 3}, True),
                                  ({'extrait_utc': nouveau, 'performances_isolees':
                                    [{'motif': 'IDENTIFIANT_COURSE_AMBIGU'}]}, True),
                                  ({'extrait_utc': nouveau, 'performances':
                                    [{**self.document['performances'][0], 'classement': 'Dai'}]}, True)):
            with self.subTest(change=change, nouvelle=nouvelle):
                report = self.report(self.cache/'capture', {**self.document, **change})
                result, _ = inc.traiter_ecart_unitaire(self.cache, self.horse, report,
                                                      collecte_independante=nouvelle)
                self.assertFalse(result['complet'])

    def test_reserve_ne_remplace_pas_une_capture_strictement_complete(self):
        preuve = preuve_ecart_unitaire(self.document)
        self.horse['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
        inc.ecrire(self.cache/'historiques'/self.id/'historique_geny.json', doc(self.now))
        change = {**self.document, 'extrait_utc': (self.now-timedelta(hours=1)).isoformat()}
        result, _ = inc.traiter_ecart_unitaire(self.cache, self.horse, self.report(self.cache/'capture', change),
                                              collecte_independante=True)
        self.assertFalse(result['complet'])

    def test_statut_ne_peut_pas_masquer_les_compteurs_sans_preuve(self):
        self.assertEqual(classifier({**self.document, 'statut': 'COMPLET'})[0], 'PARTIEL_HISTORIQUE')
        self.assertIsNone(preuve_ecart_unitaire({**self.document, 'nombre_extrait': 0}))

    def test_diagnostic_distingue_ligne_isolee_et_lecture_non_independante(self):
        for motif in ('ARRIVEE_NON_VERIFIEE', 'DISTANCE_NON_VERIFIEE', 'LIGNE_AMBIGUE'):
            doc_isole = {**self.document, 'performances_isolees': [{'motif': motif}]}
            report = self.report(self.cache/'capture', doc_isole)
            for independante, diagnostic in ((True, f'LIGNE_ISOLEE:{motif}'),
                                              (False, 'LECTURE_NON_INDEPENDANTE')):
                with self.subTest(motif=motif, independante=independante):
                    resultat, preuve = inc.traiter_ecart_unitaire(
                        self.cache, self.horse, report, collecte_independante=independante)
                    self.assertFalse(resultat['complet'])
                    self.assertIsNone(preuve)
                    self.assertEqual(resultat['diagnostic_tolerance_ecart'], diagnostic)

    def test_arrivee_non_verifiee_passee_publie_seulement_les_lignes_verifiees(self):
        ecart = {'motif': 'ARRIVEE_NON_VERIFIEE', 'course_geny': '9876543',
                 'date': (self.now - timedelta(days=3)).isoformat(), 'etat': 'PARTANT',
                 'participation': 'PARTANT', 'incident': None, 'rang': None}
        premier = {**self.document, 'performances_isolees': [ecart]}
        _, preuve = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'premier', premier), collecte_independante=True)
        self.assertIsNotNone(preuve)
        self.horse['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
        suivant = {**premier, 'extrait_utc': (self.now - timedelta(hours=1)).isoformat()}
        for changement in ({'course_geny': '123'}, {'date': (self.now + timedelta(days=1)).isoformat()},
                            {'date': None}, {'course_geny': None}):
            with self.subTest(changement=changement):
                autre = {**suivant, 'performances_isolees': [{**ecart, **changement}]}
                rapport, _ = inc.traiter_ecart_unitaire(
                    self.cache, self.horse, self.report(self.cache/'autre', autre), collecte_independante=True)
                self.assertFalse(rapport['complet'])
        rapport, _ = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'suivant', suivant), collecte_independante=True)
        self.assertTrue(rapport['complet'])
        capture = inc.accepter(self.cache, self.horse, rapport)
        self.assertEqual(capture['performances'], self.document['performances'])
        self.assertEqual(capture['performances_isolees'], [ecart])
        self.assertEqual({row['statut_verification'] for row in source_historique(self.cache).values()},
                         {'EXTRACTION_GENY_AVEC_RESERVE'})

    def test_deux_ecarts_documentes_reserves_au_stock_w03(self):
        ecarts = [
            {'motif': 'ARRIVEE_NON_VERIFIEE', 'course_geny': str(9876500 + n),
             'date': (self.now - timedelta(days=n)).isoformat()}
            for n in (3, 5)
        ]
        premiere = {**self.document, 'nombre_annonce_geny': 3, 'performances_isolees': ecarts}
        _, preuve = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'premier', premiere),
            collecte_independante=True, stock_w03=True)
        self.assertIsNotNone(preuve)
        self.horse['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
        suivante = {**premiere, 'extrait_utc': (self.now - timedelta(hours=1)).isoformat(),
                    'performances_isolees': list(reversed(ecarts))}
        for statut, variant in (
            (False, suivante),
            (True, {**suivante, 'performances_isolees': ecarts[:1]}),
            (True, {**suivante, 'performances_isolees': [ecarts[0], ecarts[0]]}),
            (True, {**suivante, 'performances_isolees': [{**ecarts[0], 'motif': 'LIGNE_AMBIGUE'}, ecarts[1]]}),
            (True, {**suivante, 'performances_isolees': [{**ecarts[0], 'date': (self.now + timedelta(days=1)).isoformat()}, ecarts[1]]}),
            (True, {**suivante, 'performances_isolees': [{**ecarts[0], 'course_geny': '9876666'}, ecarts[1]]}),
        ):
            with self.subTest(stock=statut, ecarts=variant['performances_isolees']):
                refus, _ = inc.traiter_ecart_unitaire(
                    self.cache, self.horse, self.report(self.cache/'refus', variant),
                    collecte_independante=True, stock_w03=statut)
                self.assertFalse(refus['complet'])
        rapport, _ = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'second', suivante),
            collecte_independante=True, stock_w03=True)
        self.assertTrue(rapport['complet'])
        capture = inc.accepter(self.cache, self.horse, rapport, origine='RATTRAPAGE_GLOBAL')
        self.assertEqual(capture['nombre_annonce_geny'] - capture['nombre_extrait'], 2)
        self.assertEqual(capture['performances'], self.document['performances'])
        rows = list(source_historique(self.cache, {self.id}).values())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['statut_verification'], 'EXTRACTION_GENY_AVEC_RESERVE')
        r = ReconciliationHistoriques(self.cache, rows, now=self.now)
        self.assertEqual(r.historique(self.id)[:2], ('HISTO_OK_AVEC_RESERVE', 1))

    def test_partant_w02_meme_reserve_que_w03(self):
        ecarts = [
            {'motif': 'ARRIVEE_NON_VERIFIEE', 'course_geny': str(9876500 + n),
             'date': (self.now - timedelta(days=n)).isoformat()}
            for n in (3, 5)
        ]
        premiere = {**self.document, 'nombre_annonce_geny': 3, 'performances_isolees': ecarts}
        _, preuve = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'premier', premiere),
            collecte_independante=True, partant_w02=True)
        self.assertIsNotNone(preuve)
        self.horse['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
        suivante = {**premiere, 'extrait_utc': (self.now - timedelta(hours=1)).isoformat()}
        rapport, _ = inc.traiter_ecart_unitaire(
            self.cache, self.horse, self.report(self.cache/'second', suivante),
            collecte_independante=True, partant_w02=True)
        self.assertTrue(rapport['complet'])
        capture = inc.accepter(self.cache, self.horse, rapport)
        self.assertEqual(capture['tolerance_ecart_unitaire']['origine'], 'COLLECTE_INCREMENTALE_PRODUCTION')
        self.assertEqual(capture['performances'], self.document['performances'])
        self.assertEqual({row['statut_verification'] for row in source_historique(self.cache).values()},
                         {'EXTRACTION_GENY_AVEC_RESERVE'})
