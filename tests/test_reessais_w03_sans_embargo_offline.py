from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from pmu_geny import historiques_incrementaux as inc
from pmu_geny import rattrapage_historiques as back


class ReessaisW03(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 23, 12, tzinfo=timezone.utc)
        self.horse = {'id': '2875475', 'nom': 'Nirvana d’Hermès',
                      'geny': {'id': '2875475'}, 'collecte': 'A_REPRENDRE',
                      'motif_actualisation': 'HISTORIQUE_ABSENT_PARTIEL_OU_NON_DATE'}
        self.file = {'chevaux': {'test': self.horse}}

    def test_libere_le_report_legacy_sans_ouvrir_un_refus(self):
        for motif, remove in [('PARTIEL_HISTORIQUE', True), ('AUCUN_DEPART_GENY', True),
                              ('ACCES_REFUSE_403', False), ('ACCES_REFUSE_429', False),
                              ('RECHERCHE_GENY_NON_AUTORISEE', False)]:
            with self.subTest(motif=motif):
                horse = self.horse | {
                    'dernier_echec_collecte': {'statut': motif, 'utc': self.now.isoformat()},
                    'prochain_essai_utc': (self.now + timedelta(hours=6)).isoformat(),
                    'prochaine_sync_utc': (self.now + timedelta(hours=6)).isoformat()}
                inc.retirer_anciens_reports_fixes(horse)
                self.assertEqual('prochain_essai_utc' not in horse, remove)
                self.assertIn('prochaine_sync_utc', horse)

    def test_redonne_une_chance_au_passage_suivant_pas_a_la_troisieme_fois(self):
        report = {'statut': 'PARTIEL_HISTORIQUE'}
        back.noter_echec_nocturne(self.file, self.horse, self.now, report)
        state = self.file
        self.assertEqual(back.prochaine_tache(state, self.now, {('COLLECTE', 'test'): 1},
                                              nocturne=True)[0], None)
        later = self.now + timedelta(minutes=28)
        self.assertEqual(back.prochaine_tache(state, later, {}, nocturne=True), ('test', 'COLLECTE'))
        back.noter_echec_nocturne(state, self.horse, later, report)
        self.assertEqual(back.prochaine_tache(state, later, {}, nocturne=True),
                         (None, 'LIMITE_REESSAIS_NOCTURNES'))
        self.assertEqual(back.prochaine_tache(state, later + timedelta(days=1), {}, nocturne=True),
                         ('test', 'COLLECTE'))

    def test_preserve_pause_globale_et_report_explicite(self):
        expiry = self.now + timedelta(minutes=90)
        self.file['prochain_acces_geny_utc'] = expiry.isoformat()
        self.assertEqual(back.prochaine_tache(self.file, self.now, {}, nocturne=True), (None, 'COOLDOWN'))
        del self.file['prochain_acces_geny_utc']
        self.horse['prochain_essai_utc'] = expiry.isoformat()
        self.assertEqual(back.prochaine_tache(self.file, self.now, {}, nocturne=True),
                         (None, 'ATTENTE_REESSAIS_INDIVIDUELS'))
        self.assertEqual(self.file['prochain_reessai_individuel_utc'], expiry.isoformat())

    def test_nom_bloque_ne_rejoue_pas_tant_qu_aucun_lien_n_est_arrive(self):
        self.horse.update(id=None, geny=None, recherche_geny_par_nom=True,
                          dernier_echec_collecte={'statut': 'RECHERCHE_GENY_NON_AUTORISEE'})
        with patch('pmu_geny.historique_individuel.recherche_autorisee', return_value=False):
            self.assertEqual(back.prochaine_tache(self.file, self.now, {}, nocturne=True),
                             (None, 'IDENTITE_GENY_SANS_LIEN_AUTORISE'))
            self.horse['geny'] = {'id': '2875475'}
            self.assertEqual(back.prochaine_tache(self.file, self.now, {}, nocturne=True),
                             ('test', 'COLLECTE'))

    def test_aucun_depart_verifie_n_est_pas_relu_toute_la_nuit(self):
        back.noter_echec_nocturne(self.file, self.horse, self.now, {'statut': 'AUCUN_DEPART_GENY'})
        self.assertEqual(back.prochaine_tache(self.file, self.now, {}, nocturne=True),
                         (None, 'LIMITE_REESSAIS_NOCTURNES'))

    def test_migration_publication_et_ferrures_ne_retire_que_les_rapports_anciens(self):
        capture = self.now.isoformat()
        horse = {'sync': 'A_FAIRE', 'sync_utc': capture, 'prochaine_sync_utc':
                 (self.now + timedelta(hours=6, seconds=30)).isoformat(),
                 'sync_details': {'Historique chevaux': {'lignes_ajoutees': 0}}}
        inc.retirer_anciens_reports_fixes(horse)
        self.assertNotIn('prochaine_sync_utc', horse)
        ferrures = {'motif_actualisation': 'FERRURES_HISTORIQUES_A_COMPLETER',
                    'historique_complet_au_utc': capture, 'prochain_essai_utc':
                    (self.now + timedelta(hours=2, seconds=5)).isoformat()}
        inc.retirer_anciens_reports_fixes(ferrures)
        self.assertNotIn('prochain_essai_utc', ferrures)

    def test_relecture_ferrures_attend_un_nouveau_releve_pmu_plutot_qu_un_delai(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from pmu_geny.reparer_ferrures import reparer_partants

        with TemporaryDirectory() as dossier:
            cache = Path(dossier)
            path = cache/'partants_actuels/2026-12-14_R1C1.json'
            inc.ecrire(path, {'source': 'PMU_API_PARTICIPANTS', 'capture_utc': self.now.isoformat(),
                              'chevaux': {'1': {'nom': 'Test'}}})
            fetch = Mock(return_value={})
            reparer_partants(cache, fetch=fetch)
            reparer_partants(cache, fetch=fetch)
            fetch.assert_called_once()
            data = inc.lire(path)
            data['capture_utc'] = (self.now + timedelta(minutes=1)).isoformat()
            inc.ecrire(path, data)
            reparer_partants(cache, fetch=fetch)
            self.assertEqual(fetch.call_count, 2)
