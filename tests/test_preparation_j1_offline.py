from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from pmu_geny import auto_v18
from pmu_geny.echeances_production import lire, sauver
from pmu_geny.preparation_j1 import controler, rattacher_controle_21h, relire_partants, sans_course_confirme
from scripts.valider_streamlit_registre import verifier_courses_j1
from pmu_geny.sync_google_sheets import publier_plan, SHEET_TABS


class PreparationJ1Tests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.date = '2026-12-01'
        self.now = datetime(2026, 11, 30, 20, 1, tzinfo=timezone.utc)
        self.course = {'date': self.date, 'code': 'R1C1', 'nombre_declares': 1,
                       'depart': (self.now + timedelta(hours=16)).isoformat()}
        self.raw = {'participants': [{'numPmu': 1, 'nom': 'Éclair', 'statut': 'PARTANT', 'deferre': 'DA'}]}
        self.obligation = {'date': self.date, 'creneau': self.now.isoformat(), 'controle_21h': True}
        self.profil = self.cache / 'partants_actuels' / f'{self.date}_R1C1.json'

    def preparer(self, now):
        with patch.object(auto_v18, 'programme_diagnostic', return_value=([self.course], {})), \
                patch.object(auto_v18, 'get_json', side_effect=[{}, self.raw]), \
                patch('pmu_geny.sources_experts_v23.completer_partants'):
            return auto_v18.run(self.cache, self.date, [], 0, now=now,
                                preparation_seule=True, actualiser_partants=True)

    def test_actualiser_sans_reecrire_et_detecter_np_a_effectif_constant(self):
        self.preparer(self.now)
        premiere_capture = lire(self.profil)
        self.preparer(self.now + timedelta(minutes=30))
        self.assertEqual(lire(self.profil), premiere_capture)
        self.raw['participants'][0]['statut'] = 'NON_PARTANT'
        self.preparer(self.now + timedelta(hours=1))
        self.assertEqual(lire(self.profil)['chevaux']['1']['statut_np'], 'NON_PARTANT')

    def test_lire_uniquement_j1_et_signaler_historique_ou_ligne_absente(self):
        self.preparer(self.now)
        cours, _, _ = SHEET_TABS
        row = {'date_course': self.date, 'rncn': 'R1C1', 'numero': '1',
               'cheval': 'Éclair', 'non_partant': 'PARTANT', 'ferrure': 'DA'}
        engine = Mock(cache=self.cache)
        engine.source.return_value = {cours: {'j1': row, 'j': {**row, 'date_course': '2026-11-30'}}}
        publier_plan(engine, {'mode': 'PREPARATION_J1', 'preparation_j1': self.obligation})
        self.assertEqual(engine.synchroniser_tables.call_args.args[0], {cours: {'j1': row}})
        for rows, attendu in (([], False), ([row, row], False), ([row], True)):
            preuve = {'preparation_j1': relire_partants(self.cache, self.date, rows)}
            report = controler(self.cache, self.obligation, self.now, preuve, streamlit=True)
            self.assertEqual(report['publication_complete'], attendu)
            self.assertEqual(report['historiques']['sans_historique_complet'], 1)
            self.assertFalse(report['pret'])

    def programme_hors_perimetre(self, *, incertain=False):
        stamp = self.now.isoformat()
        sauver(self.cache / 'sources_pmu' / f'programme_{self.date}.json',
               {'date_controle_utc': stamp, 'programme': [], 'inventaire_reunions': [
                   {**self.course, 'top3_attendu': False}]})
        sauver(self.cache / 'sources_pmu' / f'diagnostic_{self.date}.json',
               {'date': self.date, 'horodatage_utc': stamp, 'statut': 'ZERO_COURSE_A_DIAGNOSTIQUER',
                'courses_retenues': 0, 'reunions_pays_inconnu': 0, 'hippodromes_a_verifier': [],
                'decisions_metier': [{'code': 'R1C1', 'niveau': 'EXCLU',
                                      'motif': 'DISCIPLINE_INCONNUE' if incertain else 'HORS_TROT'}]})

    def test_jour_confirme_sans_course_est_pret_mais_pas_si_sheets_contient_une_ligne(self):
        self.programme_hors_perimetre()
        preuve = {'preparation_j1': relire_partants(self.cache, self.date, [])}
        report = controler(self.cache, self.obligation, self.now, preuve, streamlit=True)
        self.assertTrue(report['pret'])
        self.assertEqual(report['statut_programme'], 'AUCUNE_COURSE_DANS_LE_PERIMETRE')
        self.assertEqual(report['motifs'], {})
        ancienne = {'courses_attendues': 0, 'pret': False,
                    'motifs': {'ZERO_COURSE_A_DIAGNOSTIQUER': 1, 'STREAMLIT_NON_VERIFIE': 1}}
        rattacher_controle_21h(report, {'controle_21h': ancienne}, True)
        self.assertTrue(report['controle_21h']['pret'])
        self.assertEqual(report['controle_21h_initial'], ancienne)
        preuve['preparation_j1']['partants_en_trop'] = [('R1C1','1')]
        self.assertFalse(controler(self.cache, self.obligation, self.now, preuve, streamlit=True)['pret'])

    def test_un_programme_inconnu_ou_vieux_continue_a_alerter(self):
        preuve = {'preparation_j1': relire_partants(self.cache, self.date, [])}
        self.assertFalse(controler(self.cache, self.obligation, self.now, preuve, streamlit=True)['pret'])
        self.programme_hors_perimetre(incertain=True)
        self.assertFalse(sans_course_confirme(self.cache, self.obligation, self.now))
        self.programme_hors_perimetre()
        plus_tard = self.now + timedelta(hours=1)
        self.assertFalse(sans_course_confirme(self.cache, {**self.obligation, 'creneau': plus_tard.isoformat()}, plus_tard))

    def test_recette_streamlit_sur_le_selecteur_actuel_et_sur_le_jour_vide(self):
        app = Mock()
        app.radio = [Mock()]
        app.exception = app.error = []
        app.info = []
        app.selectbox = [SimpleNamespace(
            key='course_consultation', options=['13:55 · R1C1 · Vincennes · Prix 1',
                                                '14:30 · R1C2 · Vincennes · Prix 2'])]
        self.assertEqual(verifier_courses_j1(app, self.date, {'R1C1','R1C2'}), {'R1C1','R1C2'})
        with self.assertRaises(RuntimeError):
            verifier_courses_j1(app, self.date, {'R1C1'})
        app.selectbox = []
        app.info = [SimpleNamespace(value='Aucune course pour cette date.')]
        self.assertEqual(verifier_courses_j1(app, self.date, set(), jour_vide=True), set())
        with self.assertRaises(RuntimeError):
            verifier_courses_j1(app, self.date, set())
