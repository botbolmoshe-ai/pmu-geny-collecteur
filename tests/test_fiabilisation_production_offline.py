from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pmu_geny import auto_v18, cycle_production, echeances_production as prod
from pmu_geny import rapprochement_reunions as resultats
from pmu_geny.perimetre_production import perimetre_du_jour
from pmu_geny.supervision_sheets import REFERENTIEL, REFERENTIEL_DATES, REFERENTIEL_HEADERS, _publier_vue
from pmu_geny.sync_google_sheets import stabiliser_cles_courses, verifier_rapprochements_sheets


class ProductionTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.cache = Path(workspace.name)
        self.jour = '2026-11-29'
        self.premier = datetime(2026, 11, 29, 12, 30, tzinfo=timezone.utc)
        self.plan = self.cache/'plan.json'

    def creer_programme(self, *, append=(), deux_retenues=False):
        dernier = self.premier + timedelta(minutes=30)
        courses = [{'code': f'R16C{n}', 'depart': depart.isoformat(),
                    'top3_attendu': True, 'hippodrome': 'Reims'}
                   for n, depart in enumerate((self.premier, dernier), 1)]
        courses[1]['motif_selection'] = 'ALLOCATION_INFERIEURE_SEUIL_P2'
        prod.sauver(self.cache/'sources_pmu'/f'programme_{self.jour}.json', {
            'programme': courses if deux_retenues else courses[:1], 'inventaire_reunions': [*courses, *append],
            'date_controle_utc': (self.premier-timedelta(hours=4)).isoformat(),
        })

    def test_inventaire_plus_large_que_le_perimetre_predictif(self):
        self.creer_programme(append=[{'code': 'R1C3', 'top3_attendu': False}])
        rows = {row['cle']: row for row in perimetre_du_jour(
            self.cache, self.jour, self.premier-timedelta(minutes=1))}
        counts = Counter({stage: sum(bool(row[stage]) for row in rows.values())
                          for stage in ('decouverte', 'retenue', 'attendue', 'evaluation')})
        self.assertEqual(counts, Counter(decouverte=3, retenue=1, attendue=1, evaluation=0))
        self.assertIn('HORS_PERIMETRE_JALONS', rows[f'{self.jour}_R16C2']['motifs'])
        self.assertEqual(rows[f'{self.jour}_R1C3']['motifs'], ['HORS_PERIMETRE_JALONS'])

    def test_h2_repris_avant_depart_puis_ferme_sans_modifier_h3(self):
        self.creer_programme(deux_retenues=True)
        h3 = {'statut': 'PUBLIE_A_TEMPS', 'reference_utc': self.premier.isoformat(),
              'publication_utc': (self.premier-timedelta(hours=3, minutes=5)).isoformat()}
        path = self.cache/'jalons'/f'{self.jour}_R16C1.json'
        prod.sauver(path, {'H3': h3})
        archive = path.read_bytes()
        retard = self.premier - timedelta(minutes=2)
        self.assertEqual({j['phase'] for j in prod.planifier(self.cache, retard)['jalons_dus']}, {'H2'})
        plan = prod.planifier(self.cache, self.premier)
        self.assertEqual(plan['selection'], ['R16C2'])
        prod.enregistrer_publication(self.cache, self.premier, plan, False)
        cert = prod.lire(self.cache/'jalons/jours'/f'{self.jour}.json')['jalons']
        self.assertEqual(cert['H2']['courses_a_reprendre'], ['R16C2'])
        self.assertEqual(cert['H2']['courses_sans_preuve'], ['R16C1', 'R16C2'])
        self.assertEqual(path.read_bytes(), archive)

    def test_reprise_partielle_ne_recalcule_pas_une_course_deja_figee(self):
        self.creer_programme(deux_retenues=True)
        now = self.premier - timedelta(hours=2)
        path = self.cache/'jalons'/f'{self.jour}_R16C1.json'
        prod.sauver(path, {'H2': {'statut': 'PUBLIE_A_TEMPS',
                                 'reference_utc': self.premier.isoformat(),
                                 'publication_utc': now.isoformat()}})
        self.assertEqual(prod.planifier(self.cache, now)['selection'], ['R16C2'])

    def test_preparation_replanifie_le_jalon_revele_par_le_programme(self):
        now = self.premier - timedelta(hours=3)
        prod.sauver(self.plan, {'mode': 'PREPARATION_JOUR', 'global_du': False,
                               'date_preparation': self.jour, 'rapprochements_dus': []})

        def acquisition(cache, day, selection, *args, **kwargs):
            if kwargs.get('preparation_seule'):
                self.creer_programme(deux_retenues=True)
                return {'statut': 'COURSES_DISPONIBLES', 'partants_a_reprendre': []}
            self.assertEqual(kwargs['actualiser_plan'](), ['R16C1', 'R16C2'])
            return {}

        with patch.object(cycle_production, 'run', side_effect=acquisition) as acquisition:
            cycle_production.executer(self.cache, self.plan, lambda: now)
        self.assertEqual(acquisition.call_count, 2)
        self.assertEqual(prod.lire(self.plan)['mode'], 'JALONS')
        self.assertEqual({item['phase'] for item in prod.lire(self.plan)['jalons_dus']}, {'H3'})

    def test_aucune_prevision_si_pmu_annonce_une_course_deja_terminee(self):
        now = self.premier - timedelta(minutes=1)
        self.creer_programme()
        race = {'numOrdre': 1, 'heureDepart': int(self.premier.timestamp()*1000),
                'nombreDeclaresPartants': 8, 'libelle': 'Prix de Reims', 'distance': 2600,
                'specialite': 'TROT_ATTELE', 'montantPrix': 18000, 'statut': 'FIN_COURSE'}
        pmu = {'programme': {'reunions': [{'numOfficiel': 16, 'pays': 'FRA',
                'hippodrome': {'libelleLong': 'Reims'}, 'courses': [race]}]}}
        version = self.cache/'pronostics'/f'{self.jour}_R16C1_direct.json'
        prod.sauver(version, {'calcul_utc': (now-timedelta(hours=1)).isoformat()})
        frozen = version.read_bytes()
        with patch.object(auto_v18, 'get_json', return_value=pmu) as api:
            auto_v18.run(self.cache, self.jour, [], 0, max_discoveries=0, now=now,
                         production=True, clock=lambda: now)
        api.assert_called_once()
        self.assertEqual(version.read_bytes(), frozen)

    def test_h30_survit_a_une_interruption_de_plus_de_36_heures(self):
        self.creer_programme()
        # Le programme a été prévu à J-1 et aucun runner ne tourne le jour J.
        resultats.suivre_rapprochements(self.cache, self.premier - timedelta(days=1))
        now = self.premier + timedelta(days=3)
        due, = resultats.planifier_rapprochements(self.cache, now)
        self.assertEqual(due['reunion'], f'{self.jour}_R16')
        self.assertEqual(due['echeance'], (self.premier+timedelta(hours=1)).isoformat())
        record = self.cache/'rapprochements'/f'{self.jour}_R16.json'
        prod.sauver(record, {'statut': 'COMPLET', 'inventaire_pmu_verifie': True,
                            'publication_sheets_utc': now.isoformat(),
                            'courses': {'R16C1': {}, 'R16C2': {}}})
        self.assertEqual(resultats.planifier_rapprochements(self.cache, now), [])
        self.assertEqual(resultats.suivre_rapprochements(self.cache, now), {})

    def test_preuve_partielle_sheets_n_interdit_pas_une_reunion_conforme(self):
        good, bad = (f'{self.jour}_{r}' for r in ('R16', 'R5'))
        for reunion, code in ((good, 'R16C1'), (bad, 'R5C1')):
            prod.sauver(self.cache/'rapprochements'/f'{reunion}.json',
                        {'courses': {code: {'statut': 'ARRIVEE_OFFICIELLE'}}})
        scope = {code: {'rncn': code, 'reunion_pmu': reunion}
                 for reunion, code in ((good, 'R16C1'), (bad, 'R5C1'))}
        engine = Mock(cache=self.cache)
        engine.metadata.return_value = {'Résultats & Analyse': {}}
        erreurs = {}
        with patch('pmu_geny.sync_google_sheets.lire_feuille_complete',
                   return_value=[['course_key', 'reunion_pmu'], ['R16C1', good]]) as lire:
            verified = verifier_rapprochements_sheets(engine, 'Résultats & Analyse',
                                                       {good, bad}, scope, erreurs=erreurs)
        lire.assert_called_once()
        self.assertEqual(verified, {good})
        self.assertEqual(set(erreurs), {bad})
        now = self.premier + timedelta(hours=5)
        plan = {'mode': 'RAPPROCHEMENT', 'date': self.jour,
                'rapprochements_dus': [{'reunion': reunion, 'date': self.jour} for reunion in (good, bad)]}
        prod.enregistrer_publication(self.cache, now, plan, False, sheets={
            'lecture_utc': now.isoformat(), 'publications': {'Résultats & Analyse': True},
            'rapprochements_verifies': list(verified), 'erreurs_rapprochements': erreurs})
        self.assertIn('publication_sheets_utc', prod.lire(self.cache/'rapprochements'/f'{good}.json'))
        self.assertNotIn('publication_sheets_utc', prod.lire(self.cache/'rapprochements'/f'{bad}.json'))

    def test_alias_hippodrome_conserve_la_cle_deja_publiee(self):
        old = f'{self.jour}|REIMS|R16C1'
        new = f'{self.jour}|REIMS LA NEUVILLETTE|R16C1'
        original = {new: {'course_key': new}}
        self.assertEqual(stabiliser_cles_courses([{'course_key': old}], original),
                         {old: {'course_key': old}})
        participation = {'course_key': new, 'numero': 2}
        self.assertEqual(stabiliser_cles_courses([{'course_key': old}], {f'{new}|2': participation},
                         participations=True), {f'{old}|2': {**participation, 'course_key': old}})
        with self.assertRaisesRegex(ValueError, 'CLES_REGISTRE_PMU_AMBIGUES'):
            stabiliser_cles_courses([{'course_key': old}, {'course_key': new}], original)

    def test_referentiel_ajoute_les_colonnes_sans_modifier_une_ligne_cheval(self):
        engine = Mock(base='https://sheets.invalid')
        props = {'sheetId': 9, 'gridProperties': {'rowCount': 50, 'columnCount': 18}}
        horse = ['Cheval', 'geny:42', '', '', 'Nom conservé']
        old = [list(REFERENTIEL_HEADERS[:18]), horse]
        rows = [list(REFERENTIEL_HEADERS), horse]
        with patch('pmu_geny.sync_google_sheets.lire_feuille_complete', return_value=rows):
            _publier_vue(engine, REFERENTIEL, rows, props, REFERENTIEL_DATES, previous=old)
        self.assertEqual(engine.session.post.call_count, 2)
        self.assertEqual(props['gridProperties']['columnCount'], len(REFERENTIEL_HEADERS))
        data = engine.session.post.call_args.kwargs['json']['data'][0]
        self.assertEqual(data['values'][1], horse + [''] * (len(REFERENTIEL_HEADERS) - len(horse)))
