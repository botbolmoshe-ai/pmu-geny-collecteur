from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from pmu_geny.rattrapage_historiques import prochaine_tache, retirer_delais_recherche_obsoletes

NOW = datetime(2026, 12, 9, 22, tzinfo=timezone.utc)
FAILURE = NOW - timedelta(days=5)
RETRY = FAILURE + timedelta(days=7)


def horse(**kw):
    h = dict(nom="Une Étoile", id="123456", collecte="A_REPRENDRE",
             motif_actualisation="HISTORIQUE_ABSENT_PARTIEL_OU_NON_DATE",
             geny=dict(id="123456", preuve="LIENS_COURSE_GENY",
                       url_geny="https://www.geny.com/cheval/123456-une-etoile/course/1234"),
             prochain_essai_utc=RETRY.isoformat())
    h.update(kw)
    return h


class RepriseApresIdentiteConfirmee(TestCase):
    def test_efface_le_report_et_sa_copie_sans_le_reimporter_de_w02(self):
        failed = horse(dernier_echec_collecte=dict(statut="RECHERCHE_GENY_NON_AUTORISEE",
                                                    utc=FAILURE.isoformat()))
        copy = horse(nom="UNE ETOILE")
        production = deepcopy([failed])
        delai = retirer_delais_recherche_obsoletes([failed, copy], production, [deepcopy(failed)], NOW)
        for h in (failed, copy):
            self.assertNotIn("prochain_essai_utc", h)
            self.assertIsNone(delai(h))
        self.assertIn("prochain_essai_utc", production[0])
        self.assertEqual(failed["dernier_echec_collecte"]["statut"], "RECHERCHE_GENY_NON_AUTORISEE")

    def test_preserve_un_delai_de_collecte_et_une_identite_non_confirmee(self):
        failed = horse(dernier_echec_collecte=dict(statut="RECHERCHE_GENY_NON_AUTORISEE",
                                                    utc=FAILURE.isoformat()))
        validated_failure = horse(dernier_echec_collecte=dict(statut="HISTORIQUE_NON_VALIDE"))
        unknown = horse(id="", geny={}, dernier_echec_collecte=failed["dernier_echec_collecte"])
        delai = retirer_delais_recherche_obsoletes([failed, validated_failure, unknown], [], [], NOW)
        for h in (failed, validated_failure, unknown):
            self.assertEqual(h["prochain_essai_utc"], RETRY.isoformat())
            self.assertIsNone(delai(h))

    def test_archive_ne_leve_que_le_report_exact_du_bon_id(self):
        stamp = "2026-12-12T06:19:08.934776+00:00"
        def jingle(retry, ident="2728644"):
            return horse(nom="Jingle du Pont", id=ident, prochain_essai_utc=retry,
                         geny=dict(id=ident, preuve="LIENS_COURSE_GENY",
                                   url_geny=f"https://www.geny.com/cheval/{ident}-jingle-du-pont"))
        archived = jingle(stamp)
        unrelated = jingle(stamp, "2728645")
        other = jingle((RETRY + timedelta(days=3)).isoformat())
        retirer_delais_recherche_obsoletes([archived, unrelated], [], [], NOW)
        self.assertIn("prochain_essai_utc", archived)  # two IDs, no guessing
        retirer_delais_recherche_obsoletes([archived, other], [], [], NOW)
        self.assertNotIn("prochain_essai_utc", archived)
        self.assertIn("prochain_essai_utc", other)

    def test_ignore_un_delai_sans_preuve_et_garde_les_priorites(self):
        baseline = horse()
        retirer_delais_recherche_obsoletes([baseline], [], [], NOW)
        self.assertEqual(baseline["prochain_essai_utc"], RETRY.isoformat())
        baseline.pop("prochain_essai_utc")
        state = dict(chevaux={"test": baseline}, prochain_acces_geny_utc=(NOW + timedelta(minutes=10)).isoformat())
        self.assertEqual(prochaine_tache(state, NOW, {}), (None, "COOLDOWN"))
        state.pop("prochain_acces_geny_utc")
        from pmu_geny.liaison_chevaux_v22 import nom_normalise
        state["noms_partants_proteges"] = [nom_normalise(baseline["nom"])]
        self.assertEqual(prochaine_tache(state, NOW, {}), (None, "TERMINE_PASSAGE"))
        state.pop("noms_partants_proteges")
        self.assertEqual(prochaine_tache(state, NOW, {}), ("test", "COLLECTE"))
