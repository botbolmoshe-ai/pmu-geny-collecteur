import unittest
from history import normalize_rows, filter_rows, rank_number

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
if __name__ == '__main__':
    unittest.main()
