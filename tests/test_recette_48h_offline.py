"""Recette PMU sur 48 heures virtuelles avec pannes aux interfaces réseau."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, call, patch

from pmu_geny import echeances_production as prod
from pmu_geny import rapprochement_reunions as resultats
from pmu_geny.moteur_sheets import ErreurSheetsTemporaire, ErreurSynchronisation
from pmu_geny.sync_google_sheets import DISPLAY_NAMES, publier_plan, source_rows


class Recette48h(TestCase):
    def test_publication_globale_ne_touche_pas_aux_carrieres_geny(self):
        engine = Mock()
        engine.source.return_value = {'Courses & Prévisions': {}, 'Résultats & Analyse': {},
                                      'Historique chevaux': {'capture': {}}}
        self.assertEqual(publier_plan(engine, {'mode': 'GLOBAL'}), set())
        engine.synchroniser_cycle.assert_not_called()
        self.assertEqual(engine.synchroniser_tables.call_args_list, [
            call({'Courses & Prévisions': {}}, scope='CYCLE_PMU', full_source=True, allow_structure=True),
            call({'Résultats & Analyse': {}}, scope='CYCLE_PMU', full_source=True, allow_structure=True),
        ])

    def test_global_ne_publie_pas_un_top3_apres_depart(self):
        engine = Mock()
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        future = (now + timedelta(minutes=1)).isoformat()
        closed = {'heure_depart_paris': now.isoformat(), 'top3_direct_top3': 'OUI',
                  'ml_top3': 'OUI', 'version_ml_utc': (now-timedelta(hours=2)).isoformat(),
                  'non_partant': 'PARTANT'}
        engine.source.return_value = {'Courses & Prévisions': {
            'closed': closed, 'future': {**closed, 'heure_depart_paris': future}},
            'Résultats & Analyse': {}}
        publier_plan(engine, {'mode': 'GLOBAL'}, now=now)
        rows = engine.synchroniser_tables.call_args_list[0].args[0]['Courses & Prévisions']
        self.assertEqual(rows['closed'], {'heure_depart_paris': now.isoformat(), 'non_partant': 'PARTANT'})
        self.assertEqual(rows['future']['ml_top3'], 'OUI')

    def test_preuve_jalon_reutilisable_si_onglet_resultats_en_echec(self):
        engine = Mock()
        engine.source.return_value = {'Courses & Prévisions': {}, 'Résultats & Analyse': {}}
        engine.synchroniser_tables.side_effect = [None, ErreurSynchronisation('Sheets 429')]
        publications = {}
        self.assertEqual(publier_plan(engine, {'mode': 'GLOBAL'}, publications=publications), set())
        self.assertEqual(publications, {'Courses & Prévisions': True, 'Résultats & Analyse': False})

    def test_echec_temporaire_rejoue_seulement_onglet_en_echec_apres_relecture(self):
        engine = Mock()
        now = datetime(2026, 12, 8, 12, 54, 59, tzinfo=timezone.utc)
        depart = now + timedelta(seconds=1)
        engine.source.return_value = {'Courses & Prévisions': {
            'R1C1|1': {'heure_depart_paris': depart.isoformat(), 'ml_top3': 'OUI',
                        'top3_direct_top3': 'OUI', 'non_partant': 'PARTANT'}},
            'Résultats & Analyse': {}}
        engine.synchroniser_tables.side_effect = [ErreurSheetsTemporaire(503, 2), None, None]
        publications = {}
        with patch('time.sleep') as sleep:
            publier_plan(engine, {'mode': 'GLOBAL'}, publications=publications,
                         now=now, clock=lambda: depart)
        calls = engine.synchroniser_tables.call_args_list
        self.assertIn('ml_top3', calls[0].args[0]['Courses & Prévisions']['R1C1|1'])
        self.assertEqual(calls[1].args[0], {'Courses & Prévisions': {'R1C1|1': {
            'heure_depart_paris': depart.isoformat(), 'non_partant': 'PARTANT'}}})
        self.assertEqual(calls[2].args[0], {'Résultats & Analyse': {}})
        self.assertEqual(publications, {'Courses & Prévisions': True, 'Résultats & Analyse': True})
        sleep.assert_called_once_with(2)

    def test_quota_long_la_reprise_est_laissée_au_prochain_cycle(self):
        engine = Mock()
        engine.source.return_value = {'Courses & Prévisions': {}, 'Résultats & Analyse': {}}
        engine.synchroniser_tables.side_effect = [ErreurSheetsTemporaire(429, 120), None]
        publications = {}
        with patch('time.sleep') as sleep:
            publier_plan(engine, {'mode': 'GLOBAL'}, publications=publications,
                         now=datetime(2026, 12, 8, 12, tzinfo=timezone.utc))
        self.assertEqual(engine.synchroniser_tables.call_count, 2)
        self.assertEqual(publications, {'Courses & Prévisions': False, 'Résultats & Analyse': True})
        sleep.assert_not_called()

    def test_collision_reprise_et_interdiction_de_certifier_sans_relecture(self):
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            origine = datetime(2026, 11, 23, tzinfo=timezone.utc)
            jours = [origine + timedelta(days=i) for i in range(2)]
            trace = []
            for jour in jours:
                date = jour.date().isoformat()
                courses = [
                    {'date': date, 'code': f'R{reunion}C{n}', 'hippodrome': 'Vincennes',
                     'depart': (jour + timedelta(hours=h, minutes=m)).isoformat(),
                     'podium_definitif_pmu': [1, 2, 3]}
                    for reunion, n, h, m in [(1, 1, 9, 30), (1, 2, 10, 0), (2, 1, 12, 34)]
                ]
                prod.sauver(cache/'sources_pmu'/f'programme_{date}.json',
                            {'programme': courses, 'inventaire_reunions': courses,
                             'date_controle_utc': (jour - timedelta(hours=2)).isoformat()})
                collision = jour + timedelta(hours=10, minutes=30)
                self.assertNotIn(f'{date}_R1', {r['reunion'] for r in
                                 resultats.planifier_rapprochements(cache, collision-timedelta(seconds=1))})
                plan = prod.planifier(cache, collision)
                self.assertEqual(plan['mode'], 'JALONS')
                self.assertEqual(plan['selection'], ['R2C1'])
                self.assertIn(f'{date}_R1', {r['reunion'] for r in plan['rapprochements_dus']})
                # Le plan rafraîchi après acquisition peut manquer l'obligation initiale.
                plan_path = cache/'plan.json'
                prod.sauver(plan_path, {**plan, 'rapprochements_dus': []})
                podium = {'participants': [{'numPmu': n, 'ordreArrivee': n} for n in (1, 2, 3)]}
                with patch('pmu_geny.auto_v18.programme_diagnostic', return_value=(
                        [], {'inventaire_reunions': courses})), patch(
                        'pmu_geny.auto_v18.get_json', side_effect=[{}, podium, podium]):
                    plan = resultats.rattraper_obligations(cache, plan_path, lambda: collision)
                path = cache/'rapprochements'/f'{date}_R1.json'
                self.assertEqual(prod.lire(path)['statut'], 'COMPLET')
                engine = Mock(cache=cache)
                engine.metadata.return_value = {'Résultats & Analyse': {}}
                engine.source.return_value = source_rows(cache)
                expected = engine.source.return_value['Résultats & Analyse']
                rows = [row for row in expected.values() if row.get('reunion_pmu') == f'{date}_R1']
                self.assertEqual(len(rows), 2)
                headers = ['course_key', 'reunion_pmu', 'rapprochement_statut',
                           'rapprochement_arrivee_statut', 'rapprochement_declenchement_utc', 'jalon_compare',
                           'arrivee_officielle_numeros', 'arrivee_verifiee_utc', 'statut_evaluation',
                           'matching_direct_pct', 'matching_ml_pct', 'motif_ml_non_evaluable',
                           'analyse_ecarts_podium']
                table = [[DISPLAY_NAMES.get(field, field) for field in headers],
                         *[[row.get(field, '') for field in headers] for row in rows]]
                with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=table[:-1]):
                    with self.assertRaises(ErreurSynchronisation):
                        publier_plan(engine, plan)
                failed = prod.enregistrer_publication(cache, collision, plan, False)
                self.assertFalse(failed['publication_reussie'])
                self.assertNotIn('publication_sheets_utc', prod.lire(path))
                # Nouveau runner après 60 minutes de ticks manqués. Pas de nouvel accès PMU pour R1.
                retry = collision + timedelta(hours=1)
                plan = prod.planifier(cache, retry)
                with patch('pmu_geny.auto_v18.get_json') as network:
                    resultats.rapprocher(cache, plan, lambda: retry)
                network.assert_not_called()
                with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=table):
                    proofs = publier_plan(engine, plan)
                self.assertIn(f'{date}_R1', proofs)
                certificate = prod.enregistrer_publication(cache, retry, plan, True, sheets={
                    'lecture_utc': retry.isoformat(), 'rapprochements_verifies': sorted(proofs)})
                self.assertTrue(certificate['publication_reussie'])
                self.assertEqual(prod.lire(path)['publication_sheets_utc'], retry.isoformat())
                self.assertEqual(prod.lire(path)['declenchement_utc'], collision.isoformat())
                after = prod.planifier(cache, retry + timedelta(minutes=1))
                self.assertNotIn(f'{date}_R1', {r['reunion'] for r in after['rapprochements_dus']})
                trace.append((collision.isoformat(), retry.isoformat(), sorted(proofs)))
                if jour == jours[0]:
                    # Une deuxième réunion de la veille a été traitée par le cycle de soirée.
                    prod.sauver(cache/'rapprochements'/f'{date}_R2.json',
                                {'statut': 'COMPLET', 'inventaire_pmu_verifie': True,
                                 'publication_sheets_utc': (jour + timedelta(hours=14)).isoformat()})
            fin = origine + timedelta(hours=48)
            prod.planifier(cache, fin)
            print('RECETTE_48H', origine.isoformat(), fin.isoformat(), trace)

    def test_jalon_avant_7h_ignore_et_global_restreint(self):
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            now = datetime(2026, 11, 24, 5, 0, tzinfo=timezone.utc)
            date = now.date().isoformat()
            prod.sauver(cache/'sources_pmu'/f'programme_{date}.json', {'programme': [
                {'code': 'R1C1', 'date': date, 'depart': f'{date}T09:00:00+01:00'}]})
            plan = prod.planifier(cache, now, force=True)
            self.assertEqual(plan['mode'], 'PREPARATION_JOUR')
            self.assertFalse(plan['jalons_dus'])
            self.assertFalse(plan['global_du'])
            plan = prod.planifier(cache, now + timedelta(hours=1))
            self.assertEqual(plan['jalons_dus'][0]['phase'], 'H2')

    def test_vrai_cycle_deux_jours_avec_panne_cron_et_arrivee_ex_aequo(self):
        from pmu_geny.auto_v18 import BASE
        from pmu_geny.cycle_production import executer

        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            plan_path = cache/'plan.json'
            start = datetime(2026, 12, 1, tzinfo=timezone.utc)
            now = start
            retries = set()
            checkpoints = {}

            def pmu(url):
                relative = url.removeprefix(BASE).split('/')
                date = datetime.strptime(relative[0], '%d%m%Y').replace(tzinfo=timezone.utc)
                depart = date + timedelta(hours=9)
                if len(relative) > 1:
                    self.assertEqual(relative[1:], ['R2', 'C1', 'participants'])
                    ranks = {4: 1, 6: 1, 8: 3} if now >= depart else {}
                    return {'participants': [
                        {'numPmu': n, 'nom': f'Cheval {n}', 'statut': 'PARTANT',
                         'ordreArrivee': ranks.get(n), 'musique': '1a2a3a'}
                        for n in range(1, 9)]}
                final = now >= depart + timedelta(minutes=30)
                course = {'numOrdre': 1, 'heureDepart': int(depart.timestamp() * 1000),
                          'nombreDeclaresPartants': 8, 'specialite': 'TROT_ATTELE',
                          'libelle': 'Prix de recette', 'montantPrix': 18000, 'distance': 2800,
                          'arriveeDefinitive': final, 'ordreArrivee': [[6, 4], [8], [1]] if final else []}
                annulee = {**course, 'numOrdre': 2, 'statut': 'COURSE_ANNULEE',
                           'heureDepart': int((depart + timedelta(minutes=45)).timestamp() * 1000)}
                return {'programme': {'reunions': [{'numOfficiel': 2, 'pays': 'FRA',
                        'hippodrome': {'libelleLong': 'Chartres'}, 'courses': [course, annulee]}]}}

            with patch('pmu_geny.auto_v18.get_json', side_effect=pmu), patch(
                    'socket.socket.connect', side_effect=AssertionError('réseau interdit')):
                for tick in range(48 * 4):
                    now = start + timedelta(minutes=15 * tick)
                    if now.date() == start.date() and 6 <= now.hour < 12:
                        continue
                    plan = prod.planifier(cache, now)
                    if not plan['executer']:
                        continue
                    prod.sauver(plan_path, plan)
                    executer(cache, plan_path, lambda: now)
                    plan = resultats.rattraper_obligations(cache, plan_path, lambda: now)
                    if plan['mode'] == 'PREPARATION_JOUR':
                        continue
                    source = source_rows(cache, now=now)
                    engine = Mock(cache=cache)
                    engine.source.return_value = source
                    engine.metadata.return_value = {'Résultats & Analyse': {}}
                    rows = list(source['Résultats & Analyse'].values())
                    headers = ['course_key', 'reunion_pmu', 'rapprochement_statut',
                               'rapprochement_arrivee_statut', 'rapprochement_declenchement_utc',
                               'jalon_compare', 'arrivee_officielle_numeros', 'arrivee_verifiee_utc',
                               'statut_evaluation', 'matching_direct_pct', 'matching_ml_pct',
                               'motif_ml_non_evaluable', 'analyse_ecarts_podium']
                    grid = [[DISPLAY_NAMES.get(k, k) for k in headers],
                            *[[row.get(k, '') for k in headers] for row in rows]]
                    due = [item['reunion'] for item in plan['rapprochements_dus']]
                    if due and due[0] not in retries:
                        retries.update(due)
                        with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=grid[:1]):
                            with self.assertRaises(ErreurSynchronisation):
                                publier_plan(engine, plan)
                        prod.enregistrer_publication(cache, now, plan, False)
                        self.assertFalse(prod.lire(cache/'rapprochements'/f'{due[0]}.json').get('publication_sheets_utc'))
                        continue
                    with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=grid):
                        verified = publier_plan(engine, plan)
                    proof = prod.preuves_sheets(list(source['Courses & Prévisions'].values()), now)
                    prod.enregistrer_publication(cache, now, plan, True,
                                                sheets={**proof, 'rapprochements_verifies': sorted(verified)})
                    state = prod.lire(cache/'orchestration/production_etat.json')
                    if state.get('dernier_global_publie_utc'):
                        checkpoints[now.date().isoformat()] = state['dernier_global_publie_utc']

            self.assertEqual(len(retries), 2)
            self.assertEqual(len(checkpoints), 2)
            for i in range(2):
                day = (start + timedelta(days=i)).date().isoformat()
                meeting = prod.lire(cache/'rapprochements'/f'{day}_R2.json')
                self.assertEqual(meeting['statut'], 'COMPLET')
                self.assertEqual(meeting['courses']['R2C1']['podium'], [4, 6, 8])
                self.assertEqual(meeting['courses']['R2C2']['statut'], 'COURSE_ANNULEE')
                self.assertLess(prod.instant(meeting['declenchement_utc']),
                                prod.instant(meeting['publication_sheets_utc']))
                self.assertEqual(meeting['echeance'], f'{day}T09:30:00+00:00')
                for path in (cache/'pronostics').glob(f'{day}_R*.json'):
                    prediction = prod.lire(path)
                    if prediction.get('calcul_utc') and prediction.get('depart'):
                        self.assertLess(prod.instant(prediction['calcul_utc']), prod.instant(prediction['depart']))
            print('RECETTE_CYCLE_PYTHON_48H', sorted(retries), checkpoints)

    def test_le_jalon_prend_la_priorite_sur_le_cycle_global(self):
        from pmu_geny.cycle_production import executer

        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            plan_path = cache/'plan.json'
            now = datetime(2026, 11, 27, 10, tzinfo=timezone.utc)
            day = now.date().isoformat()
            meetings = [{'code': f'R{index+1}C1',
                         'depart': (now+timedelta(hours=index+3)).isoformat()} for index in range(3)]
            prod.sauver(cache/'sources_pmu'/f'programme_{day}.json',
                        {'date_controle_utc': now.isoformat(), 'programme': meetings})

            def acquisition(cache, date, selection, *args, actualiser_plan=None, **kwargs):
                self.assertEqual(selection, ['R1C1', 'R2C1', 'R3C1'])
                self.assertEqual(actualiser_plan(), selection)
                self.assertTrue(kwargs['prioritaire'])

            with patch('pmu_geny.cycle_production.run', side_effect=acquisition) as run:
                plan = prod.planifier(cache, now)
                self.assertTrue(plan['global_du'])
                self.assertEqual(plan['mode'], 'JALONS')
                prod.sauver(plan_path, plan)
                executer(cache, plan_path, lambda: now)
                self.assertEqual([call.args[1] for call in run.call_args_list], [day])
                self.assertEqual(prod.lire(plan_path)['mode'], 'JALONS')

    def test_rejeu_du_30_novembre_couvre_deux_reunions_et_reprend_une_ecriture_sheets(self):
        from pmu_geny.auto_v18 import BASE, programme_diagnostic
        from pmu_geny.cycle_ml_actif import entrainer
        from pmu_geny.cycle_production import executer
        from pmu_geny.moteur_sheets import SynchroniseurSheets
        from test_v26_chaine_offline import Response, SheetsSession

        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            plan_path = cache/'plan.json'
            day = '2026-11-30'
            first = datetime.fromisoformat(f'{day}T12:15:00+01:00')
            second = datetime.fromisoformat(f'{day}T13:55:00+01:00')
            now = datetime.fromisoformat(f'{day}T09:37:00+01:00')
            calls = []

            def course(depart):
                return {'numOrdre': 1, 'heureDepart': int(depart.timestamp()*1000), 'libelle': 'Prix test',
                        'nombreDeclaresPartants': 8, 'specialite': 'TROT_ATTELE',
                        'montantPrix': 18000, 'distance': 2700}

            programme = {'programme': {'reunions': [
                {'numOfficiel': n, 'pays': 'FRA', 'hippodrome': {'libelleLong': hip}, 'courses': [course(depart)]}
                for n, hip, depart in ((6, 'Nantes', first), (1, 'Vincennes', second))
            ]}}
            retenues, stats = programme_diagnostic(programme, day)
            self.assertEqual([(c['code'], c['priorite_metier']) for c in retenues], [('R6C1', 'P2'), ('R1C1', 'P1')])
            prod.sauver(cache/'sources_pmu'/f'programme_{day}.json',
                        {'programme': retenues, 'inventaire_reunions': stats['inventaire_reunions']})
            # Un modèle expérimental peut être chargé sans historique Geny sur les courses du jour.
            previous = '2026-11-29'
            prod.sauver(cache/'ml/instantanes'/f'{previous}_R1C1.json',
                        {'date': previous, 'code': 'R1C1', 'depart': f'{previous}T12:00:00+00:00',
                         'capture_utc': f'{previous}T10:00:00+00:00',
                         'chevaux': [{'numero': n, 'features': {'pmu_score_direct': n, 'age_ans': 5}}
                                     for n in range(1, 5)]})
            prod.sauver(cache/'arrivees'/f'{previous}_R1C1.json',
                        {'date': previous, 'course': 'R1C1', 'verifie_utc': f'{previous}T13:00:00+00:00',
                         'arrivee': [{'numero': n, 'rang': n} for n in (1, 2, 3)]})
            entrainer(cache, now-timedelta(minutes=30))
            np = set()

            def pmu(url):
                calls.append(url)
                if url == BASE + '30112026':
                    return programme
                self.assertTrue(url.endswith('/participants'))
                return {'participants': [
                    {'numPmu': n, 'nom': f'Cheval {n}', 'nonPartant': n in np,
                     'age': 5, 'sexe': 'HONGRES', 'gainsCarriere': n*10000, 'musique': '1a2a3a'}
                    for n in range(1, 9)]}

            tab = 'Courses & Prévisions'
            headers = ('course_key', 'numero', 'date_course', 'rncn', 'cheval', 'non_partant',
                       'top3_direct_rang', 'top3_direct_top3', 'top3_direct_utc',
                       'ml_rang', 'ml_top3', 'version_ml_utc')
            class Registre(SheetsSession):
                def post(self, url, **kwargs):
                    requests = kwargs['json'].get('requests', [])
                    if requests and not any('appendCells' in request for request in requests):
                        return Response({})
                    return super().post(url, **kwargs)

            session = Registre()
            session.tables[tab] = [list(headers)]
            session.tables['Résultats & Analyse'] = [['course_key']]
            engine = SynchroniseurSheets(cache, 'recette-quotidienne', session=session)

            def cycle(phase):
                plan = prod.planifier(cache, now)
                self.assertEqual(plan['selection'], ['R6C1', 'R1C1'])
                self.assertEqual({item['phase'] for item in plan['jalons_dus']}, {phase})
                prod.sauver(plan_path, plan)
                executer(cache, plan_path, lambda: now)
                return prod.lire(plan_path)

            def publication(plan, relire):
                with patch.object(engine, 'source', side_effect=lambda: source_rows(cache, now=now)):
                    publier_plan(engine, plan, now=now)
                if not relire:
                    return prod.enregistrer_publication(cache, now, plan, False)
                preuve = prod.preuves_sheets(engine.lire_courses(engine.metadata()), now)
                return prod.enregistrer_publication(cache, now, plan, True, sheets=preuve)

            with patch('pmu_geny.auto_v18.get_json', side_effect=pmu), patch(
                    'socket.socket.connect', side_effect=AssertionError('réseau interdit')):
                plan = cycle('H3')
                self.assertEqual(len(calls), 3)
                publication(plan, False)
                self.assertEqual(len(session.tables[tab]), 17)
                self.assertFalse((cache/'jalons/2026-11-30_R6C1.json').exists())
                writes = len(session.writes)
                now += timedelta(minutes=5)
                plan = cycle('H3')
                self.assertTrue(all('tentative_utc' in item for item in plan['jalons_dus']))
                self.assertEqual(len(calls), 4)
                h3 = publication(plan, True)['jalons_quotidiens']['jalons']['H3']
                self.assertEqual(h3['statut'], 'PUBLIE_EN_RETARD')
                self.assertEqual(len(session.writes), writes)
                self.assertEqual(len(session.tables[tab]), 17)

                key = f'{day}_R6C1'
                version_h3 = (cache/'jalons'/f'{key}.json').read_bytes()
                now = datetime.fromisoformat(f'{day}T10:15:00+01:00')
                np.add(1)
                plan = cycle('H2')
                report = publication(plan, True)
                self.assertEqual(report['jalons_quotidiens']['jalons']['H2']['statut'], 'PUBLIE_A_TEMPS')
                cert = prod.lire(cache/'jalons'/f'{key}.json')
                self.assertEqual(prod.lire(cache/cert['H2']['versions']['ml']['fichier'])['top3'][0]['numero'], 2)
                self.assertEqual(cert['H3'], json.loads(version_h3)['H3'])
                self.assertFalse(prod.planifier(cache, now)['jalons_dus'])
                now = datetime.fromisoformat(f'{day}T11:00:00+01:00')
                np.add(2)
                saved_h2 = (cache/'jalons'/f'{key}.json').read_bytes()
                # Le contrôle ultérieur des NP conserve les deux preuves de jalon.
                from pmu_geny.auto_v18 import run
                with patch('pmu_geny.contexte_meteo_v20.collecter_meteo', return_value='TEST'), patch(
                        'pmu_geny.sources_experts_v23.collecter', return_value='TEST'):
                    run(cache, day, [], 0, max_discoveries=0, now=now, production=True)
                self.assertEqual((cache/'jalons'/f'{key}.json').read_bytes(), saved_h2)
                direct = prod.lire(cache/'pronostics'/f'{key}_direct.json')
                self.assertEqual(direct['non_partants_confirmes'], [1, 2])
