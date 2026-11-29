from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from dashboard.trot_analytics.quality import CRITERES_PREFIX, CRITERES_SECTION, quality_sections
from dashboard.trot_analytics.quality_dates import history_series
from pmu_geny.criteres_ml import historique_qualifie, programme_qualifie
from pmu_geny.historique_kpi import HEADERS, SOURCE_HEADERS, planifier
from pmu_geny.ml_v19 import ACTIVE_FEATURES, pmu_rows, snapshot_pmu
from pmu_geny.moteur_sheets import SynchroniseurSheets
from pmu_geny.qualite_criteres_ml import bilan
from test_v26_chaine_offline import SheetsSession


class QualificationCriteresTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, 10, tzinfo=timezone.utc)
        self.course = {'date': '2026-11-29', 'code': 'R1C2', 'depart': '2026-11-29T14:00:00+01:00',
                       'nom': 'PRIX TEST', 'discipline': 'TROT_ATTELE', 'hippodrome': 'HIPPODROME DE VINCENNES',
                       'nombre_declares': 3, 'distance_m': 2100,
                       'parametres_pmu': {'categorieParticularite': 'EUROPEENNE_AUTOSTART',
                                          'conditions': 'PRIX TEST Course 2 Course F 30.000. - Attelé. '
                                                        'Pour chevaux n’ayant pas couru Groupe III.',
                                          'parcours': 'GRANDE PISTE', 'corde': 'CORDE_GAUCHE'}}
        self.raw = {'participants': [
            {'numPmu': 1, 'nom': 'UN', 'nonPartant': False, 'musique': '1a2a3a', 'placeCorde': 10, 'deferre': 'D4'},
            {'numPmu': 2, 'nom': 'DEUX', 'nonPartant': False, 'placeCorde': 99, 'deferre': 'XX'},
            {'numPmu': 3, 'nom': 'TROIS', 'nonPartant': False},
        ]}

    def test_programme_uses_header_and_explicit_compound_autostart(self):
        result = programme_qualifie(self.course)
        self.assertEqual(result['mode'], 'Autostart')
        self.assertEqual(result['niveau'], ('classe', 'F'))
        self.assertEqual(result['piste'], 'grande')
        self.course['parametres_pmu']['conditions'] = (
            'PRIX TEST Course 2 30.000. - Attelé. Pour chevaux ayant gagné Course 2 Groupe III.')
        self.assertIsNone(programme_qualifie(self.course)['niveau'])
        self.course['parametres_pmu']['conditions'] = 'PRIX TEST Course 7 Groupe II 120.000. - Attelé.'
        self.assertEqual(programme_qualifie(self.course)['niveau'], ('groupe', 2))
        self.course['nom'] = 'PRIX D’UNE AUTRE COURSE'
        self.assertEqual(programme_qualifie(self.course)['etat_niveau'], 'INVALIDE')

    def test_exact_geny_archive_counts_explicit_disqualifications_and_rejects_future(self):
        document = {'extrait_utc': '2026-11-29T09:00:00Z', 'statut': 'COMPLET',
                    'source_url': 'https://www.geny.com/cheval/123', 'performances': [
                        {'date': '2026-11-01', 'hippodrome': 'Vincennes', 'discipline': 'a', 'classement': 'Dpg'},
                        {'date': '2026-11-02', 'hippodrome': 'Vincennes', 'discipline': 'a', 'classement': '2e'},
                        {'date': '2026-11-03', 'hippodrome': 'Vincennes', 'discipline': 'a', 'classement': 'Arr'},
                        {'date': '2026-11-30', 'hippodrome': 'Vincennes', 'discipline': 'a', 'classement': 'Dai'},
                    ]}
        lien = {'methode': 'NOM_EXACT_UNIQUE', 'cheval_id': '123', 'historique': document}
        signaux, etats = historique_qualifie(self.course, lien, self.now)
        self.assertEqual(signaux['disqualifications_120j_documentees'], 1)
        self.assertAlmostEqual(signaux['aptitude_hippodrome_normalisee'], 1 / 3)
        self.assertEqual(etats['historique'], 'QUALIFIE')
        document['extrait_utc'] = '2026-11-29T11:00:00Z'
        self.assertEqual(historique_qualifie(self.course, lien, self.now), ({}, {}))

    def test_capture_sheets_and_streamlit_keep_the_same_criterion_and_date(self):
        with TemporaryDirectory() as folder, patch('pmu_geny.liaison_chevaux_v22.etablir', return_value={}):
            cache = Path(folder)
            status, rows, meta = pmu_rows(cache, self.course, self.raw, self.now)
            self.assertEqual(rows[0]['features']['groupe_pmu_3'], 0)
            self.assertEqual(rows[0]['features']['classe_pmu_f'], 1)
            self.assertEqual(rows[0]['features']['ligne_auto_pmu_attestee'], 2)
            self.assertNotIn('ligne_auto_pmu_attestee', ACTIVE_FEATURES)
            self.assertEqual(rows[1]['qualite_criteres']['ferrure_courante'], 'INVALIDE')
            self.assertEqual(rows[2]['qualite_criteres']['ferrure_courante'], 'NON_COLLECTE')
            snapshot_pmu(cache, self.course, self.raw, self.now, prepared=(status, rows, meta))
            path = cache / 'ml/instantanes/2026-11-29_R1C2.json'
            before = path.read_bytes()
            self.assertEqual(snapshot_pmu(cache, self.course, self.raw, self.now + timedelta(minutes=1)),
                             'DEJA_CAPTURE')
            quality = bilan(cache, self.now)['criteres']
            self.assertEqual(quality['groupe_pmu']['etats']['INEXISTANT'], 3)
            self.assertEqual(quality['recul']['etats']['NON_APPLICABLE'], 3)
            self.assertEqual(quality['position_autostart']['etats']['QUALIFIE'], 1)

            session = SheetsSession()
            engine = SynchroniseurSheets(cache, 'test', session=session)
            source = {'Courses & Prévisions': {}, 'Résultats & Analyse': {}}
            first = engine._synchroniser_kpi(engine.metadata(), source)
            label = CRITERES_PREFIX + 'Ferrure courante'
            table = session.tables['Data Quality & KPI']
            line = next(row for row in table if len(row) > 1 and row[1] == label)
            self.assertEqual((line[0], line[4]), (CRITERES_SECTION, 3))
            self.assertAlmostEqual(line[2], 1 / 3)
            self.assertIn('Invalides 1', line[3])
            self.assertGreater(first['Data Quality & KPI']['indicateurs_verifies'], 30)
            second = engine._synchroniser_kpi(engine.metadata(), source)
            self.assertEqual(second['Data Quality & KPI']['indicateurs_actualises'], 0)
            self.assertEqual(path.read_bytes(), before)

            history_grid = [change['values'][0] for change in planifier([SOURCE_HEADERS, line], [], self.now)[0]]
            next_day = self.now + timedelta(days=1)
            changes, _ = planifier([SOURCE_HEADERS, line], history_grid, next_day)
            history_grid += [change['values'][0] for change in changes]
            published = history_series([dict(zip(HEADERS, row)) for row in history_grid[1:]],
                                       self.now.date(), next_day.date(), next_day)
            self.assertEqual([row['Date'] for row in published], ['2026-11-29', '2026-11-30'])
            self.assertEqual(quality_sections(published[:1])[CRITERES_SECTION][0]['Nombre / valeur'], '33,3 %')
