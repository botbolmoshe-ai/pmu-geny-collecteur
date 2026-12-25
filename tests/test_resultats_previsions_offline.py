"""Synthèse pré-course sur la même clé que l'arrivée, sans évaluation anticipée."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from pmu_geny.ml_v19 import save
from pmu_geny.sync_google_sheets import (PREVISIONS_EN_ATTENTE, SHEET_TABS,
                                         plan_sheet, publier_plan, source_rows)


class ResultatsPrevisions(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.day, self.code = '2026-12-25', 'R1C1'
        self.key = f'{self.day}_{self.code}'
        self.depart = datetime(2026, 12, 25, 16, tzinfo=timezone.utc)
        self.now = self.depart - timedelta(hours=2)
        self.course = {'date': self.day, 'code': self.code, 'hippodrome': 'Vincennes',
                       'depart': self.depart.isoformat(), 'discipline': 'TROT_ATTELE'}
        save(self.cache/'sources_pmu'/f'programme_{self.day}.json', {'programme':[self.course]})
        save(self.cache/'partants_actuels'/f'{self.key}.json', {'chevaux':{
            str(n): {'nom': f'CHEVAL {n}', 'statut_np': 'PARTANT'} for n in range(1,7)}})
        self.direct = self.cache/'pronostics'/f'{self.key}_direct.json'
        self.ml = self.cache/'pronostics'/f'{self.key}_ml_latest.json'

    def prediction(self, nums, when=None):
        return {'date': self.day, 'course': self.code, 'depart': self.depart.isoformat(),
                'calcul_utc': (when or self.now).isoformat(),
                'top3': [{'numero': n} for n in nums]}

    def test_prevision_puis_arrivee_meme_cle_sans_score_anticipe(self):
        save(self.direct, self.prediction([3,1,2]))
        save(self.ml, self.prediction([4,3,5]))
        report, = source_rows(self.cache, now=self.now)[SHEET_TABS[2]].values()
        self.assertEqual(report['statut_evaluation'], PREVISIONS_EN_ATTENTE)
        self.assertEqual(report['top3_direct_numeros'], '3,1,2')
        self.assertEqual(report['top3_ml_noms'], 'CHEVAL 4 · CHEVAL 3 · CHEVAL 5')
        self.assertEqual(report['gagnant_direct_numero'], 3)
        for field in ('score_direct', 'score_ml', 'matching_direct_pct', 'matching_ml_pct',
                      'arrivee_officielle_numeros', 'gagnant_direct_verdict'):
            self.assertNotIn(field, report)
        headers, _, append = plan_sheet(list(report), [], {'k':report}, SHEET_TABS[2])
        self.assertEqual(len(append), 1)
        self.assertEqual(plan_sheet(headers, [report], {'k':report}, SHEET_TABS[2])[1:], ([], []))
        self.assertFalse(source_rows(self.cache, now=self.depart)[SHEET_TABS[2]])
        arrival = {'verifie_utc': (self.depart+timedelta(minutes=10)).isoformat(),
                   'arrivee': [{'numero': n, 'rang': i} for i,n in enumerate([3,2,6],1)]}
        save(self.cache/'arrivees'/f'{self.key}.json', arrival)
        final, = source_rows(self.cache, now=self.depart+timedelta(minutes=20))[SHEET_TABS[2]].values()
        self.assertEqual(final['course_key'], report['course_key'])
        self.assertEqual(final['score_direct'], 2)
        _, changes, append = plan_sheet(headers, [report], {'k':final}, SHEET_TABS[2])
        self.assertTrue(changes)
        self.assertFalse(append)
        self.assertEqual(plan_sheet(headers, [final], {'k': report}, SHEET_TABS[2])[1:], ([], []))

    def test_seul_mode_valide_et_pas_de_retour_en_arriere(self):
        save(self.direct, self.prediction([1,2,3]))
        save(self.ml, self.prediction([1,2,3], self.depart))
        row, = source_rows(self.cache, now=self.now)[SHEET_TABS[2]].values()
        self.assertNotIn('top3_ml_numeros', row)
        newer = {**row, 'top3_direct_numeros':'1,3,2',
                 'top3_direct_calcule_utc': (self.now+timedelta(minutes=1)).isoformat()}
        self.assertEqual(plan_sheet(list(row), [newer], {'k':row}, SHEET_TABS[2])[1:], ([], []))

    def test_publication_jalon_cible_avec_les_partants(self):
        save(self.direct, self.prediction([3,1,2]))
        data = source_rows(self.cache, now=self.now)
        engine = Mock()
        engine.cache = self.cache
        engine.source.return_value = data
        # Le jalon ne modifie ni le délai de rapprochement, ni les autres courses.
        with patch('pmu_geny.echeances_production.jalons_du_jour', return_value=({}, {self.code:self.course}, {})), \
             patch('pmu_geny.echeances_production.course_ouverte', return_value=True), \
             patch('pmu_geny.sync_tandem.actualiser_nouvelles_courses', return_value=0), \
             patch('pmu_geny.moteur_sheets.verrou_local'):
            publier_plan(engine, {'mode':'JALONS','date':self.day,'selection':[self.code]},
                         now=self.now)
        self.assertEqual([next(iter(c.args[0])) for c in engine.synchroniser_tables.call_args_list],
                         [SHEET_TABS[0], SHEET_TABS[2]])
        report, = engine.synchroniser_tables.call_args_list[1].args[0][SHEET_TABS[2]].values()
        self.assertEqual(report['top3_direct_numeros'], '3,1,2')
