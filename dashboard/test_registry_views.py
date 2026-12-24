"""Publish-reader contract from the actual sheet header names (no network)."""
import unittest
from pathlib import Path
from trot_analytics.registry_views import (
    REF, TANDEM, COMPARE, coverage_comments, parse_view, filter_view, profiles_in,
)


class RegistryViews(unittest.TestCase):
    def test_ref_header_after_criteria_and_profile_filter(self):
        rows = parse_view(REF, [['Nature du cheval'], ['Critères'],
                               ['ID Geny','Cheval','Nature du cheval','Carrière · Taux de podiums'],
                               ['2780771','Ready Star','Candidat Crack','55,6%'],
                               ['42','Test','Performeur régulier','38,9%']])
        self.assertEqual(filter_view(REF, rows, horse='2780771')[0]['Cheval'], 'Ready Star')
        self.assertEqual(filter_view(REF, rows, profile='Performeur Régulier')[0]['Carrière · Taux de podiums'], '38,9%')
        self.assertEqual(profiles_in('Crack + Haut potentiel'), ('Crack confirmé','Haut potentiel'))

    def test_tandem_published_values_not_fabricated(self):
        rows = parse_view(TANDEM,[['Tandems cheval–driver / jockey'],
                                ['Cheval','ID historique','Discipline','Tandem qui ressort · Victoires'],
                                ['TEST','123','Attelé','']])
        self.assertEqual(filter_view(TANDEM, rows, horse='test')[0]['Tandem qui ressort · Victoires'], '')
        with self.assertRaises(ValueError):
            parse_view(TANDEM,[['Cheval','ID historique','Discipline','Discipline']])

    def test_comparatif_distinct_preserves_status_and_zero(self):
        rows = parse_view(COMPARE,[['Comparatif'], [],
                    ['Date','Course','Prix','Départ (Paris)','ML Gradient Boosting','ML LightGBM','Podiums GB /3','Statut'],
                    ['2026-12-24','R1C6','Prix','15:15','2 – 6 – 4','2 – 4 – 5','0','hors mesure prospective'],
                    ['25/12/2026','R1C1','Prix','12:00','1 – 2 – 3','4 – 5 – 6','','']])
        first = filter_view(COMPARE, rows, day='2026-12-24')[0]
        self.assertEqual(first['ML Gradient Boosting'], '2 – 6 – 4')
        self.assertEqual(first['ML LightGBM'], '2 – 4 – 5')
        self.assertEqual(first['Podiums GB /3'], '0')
        self.assertEqual(first['Statut'], 'hors mesure prospective')

    def test_comments_excludes_non_partants_and_status_only(self):
        rows = [{'Non-partant (NP)':'PARTANT','Statut Geny':'Base','ZEturf · Bruit d’écurie':'bruit'},
                {'Non-partant (NP)':'PARTANT','Avis synthétisé':'Analyse','Avis expert PMU':'Conseil',
                 'ZEturf · Commentaire avant course':'Commentaire'},
                {'Non-partant (NP)':'NON_PARTANT','Avis synthétisé':'Analyse'}]
        self.assertEqual(coverage_comments(rows), {'PMU':(1,2), 'Geny':(1,2), 'ZEturf':(1,2)})

    def test_standalone_helpers_synced(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual((root/'dashboard/trot_analytics/registry_views.py').read_text(),
                         (root/'dashboard_nicegui/registry_views.py').read_text())
