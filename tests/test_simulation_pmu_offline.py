import unittest
from pmu_geny.simulation_pmu import choose, payout_map, settle

class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.bet={'numero':11,'type':'PLACE','depart':'2026-12-28T15:57:00+01:00'}
        self.arrival={'source':'PMU_API_PARTICIPANTS','verifie_utc':'2026-12-28T15:34:28+00:00',
          'arrivee':[{'numero':n,'rang':i} for i,n in enumerate([11,6,10,7,8,5,3,1,4,9],1)],
          'podium_definitif_pmu':[11,6,10],
          'statuts_participation':{str(n):'PARTANT' for n in range(1,12)}}
        self.payload=[{'typePari':'E_SIMPLE_PLACE','rapports':[
            {'combinaison':[n],'dividendePourUnEuro':v} for n,v in [(11,110),(6,240),(10,310)]]}]
    def test_choice(self):
        self.assertEqual(choose([1,7,11],[11,10,6]),(11,'PLACE'))
        self.assertEqual(choose([1,2,3],[1,4,5]),(1,'GAGNANT'))
        self.assertEqual(choose([1,2,3],[4,5,6]),(4,'PLACE'))
        self.assertEqual(choose([1,2,3],[2,1,4]),(2,'PLACE'))
        self.assertIsNone(choose([], [4,5,6]))
        self.assertIsNone(choose([1,2,3], []))
    def test_win_loss_pending_refund(self):
        self.assertEqual(settle(self.bet,self.arrival,self.payload),{'statut':'GAGNE','rapport':1.1,'retour':5.5,'net':.5})
        self.assertEqual(settle(dict(self.bet,numero=7),self.arrival,self.payload)['net'],-5)
        self.assertEqual(settle(self.bet,self.arrival,None),{})
        self.assertEqual(settle(self.bet,self.arrival,self.payload,True)['net'],0)
        self.arrival['statuts_participation']['11']='NON_PARTANT'
        self.assertEqual(settle(self.bet,self.arrival,None)['statut'],'REMBOURSE')
    def test_invalid_rapport(self):
        self.assertIsNone(payout_map([{'typePari':'SIMPLE_PLACE','rapports':[]}],'PLACE'))
        self.assertEqual(settle(self.bet,self.arrival,[{'typePari':'E_SIMPLE_PLACE','rapports':[
            {'combinaison':'11','dividendePourUnEuro':110}]}]),{})
