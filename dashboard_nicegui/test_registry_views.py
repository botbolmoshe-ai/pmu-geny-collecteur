"""Regression on the standalone dashboard's read-only data contract."""
import os
import unittest
from unittest.mock import patch
from registry_views import coverage_comments, parse_view, COMPARE, filter_view


class RegistryViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {'APP_PASSWORD':'x'*16, 'STORAGE_SECRET':'x'*32,
                                      'GOOGLE_SHEETS_ID':'fixture'}), patch('nicegui.ui.run'):
            from app import registry_value, display_quality
        cls.registry_value = staticmethod(registry_value)
        cls.display_quality = staticmethod(display_quality)

    def test_native_numeric_dates_and_driver_numbers(self):
        self.assertEqual(self.registry_value('Date', 46380), '2026-12-24')
        self.assertEqual(self.registry_value('Cheval–driver · Courses attestées (365 j)', 1), 1)
        self.assertEqual(self.registry_value('Cheval–driver · Podiums (%, 365 j)', 100), 100)
        self.assertEqual(self.registry_value('Cotes · Valeur', 4.5), 4.5)
        self.assertEqual(self.display_quality({'Complétude':0.984})['Complétude'], '98,4%')
        self.assertEqual(self.display_quality({'Unité':'%', 'Valeur (automatique)':0.5})['Valeur (automatique)'], '50,0%')

    def test_avis_et_comparatif(self):
        self.assertEqual(coverage_comments([{'Non-partant (NP)':'PARTANT','Statut Geny':'Base',
                                            'ZEturf · Bruit d’écurie':'bruit'}]),
                         {'PMU':(0,1),'Geny':(0,1),'ZEturf':(0,1)})
        rows = parse_view(COMPARE,[['Titre'], ['Date','Course','Prix','Départ (Paris)','ML LightGBM'],
                                   ['24/12/2026','R1C1','Prix','12h','1 – 2 – 3']])
        self.assertEqual(filter_view(COMPARE, rows, day='2026-12-24')[0]['ML LightGBM'],'1 – 2 – 3')
