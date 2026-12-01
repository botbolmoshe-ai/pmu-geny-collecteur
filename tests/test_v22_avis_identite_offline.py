"""Regressions identité des chevaux, profils partants et colonnes du rapport."""
import json
import tempfile
import unittest
from pathlib import Path
from pmu_geny.liaison_chevaux_v22 import etablir

COURSE={'date':'2026-11-12','code':'R1C1',
        'nom':'PRIX MARCEL LAURENT','hippodrome':'HIPPODROME DE PARIS-VINCENNES',
        'depart':'2026-11-12T13:55:00+01:00'}

class TestExpertsAndIdentity(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name)
 def write(self,path,data):
  target=self.root/path;target.parent.mkdir(parents=True,exist_ok=True)
  target.write_text(json.dumps(data),encoding='utf-8')
 def test_stable_geny_id_first_over_name(self):
  self.write('etat_persistant.json',{'chevaux':{
    '1111':{'nom':'Lombok Jiel','statut':'COMPLET'},
    '2222':{'nom':'Lombok Jiel','statut':'COMPLET'}}})
  for ident in ('1111','2222'):
   self.write(f'historiques/{ident}/historique_geny.json',
     {'statut':'COMPLET','performances':[{'date':'2026-01-01','classement':'1'}]})
  self.write('orchestration/correspondances_geny.json',{'2026-11-12_R1C1':'GENY-9999'})
  self.write('manifestes/GENY-9999.json',{'courses':[{'course_id':'GENY-9999',
    'partants':[{'numero':1,'nom':'Lombok Jiel','id':'1111'}]}]})
  got=etablir(self.root,COURSE,[{'numero':1,'nom':'Lombok Jiel'}])
  self.assertEqual(got['1']['cheval_id'],'1111')
  self.assertEqual(got['1']['methode'],'NOM_AMBIGU_ID_CONFIRME')
  got=etablir(self.root,COURSE,[{'numero':1,'nom':'Autre Cheval'}])
  self.assertEqual(got['1']['methode'],'NON_ASSOCIE')
  got=etablir(self.root,COURSE,[{'numero':1,'nom':'Lombok Jiel'}])
  self.assertEqual(got['1']['methode'],'NOM_AMBIGU_ID_CONFIRME')
  (self.root/'orchestration/correspondances_geny.json').unlink()
  got=etablir(self.root,COURSE,[{'numero':1,'nom':'Lombok Jiel'}])
  self.assertEqual(got['1']['methode'],'NOM_AMBIGU')

 def test_partant_age_sexe_gains_ferrure(self):
  from pmu_geny.partants_actuels_v21 import extraire_partants
  d=extraire_partants({'participants':[{
   'numPmu':1,'nomCheval':'LOMBOK JIEL','age':5,'sexe':'M',
   'gainsCarriere':888175,'ferrure':'DP/PA','nonPartant':False}]})
  self.assertEqual(d[1]['age_ans'],5)
  self.assertEqual(d[1]['sexe'],'Mâle')
  self.assertEqual(d[1]['gains_euros'],888175)
  self.assertEqual(d[1]['ferrure'],'DP/PA')
 def test_public_pmu_centimes_and_shoeing_enums(self):
  from pmu_geny.partants_actuels_v21 import extraire_partants
  raw={'participants':[
   {'numPmu':1,'nom':'LOMBOK JIEL','age':5,'sexe':'MALES',
    'deferre':'PROTEGE_ANTERIEURS_DEFERRRE_POSTERIEURS',
    'gainsParticipant':{'gainsCarriere':88817500}},
   {'numPmu':2,'nom':'FRANK GIO','age':5,'sexe':'MALES',
    'deferre':'DEFERRE_ANTERIEURS',
    'gainsParticipant':{'gainsCarriere':140059000}},
   {'numPmu':3,'nom':'TROT TEST','age':5,'sexe':'HONGRES',
    'deferre':'DEFERRE_ANTERIEURS_POSTERIEURS',
    'gainsParticipant':{'gainsCarriere':3250000}}]}
  d=extraire_partants(raw)
  self.assertEqual((d[1]['ferrure'],d[1]['sexe'],d[1]['gains_euros']),
                   ('DP/PA','Mâle',888175))
  self.assertEqual((d[2]['ferrure'],d[2]['gains_euros']),('DA',1400590))
  self.assertEqual((d[3]['ferrure'],d[3]['sexe'],d[3]['gains_euros']),
                   ('D4','Hongre',32500))

 def test_historic_ferrure_explicit_only(self):
  from pmu_geny.partants_actuels_v21 import ferrure_historique_explicite
  self.assertEqual(ferrure_historique_explicite('Vincennes 2100 D4 1e'),'D4')
  self.assertEqual(ferrure_historique_explicite('Vincennes 2100 D - dur 5e'),'')
 def test_report_fields_are_compact_and_essential(self):
  from pmu_geny.sync_google_sheets import REPORT_COLUMNS,DISPLAY_NAMES,canonical_headers
  for phase in ('h3', 'h2'):
   for field in ('statut', 'echeance_utc', 'publication_utc'):
    self.assertIn(f'jalon_{phase}_{field}', REPORT_COLUMNS)
   for method in ('direct', 'ml'):
    self.assertIn(f'score_{phase}_{method}', REPORT_COLUMNS)
  for nums, names in (('top3_direct_numeros','top3_direct_noms'),
                      ('top3_ml_numeros','top3_ml_noms'),
                      ('arrivee_officielle_numeros','arrivee_officielle_noms')):
   self.assertEqual(REPORT_COLUMNS[REPORT_COLUMNS.index(nums)+1],names)
  self.assertEqual(REPORT_COLUMNS[18:20],('matching_direct_pct','matching_ml_pct'))
  for mode in ('direct','ml'):
   start=REPORT_COLUMNS.index(f'gagnant_{mode}_numero')
   self.assertEqual(REPORT_COLUMNS[start:start+4],
                    tuple(f'gagnant_{mode}_{field}' for field in ('numero','nom','rang','verdict')))
  self.assertEqual(canonical_headers([DISPLAY_NAMES[x] for x in REPORT_COLUMNS]),list(REPORT_COLUMNS))

if __name__=='__main__':unittest.main()
