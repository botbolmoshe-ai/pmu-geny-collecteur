"""Rapprochement de disqualifications dont Geny a omis des champs optionnels."""
import unittest

from pmu_geny.reconciliation_historiques import correspondances_dai_enrichies


class TestDisqualificationsEnrichies(unittest.TestCase):
    def setUp(self):
        self.base = ('2654156', '2020-07-26', 'LA FERTÉ-VIDAME', 'ATTELÉ')
        self.capture = self.base + ('', 'DAI', '')
        self.publiee = self.base + ('2775', 'DAI', '')

    def test_distance_absente_capture(self):
        self.assertEqual(correspondances_dai_enrichies({self.capture}, {self.publiee}),
                         {self.capture})

    def test_chrono_absent_capture(self):
        a = self.base + ('2600', 'DAI', '')
        b = self.base + ('2600', 'DAI', "1'22''2")
        self.assertEqual(correspondances_dai_enrichies({a}, {b}), {a})

    def test_plusieurs_disqualifications_distinctes(self):
        a = ('2806942', '2026-09-20', 'CHÂLONS-EN-CHAMPAGNE', 'ATTELÉ')
        b = ('2806942', '2024-08-19', 'CHERBOURG', 'ATTELÉ')
        captures = {a + ('', 'DAI', ''), b + ('', 'DAI', '')}
        publications = {a + ('2625', 'DAI', ''), b + ('2625', 'DAI', '')}
        self.assertEqual(correspondances_dai_enrichies(captures, publications), captures)

    def test_distance_connue_divergente(self):
        a = self.base + ('2750', 'DAI', '')
        self.assertFalse(correspondances_dai_enrichies({a}, {self.publiee}))

    def test_chrono_connu_divergent(self):
        a = self.base + ('', 'DAI', "1'15''0")
        b = self.base + ('2775', 'DAI', "1'16''0")
        self.assertFalse(correspondances_dai_enrichies({a}, {b}))

    def test_pas_de_rapprochement_sur_classement_different(self):
        a = self.base + ('', '3', '')
        b = self.base + ('2775', '3', '')
        self.assertFalse(correspondances_dai_enrichies({a}, {b}))
        self.assertFalse(correspondances_dai_enrichies({self.capture}, {b}))

    def test_contexte_ambigu(self):
        b = self.base + ('2800', 'DAI', '')
        self.assertFalse(correspondances_dai_enrichies({self.capture}, {self.publiee, b}))
        self.assertFalse(correspondances_dai_enrichies({self.capture, b}, {self.publiee}))

    def test_pas_de_rapprochement_identite_date_hippodrome_discipline(self):
        for i in range(4):
            candidate = list(self.publiee)
            candidate[i] = 'AUTRE'
            self.assertFalse(correspondances_dai_enrichies({self.capture}, {tuple(candidate)}))

    def test_pas_de_reconnaissance_si_publication_moins_riche(self):
        self.assertFalse(correspondances_dai_enrichies({self.publiee}, {self.capture}))

    def test_correspondance_exacte_inchangee(self):
        self.assertFalse(correspondances_dai_enrichies({self.publiee}, {self.publiee}))
