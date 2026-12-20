import unittest
from unittest.mock import patch
from history import normalize_rows, filter_rows, rank_number, column_a1, row_blocks
from history_view import IndexPerime, fetch_index, fetch_rows

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.rows = normalize_rows([
            {'date_course_historique':'02/12/2026','Cheval':'Éclair','Hippodrome':'Vincennes','Geny · Driver / Jockey':'B. Rochard','classement':'2e'},
            {'date_course_historique':'2025-12-01','Cheval':'Eclair','Hippodrome':'Caen','classement':'Dai'},
            {'date_course_historique':'01/12/2026','Cheval':'Autre','Hippodrome':'Vincennes','Geny · Driver / Jockey':'B. Rochard','classement':'1er'},
        ])
    def test_combined(self):
        result = filter_rows(self.rows, start='2026-01-01', end='2026-12-31', horse='eclair', driver='rochard', hip='vincennes', rank='Top 3')
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]['Classement'], '2e')
    def test_missing_driver(self):
        self.assertEqual(len(filter_rows(self.rows, driver='rochard')), 2)
        self.assertEqual(len(filter_rows(self.rows)), 3)
    def test_exact_status_and_order(self):
        self.assertEqual(filter_rows(self.rows, rank='Dai')[0]['Cheval'], 'Eclair')
        self.assertEqual(filter_rows(self.rows)[0]['Cheval'], 'Éclair')
        self.assertIsNone(rank_number('Dai'))
        self.assertEqual(rank_number('1er'), 1)
class HistoricalReadTests(unittest.TestCase):
    def setUp(self):
        self.headers = ['identifiant_cheval', 'cheval', 'date_course_historique',
                        'hippodrome', 'classement', 'Geny · Driver / Jockey']
        self.values = [
            ['10','ÉCLAIR','01/12/2026','Vincennes','2','A. Barrier'],
            ['12','Autre','15/12/2026','Caen','1','B. Rochard'],
            ['10','Eclair','10/12/2026','Vincennes','1','A. Barrier'],
        ]
        self.index = (self.headers, {'eclair': 'ÉCLAIR', 'autre': 'Autre'},
                      {'eclair': [2, 4], 'autre': [3]}, 4, 'F')

    def test_index_lit_seulement_la_colonne_du_nom(self):
        with patch('history_view.AuthorizedSession'), patch('history_view._values',
                side_effect=[[[self.headers]], [[['ÉCLAIR'], ['Autre'], ['Eclair']]]]) as source:
            self.assertEqual(fetch_index(lambda: None, 'fixture'), self.index)
            self.assertEqual([x.args[2] for x in source.call_args_list],
                             [["'Historique chevaux'!1:1"], ["'Historique chevaux'!B2:B"]])

    def test_carriere_regroupe_les_lignes_et_ne_melange_pas_les_chevaux(self):
        with patch('history_view.AuthorizedSession'), patch('history_view._values',
                return_value=[self.values]) as source:
            rows = fetch_rows(lambda: None, 'fixture', self.index, 'eclair')
            self.assertEqual([r['Cheval'] for r in rows], ['ÉCLAIR', 'Eclair'])
            self.assertEqual(rows[1]['Driver'], 'A. Barrier')
            self.assertEqual(source.call_args.args[2], ["'Historique chevaux'!A2:F4"])

    def test_index_decale_ne_renvoie_jamais_une_autre_carriere(self):
        with patch('history_view.AuthorizedSession'), patch('history_view._values',
                return_value=[self.values[1:]]):
            with self.assertRaises(IndexPerime):
                fetch_rows(lambda: None, 'fixture', self.index, 'eclair')

    def test_lignes_eloignees_restent_distinctes(self):
        self.assertEqual(row_blocks([2, 100000, 4, 100000]), [(2, 4), (100000, 100000)])
        self.assertEqual(column_a1(26), 'AA')

if __name__ == '__main__':
    unittest.main()
