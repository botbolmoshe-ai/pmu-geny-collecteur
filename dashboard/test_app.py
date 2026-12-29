"""Exercise the real app with a local read-only Sheets double, never real keys."""
import importlib.util
from datetime import datetime,timedelta,timezone,time
from pathlib import Path
import unittest
from unittest.mock import MagicMock,patch
from zoneinfo import ZoneInfo

READY=all(importlib.util.find_spec(m) is not None for m in ('streamlit','pandas','plotly','googleapiclient'))


@unittest.skipUnless(READY,'Installer dashboard/requirements.txt pour le test de navigation')
class AppTests(unittest.TestCase):
    def setUp(self):
        import streamlit as st
        from streamlit.testing.v1 import AppTest
        st.cache_data.clear()
        self.now=datetime.now(timezone.utc)
        self.today=self.now.astimezone(ZoneInfo('Europe/Paris')).date()
        self.app=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=15)
        self.app.secrets['app_password']='mot-de-passe-test-local-uniquement'
        self.app.secrets['google_service_account']={}
        self.app.secrets['spreadsheet_id']='registre-test-local'
        self.api=MagicMock()
        self.build=patch('googleapiclient.discovery.build',return_value=self.api)
        self.credentials=patch('google.oauth2.service_account.Credentials.from_service_account_info',return_value=object())
        self.mock_build=self.build.start();self.addCleanup(self.build.stop)
        self.credentials.start();self.addCleanup(self.credentials.stop)
        coverage = patch('trot_analytics.couverture_historique.urlopen')
        self.mock_coverage = coverage.start();self.addCleanup(coverage.stop)
        self.mock_coverage.return_value.__enter__.return_value.read.return_value = b'{}'

    def source(self,history=True,odds=False,market_top3=False,dual_profile=False,ipr=False):
        from trot_analytics.quality_dates import VALUE,TOTAL
        day=self.today.isoformat();depart=datetime.combine(self.today,time(12),ZoneInfo('Europe/Paris'))
        courses=[{'Clé course (technique)':day+'|R1C1','Date':day,'Course R/C':'R1C1','Hippodrome':'VINCENNES',
            'Départ (Paris)':depart.isoformat(),'Discipline':'Attelé','Distance (m)':2700,
            'Course · Nom PMU':'PRIX TEST','Course · Catégorie PMU':'Course C','Course · Âges admis':'5 ans',
            'Course · Allocation (€)':53000,'Course · Parcours':'Grande piste','Course · Mode de départ':'Autostart',
            'Autostart · Position assignée': n + 2, 'Autostart · Ligne': 1,
            'N°':n,'Cheval':f'Cheval test {n}','Non-partant (NP)':'PARTANT',
            'Cotes · Valeur': n+0.5, 'Cotes · Relevé UTC': (min(self.now, depart)-timedelta(minutes=5)).isoformat(),
            'TOP3 direct · Rang':n,'TOP3 direct · Sélection':'OUI','ML · Rang':n,'ML · Sélection':'OUI',
            'Gagnant potentiel direct · Sélection':'OUI' if n==1 else '',
            'Gagnant potentiel ML · Sélection':'OUI' if n==1 else '',
            'Historique · Nb performances récupérées':2,'Ferrure · Course du jour':'D4',
            'Profil du cheval': {1:'Crack',2:'Haut potentiel'}.get(n,''),
            'Profil · Indices': {1:'2 podiums en Groupe I/II',2:'2 podiums sur 3'}.get(n,''),
            'Âge (ans)':5,'Sexe':'Hongre','Gains carrière (€)':0} for n in (1,2,3)]
        if ipr:
            from trot_analytics.usages import IPR
            for index, row in enumerate(courses):
                values = {
                    'ipr_score': 0 if index == 0 else None,
                    'ipr_rang_shadow': 1 if index == 0 else None,
                    'ipr_confiance': 'FAIBLE' if index == 0 else 'NON ÉVALUABLE',
                    'ipr_n_historiques_comparables': 3 if index == 0 else 0,
                    'ipr_couverture': 16.7 if index == 0 else None,
                    'ipr_version': 'ipr-v1',
                    'ipr_calcul_utc': self.now.isoformat(),
                    'ipr_statut': IPR.usage,
                    'ipr_motifs': 'Une sortie <ambiguë>',
                }
                row.update({IPR.libelles[k]: value for k, value in values.items()})
        if dual_profile:
            courses[0].update({'Profil du cheval': 'Crack confirmé + Haut potentiel',
                               'Profil · Indices': 'Geny : preuves des deux profils'})
        if odds:
            stamp = min(self.now, depart) - timedelta(minutes=5)
            courses[0].update({'Cotes · Valeur': 7.5, 'Cotes · Relevé UTC': stamp.isoformat()})
        if market_top3:
            for row in courses:
                row.update({'Cotes · Sélection': 'OUI', 'Cotes · Rang': 4 - row['N°']})
        kpis=[{'Dimension':'Historique','Indicateur':'Taux de couverture',VALUE:0.75,TOTAL:4,'Définition / réserve':'Fixture locale'}]
        yesterday=self.today-timedelta(days=1)
        old=datetime.combine(yesterday,time(12),ZoneInfo('Europe/Paris'))
        snapshots=[{**kpis[0],'Date du relevé':d.isoformat(),'Relevé UTC':stamp.isoformat(),VALUE:value}
                   for d,stamp,value in ((yesterday,old,0.25),(self.today,self.now,0.75))]
        def table(rows):
            if not rows:return {'values':[]}
            keys=list(rows[0]);return {'values':[keys,*[[r.get(k,'') for k in keys] for r in rows]]}
        data=[table(courses),{'values':[['Date']]},table(kpis)]
        if history:data.append(table(snapshots))
        self.api.spreadsheets().get().execute.return_value={'sheets':[{'properties':{'title':'Historique qualité'}}] if history else []}
        self.api.spreadsheets().values().batchGet().execute.return_value={'valueRanges':data}

    def test_simulation_campaign_visible_across_dates(self):
        self.source(history=False)
        from dashboard_nicegui.simulation_view import LABELS
        payload = self.api.spreadsheets().values().batchGet().execute.return_value
        row = {'Clé course (technique)': '2026-12-28|BORDEAUX|R2C8',
               'Date': '2026-12-28', 'Hippodrome': 'BORDEAUX', 'Course R/C': 'R2C8',
               'TOP3 direct · Chevaux': '1,7,11', 'TOP3 ML · Chevaux': '11,10,6',
               LABELS['sim_numero']: 11, LABELS['sim_cheval']: 'CHEVAL TEST',
               LABELS['sim_type']: 'PLACE', LABELS['sim_mise']: 5,
               LABELS['sim_statut']: 'GAGNE', LABELS['sim_net']: 0.5}
        payload['valueRanges'][1] = {'values': [list(row), list(row.values())]}
        self.app.session_state.authenticated = True
        self.app.run()
        self.app.radio[0].set_value('Résultats').run()
        self.assertEqual(len(self.app.exception), 0)
        frame = self.app.dataframe[0].value
        self.assertEqual(list(frame['Cheval']), ['11 · CHEVAL TEST'])
        self.assertEqual(list(frame['Critère (Top 3 enregistrés)']), ['Commun · Direct 3 / ML 1'])
        self.assertEqual(list(frame['Net (€)']), [0.5])

    def test_forecast_cards_show_each_published_ml(self):
        self.source(history=False)
        self.app.session_state.authenticated = True
        self.app.run()
        record = {'Date': self.today.isoformat(), 'Course': 'R1C1', 'Prix': 'PRIX TEST',
                  'Départ (Paris)': '12:00:00', 'Photo H−2': '10:00:00',
                  'ML Gradient Boosting': '2 – 3 – 1', 'ML LightGBM': '3 – 1 – 2',
                  'ML Plackett-Luce': '1 – 3 – 2', 'Calcul LightGBM (Paris)': '10:05:00',
                  'Calcul Plackett-Luce (Paris)': '10:06:00', 'Statut': 'mesure prospective',
                  'Statut Plackett-Luce': 'mesure prospective'}
        self.api.spreadsheets().values().get().execute.return_value = {
            'values': [list(record), list(record.values())]}
        self.app.radio[0].set_value('Courses').run()
        self.assertFalse(self.app.exception)
        markdown = ' '.join(x.value for x in self.app.markdown)
        for expected in ('TOP3 ML actif (logistique)', 'TOP3 ML Gradient Boosting : 2 — 3 — 1',
                         'TOP3 ML LightGBM : 3 — 1 — 2', 'TOP3 ML Plackett-Luce : 1 — 3 — 2'):
            self.assertIn(expected, markdown)

    def test_comparatif_et_referentiel_sont_visibles_sans_recalcul(self):
        self.source(history=False)
        self.app.session_state.authenticated = True
        self.app.run()
        reader = self.api.spreadsheets().values().get()
        reader.execute.return_value = {'values': [
            ['COMPARATIF ML'], [], ['Date','Course','Prix','Départ (Paris)',
                                   'ML Gradient Boosting','ML LightGBM','Statut'],
            [self.today.isoformat(),'R1C1','Prix','12:00','1 – 2 – 3','3 – 2 – 1','GB et LightGBM figés']]}
        self.app.radio[0].set_value('Comparatif ML').run()
        self.assertEqual(len(self.app.exception), 0)
        frame = self.app.dataframe[0].value
        self.assertEqual(list(frame['ML Gradient Boosting']), ['1 – 2 – 3'])
        self.assertEqual(list(frame['ML LightGBM']), ['3 – 2 – 1'])
        reader.execute.return_value = {'values': [
            ['Nature du cheval'], ['Critères'], ['ID Geny','Cheval','Nature du cheval',
                                                'Carrière · Taux de podiums'],
            ['2780771','Ready Star','Candidat Crack','55,6%']]}
        self.app.radio[0].set_value('Référentiels').run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertEqual(self.app.dataframe[0].value.iloc[0]['Nature du cheval'], 'Candidat Crack')

    def test_refonte_affiche_les_axes_et_le_jalon_experimentation(self):
        from trot_analytics.quality_schema import AXES, HEADERS, SOURCE_HEADERS
        self.source(history=False)
        response = self.api.spreadsheets().values().batchGet().execute.return_value
        values = {SOURCE_HEADERS[0]: AXES[2], SOURCE_HEADERS[1]: "IPR",
                  SOURCE_HEADERS[2]: .6, "Unité": "%", "Cible": 1,
                  "Avancement": .6, "Blocage": "Gain à démontrer"}
        response['valueRanges'][2] = {'values': [HEADERS, [values.get(h, "") for h in HEADERS]]}
        self.app.session_state.authenticated = True
        self.app.run()
        self.app.radio[0].set_value('Qualité').run()
        self.assertEqual(len(self.app.exception), 0)
        self.assertIn("Expérimentations", [item.value for item in self.app.subheader])
        table = next(item.value for item in self.app.dataframe if 'Avancement' in item.value)
        self.assertEqual(table['Avancement'].tolist(), [.6])

    def test_ouverture_sur_un_processus_qui_conserve_les_anciens_modules(self):
        from types import ModuleType
        from trot_analytics import logic, profils

        modules = {}
        for source, absents in ((logic, ('cote_affichee',)),
                                (profils, ('HORS_PERIMETRE', 'profils_ligne'))):
            module = ModuleType(source.__name__)
            module.__dict__.update({k: v for k, v in vars(source).items() if k not in absents})
            modules[source.__name__] = module
        self.source(odds=True)
        self.app.session_state.authenticated = True
        with patch.dict('sys.modules', modules):
            import sys
            sys.modules.pop('trot_analytics.affichage_registre_v2', None)
            with self.assertRaises(ImportError):
                exec('from trot_analytics.logic import cote_affichee', {})
            self.app.run()
            self.assertFalse(self.app.exception)
            self.app.radio[0].set_value('Courses').run()
            self.assertFalse(self.app.exception)
            self.assertEqual(self.app.dataframe[0].value['Cote PMU'].iloc[0], 7.5)

    def test_authentication_blocks_reads_until_login(self):
        self.app.run()
        self.assertEqual(len(self.app.exception),0)
        self.mock_build.assert_not_called()
        self.mock_coverage.assert_not_called()
        self.assertTrue(any('Lecture seule' in x.value for x in self.app.caption))

    def test_performance_demarrage_depuis_dossier_dashboard(self):
        # Le runner de CI démarre à la racine, contrairement à certains hébergeurs.
        import os
        import subprocess
        import sys

        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        result = subprocess.run(
            [sys.executable, '-m', 'unittest',
             'test_app.AppTests.test_performance_couverture_journaliere_et_lecture_en_cache'],
            cwd=Path(__file__).resolve().parent, env=env,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_performance_couverture_journaliere_et_lecture_en_cache(self):
        import json
        self.source()
        today, yesterday = self.today.isoformat(), (self.today - timedelta(days=1)).isoformat()
        self.mock_coverage.return_value.__enter__.return_value.read.return_value = json.dumps({
            'figes': [{'date': yesterday, 'partants': 4, 'historiques_complets': 1, 'taux': 25,
                       'fige_paris': yesterday + 'T21:00:00+01:00'}],
            'provisoire': {'date': today, 'partants': 6, 'historiques_complets': 3, 'taux': 50,
                           'fige_paris': None},
        }).encode()
        self.app.session_state.authenticated = True
        self.app.run()
        batch = self.api.spreadsheets().values().batchGet
        self.mock_coverage.assert_not_called()
        self.app.radio[0].set_value('Performance').run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len(self.app.get('plotly_chart')), 1)
        self.assertEqual(self.app.metric[0].value, '50,00 %')
        self.assertEqual(self.app.metric[0].delta, '+25,00 points')
        self.assertIn('provisoire', self.app.metric[0].label)
        chart = json.loads(self.app.get('plotly_chart')[0].proto.spec)
        self.assertEqual(chart['layout']['yaxis']['range'], [0, 100])
        self.assertEqual(chart['data'][0]['marker']['symbol'], ['circle', 'circle-open'])
        for label in ('Chevaux partants', 'Historiques complets', 'Taux de couverture'):
            self.assertIn(label, chart['data'][0]['hovertemplate'])
        period = self.app.date_input(key='performance_period')
        self.assertEqual(period.value, (self.today - timedelta(days=1), self.today))
        period.set_value((self.today, self.today)).run()
        chart = json.loads(self.app.get('plotly_chart')[0].proto.spec)
        self.assertEqual(chart['data'][0]['marker']['symbol'], ['circle-open'])
        self.assertEqual(self.app.metric[0].delta, '+25,00 points')
        previous = self.today - timedelta(days=1)
        period.set_value((previous, previous)).run()
        self.assertEqual(self.app.metric[0].value, '25,00 %')
        self.mock_coverage.assert_called_once()
        self.assertEqual(sum('spreadsheetId' in call.kwargs for call in batch.call_args_list), 1)

    def test_performance_periode_commune_aux_deux_sections(self):
        import json
        from test_performance import PerformanceTests

        self.source()
        result_day = self.today - timedelta(days=2)
        coverage_day = self.today - timedelta(days=1)
        result = PerformanceTests().row(day=result_day.isoformat())
        response = self.api.spreadsheets().values().batchGet().execute.return_value
        response['valueRanges'][1] = {'values': [list(result), list(result.values())]}
        self.mock_coverage.return_value.__enter__.return_value.read.return_value = json.dumps({
            'figes': [{'date': coverage_day.isoformat(), 'partants': 4, 'historiques_complets': 1,
                       'taux': 25, 'fige_paris': coverage_day.isoformat() + 'T21:00:00+01:00'}],
        }).encode()
        self.app.session_state.authenticated = True
        self.app.run()
        self.app.radio[0].set_value('Performance').run()
        period = self.app.date_input(key='performance_period')
        self.assertEqual(len(self.app.date_input), 1)
        self.assertEqual(period.value, (result_day, coverage_day))
        self.assertEqual(len(self.app.get('plotly_chart')), 3)
        period.set_value((result_day, result_day)).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len(self.app.get('plotly_chart')), 2)
        self.assertIn('Aucun relevé de couverture sur cette période.', [item.value for item in self.app.info])
        period.set_value((coverage_day, coverage_day)).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len(self.app.get('plotly_chart')), 1)
        self.assertEqual(self.app.metric[1].value, '0/0')

    def test_mobile_parcours_course_ecran_unique_et_colonnes(self):
        self.source()
        values = self.api.spreadsheets().values().batchGet().execute.return_value['valueRanges'][0]['values']
        idx = {label: n for n, label in enumerate(values[0])}
        copies = [row.copy() for row in values[1:]]
        for row in copies:
            row[idx['Clé course (technique)']] = self.today.isoformat() + '|R1C4'
            row[idx['Course R/C']] = 'R1C4'
            row[idx['Course · Nom PMU']] = 'PRIX DE BRIARE'
            row[idx['Cheval']] = 'Briare ' + str(row[idx['N°']])
        values.extend(copies)
        self.app.session_state.authenticated = True
        self.app.run()
        next(b for b in self.app.button if b.label == "Voir les pronostics et les partants").click().run()
        self.assertEqual(self.app.radio(key='navigation').value, 'Courses')
        self.app.selectbox(key='course_consultation').set_value(self.today.isoformat() + '|R1C4').run()
        self.assertFalse(self.app.exception)
        self.assertEqual(len(self.app.dataframe), 1)
        self.assertEqual([x.value for x in self.app.subheader], ['PRIX DE BRIARE'])
        self.assertEqual(self.app.dataframe[0].value['Cheval'].tolist(), ['Briare 1', 'Briare 2', 'Briare 3'])
        self.assertTrue(any('Cotes 3/3' in c.value for c in self.app.caption))
        self.app.checkbox(key='details_partants').check().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.dataframe[0].value['Âge (ans)'].tolist(), [5, 5, 5])
        self.app.date_input(key='date_consultation').set_value(self.today + timedelta(days=1)).run()
        self.assertFalse(self.app.exception)
        self.assertTrue(any('Aucune course' in message.value for message in self.app.info))

    def test_navigation_date_filters_and_optional_history(self):
        self.source()
        self.app.session_state.authenticated=True
        self.app.run();self.assertEqual(len(self.app.exception),0)
        for page in ('Courses','Résultats','Performance','Qualité'):
            self.app.radio[0].set_value(page).run()
            self.assertEqual(len(self.app.exception),0,page)
        self.assertEqual(len(self.app.date_input),1)
        self.app.selectbox(key='quality_mode').set_value('Relevés historiques').run()
        self.app.date_input(key='quality_period').set_value((self.today-timedelta(days=1),self.today)).run()
        self.assertEqual(len(self.app.exception),0)
        self.assertEqual(len(self.app.error),0)
        self.assertEqual(list(self.app.dataframe[0].value['Nombre / valeur']),['25,0 %','75,0 %'])
        self.app.selectbox(key='quality_mode').set_value('Registre actuel').run()
        self.assertEqual(len(self.app.date_input),0)
        import streamlit as st
        st.cache_data.clear();self.source(history=False)
        self.app.button[0].click().run()
        self.app.selectbox(key='quality_mode').set_value('Relevés historiques').run()
        self.assertEqual(len(self.app.exception),0)
        self.assertTrue(any('Aucun relevé' in x.value for x in self.app.info))


    def test_geny_history_and_quality(self):
        from trot_analytics.usages import GENY_HISTORIQUE

        self.source()
        sheets = self.api.spreadsheets()
        metadata = sheets.get().execute.return_value
        metadata['sheets'].append({'properties': {
            'title': 'Historique chevaux', 'gridProperties': {'rowCount': 2001},
        }})
        original = sheets.values().batchGet().execute.return_value
        labels = GENY_HISTORIQUE.libelles
        historic = {'valueRanges': [
            {'values': [['cheval', '', '', labels['piste_geny'], labels['geny_parsing_version']],
                        ['Cheval test', '', '', 'PP', '1']]},
            {'values': [['Cheval test', '', '', 'GP', '1']]},
        ]}

        def batch(**kwargs):
            from unittest.mock import Mock
            return Mock(execute=Mock(return_value=historic if kwargs['ranges'][0].startswith(
                "'Historique chevaux'") else original))

        sheets.values().batchGet.side_effect = batch
        self.app.session_state.authenticated = True
        self.app.run()
        self.app.radio[0].set_value('Historique').run()
        self.app.selectbox[0].set_value('Cheval test').run()
        self.assertFalse(self.app.exception)
        html = next(item.proto.body for item in self.app.get('html') if 'Historique Geny' in item.proto.body)
        for value in (labels['piste_geny'], 'PP', 'GP'):
            self.assertIn(f'<em>{value}</em>', html)
        self.app.radio[0].set_value('Qualité').run()
        next(item for item in self.app.checkbox if item.label == 'Afficher la couverture Geny').check().run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error)
        coverage = next(table.value for table in self.app.table if 'Lignes renseignées' in table.value)
        self.assertEqual(coverage.loc[coverage['Champ'] == labels['piste_geny'], 'Lignes renseignées'].item(), 2)


    def test_profils_de_course_dans_le_tableau_et_styles(self):
        self.source()
        self.app.session_state.authenticated=True
        self.app.run()
        self.app.radio[0].set_value('Courses').run()
        self.assertEqual(len(self.app.exception), 0)
        tableau = self.app.dataframe[0]
        self.assertIn('PRIX TEST', [heading.value for heading in self.app.subheader])
        captions = [caption.value for caption in self.app.caption]
        self.assertTrue(any('Course C' in line and '53\u202f000 €' in line for line in captions))
        self.assertTrue(any('5 ans' in line and 'Grande piste · Autostart' in line for line in captions))
        self.assertEqual(list(tableau.value['Âge (ans)']), [5, 5, 5])
        self.assertEqual(list(tableau.value['Autostart · Position assignée']), [3, 4, 5])
        self.assertEqual(list(tableau.value['Cote PMU']), [1.5, 2.5, 3.5])
        ranges = self.api.spreadsheets().values().batchGet.call_args.kwargs['ranges']
        self.assertIn("'Courses & Prévisions'", ranges)
        self.assertIn('**Gagnant potentiel direct : 1 — Cheval test 1**',
                      [item.value for item in self.app.markdown])
        self.assertIn('**Gagnant potentiel ML : 1 — Cheval test 1**',
                      [item.value for item in self.app.markdown])
        self.assertEqual(list(tableau.value['Profil du cheval']), ['Crack confirmé', 'Haut potentiel', 'Non évaluable'])
        css = getattr(tableau.proto, "arrow_data", tableau.proto).styler.styles
        self.assertIn('background-color: #4b2574', css)
        self.assertIn('background-color: #123b72', css)
        self.assertIn('font-weight: bold', css)

    def test_ipr_est_lu_du_registre_et_affiche_en_italique(self):
        self.source(ipr=True)
        self.app.session_state.authenticated=True
        self.app.run()
        self.app.radio[0].set_value('Courses').run()
        self.assertFalse(self.app.exception)
        html = next(item.proto.body for item in self.app.get('html') if 'Indice de performance relative' in item.proto.body)
        self.assertIn('<em>IPR · Score (/100)</em>', html)
        self.assertIn('<em>EXPÉRIMENTAL — NON UTILISÉ DANS LES PRONOSTICS</em>', html)
        self.assertIn('<em>0</em>', html)
        self.assertIn('<em>—</em>', html)
        self.assertIn('&lt;ambiguë&gt;', html)
        self.assertIn('**Gagnant potentiel direct : 1 — Cheval test 1**',
                      [item.value for item in self.app.markdown])

    def test_ipr_affiche_en_police_normale_apres_promotion(self):
        from trot_analytics.observations import tableau_observations
        from trot_analytics.usages import IPR, PRODUCTION

        labels = IPR.libelles
        html = tableau_observations([{'N°': 1, 'Cheval': 'Test', labels['ipr_version']: 'v2',
                                    labels['ipr_score']: 75, labels['ipr_statut']: PRODUCTION}], IPR)
        self.assertIn('<td>75</td>', html)
        self.assertNotIn('<em>', html)

    def test_cumul_filtre_et_fiche_cheval(self):
        self.source(dual_profile=True)
        self.app.session_state.authenticated=True
        self.app.run()
        self.app.radio[0].set_value('Courses').run()
        self.app.multiselect(key='profils_filtre').set_value(['Haut potentiel']).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(list(self.app.dataframe[0].value['N°']), [1, 2])
        fiche = next(widget for widget in self.app.selectbox if widget.label == 'Fiche cheval')
        fiche.set_value("1").run()
        self.assertFalse(self.app.exception)
        self.assertTrue(any('Geny : preuves des deux profils' in x.value for x in self.app.text))
        badge = self.app.get('html')[-1].proto.body
        self.assertIn('★ Crack confirmé', badge)
        self.assertIn('◆ Haut potentiel', badge)
        self.assertIn('#ffdf75', badge)
        self.assertIn('#75eee1', badge)

    def test_fiche_distingue_statut_geny_synthese_et_avis_expert_pmu(self):
        self.source()
        courses = self.api.spreadsheets().values().batchGet().execute.return_value['valueRanges'][0]['values']
        courses[0].extend(['Statut Geny', 'Avis synthétisé', 'Avis expert PMU'])
        courses[1].extend(['Opposant', 'Synthèse du registre', 'Texte expert PMU'])
        self.app.session_state.authenticated = True
        self.app.run()
        self.app.radio[0].set_value('Courses').run()
        self.assertEqual(self.app.dataframe[0].value['Statut Geny'].iloc[0], 'Opposant')
        fiche = next(widget for widget in self.app.selectbox if widget.label == 'Fiche cheval')
        fiche.set_value("1").run()
        self.assertFalse(self.app.exception)
        self.assertIn('Statut Geny · Opposant', [item.value for item in self.app.caption])
        self.assertIn('Synthèse du registre', [item.value for item in self.app.text])
        self.assertIn('Texte expert PMU', [item.value for item in self.app.text])

    def test_cote_horodatee_visible_sans_selection_de_marche(self):
        self.source(odds=True)
        self.app.session_state.authenticated=True
        self.app.run()
        self.app.radio[0].set_value('Courses').run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.dataframe[0].value['Cote PMU'].iloc[0], 7.5)
        self.assertTrue(any('Dernier relevé PMU à' in x.value for x in self.app.caption))
        self.assertTrue(any('TOP3 Cotes indisponible' in x.value for x in self.app.caption))

    def test_courses_charge_le_top3_cotes_meme_si_un_ancien_module_est_en_memoire(self):
        from types import ModuleType
        from trot_analytics import logic

        legacy = ModuleType('logic')
        for name in ('records', 'number', 'timestamp', 'result_matching'):
            setattr(legacy, name, getattr(logic, name))
        legacy.selected = lambda rows, method: {'direct': [], 'ml': []}[method]
        self.source(market_top3=True)
        self.app.session_state.authenticated = True
        with patch.dict('sys.modules', {'logic': legacy}):
            self.app.run()
            self.app.radio[0].set_value('Courses').run()
        self.assertFalse(self.app.exception)
        self.assertIn('**TOP3 Cotes** · 3 — 2 — 1', [item.value for item in self.app.markdown])

    def test_performance_real_page_and_filters(self):
        self.source()
        d=self.today-timedelta(days=1)
        t=datetime.combine(d,time(12),ZoneInfo('Europe/Paris'))
        row={'Clé course (technique)':d.isoformat()+'|VINCENNES|R1C1',
             'Date':d.isoformat(),'Course R/C':'R1C1','Hippodrome':'VINCENNES','Départ (Paris)':t.isoformat(),
             'Arrivée · Vérifiée UTC':(t+timedelta(minutes=15)).isoformat(),
             'Évaluation · État':'EVALUE','Arrivée · N° officiels':'1,2,3',
             'TOP3 direct · Chevaux':'1,2,4','TOP3 direct · Heure calcul UTC':(t-timedelta(hours=1)).isoformat(),
             'TOP3 direct · Chevaux à l’arrivée (0–3)':2,'TOP3 direct · Matching (%)':66.67,
             'TOP3 ML · Chevaux':'4,5,6','TOP3 ML · Chevaux à l’arrivée (0–3)':0,
             'TOP3 ML · Matching (%)':0,'ML · Statut':'ML_EXPERIMENTAL_ENTRAINE_NON_CALIBRE',
             'TOP3 direct · Noms':'A · B · D','TOP3 ML · Noms':'D · E · F',
             'Arrivée · Noms officiels':'A · B · C',
             'Gagnant potentiel direct · N°':'1','Gagnant potentiel direct · Nom':'A',
             'Gagnant potentiel direct · Rang officiel':'1','Gagnant potentiel direct · Verdict':'Trouvé',
             'Gagnant potentiel ML · N°':'4','Gagnant potentiel ML · Nom':'ENTRAINEUR',
             'Gagnant potentiel ML · Rang officiel':'7','Gagnant potentiel ML · Verdict':'Non trouvé'}
        data=self.api.spreadsheets().values().batchGet().execute.return_value['valueRanges']
        data[1]={'values':[list(row),list(row.values())]}
        self.app.session_state.authenticated=True
        self.app.run()
        self.app.radio[0].set_value('Résultats').run()
        self.app.date_input[0].set_value(d).run()
        result = self.app.dataframe[0].value
        columns = ['Direct', 'Direct · Noms', 'ML', 'ML · Noms', 'Podium enregistré', 'Podium · Noms']
        self.assertEqual(list(result.columns[1:7]), columns)
        self.assertEqual(result.iloc[0][columns].tolist(),
                         ['1,2,4', 'A · B · D', '4,5,6', 'D · E · F', '1,2,3', 'A · B · C'])
        self.assertEqual(result.iloc[0]['Gagnant potentiel direct · Verdict'],'Trouvé')
        self.assertEqual(result.iloc[0]['Gagnant potentiel ML · Rang officiel'],'7')
        self.assertEqual(result.iloc[0]['Gagnant potentiel ML · Nom'],'D')
        self.assertEqual(result.iloc[0]['Arrivée lue dans le flux PMU (Paris)'],d.strftime('%d/%m/%Y')+' 12:15:00')
        self.app.radio[0].set_value('Performance').run()
        self.assertEqual(len(self.app.exception),0)
        self.assertEqual(len(self.app.error),0)
        self.assertEqual(self.app.metric[0].value,'1/1')
        self.assertEqual(len(self.app.get('plotly_chart')),2)
        self.app.radio(key='performance_mode').set_value('Par jour').run()
        self.assertEqual(len(self.app.exception),0)
        self.assertEqual(len(self.app.get('plotly_chart')),2)
