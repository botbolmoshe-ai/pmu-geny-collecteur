from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pmu_geny import auto_v18
from pmu_geny.echeances_production import lire, sauver
from pmu_geny.preparation_j1 import controler, relire_partants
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
