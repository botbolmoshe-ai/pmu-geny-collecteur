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
                inc.retirer_ancien_report_six_heures(horse)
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
