import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from pmu_geny import historiques_incrementaux as inc
from pmu_geny.moteur_sheets import SynchroniseurSheets
from pmu_geny.resultats_v18 import enregistrer_resultats
from pmu_geny.sorties_pmu import (ATTENTE, CONFIRME, ECART, charger, chemin_preuve,
                                  performances_officielles, projeter, rapprocher_geny, reprendre_archives,
                                  reprise_archivee_a_publier)
from pmu_geny.sync_google_sheets import (SHEET_TABS, plan_sheet, publier_plan,
                                        reconcilier_cles_historiques, source_rows)
from test_v26_chaine_offline import Response, SheetsSession


class SortiesPMU(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        self.day = '2026-12-03'
        self.stamp = datetime(2026, 12, 3, 17, tzinfo=timezone.utc)
        self.course = {'date': self.day, 'code': 'R1C3', 'hippodrome': 'PARIS VINCENNES',
                       'depart': self.day + 'T13:00:00+00:00', 'distance_m': 2175,
                       'discipline': 'TROT_MONTE', 'nombre_declares': 6,
                       'podium_definitif_pmu': [1, 2, 3]}
        self.race = self.day + '_R1C3'
        self.geny = {'id': '123456', 'nom': 'Test', 'url_geny': 'https://www.geny.com/cheval/123456-test'}
        self.doc = {'statut': 'COMPLET', 'identifiant_cheval': '123456', 'nom': 'Test',
                    'source_url': self.geny['url_geny'], 'extrait_utc': '2026-12-02T18:00:00+00:00',
                    'nombre_annonce_geny': 0, 'nombre_extrait': 0, 'performances': []}
        self.carriere = self.cache / 'historiques/123456/historique_geny.json'
        inc.ecrire(self.carriere, self.doc)
        inc.ecrire(self.cache / 'etat_persistant.json', {'chevaux': {'123456': {
            'id': '123456', 'nom': 'Test', 'statut': 'COMPLET'}}})
        self.raw = {'participants': [
            {'numPmu': n, 'nom': 'Test' if n == 1 else f'Cheval {n}',
             'idCheval': f'PMU-{n}', 'statut': 'PARTANT', 'ordreArrivee': n}
            for n in range(1, 4)
        ] + [
            {'numPmu': 4, 'nom': 'Test', 'idCheval': 'PMU-4', 'statut': 'NON_PARTANT'},
            {'numPmu': 5, 'nom': 'Autre', 'idCheval': 'PMU-5', 'statut': 'PARTANT'},
            {'numPmu': 6, 'nom': 'Dernier', 'idCheval': 'PMU-6', 'statut': 'PARTANT',
             'incident': 'DISQUALIFIE_POUR_ALLURE_IRREGULIERE'},
        ]}
        journal = self.cache / 'etat_persistant.json'
        state = inc.lire(journal)
        for ident, nom in (('123457', 'Autre'), ('123458', 'Dernier')):
            inc.ecrire(self.cache / 'historiques' / ident / 'historique_geny.json',
                       {**self.doc, 'identifiant_cheval': ident, 'nom': nom,
                        'source_url': f'https://www.geny.com/cheval/{ident}'})
            state['chevaux'][ident] = {'id': ident, 'nom': nom, 'statut': 'COMPLET'}
        inc.ecrire(journal, state)

    def w01(self, stamp=None):
        return enregistrer_resultats(self.cache, self.course, self.raw, observe=stamp or self.stamp)

    def test_arrivee_definitive_et_rejeu(self):
        self.assertEqual(self.w01(), 'ARRIVEE_ENREGISTREE')
        path = self.cache / 'sorties_pmu' / f'{self.race}.json'
        before = path.read_bytes()
        self.assertEqual(self.w01(self.stamp.replace(hour=18)), 'ARRIVEE_DEJA_ENREGISTREE')
        self.assertEqual(path.read_bytes(), before)
        rows = list(charger(self.cache))
        self.assertEqual([(r['numero'], r['rang'], r['statut']) for r in rows],
                         [(1, 1, None), (2, 2, None), (3, 3, None), (5, None, None), (6, None, 'Dai')])
        self.assertEqual({r['nombre_partants_effectifs'] for r in rows}, {5})
        self.assertEqual(inc.lire(self.carriere), self.doc)
        projection = projeter(self.cache, rows)
        self.assertEqual({r['discipline'] for r in projection.values()}, {'Monté'})
        self.assertEqual(projection[f'PMU|{self.race}|PMU-2']['identifiant_cheval'], 'PMU:PMU-2')

    def test_pmu_enrichit_sortie_et_rejeu_sur_meme_cle(self):
        item = self.raw['participants'][0]
        self.course.update(allocation_eur=54000, parametres_pmu={
            'typeDepart': 'AUTOSTART', 'parcours': 'GRANDE PISTE',
            'corde': 'CORDE_GAUCHE', 'conditions': 'Course D'})
        self.w01()
        item.update(driver='M. Dupont', deferre='DEFERRE_ANTERIEURS_POSTERIEURS',
                    reductionKilometrique=72100, handicapDistance=2175)
        self.w01(self.stamp.replace(hour=18))
        key = f'PMU|{self.race}|PMU-1'
        rows = projeter(self.cache, charger(self.cache))
        row = rows[key]
        self.assertEqual(len(rows), 5)
        self.assertEqual(row['chrono'], "1'12''1")
        self.assertEqual(row['chrono_geny_sec_km'], 72.1)
        self.assertEqual(row['driver_geny'], 'M. Dupont')
        self.assertEqual(row['ferrure'], 'D4')
        self.assertEqual(row['depart_geny'], 'Auto')
        self.assertEqual(row['piste_geny'], 'GP')
        self.assertEqual(row['corde_geny'], 'G')
        self.assertEqual(row['allocation_geny_eur'], 54000)
        self.assertEqual(row['categorie_geny'], 'D')
        self.assertNotIn('chrono', rows[f'PMU|{self.race}|PMU-6'])
        self.assertEqual(row['statut_verification'], ATTENTE)
        headers = list(row)
        old = {**row, 'chrono': "1'12''2", 'driver_geny': 'Autre', 'ferrure': 'F'}
        _, changes, adds = plan_sheet(headers, [old], {key: row}, SHEET_TABS[1])
        self.assertEqual(adds, [])
        self.assertFalse(any(headers[c-1] in ('chrono', 'ferrure', 'driver_geny') for _, c, _ in changes))

    def test_complement_archive_identite_capture_et_prudence_chrono(self):
        self.w01()
        inc.ecrire(self.cache / 'sources_pmu' / f'programme_{self.day}.json', {
            'programme': [{**self.course, 'allocation_eur': 60000,
                           'parametres_pmu': {'typeDepart': 'VOLTE'}}]})
        profile = {'date': self.day, 'course': self.course['code'],
                   'source': 'PMU_API_PARTICIPANTS', 'capture_utc': self.course['depart'],
                   'chevaux': {'1': {'id_pmu': 'PMU-1', 'nom': 'Test', 'statut_np': 'PARTANT',
                                    'driver_jockey': 'M. Dupont', 'ferrure': 'DP'},
                               '2': {'id_pmu': 'ERREUR', 'nom': 'Cheval 2',
                                     'statut_np': 'PARTANT', 'driver_jockey': 'Autre'}}}
        path = self.cache / 'partants_actuels' / f'{self.race}.json'
        inc.ecrire(path, profile)
        rows = projeter(self.cache, charger(self.cache))
        row = rows[f'PMU|{self.race}|PMU-1']
        self.assertEqual(row['driver_geny'], 'M. Dupont')
        self.assertEqual(row['ferrure'], 'DP')
        self.assertEqual(row['depart_geny'], 'Volté')
        self.assertEqual(row['allocation_geny_eur'], 60000)
        self.assertNotIn('chrono', row)
        self.assertNotIn('driver_geny', rows[f'PMU|{self.race}|PMU-2'])
        inc.ecrire(path, {**profile, 'capture_utc': self.stamp.replace(hour=19).isoformat()})
        self.assertNotIn('driver_geny', projeter(self.cache, charger(self.cache))[f'PMU|{self.race}|PMU-1'])

    def test_publication_historique_avec_rapprochement_pendant_jalons(self):
        self.w01()
        courses, historique, resultats = SHEET_TABS
        reunion = f'{self.day}_R1'
        rapport = {'date_course': self.day, 'rncn': 'R1C3', 'reunion_pmu': reunion,
                   'rapprochement_arrivee_statut': 'ARRIVEE_OFFICIELLE'}
        plan = {'mode': 'JALONS', 'date': self.day, 'selection': ['R1C3'],
                'rapprochements_dus': [{'reunion': reunion}]}
        engine = MagicMock(cache=self.cache)
        engine.source.return_value = {courses: {}, historique: projeter(self.cache, charger(self.cache)),
                                      resultats: {'course': rapport}}

        with patch('pmu_geny.sync_google_sheets.verifier_rapprochements_sheets', return_value={reunion}):
            self.assertEqual(publier_plan(engine, plan), {reunion})
            expected = f'PMU|{self.race}|PMU-2'
            publication = next(call.args[0][historique] for call in engine.synchroniser_tables.call_args_list
                               if historique in call.args[0])
            self.assertEqual(publication[expected]['classement'], '2')

            def refuser(tables, **kwargs):
                if historique in tables:
                    raise ValueError('Écriture indisponible')

            engine.synchroniser_tables.side_effect = refuser
            publications, erreurs = {}, {}
            self.assertEqual(publier_plan(engine, plan, publications=publications,
                                          erreurs_rapprochements=erreurs), set())
            self.assertFalse(publications[historique])
            self.assertIn(reunion, erreurs)

    def test_preuve_individuelle_relecture_sheets_et_ecart_cible(self):
        from pmu_geny.sorties_pmu import (confirmer_lectures_sheets, couverture_collecte,
                                          lire_sorties_pour_collecte)
        self.w01()
        arrivee = inc.instant(self.course['depart'])
        maintenant = self.stamp + timedelta(minutes=5)
        cles = projeter(self.cache, charger(self.cache))
        cle = f'PMU|{self.race}|PMU-1'
        def statut(numero='1', participant=None, ident='123456'):
            rows = lire_sorties_pour_collecte(self.cache, self.race, maintenant, arrivee)
            return couverture_collecte(self.cache, self.race, rows.get(numero),
                                        participant or {'nom': 'Test', 'id_pmu': 'PMU-1'},
                                        ident, maintenant)
        self.assertEqual(statut(), 'A_PUBLIER_PMU')
        confirmer_lectures_sheets(self.cache, cles.values(), [{**cles[cle], 'classement': 2}])
        self.assertEqual(statut(), 'A_PUBLIER_PMU')
        confirmer_lectures_sheets(self.cache, cles.values(), cles.values())
        self.assertEqual(statut(), 'RELUE_SHEETS')
        self.assertEqual(statut(participant={'nom': 'Test', 'id_pmu': 'PMU-4'}), '')
        self.assertEqual(statut(numero='6', participant={'nom': 'Dernier', 'id_pmu': 'PMU-6'},
                                ident='123458'), 'RELUE_SHEETS')
        self.assertEqual(statut(numero='5', participant={'nom': 'Autre', 'id_pmu': 'PMU-5'},
                                ident='123457'), '')
        sortie = next(row for row in charger(self.cache) if row['cle'] == cle)
        inc.ecrire(chemin_preuve(self.cache, sortie), {'observations': [{
            'cle_sortie_pmu': cle, 'verifie_utc': self.stamp.isoformat(), 'motif': 'Rang différent'}]})
        self.assertEqual(statut(), 'ECART')

    def test_statut_pmu_confirme_et_compatibilite_ancien_libelle(self):
        from pmu_geny.sorties_pmu import (ATTENTE_LEGACY, confirmer_lectures_sheets,
                                          couverture_collecte, lire_sorties_pour_collecte)
        self.w01()
        cles = projeter(self.cache, charger(self.cache))
        cle = f'PMU|{self.race}|PMU-1'
        self.assertEqual(cles[cle]['statut_verification'], 'PMU confirmé')
        arrivee = inc.instant(self.course['depart'])
        maintenant = self.stamp + timedelta(minutes=5)
        def statut():
            rows = lire_sorties_pour_collecte(self.cache, self.race, maintenant, arrivee)
            return couverture_collecte(self.cache, self.race, rows['1'],
                                        {'nom': 'Test', 'id_pmu': 'PMU-1'}, '123456', maintenant)
        self.assertEqual(statut(), 'A_PUBLIER_PMU')
        confirmer_lectures_sheets(self.cache, cles.values(),
                                  [{**cles[cle], 'statut_verification': ECART}])
        self.assertEqual(statut(), 'A_PUBLIER_PMU')
        confirmer_lectures_sheets(self.cache, cles.values(),
                                  [{**cles[cle], 'statut_verification': ATTENTE_LEGACY}])
        self.assertEqual(statut(), 'RELUE_SHEETS')

    def test_forme_ml_fusionne_pmu_et_geny_sans_fuite_ni_doublon(self):
        from pmu_geny.liaison_chevaux_v22 import etablir
        from pmu_geny.ml_v19 import features

        self.w01()
        ancienne = {'date': '2026-12-01', 'hippodrome': 'Vincennes', 'discipline': 'Monté',
                    'distance_m': 2175, 'classement': '5'}
        inc.ecrire(self.carriere, {**self.doc, 'performances': [ancienne]})
        course = {**self.course, 'date': '2026-12-04', 'code': 'R1C1',
                  'hippodrome': 'HIPPODROME DE PARIS-VINCENNES',
                  'depart': '2026-12-04T13:00:00+00:00'}
        participants = [{'numero': 1, 'nom': 'Test', 'id_pmu': 'PMU-1'}]

        def historique(observation):
            return etablir(self.cache, course, participants, observation=observation,
                           secours_pmu=True)['1']['historique']

        self.assertEqual(historique(self.stamp - timedelta(seconds=1))['performances'], [ancienne])
        observation = self.stamp + timedelta(hours=12)
        fusion = historique(observation)
        self.assertEqual([p['classement'] for p in fusion['performances']], ['1', '5'])
        self.assertEqual(fusion['performances'][0]['course_pmu'], self.race)
        forme = features(participants[0], fusion, course)
        self.assertEqual(forme['jours_repos'], 1)
        self.assertEqual(forme['aptitude_hippodrome'], 0.5)

        confirmee = {**ancienne, 'date': self.day, 'classement': '1', 'ferrure': 'D4'}
        inc.ecrire(self.carriere, {**self.doc, 'extrait_utc': observation.isoformat(),
                                  'performances': [confirmee, ancienne]})
        self.assertEqual(historique(observation)['performances'], [confirmee, ancienne])

    def test_preuve_podium_et_liste_incomplete(self):
        self.course['podium_definitif_pmu'] = []
        self.assertEqual(self.w01(), 'ARRIVEE_NON_VERIFIEE')
        self.assertEqual(list(charger(self.cache)), [])
        self.course['podium_definitif_pmu'] = [1, 2, 3]
        self.raw['participants'].pop()
        self.assertEqual(self.w01(), 'ARRIVEE_ENREGISTREE')
        self.assertEqual({r['nombre_partants_effectifs'] for r in charger(self.cache)}, {None})

    def test_reprise_archivee_rejouable_et_publiee_apres_echec(self):
        self.w01()
        (self.cache / 'sorties_pmu' / f'{self.race}.json').unlink()
        inc.ecrire(self.cache / 'partants_actuels' / f'{self.race}.json', {
            'date': self.day, 'course': 'R1C3', 'source': 'PMU_API_PARTICIPANTS',
            'capture_utc': (self.stamp + timedelta(minutes=5)).isoformat(),
            'chevaux': {'1': {'id_pmu': 'PMU-1', 'nom': 'Test', 'statut_np': 'PARTANT'},
                        '2': {'id_pmu': 'PMU-2', 'nom': 'Homonyme', 'statut_np': 'PARTANT'},
                        '6': {'id_pmu': 'PMU-6', 'nom': 'Dernier', 'statut_np': 'PARTANT'}},
        })
        now = self.stamp + timedelta(days=1)
        with patch('pmu_geny.sync_google_sheets.course_info', return_value=self.course):
            self.assertEqual(reprendre_archives(self.cache, now), 2)
            self.assertEqual(reprendre_archives(self.cache, now), 0)
        identites = {('PMU-1', 'TEST'), ('PMU-6', 'DERNIER')}
        self.assertFalse(performances_officielles(self.cache, identites, self.stamp))
        lignes = performances_officielles(self.cache, identites, now)
        self.assertEqual({ident: rows[0]['classement'] for ident, rows in lignes.items()},
                         {('PMU-1', 'TEST'): '1', ('PMU-6', 'DERNIER'): 'Dai'})

        courses, historique, resultats = SHEET_TABS
        engine = MagicMock(cache=self.cache)
        engine.source.return_value = {courses: {}, historique: projeter(self.cache, charger(self.cache)),
                                      resultats: {}}
        plan = {'mode': 'GLOBAL', 'date': now.date().isoformat()}
        engine.synchroniser_tables.side_effect = [None, None, ValueError('indisponible')]
        publier_plan(engine, plan, publications={})
        self.assertEqual(len(reprise_archivee_a_publier(self.cache)), 2)
        engine.synchroniser_tables.side_effect = None
        publier_plan(engine, plan)
        self.assertFalse(reprise_archivee_a_publier(self.cache))

    def test_lecture_existante_publie_sur_la_meme_cle_et_conserve_les_ecarts(self):
        self.w01()
        sortie = next(charger(self.cache))
        key = sortie['cle']
        pending = projeter(self.cache, [sortie])[key]
        self.assertEqual(pending['statut_verification'], ATTENTE)
        inc.ecrire(self.cache / 'partants_actuels' / f'{self.race}.json',
                   {'chevaux': {'1': {'nom': 'Test', 'id_pmu': 'PMU-1', 'statut_np': 'PARTANT'}}})
        perf = {'date': self.day, 'hippodrome': 'Vincennes', 'discipline': 'Monté',
                'distance_m': '2175', 'classement': '2', 'chrono': "1'13''0"}

        def lire_geny(row, stamp):
            # Une preuve partielle déjà archivée reste exploitable pendant la transition.
            document = {**self.doc, 'performances': [row], 'extrait_utc': stamp,
                        'nombre_annonce_geny': 2, 'nombre_extrait': 1}
            from pmu_geny.historiques_partiels import conserver
            dossier = self.cache / 'ancienne_capture'
            inc.ecrire(dossier/'historique_geny.json', document)
            cheval = {'id': '123456', 'nom': 'Test'}
            rapport = {'geny': self.geny, 'statut': 'PARTIEL_HISTORIQUE',
                       'identite_verifiee': True, 'dossier': str(dossier)}
            self.assertTrue(conserver(self.cache, cheval, rapport))
            capture = inc.lire(self.cache/'historiques_partiels/123456/historique_geny.json')
            rapprocher_geny(self.cache, [sortie], self.geny, capture, id_pmu='PMU-1')

        lire_geny(perf, '2026-12-03T18:00:00+00:00')
        tab = SHEET_TABS[1]
        rows = source_rows(self.cache)[tab]
        self.assertEqual(rows[key]['statut_verification'], ECART)
        self.assertEqual(rows[key]['classement'], '1')
        self.assertEqual(len([r for r in rows.values() if r['identifiant_cheval'] == '123456']), 1)

        lire_geny({**perf, 'classement': '1'}, '2026-12-03T19:00:00+00:00')
        rows = source_rows(self.cache)[tab]
        self.assertEqual(rows[key]['statut_verification'], CONFIRME)
        self.assertEqual(len([r for r in rows.values() if r['identifiant_cheval'] == '123456']), 1)
        self.assertEqual(len(inc.lire(chemin_preuve(self.cache, sortie))['observations']), 2)
        self.assertEqual(inc.lire(self.carriere), self.doc)

        for prior in (pending, {**pending, 'cle_performance': 'ancienne', 'cle_sortie_pmu': ''}):
            incoming = reconcilier_cles_historiques([prior], {key: rows[key]})
            self.assertEqual(list(incoming), [prior['cle_performance']])
            _, updates, appends = plan_sheet(list(prior), [prior], incoming, tab)
            self.assertTrue(updates)
            self.assertEqual(appends, [])

        class RegistreLocal(SheetsSession):
            def post(self, url, **kwargs):
                requests = kwargs['json'].get('requests')
                if requests and all('appendDimension' in r or 'repeatCell' in r for r in requests):
                    return Response({})
                return super().post(url, **kwargs)

        session = RegistreLocal()
        session.tables[tab] = [[name for name in pending if name not in (
            'cle_sortie_pmu', 'statut_verification', 'source_sortie_pmu', 'sortie_geny_verifiee_utc')] + ['rncn']]
        engine = SynchroniseurSheets(self.cache, 'recette-sorties-pmu', session=session)
        with patch.dict('os.environ', {'PMU_SHEETS_LOCK_DIR': str(self.cache),
                                       'PMU_SHEETS_CONTROLES': str(self.cache / 'controles.jsonl')}):
            first = engine.synchroniser_tables({tab: {key: pending}}, scope='RAPPROCHEMENT', lot=True)
            second = engine.synchroniser_tables({tab: {key: rows[key]}}, scope='LOT_GENY', lot=True)
        headers, values = session.tables[tab]
        self.assertIn('rncn', headers)
        self.assertEqual(dict(zip(headers, values))['statut_verification'], CONFIRME)
        self.assertEqual(first[tab]['lignes_ajoutees'], 1)
        self.assertEqual(second[tab]['lignes_ajoutees'], 0)
        preuve = inc.lire(self.cache / 'sorties_pmu_sheets' / f'{self.race}.json')
        self.assertEqual(preuve[key]['classement'], '1')
        self.assertFalse(preuve[key]['ecart'])


class PrioriteArchivesSortiesPMU(unittest.TestCase):
    def test_sortie_archivee_publiee_et_neutralisee_seulement_si_relue(self):
        from pmu_geny.sorties_pmu import (LECTURES_SHEETS, preuve_archive_pour_partant,
                                          proposer_reprise_partants, reprise_archivee_a_publier)

        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier)
            now = datetime.fromisoformat('2026-12-16T06:05:45+00:00')
            course = '2026-12-05_R1C5'
            cle = f'PMU|{course}|PMU-1'
            source = 'https://online.turfinfo.api.pmu.fr/rest/client/7/programme/05122026/R1/C5/participants'
            archive = {'course': course, 'date': '2026-12-05', 'depart': '2026-12-05T13:00:00+00:00',
                       'discipline': 'TROT_ATTELE', 'hippodrome': 'Vincennes', 'verifie_utc': '2026-12-05T13:20:00+00:00', 'source': source, 'sorties': [
                           {'cle': cle, 'numero': 1, 'nom': 'Test', 'id_pmu': 'PMU-1',
                            'id_geny': '123456', 'rang': 5, 'distance_m': 2700}
                       ]}
            inc.ecrire(cache/'sorties_pmu'/f'{course}.json', archive)
            h = {'id': '123456', 'id_pmu': 'PMU-1', 'nom': 'Test',
                 'historique_complet_au_utc': '2026-11-26T14:00:00+00:00',
                 'derniere_performance_date': '2026-11-23',
                 'derniere_course_officielle_utc': archive['depart'],
                 'depart_a_venir_utc': '2026-12-17T13:00:00+00:00',
                 'motif_actualisation': 'PUBLICATION_GENY_EN_ATTENTE'}
            inc.ecrire(cache/inc.QUEUE, {'chevaux': {'123456': h}})
            self.assertEqual(preuve_archive_pour_partant(cache, h, now, {}), (course, cle, 'A_PUBLIER_PMU'))
            self.assertEqual(inc.actualisation_requise(h, now), 'PUBLICATION_GENY_EN_ATTENTE')
            self.assertEqual(proposer_reprise_partants(cache, now), 1)
            self.assertEqual(proposer_reprise_partants(cache, now), 0)
            self.assertEqual(reprise_archivee_a_publier(cache), {cle})
            self.assertIsNone(preuve_archive_pour_partant(cache, {**h, 'id': '222222'}, now, {}))
            self.assertIsNone(preuve_archive_pour_partant(cache, {**h, 'nom': 'Autre cheval'}, now, {}))
            proof = {'id_pmu': 'PMU-1', 'nom': 'TEST', 'classement': '5', 'source': source, 'ecart': False}
            inc.ecrire(cache/LECTURES_SHEETS/f'{course}.json', {cle: proof})
            self.assertEqual(preuve_archive_pour_partant(cache, h, now, {}), (course, cle, 'RELUE_SHEETS'))
            self.assertEqual(inc.actualisation_requise({**h, 'couverture_derniere_sortie_pmu': 'RELUE_SHEETS'}, now), '')
            inc.ecrire(cache/LECTURES_SHEETS/f'{course}.json', {cle: {**proof, 'ecart': True}})
            self.assertEqual(preuve_archive_pour_partant(cache, h, now, {}), (course, cle, 'ECART'))
