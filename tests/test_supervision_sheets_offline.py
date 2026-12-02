from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dashboard.trot_analytics.dates import nombre_paris
from pmu_geny.echeances_production import sauver
from pmu_geny.moteur_sheets import ErreurSynchronisation
from pmu_geny.supervision_sheets import (
    CHECKPOINT, INCREMENTAL, MAPPING, REFERENTIEL, SUPERVISION, SUPERVISION_HEADERS, TICKS_PMU, TICKS_PMU_JOUR,
    _publier_vue, lignes_referentiel, lignes_supervision, prochain_tick,
)


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.cache = Path(workspace.name)
        self.now = datetime(2026, 11, 27, 13, 16, tzinfo=timezone.utc)

    def test_publication_ciblee_ne_masque_pas_le_retard_global(self):
        prev = self.now-timedelta(hours=2, minutes=49)
        sauver(self.cache/CHECKPOINT, {
            'dernier_global_publie_utc': prev.isoformat(),
            'dernier_jalon_publie_utc': (self.now-timedelta(minutes=10)).isoformat(),
            'derniere_publication_pmu_utc': (self.now+timedelta(minutes=1)).isoformat(),
        })
        rows = {row[1]: row for row in lignes_supervision(self.cache, self.now)[1:]}
        self.assertEqual(rows['Cycle global J/J+1'][2], 'En retard')
        self.assertEqual(rows['Cycle global J/J+1'][3], nombre_paris(prev))
        self.assertEqual(rows['Cycle global J/J+1'][6], 169)
        self.assertEqual(rows['Publication PMU'][2], 'Horodatage futur')
        self.assertNotEqual(rows['Jalon quotidien H-3'][3], rows['Cycle global J/J+1'][3])

    def test_une_preuve_anterieure_au_checkpoint_reste_visible(self):
        publication = self.now - timedelta(hours=3)
        checked = publication - timedelta(minutes=2)
        sauver(self.cache/'rapprochements/2026-11-27_R2.json', {
            'publication_sheets_utc': publication.isoformat(),
            'courses': {'R2C1': {'statut': 'ARRIVEE_OFFICIELLE', 'podium': [1, 2, 3]}},
        })
        sauver(self.cache/'arrivees/2026-11-27_R2C1.json', {
            'source': 'PMU_API_PARTICIPANTS', 'verifie_utc': checked.isoformat(), 'podium_definitif_pmu': [1, 2, 3],
        })
        rows = {row[1]: row for row in lignes_supervision(self.cache, self.now)[1:]}
        self.assertEqual(rows['Rapprochements H+30'][3], nombre_paris(publication))
        self.assertEqual(rows['Arrivée officielle'][3], nombre_paris(checked))
        self.assertTrue(rows['Arrivée officielle'][-1].endswith('/arrivees/2026-11-27_R2C1.json'))
        self.assertFalse((self.cache/CHECKPOINT).exists())

    def test_tick_paris_change_de_jour_et_suit_le_passage_a_l_heure_d_ete(self):
        spring = datetime(2026, 3, 29, 0, 59, tzinfo=timezone.utc)
        self.assertEqual(prochain_tick(spring, TICKS_PMU), '2026-03-29T01:00:00+00:00')
        self.assertEqual(prochain_tick(spring, TICKS_PMU_JOUR), '2026-03-29T05:00:00+00:00')

    def test_echeances_geny_affichees_aux_transitions_et_apres_pause(self):
        soir = datetime(2026, 11, 27, 19, 36, tzinfo=timezone.utc)
        matin = datetime(2026, 11, 28, 5, 21, tzinfo=timezone.utc)
        for now, incremental, stock in ((soir, soir + timedelta(hours=10, minutes=29), soir + timedelta(minutes=34)),
                                         (matin, matin + timedelta(minutes=44), matin + timedelta(hours=14, minutes=49))):
            rows = {row[0]: row[4] for row in lignes_supervision(self.cache, now)
                    if row[1] == 'Carrières acquises'}
            self.assertEqual(rows['Geny incrémental'], nombre_paris(incremental))
            self.assertEqual(rows['Geny rattrapage'], nombre_paris(stock))
        sauver(self.cache/INCREMENTAL, {'prochain_acces_geny_utc': (soir + timedelta(minutes=30)).isoformat()})
        rows = {row[0]: row[4] for row in lignes_supervision(self.cache, soir) if row[1] == 'Carrières acquises'}
        self.assertEqual(rows['Geny incrémental'], nombre_paris(soir + timedelta(hours=10, minutes=29)))

    def test_referentiel_identite_et_historique_separes_sans_doublons(self):
        now = self.now.isoformat()
        engagement = '2026-11-27_R2C1'
        url = 'https://www.geny.com/cheval/12345-test/course/6789'
        sauver(self.cache/MAPPING, {engagement: 'GENY-6789'})
        horse = {'nom': 'Test', 'engagement': engagement, 'numero': '4', 'id_pmu': '42'}
        autre = {'nom': 'Autre', 'engagement': engagement, 'numero': '5', 'id_pmu': '43'}
        sauver(self.cache/INCREMENTAL, {'chevaux': {
            'one': horse, 'other': {**autre, 'recherche_identite_geny': {
                'statut': 'RECHERCHE_BLOQUEE', 'motif': 'ACCES_GENY_429', 'utc': now,
                'reprise_utc': (self.now+timedelta(minutes=30)).isoformat(),
            }},
        }})
        sauver(self.cache/'rattrapage_historiques/etat.json', {'chevaux': {
            'duplicate': {**horse, 'id': '12345', 'geny': {'id': '12345', 'url_geny': url}},
        }})
        sauver(self.cache/'sources_geny/identites/preuve.json', {
            'nom_attendu': 'Test', 'id_pmu': '42', 'resolution_utc': now,
            'preuve': 'RECHERCHE_GENY_NOM_EXACT', 'geny': {'id': '12345', 'nom': 'Test', 'url_geny': url},
        })
        with patch('pmu_geny.identites_chevaux.courses_verifiees', return_value=[]):
            rows = lignes_referentiel(self.cache, [], self.now)
        data = {row[1]: row for row in rows[1:]}
        self.assertEqual(len(rows)-1, len(data))
        self.assertEqual(set(data), {'course:'+engagement, 'geny:12345', 'pmu:43'})
        self.assertEqual(data['geny:12345'][5:12], [
            '42', 'Test', '12345', url, 'CORRESPONDANCE_CONFIRMEE', 'GENY_IDENTIFIE_CARRIERE_MANQUANTE', 0,
        ])
        self.assertEqual(data['pmu:43'][9], 'RECHERCHE_BLOQUEE')
        self.assertEqual(data['pmu:43'][14], nombre_paris(self.now+timedelta(minutes=30)))

    def test_publication_relie_et_ne_reecrit_pas_une_vue_identique(self):
        engine = Mock(base='https://sheets.invalid')
        props = {'sheetId': 9, 'gridProperties': {'rowCount': 50, 'columnCount': len(SUPERVISION_HEADERS)}}
        rows = [list(SUPERVISION_HEADERS), ['PMU', 'Cycle global', 'À jour', nombre_paris(self.now)]]
        formatted = [rows[0], [*rows[1][:3], '27/11/2026 14:16:00']]
        reader = 'pmu_geny.sync_google_sheets.lire_feuille_complete'
        with patch(reader, side_effect=[rows[:1], rows, formatted, rows, formatted]):
            _publier_vue(engine, SUPERVISION, rows, props, {3, 4})
            _publier_vue(engine, SUPERVISION, rows, props, {3, 4})
        self.assertEqual(engine.session.post.call_count, 1)
        self.assertEqual(engine.session.post.call_args.kwargs['json']['data'][0]['values'][1], rows[1])
        with patch(reader, return_value=rows[:1]), self.assertRaises(ErreurSynchronisation):
            _publier_vue(engine, SUPERVISION, rows, props, {3, 4})

    def test_referentiel_explique_une_carriere_aux_signatures_identiques(self):
        ident = '2731917'
        nom = 'JAZZ PETTEVINIERE'
        url = f'https://www.geny.com/cheval/{ident}-jazz-petteviniere/course/1698195'
        performance = {'date': '2026-07-14', 'hippodrome': 'Agon-Coutainville',
                       'discipline': 'Attelé', 'distance_m': '3450', 'classement': 'Nc'}
        sauver(self.cache/INCREMENTAL, {'chevaux': {ident: {
            'nom': nom, 'id': ident, 'geny': {'id': ident, 'nom': nom, 'url_geny': url},
            'motif_actualisation': 'FERRURES_HISTORIQUES_A_COMPLETER',
        }}})
        sauver(self.cache/f'historiques/{ident}/historique_geny.json', {
            'nom': nom, 'source_url': url, 'statut': 'COMPLET',
            'extrait_utc': self.now.isoformat(), 'nombre_extrait': 2, 'nombre_annonce_geny': 2,
            'performances': [{**performance, 'texte_source': texte}
                             for texte in ('Herbe | Crse E | 23 000 € | Nc', 'Herbe | 23 000 € | Nc')],
        })
        publication = {**performance, 'identifiant_cheval': ident, 'cheval': nom, 'source_url': url,
                       'date_course_historique': performance['date'], 'cle_performance': 'test'}
        rows = lignes_referentiel(self.cache, [publication], self.now)
        row = next(row for row in rows if row[1] == 'geny:'+ident)
        self.assertEqual(row[10:12], ['HISTO_PARTIEL_GENY', 1])
        self.assertIn('1/2 signatures sportives distinctes', row[15])
        self.assertIn('FERRURES_HISTORIQUES_A_COMPLETER', row[15])

    def test_repare_un_format_perdu_sans_reecrire_la_valeur(self):
        engine = Mock(base='https://sheets.invalid')
        props = {'sheetId': 9, 'gridProperties': {'rowCount': 50, 'columnCount': len(SUPERVISION_HEADERS)}}
        rows = [list(SUPERVISION_HEADERS), ['PMU', 'Programme J+1', 'Acquis', nombre_paris(self.now)]]
        bad = [rows[0], [*rows[1][:3], '46353,59444']]
        good = [rows[0], [*rows[1][:3], '27/11/2026 14:16:00']]
        reader = 'pmu_geny.sync_google_sheets.lire_feuille_complete'
        with patch(reader, side_effect=[rows, bad, good]):
            _publier_vue(engine, SUPERVISION, rows, props, {3, 4})
        engine.session.post.assert_called_once()
        args = engine.session.post.call_args
        self.assertTrue(args.args[0].endswith(':batchUpdate'))
        self.assertEqual(args.kwargs['json']['requests'][0]['repeatCell']['range'],
                         {'sheetId': 9, 'startRowIndex': 1, 'endRowIndex': 2,
                          'startColumnIndex': 3, 'endColumnIndex': 4})

    def test_creation_atomique_presente_deux_vues_filtrees(self):
        engine = Mock(base='https://sheets.invalid')
        engine.metadata.return_value = {}
        rows = [['Type', 'Clé'], ['Course', 'clé test']]
        with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=rows):
            _publier_vue(engine, REFERENTIEL, rows, None, set())
        requests = engine.session.post.call_args_list[0].kwargs['json']['requests']
        self.assertIn('addSheet', requests[0])
        filters = [request['addFilterView']['filter'] for request in requests if 'addFilterView' in request]
        self.assertEqual([view['title'] for view in filters],
                         ['Toutes les correspondances', 'Courses PMU–Geny', 'Chevaux PMU–Geny'])
        self.assertEqual(filters[1]['filterSpecs'][0]['filterCriteria']['hiddenValues'], ['Cheval'])
