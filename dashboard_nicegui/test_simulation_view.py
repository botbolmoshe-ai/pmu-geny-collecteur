import unittest
try:
    from simulation_view import LABELS, summary
except ImportError:
    from dashboard_nicegui.simulation_view import LABELS, summary

class SimulationViewTests(unittest.TestCase):
    def row(self, key, status, net=None):
        return {'Clé course (technique)':key, LABELS['sim_mise']:5,
                LABELS['sim_statut']:status, LABELS['sim_net']:net}
    def test_summary(self):
        rows=[self.row('a','GAGNE',.5),self.row('b','PERDU',-5),
              self.row('c','REMBOURSE',0),self.row('d','EN_ATTENTE_RAPPORT')]
        s=summary(rows)
        self.assertEqual((s['n'],s['pending'],s['stake'],s['net'],s['roi'],s['success']),
                         (4,1,15,-4.5,-30,50))
    def test_duplicates_and_empty(self):
        r=self.row('a','GAGNE',.5)
        self.assertIsNone(summary([r,r])['roi'])
        self.assertIsNone(summary([])['success'])
