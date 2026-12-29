import unittest
try:
    from simulation_view import LABELS, campaign_rows, selection_reason, summary
except ImportError:
    from dashboard_nicegui.simulation_view import LABELS, campaign_rows, selection_reason, summary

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

    def test_campaign_preserves_choices_and_missing_reports(self):
        def bet(key, direct, ml, n, kind, status, net=None):
            return {**self.row(key, status, net), 'TOP3 direct · Chevaux': direct,
                    'TOP3 ML · Chevaux': ml, LABELS['sim_numero']: n,
                    LABELS['sim_type']: kind, LABELS['sim_cheval']: 'TEST',
                    LABELS['sim_retour']: 0 if status == 'PERDU' else None}
        winner = bet('2026-12-29|VINCENNES|R1C1','5,1,2','5,2,4',5,'GAGNANT','GAGNE',5)
        common = bet('2026-12-29|VINCENNES|R1C2','16,14,9','14,7,12',14,'PLACE','EN_ATTENTE_ARRIVEE')
        disjoint = bet('2026-12-29|VINCENNES|R1C3','13,3,7','6,8,9',6,'PLACE','PERDU',-5)
        rows = campaign_rows([disjoint, common, winner])
        self.assertEqual([r['Cheval'] for r in rows], ['5 · TEST','14 · TEST','6 · TEST'])
        self.assertEqual([r['Critère (Top 3 enregistrés)'] for r in rows],
                         ['Premier des deux modèles','Commun · Direct 2 / ML 1','Aucun commun · premier ML'])
        self.assertIsNone(rows[1]['Rapport / 1 €'])
        self.assertIsNone(rows[1]['Net (€)'])
        self.assertEqual(rows[2]['Retour (€)'], 0)
        self.assertEqual(rows[2]['Net (€)'], -5)
        self.assertEqual(campaign_rows([winner,winner]), [])
        self.assertEqual(selection_reason({**winner, LABELS['sim_numero']: 4}), 'Critère non corroboré')
