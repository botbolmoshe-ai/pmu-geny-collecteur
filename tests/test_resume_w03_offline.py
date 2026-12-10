from unittest import TestCase

from pmu_geny.resume_w03 import masquer_diagnostic, rapport


class ResumeW03Tests(TestCase):
    def setUp(self):
        self.debut = "2026-12-09T22:43:00+00:00"
        self.etat = {
            "collecte_cycle": {
                "debut_utc": "2026-12-09T21:00:00+00:00",
                "carrieres_completes_distinctes": 17,
                "chevaux_confirmes_sheets": 12,
                "performances_ajoutees_et_confirmees_sheets": 145,
            },
            "bilan": {
                "tentatives_collecte": 19,
                "captures_partielles": 2,
                "travaux_distincts_restants": 49,
                "historiques_ferrures_a_completer": 2,
                "noms_distincts_sans_identifiant": 1,
            },
            "dernier_controle_nocturne": {"prochain_acces_geny_utc": "2026-12-09T22:53:00+00:00"},
        }

    def test_pause_ne_republie_pas_les_kpi_du_cycle_precedent(self):
        sortie = rapport(self.etat, "RATTRAPAGE_FOND_DIFFERE COOLDOWN_GENY_GLOBAL\n",
                         self.debut, "success", "true", "success")
        self.assertIn("23:53 (Paris)", sortie)
        self.assertIn("| Nouvelles lignes vérifiées dans Sheets | 0 |", sortie)
        self.assertNotIn("| 145 |", sortie)
        self.assertIn("| Dossiers distincts restant à traiter (dernier état connu) | 49 |", sortie)

    def test_relecture_sheets_et_collecte_sont_distinctes(self):
        self.etat["collecte_cycle"]["debut_utc"] = self.debut
        self.etat["motif_fin_passage"] = "BUDGET_TEMPS_ATTEINT"
        sortie = rapport(self.etat, "", self.debut, "success", "true", "success")
        self.assertIn("| Carrières complètes validées | 17 |", sortie)
        self.assertIn("| Chevaux dont les données ont été vérifiées dans Sheets | 12 |", sortie)
        self.assertIn("| Nouvelles lignes vérifiées dans Sheets | 145 |", sortie)
        self.assertIn("BUDGET_TEMPS_ATTEINT", sortie)

    def test_refus_avis_distinct_des_compteurs_historiques(self):
        self.etat["collecte_cycle"]["debut_utc"] = self.debut
        self.etat["motif_fin_passage"] = "TERMINE_PASSAGE"
        sortie = rapport(self.etat, "RATTRAPAGE_AVIS_REFUS_GENY 403\n",
                         self.debut, "success", "true", "success")
        self.assertIn("Avis Geny : refus `403`", sortie)
        self.assertIn("| Nouvelles lignes vérifiées dans Sheets | 145 |", sortie)
        self.assertNotIn("Collecte suspendue", sortie)

    def test_echec_ne_presente_pas_des_zeros_inventes(self):
        sortie = rapport(self.etat, "", self.debut, "failure", "true", "failure")
        self.assertIn("Échec de la collecte", sortie)
        self.assertIn("Échec de l’actualisation du référentiel", sortie)
        self.assertIn("| Nouvelles lignes vérifiées dans Sheets | — |", sortie)

    def test_hors_creneau(self):
        sortie = rapport({}, "", "", "skipped", "false", "skipped")
        self.assertIn("hors créneau", sortie)
        self.assertIn("| Tentatives de collecte historique | 0 |", sortie)

    def test_masque_les_secrets_dans_l_artefact(self):
        env = {"GH_TOKEN": "ghp_exemple", "GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON":
               '{"private_key":"ligne_privee","client_email":"private@example.com"}'}
        source = ['commande ghp_exemple\n', 'ligne_privee\n', 'private@example.com\n', 'info utile\n']
        self.assertEqual(list(masquer_diagnostic(source, env)), ['commande ***\n', '***\n', '***\n', 'info utile\n'])
