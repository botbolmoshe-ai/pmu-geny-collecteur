"""V32: tests sans reseau de la contextualisation du TOP3 direct."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from pmu_geny.formes_contextuelles_v32 import (
    _musique_pmu, _historique_contextuel, noter_partant,
)
from pmu_geny.ml_v19 import pmu_rows, save
from pmu_geny.top3_independants_v22 import VERSION_MOTEUR, calculer

NOW = datetime(2026, 11, 15, 9, tzinfo=timezone.utc)
COURSE = {"date": "2026-11-15", "code": "R1C2",
          "depart": "2026-11-15T14:00:00+01:00",
          "nombre_declares": 4, "distance_m": 2700,
          "discipline": "TROT_ATTELE", "hippodrome": "HIPPODROME DE PARIS-VINCENNES"}


def hist(races, statut="COMPLET"):
    return {"statut": statut, "performances": races,
            "extrait_utc": "2026-11-14T22:00:00+00:00",
            "source_url": "https://www.geny.com/cheval/42-etoile"}


def perf(date="2026-10-25", rang="1", distance="2700", hippodrome="Vincennes",
         discipline="Attelé", ferrure="D4"):
    return {"date": date, "classement": rang, "distance_m": distance,
            "hippodrome": hippodrome, "discipline": discipline, "ferrure": ferrure}


class ScoresV32(unittest.TestCase):
    def test_palmares_toute_carriere_separe_de_la_saison_et_de_la_forme(self):
        from pmu_geny.ml_v19 import features

        sortie = perf("2026-09-10", "2")
        historique = hist([
            perf("2022-10-25", "1"), perf("2026-09-09", "1", discipline="Monté"),
            sortie, sortie.copy(), perf("2026-10-29", "4"),
            perf("2026-11-15", "1"), perf("2026-11-17", "1"),
        ])
        result = features({}, historique, COURSE)
        self.assertEqual(tuple(result[k] for k in (
            "carriere_sorties", "carriere_victoires", "carriere_podiums")), (4, 2, 3))
        self.assertEqual(tuple(result[k] for k in (
            "saison_sorties", "saison_taux_victoires", "saison_taux_podiums")), (2, 0, 0.5))
        self.assertEqual(result["forme_30j"], 1.3)
        historique["statut"] = "PARTIEL"
        self.assertNotIn("carriere_victoires", features({}, historique, COURSE))

    def test_musique_pas_de_confusion_monte_attele(self):
        score, count = _musique_pmu({"musique": "1m 3a 2a 4m"}, "a")
        self.assertEqual(count, 2)
        self.assertLess(score, 4)
        self.assertEqual(_musique_pmu({"musique": "1m2m"}, "a"), (None, 0))
        self.assertEqual(_musique_pmu({"musique": "Da Ta Aa"}, "a")[1], 3)

    def test_course_identique_plus_comparable_qu_une_victoire_lointaine(self):
        proche = _historique_contextuel(hist([
            perf(rang="2"), perf("2026-10-20", rang="2")]), COURSE, {"ferrure": "D4"})
        loin = _historique_contextuel(hist([
            perf(rang="1", distance="1600", hippodrome="Caen", ferrure="P4"),
            perf("2026-10-20", rang="1", distance="1600", hippodrome="Caen", ferrure="P4"),
        ]), COURSE, {"ferrure": "D4"})
        self.assertGreater(proche["poids_total"], loin["poids_total"])
        self.assertGreater(proche["score"], loin["score"])
        self.assertEqual(proche["ferrures_comparees"], 2)
        self.assertEqual(proche["courses_distance_proche"], 2)

    def test_allocation_inferieure_reduit_comparabilite(self):
        from pmu_geny.formes_contextuelles_v32 import _facteur_niveau
        cible={**COURSE, "allocation_eur": 120000}
        basse={"texte_source": "12/10/26 | Caen | Attelé | 2 700 | Crse D | 20 000 €"}
        proche={"texte_source": "12/10/26 | Vincennes | Attelé | 2 700 | 120 000 €"}
        self.assertEqual(_facteur_niveau(cible,basse),(0.70,True))
        self.assertEqual(_facteur_niveau(cible,proche),(1.0,True))
        self.assertEqual(_facteur_niveau(cible,{"texte_source":""}),(1.0,False))

    def test_disqualifications_et_pas_de_reconstruction_des_ferrures(self):
        données = hist([perf(rang="Dai", ferrure=""),
                        perf("2026-10-20", rang="2", ferrure="")])
        score = _historique_contextuel(données, COURSE, {"ferrure": "D4"})
        self.assertEqual(score["ferrures_comparees"], 0)
        self.assertEqual(score["performances_valides"], 2)
        self.assertLess(score["score"], 2.5)

    def test_pas_de_fuite_temporelle_ni_de_melange_monte(self):
        données = hist([
            perf("2026-11-16", rang="1"),
            perf("2026-11-15", rang="1"),
            perf("2026-10-15", rang="1", discipline="Monté"),
            perf("2026-10-10", rang="3"),
        ])
        item = _historique_contextuel(données, COURSE, {})
        self.assertEqual(item["performances_valides"], 1)

    def test_historique_absent_musique_pmu_secours(self):
        item = noter_partant({"musique": "1a2a"}, COURSE, {}, {"ferrure": "D4"})
        self.assertEqual(item["source_forme"], "PMU_MUSIQUE_SEULE")
        self.assertEqual(item["historique_exploitable"], 0)
        self.assertIsNotNone(item["score"])

    def test_historique_geny_sans_musique_pmu(self):
        lien = {"cheval_id": "42", "methode": "NOM_EXACT_UNIQUE",
                "historique": hist([perf("2026-11-01", "2"), perf("2026-10-10", "3")])}
        item = noter_partant({}, COURSE, lien, {"ferrure": "D4"})
        self.assertEqual(item["source_forme"], "GENY_CONTEXTUEL_SEUL")
        self.assertEqual(item["historique_exploitable"], 2)

    def test_historique_officiel_pmu_puis_priorite_geny(self):
        lien = {"historique_pmu": {"performances": [
            perf("2026-11-01", "2", discipline="TROT_ATTELE", ferrure=""),
            perf("2026-10-10", "3", discipline="TROT_ATTELE", ferrure=""),
        ]}}
        item = noter_partant({"musique": "3a"}, COURSE, lien, {})
        self.assertEqual(item["source_forme"], "PMU_HISTORIQUE_OFFICIEL")
        self.assertEqual(item["historique_exploitable"], 2)
        self.assertIsNone(item["forme_geny_direct"])
        lien.update(cheval_id="42", methode="NOM_EXACT_UNIQUE", historique=hist([perf()]))
        self.assertEqual(noter_partant({}, COURSE, lien, {})["source_forme"], "GENY_CONTEXTUEL_SEUL")

    def test_homonyme_ambigu_interdit_historique(self):
        lien = {"cheval_id": "", "methode": "NOM_AMBIGU", "historique": hist([perf()])}
        self.assertEqual(noter_partant({}, COURSE, lien, {})["score"], None)

    def test_historique_donnees_incoherentes_rejete(self):
        lien = {"cheval_id": "42", "methode": "NOM_EXACT_UNIQUE",
                "historique": hist([perf()], "DONNEES_INCOHERENTES")}
        self.assertEqual(noter_partant({"musique":"3a"}, COURSE, lien, {})["source_forme"],
                         "PMU_MUSIQUE_SEULE")


class IntegrationV32(unittest.TestCase):
    def test_direct_utilise_les_sorties_pmu_du_bon_cheval_uniquement(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            for date, verification, ident in (
                ("2026-11-01", "2026-11-01T18:00:00+00:00", "ET-PMU"),
                ("2026-11-02", "2026-11-16T18:00:00+00:00", "ET-PMU"),
                ("2026-11-03", "2026-11-03T18:00:00+00:00", "AUTRE-ID"),
            ):
                save(cache / "sorties_pmu" / f"{date}_R1C2.json", {
                    "date": date, "hippodrome": "Vincennes", "discipline": "TROT_ATTELE",
                    "depart": f"{date}T13:00:00+00:00",
                    "source": "https://online.turfinfo.api.pmu.fr/rest/client/7/programme/",
                    "sorties": [{"id_pmu": ident, "nom": "ÉTOILE", "rang": 2,
                                 "distance_m": 2700, "verifie_utc": verification}],
                })
            raw = {"participants": [
                {"numPmu": n, "nomCheval": "ÉTOILE" if n == 1 else f"CHEVAL {n}",
                 "idCheval": "ET-PMU" if n == 1 else f"ID-{n}",
                 "musique": "" if n == 1 else "3a", "nonPartant": False}
                for n in range(1, 5)
            ]}
            self.assertEqual(calculer(cache, COURSE, raw, NOW, inclure_cotes=False)["direct"],
                             "CALCULE_COMPLET")
            doc = json.loads((cache / "pronostics/2026-11-15_R1C2_direct.json").read_text())
            direct = next(h for h in doc["classement_complet"] if h["numero"] == 1)
            self.assertEqual(direct["source_forme"], "PMU_HISTORIQUE_OFFICIEL")
            self.assertEqual(direct["historique_exploitable"], 1)

    def test_direct_et_ml_reutilisent_la_capture_disponible_du_bon_homonyme(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            chevaux = [
                {"numPmu": 1, "nomCheval": "ÉTOILE", "idCheval": "ET-PMU", "age": 5,
                 "musique": "3a", "nonPartant": False},
                *({"numPmu": n, "nomCheval": f"CHEVAL {n}", "musique": "2a",
                   "nonPartant": False} for n in (2, 3, 4)),
            ]
            save(cache/"etat_persistant.json", {"chevaux": {
                "4242": {"nom": "ÉTOILE", "statut": "COMPLET"},
                "4343": {"nom": "ÉTOILE", "statut": "COMPLET"},
            }})
            save(cache/"sources_geny/identites/etoile.json", {
                "preuve": "FICHE_GENY_VERIFIEE", "nom_attendu": "ÉTOILE", "id_pmu": "ET-PMU",
                "resolution_utc": "2026-11-14T21:00:00+00:00", "annee_naissance_pmu": 2021,
                "geny": {"id": "4242", "nom": "ÉTOILE", "url_geny": "https://www.geny.com/cheval/4242-etoile",
                         "homonymes": [{"id": "4343", "nom": "ÉTOILE",
                                        "url_geny": "https://www.geny.com/cheval/4343-etoile"}]},
            })
            capture = {**hist([perf()]), "source_url": "https://www.geny.com/cheval/4242-etoile"}
            latest = {**capture, "extrait_utc": "2026-11-15T10:00:00+00:00"}
            save(cache/"historiques/4242/historique_geny.json", latest)
            raw = {"participants": chevaux}

            def mesurer():
                calculer(cache, COURSE, raw, NOW, inclure_cotes=False)
                doc = json.loads((cache/"pronostics/2026-11-15_R1C2_direct.json").read_text())
                direct = next(h for h in doc["classement_complet"] if h["numero"] == 1)
                status, rows, _ = pmu_rows(cache, COURSE, raw, NOW)
                self.assertEqual(status, "OK")
                return direct, rows[0]

            direct, ml = mesurer()
            self.assertEqual(direct["historique_exploitable"], 0)
            self.assertFalse(ml["historique_ok"])
            save(cache/"historiques_versions/4242/ancienne.json", capture)
            direct, ml = mesurer()
            self.assertEqual(direct["identifiant_historique"], "4242")
            self.assertEqual(direct["historique_exploitable"], 1)
            self.assertEqual(ml["methode_liaison"], "ID_PMU_VERIFIE")
            self.assertTrue(ml["historique_ok"])
            self.assertGreater(ml["features"]["forme_geny_comparable"], 0)

    def test_avis_croises_modifient_le_top3_sans_compter_deux_fois_un_theme(self):
        from pmu_geny import avis_geny, avis_zeturf

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            engagement = "2026-11-15_R1C2"
            capture = NOW.isoformat()
            raw = {"participants": [
                {"numPmu": n, "nomCheval": f"CHEVAL {n}", "musique": "2a",
                 "nonPartant": False} for n in range(1, 5)
            ]}
            save(cache / "avis_experts" / f"{engagement}.json", {
                "version": 23, "date": COURSE["date"], "course": COURSE["code"],
                "sources": {"pmu": {"capture_utc": capture, "chevaux": {
                    "4": {"nom": "CHEVAL 4", "commentaire": "Engagement idéal."},
                }}},
            })
            save(cache / avis_geny.DOSSIER / f"{engagement}_4.json", {
                "capture_utc": capture, "cheval": "CHEVAL 4", "statut_geny_avis": "Favori",
                "avis_geny_synthetise": "Engagement idéal. Il a déjà gagné sur ce parcours.",
            })
            zeturf = {"version": 1, "engagement": engagement, "capture_utc": capture,
                      "url": "https://www.zeturf.fr/fr/course-du-jour/2026-11-15/R1C2-prix",
                      "chevaux": {
                          "1": {"nom": "AUTRE CHEVAL", "commentaire": "Engagement idéal."},
                          "4": {"nom": "CHEVAL 4", "bruit_ecurie": "S’il reste sage."},
                      }}
            dossier = cache / avis_zeturf.DOSSIER / engagement
            save(dossier / "valide.json", zeturf)
            save(dossier / "future.json", {
                **zeturf, "capture_utc": "2026-11-15T10:00:00+00:00",
                "chevaux": {"4": {"nom": "CHEVAL 4", "commentaire": "Course de préparation."}},
            })
            self.assertEqual(calculer(cache, COURSE, raw, NOW, inclure_cotes=False)["direct"],
                             "CALCULE_COMPLET")
            doc = json.loads((cache / "pronostics" / f"{engagement}_direct.json").read_text())
            self.assertEqual([h["numero"] for h in doc["top3"]], [4, 1, 2])
            avis = doc["top3"][0]["avis_direct"]
            self.assertEqual(avis["ajustement"], 0.08)
            self.assertEqual(avis["signaux"]["engagement"]["favorable"], ["PMU", "Geny"])
            self.assertEqual(avis["signaux"]["faute"]["defavorable"], ["ZEturf"])
            self.assertEqual(doc["top3"][1]["avis_direct"]["sources"], [])
            from pmu_geny.ml_v19 import ACTIVE_FEATURES, AVIS_MODELE, pmu_rows

            self.assertTrue(set(AVIS_MODELE) <= set(ACTIVE_FEATURES))
            status, rows, _ = pmu_rows(cache, COURSE, raw, NOW)
            self.assertEqual(status, "OK")
            features = {row["numero"]: row["features"] for row in rows}
            self.assertAlmostEqual(features[4]["avis_pmu_score_texte"], 0.1)
            self.assertEqual(features[4]["avis_geny_favori"], 1)
            self.assertEqual(features[4]["zeturf_ecurie_faute"], 1)
            self.assertNotIn("zeturf_commentaire_engagement", features[4])
            self.assertTrue(set(AVIS_MODELE).isdisjoint(features[1]))

    def test_pmu_geny_palimpseste_scores_sources_et_np(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            def write(path, doc):
                p = cache / path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(doc), encoding="utf-8")
            write("etat_persistant.json", {"chevaux": {"42": {"nom": "Étoile d Or", "statut": "COMPLET"}}})
            write("historiques/42/historique_geny.json",
                  hist([perf("2026-11-01", "1"), perf("2026-10-15", "2"), perf("2026-09-25", "3")]))
            chevaux = [
                {"numPmu": 1, "nomCheval": "Etoile d Or", "musique": "3a4a5a",
                 "nonPartant": False, "deferre": "DEFERRE_ANTERIEURS_POSTERIEURS"},
                {"numPmu": 2, "nomCheval": "Second", "musique": "1a2a3a", "nonPartant": False},
                {"numPmu": 3, "nomCheval": "Trois", "musique": "Da5a", "nonPartant": False},
                {"numPmu": 4, "nomCheval": "Sans forme", "nonPartant": False},
            ]
            status = calculer(cache, COURSE, {"participants": chevaux}, NOW)
            self.assertEqual(status["direct"], "CALCULE_PARTIEL")
            doc = json.loads((cache/"pronostics/2026-11-15_R1C2_direct.json").read_text())
            self.assertEqual(len(doc["top3"]), 3)
            self.assertEqual(doc["partants_eligibles"], 4)
            self.assertEqual(doc["couverture_sources"]["sans_score"], 1)
            self.assertEqual(doc["couverture_sources"]["geny_historique"], 1)
            first = next(h for h in doc["classement_complet"] if h["numero"] == 1)
            self.assertEqual(first["source_forme"], "PMU+GENY_CONTEXTUEL")
            self.assertEqual(first["identifiant_historique"], "42")
            self.assertEqual(first["ferrures_historiques_comparees"], 3)
            self.assertEqual(doc["version_moteur"], VERSION_MOTEUR)
            # Les cotes n'ont pas de donnee: aucune imputation depuis le direct.
            self.assertEqual(status["cotes"], "DONNEES_INSUFFISANTES")
            # Une nouvelle execution apres depart ne reecrit aucun instantane.
            avant = (cache/"pronostics/2026-11-15_R1C2_direct.json").read_text()
            self.assertEqual(calculer(cache, COURSE, {"participants": chevaux},
                                     datetime(2026, 11, 15, 14, tzinfo=timezone.utc))["direct"],
                             "APRES_DEPART")
            self.assertEqual((cache/"pronostics/2026-11-15_R1C2_direct.json").read_text(), avant)

    def test_ferrure_tierce_ignoree_meme_avec_preuve_et_heure(self):
        def run_with(capture, name="Etoile", url="https://www.equidia.fr/course-test", source="equidia"):
            with tempfile.TemporaryDirectory() as tmp:
                cache = Path(tmp)
                def write(rel, doc):
                    path = cache/rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(doc), encoding="utf-8")
                write("etat_persistant.json", {"chevaux": {"42": {"nom": "Etoile", "statut": "COMPLET"}}})
                write("historiques/42/historique_geny.json",
                      hist([perf("2026-11-01", "2"), perf("2026-10-15", "1")]))
                write("partants_actuels/2026-11-15_R1C2.json", {
                    "date": "2026-11-15", "course": "R1C2",
                    "capture_utc": "2026-11-15T07:00:00+00:00",
                    "chevaux": {"1": {"nom": name, "ferrure": "D4", "provenance_champs": {
                        "ferrure": {"source": source, "url": url,
                                    "capture_utc": capture}}}}
                })
                partants=[{"numPmu":i, "nomCheval":("Etoile" if i==1 else "Cheval "+str(i)),
                           "musique":"2a3a", "nonPartant":False}
                          for i in range(1,5)]
                calculer(cache, COURSE, {"participants":partants}, NOW)
                doc=json.loads((cache/"pronostics/2026-11-15_R1C2_direct.json").read_text())
                h=next(x for x in doc["classement_complet"] if x["numero"]==1)
                return h["ferrures_historiques_comparees"], h["source_ferrure_courante"]

        self.assertEqual(run_with("2026-11-15T08:00:00+00:00"), (0,"NON_DOCUMENTEE"))
        self.assertEqual(run_with("2026-11-15T13:20:00+00:00"), (0,"NON_DOCUMENTEE"))
        self.assertEqual(run_with("2026-11-15T08:00:00+00:00",name="Autre"), (0,"NON_DOCUMENTEE"))
        self.assertEqual(run_with("2026-11-15T08:00:00+00:00",url=""), (0,"NON_DOCUMENTEE"))
        self.assertEqual(run_with("2026-11-15T08:00:00+00:00",source="zeturf"), (0,"NON_DOCUMENTEE"))

    def test_non_partant_exclu_et_pas_de_score_invente(self):
        with tempfile.TemporaryDirectory() as tmp:
            participants = [
                {"numPmu": i, "nomCheval": f"Cheval {i}",
                 "musique": "1a2a", "nonPartant": i == 1}
                for i in range(1, 5)]
            res = calculer(tmp, COURSE, {"participants": participants}, NOW)
            self.assertEqual(res["direct"], "CALCULE_COMPLET")
            path = Path(tmp) / "pronostics/2026-11-15_R1C2_direct.json"
            self.assertNotIn(1, [x["numero"] for x in json.loads(path.read_text())["top3"]])


if __name__ == "__main__":
    unittest.main()
