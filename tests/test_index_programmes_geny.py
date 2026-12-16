import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pmu_geny.index_programmes_geny import dates_a_traiter, run


class IndexProgrammesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name)
        self.now = datetime(2026, 11, 18, 8, tzinfo=timezone.utc)
        for day in ("2026-11-18", "2026-11-19"):
            self.save("sources_pmu/programme_"+day+".json", {"programme": [
                {"depart": day+"T14:00:00+01:00"}]})

    def save(self, name, value):
        path = self.cache / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def test_index_sans_publication_pmu(self):
        self.assertEqual(dates_a_traiter(self.cache, self.now),
                         ["2026-11-18", "2026-11-19"])

    def test_fresh_cache(self):
        self.save("sources_geny/index_2026-11-18.json", {
            "statut":"OK", "schema_index":2, "consultation_utc":self.now.isoformat()})
        self.assertEqual(dates_a_traiter(self.cache, self.now), ["2026-11-19"])

    def test_shared_pause(self):
        self.save("rattrapage_historiques/etat.json", {
            "prochain_acces_geny_utc":(self.now+timedelta(minutes=5)).isoformat()})
        self.assertEqual(dates_a_traiter(self.cache, self.now), [])

    def test_stop_on_first_refusal(self):
        called = []
        def fetch(cache, date, state):
            called.append(date)
            return {"statut":"GENY_BLOQUE"}
        run(self.cache, clock=lambda: self.now, fetch=fetch)
        run(self.cache, clock=lambda: self.now + timedelta(seconds=10), fetch=fetch)
        self.assertEqual(called,["2026-11-18"])

    def test_echec_du_jour_ne_prive_pas_le_lendemain_de_son_passage(self):
        called = []

        def fetch(cache, date, state):
            called.append(date)
            raise TimeoutError

        run(self.cache, clock=lambda: self.now, fetch=fetch)
        run(self.cache, clock=lambda: self.now + timedelta(minutes=30), fetch=fetch)
        self.assertEqual(called, ["2026-11-18", "2026-11-19"])

    def test_ne_consulte_que_les_dates_avec_identites_non_resolues(self):
        from pmu_geny.historiques_incrementaux import dates_identites_en_attente

        self.save('collecte_incrementale/etat.json', {'chevaux': {
            'connu': {'geny': {'id': '123'}, 'depart_a_venir_utc': '2026-11-18T14:00:00+01:00',
                      'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE'},
            'inconnu': {'depart_a_venir_utc': '2026-11-19T14:00:00+01:00',
                        'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE'},
        }})
        cible = dates_identites_en_attente(self.cache, self.now)
        appelees = []
        run(self.cache, clock=lambda: self.now,
            fetch=lambda cache, date, journal: appelees.append(date) or {'statut': 'OK'},
            cible=cible)
        self.assertEqual(appelees, ['2026-11-19'])

    def test_repertoire_ne_rejoue_pas_toujours_la_premiere_date(self):
        from unittest.mock import patch
        from pmu_geny.geny_public import actualiser

        for jour in ('2026-11-18', '2026-11-19'):
            self.save(f'orchestration/{jour}.json',
                      {'courses': {'R1C1': {'depart': f'{jour}T14:00:00+01:00'}}})
        appels = []

        def fetch(chemin):
            appels.append(chemin)
            return '', {'statut': 'ERREUR_RESEAU'}

        with patch('pmu_geny.geny_public.datetime', wraps=datetime) as horloge:
            horloge.min = datetime.min
            horloge.now.return_value = self.now
            actualiser(self.cache, self.now, fetch=fetch)
            suivant = self.now + timedelta(minutes=30)
            horloge.now.return_value = suivant
            actualiser(self.cache, suivant, fetch=fetch)
        self.assertEqual(appels, ['chevaux/2026-11-18', 'chevaux/2026-11-19'])

    def test_workflow_order(self):
        workflow = Path(__file__).resolve().parents[1]/".github/workflows/pmu-v16.yml"
        s = workflow.read_text(encoding="utf-8")
        self.assertLess(s.index("Cycle automatique quotidien"),s.index("Synchroniser le registre Google Sheets"))
        self.assertNotIn("index_programmes_geny", s)
        geny = workflow.with_name("historiques-incrementaux.yml").read_text(encoding="utf-8")
        self.assertLess(geny.index("python -m pmu_geny.geny_public"),
                        geny.index("Collecter, sauvegarder et synchroniser"))
        self.assertLess(geny.index("python -m pmu_geny.index_programmes_geny"),
                        geny.index("--acquisition-seule --max-minutes"))
        self.assertLess(s.index("Synchroniser le registre Google Sheets"),s.index("Apprentissage ML unique apres les cycles de resultats"))
        auto = s.split("Cycle automatique quotidien",1)[1].split("Experience ML manuelle",1)[0]
        self.assertNotIn("max_discoveries=1",auto)
        self.assertNotIn("max_discoveries=0 if",auto)
