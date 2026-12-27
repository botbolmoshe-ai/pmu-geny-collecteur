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

    def test_preuves_refus_index_reelles_et_simulees(self):
        from pmu_geny.collecte_geny_v4 import diagnostic_acces
        from pmu_geny.rapprochement_v20_6 import mesure_refus_index

        refus = (Path(__file__).parent / 'fixtures/diagnostic_geny_403.html').read_text(encoding='utf-8')
        cas = [
            (403, '', '', '', 'ACCES_REFUSE_403', 'CODE_HTTP'),
            (429, '', '', '', 'ACCES_LIMITE_429', 'CODE_HTTP'),
            (200, 'Accès refusé - Geny', '403\nAccès refusé', refus, 'ACCES_REFUSE_403', 'MARQUEUR_ERROR_STATUS'),
            (200, '', '', '<title>Accès refusé - Geny</title>', 'ACCES_REFUSE_403', 'TITRE_HTML_ERREUR'),
            (200, '', '403\nAccès refusé', '', 'ACCES_REFUSE_403', 'TEXTE_ERREUR'),
            (200, 'Trop de requêtes - Geny', '', '', 'ACCES_LIMITE_429', 'TITRE_ERREUR'),
            (200, '', '429\nTrop de requêtes', '', 'ACCES_LIMITE_429', 'TEXTE_ERREUR'),
            (200, '', '', "error_status: '429'", 'ACCES_LIMITE_429', 'MARQUEUR_ERROR_STATUS'),
            (200, '', '', '<title>Trop de requêtes</title>', 'ACCES_LIMITE_429', 'TITRE_HTML_ERREUR'),
        ]
        for http, titre, texte, html, verdict, preuve in cas:
            with self.subTest(preuve=preuve, verdict=verdict):
                self.assertEqual(diagnostic_acces(http, titre, texte, html), verdict)
                mesure = mesure_refus_index(http, titre, texte, html, verdict)
                self.assertEqual(mesure['preuve_refus'], preuve)
                self.assertEqual(mesure['http'], http)
                self.assertEqual(mesure['octets'], len(html.encode('utf-8')))

    def test_index_refus_trace_sans_nouvelle_navigation_et_pause_inchangee(self):
        from unittest.mock import Mock, patch
        from pmu_geny.rapprochement_v20_6 import index_programme

        page = Mock()
        page.goto.return_value.status = 200
        page.goto.return_value.header_value.return_value = '120'
        page.title.return_value = 'Programme PMU'
        page.locator.return_value.inner_text.return_value = 'Programme'
        page.content.return_value = "<a href='/course/123-course-test'>Course</a> error_status: '403'"
        etat = self.cache / 'etat.json'
        with patch('playwright.sync_api.sync_playwright') as pw, \
                patch('pmu_geny.cadence_geny.journaliser_refus') as journal:
            browser = pw.return_value.__enter__.return_value.chromium.launch.return_value
            browser.new_context.return_value.new_page.return_value = page
            out = index_programme(self.cache, '2026-11-18', etat)
        self.assertEqual(out['statut'], 'GENY_BLOQUE')
        page.goto.assert_called_once()
        page.content.assert_called_once()
        journal.assert_called_once()
        mesure = journal.call_args.kwargs['mesure']
        self.assertEqual(mesure['http'], 200)
        self.assertEqual(mesure['preuve_refus'], 'MARQUEUR_ERROR_STATUS')
        self.assertEqual(mesure['indices_refus']['liens_course_html'], 1)
        self.assertEqual(mesure['reponses_refusees'], {})
        incident = json.loads(etat.read_text())['dernier_blocage_geny']
        self.assertEqual(incident['code'], '403')
        self.assertEqual(mesure['reprise_au_plus_tot_utc'], incident['reprise_au_plus_tot_utc'])
        self.assertNotIn('Programme PMU', json.dumps(mesure))
        browser.close.assert_called_once()

    def test_index_valide_continue_sans_journal_refus(self):
        from unittest.mock import Mock, patch
        from pmu_geny.rapprochement_v20_6 import index_programme

        page = Mock()
        page.goto.return_value.status = 200
        page.title.return_value = 'Programme'
        page.locator.return_value.inner_text.return_value = 'Course'
        page.content.return_value = '<title>Programme</title>'
        anchors = [{'href': 'https://www.geny.com/course/123-2026-11-18-vincennes-prix-test', 'text': 'Prix Test'}]
        with patch('playwright.sync_api.sync_playwright') as pw, \
                patch('pmu_geny.cadence_geny.journaliser_refus') as journal, \
                patch('pmu_geny.collecte_geny_v4.dismiss_consent'), \
                patch('pmu_geny.rapprochement_v20_6.liens_programme_avec_contexte', return_value=anchors):
            pw.return_value.__enter__.return_value.chromium.launch.return_value.new_context.return_value.new_page.return_value = page
            out = index_programme(self.cache, '2026-11-18', self.cache / 'etat.json')
        self.assertEqual(out['statut'], 'OK')
        self.assertEqual(len(out['courses']), 1)
        page.goto.assert_called_once()
        journal.assert_not_called()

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
