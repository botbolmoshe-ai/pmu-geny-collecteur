from tempfile import TemporaryDirectory
from pathlib import Path
from datetime import datetime
import json
import unittest
from unittest.mock import patch
from pmu_geny import avis_reemploi as re,avis_geny
from pmu_geny.echeances_production import sauver,identite_course
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.cache=Path(self.tmp.name)
  self.day='2026-12-24';self.eng=self.day+'_R1C6';self.cap=datetime.fromisoformat('2026-12-23T10:00:00+01:00')
  self.p={'nom':'Jiquel','id_pmu':'pmu-1','statut_np':'PARTANT'}
  self.h={'nom':'Jiquel','numero':'1','engagement':self.eng,'id_pmu':'pmu-1','geny':{'id':'2729792','nom':'Jiquel'}}
  self.c=dict(date=self.day,code='R1C6',nom='PRIX DE PLESSE',hippodrome='Vincennes',discipline='TROT_ATTELE',distance_m=2100,allocation_eur=56000,depart='2026-12-24T15:15:00+01:00')
  first=dict(self.c,code='R1C1',nom='PRIX TEST',depart='2026-12-24T12:11:00+01:00')
  sauver(self.cache/'sources_pmu'/f'programme_{self.day}.json',{'programme':[first,self.c]})
  sauver(self.cache/'partants_actuels'/f'{self.eng}.json',{'chevaux':{'1':self.p}})
  sauver(self.cache/'sources_geny/repertoires'/f'{self.day}.json',{'capture':self.cap.isoformat(),'liens':{'vincennes|6|15:15:00':{'1':{'id':'2729792','nom':'Jiquel','course':'1706317'}}}})
  self.source='https://www.geny.com/cheval/2729792-jiquel'
  self.pr={'typeSelection':'SEL_GROUPE_2','idParticipationCourse':111,'texte':{'idParticipation':111,'bloc':[{'id':'crible_long','commentaire':'Texte de test.'},{'id':'crible_court','commentaire':None}]}}
 def html(self,course=1706317,nom='Jiquel',pronostic=True):
  d={'participation':{'id':111,'numero':1,'etatParticipation':'PARTANT','cheval':{'id':2729792,'nom':nom},'course':{'id':course},'reunion':{'dateReunion':self.day,'hippodrome':{'nom':'Vincennes'}}},'pronostic':self.pr if pronostic else {'typeSelection':None,'texte':None}}
  doc={'queryKey':['ficheCheval',2729792],'state':{'status':'success','data':d}}
  return '<script>self.__next_f.push('+json.dumps([1,'1:'+json.dumps(doc)+'\n'])+')</script>'
 def run_poc(self,html=None,horse=None,source=None,cap=None):
  return re.reutiliser(self.cache,horse or self.h,html or self.html(),source or self.source,cap or self.cap,maintenant=cap or self.cap)
 def test_1_valid_only_w02_own_dir(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  self.assertFalse((self.cache/'avis_geny').exists())
  data=json.loads((self.cache/re.DOSSIER_REEMPLOI/f'{self.eng}_1.json').read_text())
  self.assertEqual(data[avis_geny.COLONNES[1]],'Texte de test.')
  self.assertEqual(self.run_poc(),'DEJA_COMPLET')
 def test_2_wrong_course(self):self.assertEqual(self.run_poc(self.html(course=12345)),'FICHE_NON_INTERPRETABLE')
 def test_3_wrong_horse(self):self.assertEqual(self.run_poc(self.html(nom='Autre')),'FICHE_NON_INTERPRETABLE')
 def test_4_absent(self):self.assertEqual(self.run_poc(self.html(pronostic=False)),'PAS_D_AVIS_PRESENT')
 def test_5_after_h2(self):
  cap=datetime.fromisoformat('2026-12-24T10:12:00+01:00')
  self.assertEqual(self.run_poc(cap=cap),'HORS_FENETRE')
 def test_6_bad_pmu_id(self):self.assertEqual(self.run_poc(horse=dict(self.h,id_pmu='autre')),'IDENTITE_PMU_INCOHERENTE')
 def test_7_declared_nonpartant(self):
  sauver(self.cache/'partants_actuels'/f'{self.eng}.json',{'chevaux':{'1':dict(self.p,statut_np='NON_PARTANT')}})
  self.assertEqual(self.run_poc(),'PARTANT_NON_CONFIRME')
 def test_8_wrong_url(self):self.assertEqual(self.run_poc(source='https://www.geny.com/cheval/123456-autre'),'IDENTITE_OU_CAPTURE_NON_VERIFIEE')
 def test_9_h2_frozen(self):
  preuve={'statut':'PUBLIE_A_TEMPS','publication_utc':'2026-12-23T09:00:00+01:00','versions':{k:{'programme_pmu':{'identite':identite_course(self.c)}} for k in ('direct','ml')}}
  sauver(self.cache/'jalons'/f'{self.eng}.json',{'H2':preuve})
  self.assertEqual(self.run_poc(),'HORS_FENETRE')
 def test_10_shared_values_no_reload(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  self.assertEqual(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap),{avis_geny.COLONNES[0]:'Opposant',avis_geny.COLONNES[1]:'Texte de test.'})
 def test_11_later_comment_preserves_status(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  new=datetime.fromisoformat('2026-12-23T10:01:00+01:00')
  avis_geny.enregistrer(self.cache,self.eng,'1',self.p,{avis_geny.COLONNES[1]:'Commentaire récent'},self.source,new)
  self.assertEqual(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),new),{avis_geny.COLONNES[0]:'Opposant',avis_geny.COLONNES[1]:'Commentaire récent'})
 def test_12_wrong_id_not_read(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  self.assertFalse(re.champs_combines(self.cache,self.eng,'1',dict(self.p,id_pmu='inconnu'),datetime.fromisoformat(self.c['depart']),self.cap))
 def test_13_future_value_excluded(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  self.assertFalse(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),datetime.fromisoformat('2026-12-23T09:00:00+01:00')))
 def test_14_http_acquisition_reuses_even_incomplete_hist(self):
  from pmu_geny import geny_public
  self.h['geny']['url_geny']=self.source
  out=self.cache/'test_out'
  with patch.object(geny_public,'charger',return_value=(self.html(),{'http':200,'statut':'OK'})) as fetch, patch.object(geny_public,'historique',side_effect=ValueError('structure carrière non validée')), patch.object(geny_public,'datetime') as clock:
   clock.now.return_value=self.cap
   r=geny_public.collecter(self.h,out,cache_avis=self.cache)
  self.assertEqual(fetch.call_count,1)
  self.assertFalse(r['complet'])
  self.assertEqual(r['avis_reemploi'],'AVIS_REUTILISE')
  self.assertEqual(avis_geny.champs_sheet(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap),{avis_geny.COLONNES[0]:'Opposant',avis_geny.COLONNES[1]:'Texte de test.'})
 def test_15_no_reuse_after_refusal(self):
  from pmu_geny import geny_public
  self.h['geny']['url_geny']=self.source
  with patch.object(geny_public,'charger',return_value=('',{'http':429,'statut':'ACCES_LIMITE_429','refus':'429'})) as fetch:
   r=geny_public.collecter(self.h,self.cache/'test_out',cache_avis=self.cache)
  self.assertEqual(fetch.call_count,1);self.assertEqual(r['statut'],'ACCES_LIMITE_429')
  self.assertFalse((self.cache/re.DOSSIER_REEMPLOI).exists())
 def test_16_corrupt_optional_file_does_not_hide_w01(self):
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
  avis_geny.enregistrer(self.cache,self.eng,'1',self.p,{avis_geny.COLONNES[1]:'Avis W01 initial'},self.source,self.cap)
  (self.cache/re.DOSSIER_REEMPLOI/f'{self.eng}_1.json').write_text("{JSON invalide")
  self.assertEqual(avis_geny.champs_sheet(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap),{avis_geny.COLONNES[1]:'Avis W01 initial'})
 def test_17_optional_parser_exception_keeps_history(self):
  from pmu_geny import geny_public
  self.h['geny']['url_geny']=self.source
  doc={'nombre_annonce_geny':1,'nombre_extrait':1,'performances':[]}
  with patch.object(geny_public,'charger',return_value=(self.html(),{'http':200,'statut':'OK'})), patch.object(geny_public,'historique',return_value=doc), patch.object(geny_public,'classifier',return_value=('COMPLET',[])), patch.object(re,'reutiliser',side_effect=AttributeError('format inattendu')):
   result=geny_public.collecter(self.h,self.cache/'out',cache_avis=self.cache)
  self.assertTrue(result['complet'])
  self.assertIn('ERREUR_AVIS',result['avis_reemploi'])
 def test_18_missing_comments_before_status_even_if_earlier_course(self):
  from pmu_geny.avis_futurs import ordre_individuel_equilibre
  c1=(False,0,self.cap,'cle1',self.day+'_R1C1','1',{}, {},{},'r1')
  c6=(False,0,self.cap,'cle6',self.eng,'1',{}, {},{},'r6')
  connus={'cle1':{avis_geny.COLONNES[1]},'cle6':set()}
  self.assertEqual(next(ordre_individuel_equilibre([c1,c6],{}, {},connus))[3],'cle6')
 def cartouche(self):
  return """<h1>1. Jiquel</h1><div>
  <div><div dir="auto">24/12/26</div><div dir="auto">R1C6</div><div dir="auto">Vincennes</div></div>
  <div><div><div dir="auto">Opposant</div></div>
  <div><div dir="auto" style="-webkit-line-clamp:3">Avis cartouche de test.</div></div></div></div>"""
 def test_19_cartouche_seul_reutilise(self):
  self.assertEqual(self.run_poc(self.cartouche()),'AVIS_REUTILISE')
  self.assertEqual(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap),{avis_geny.COLONNES[0]:'Opposant',avis_geny.COLONNES[1]:'Avis cartouche de test.'})
 def test_20_structure_statut_seul_complete(self):
  self.pr['texte']=None
  self.assertEqual(self.run_poc(self.html()+self.cartouche()),'AVIS_REUTILISE')
  self.assertEqual(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap)[avis_geny.COLONNES[1]],'Avis cartouche de test.')
 def test_21_cartouche_incoherent_refuse(self):
  for mauvais in ('R1C7', 'Cabourg', '23/12/26', '2. Jiquel', '1. Autre'):
   html=self.cartouche().replace({'R1C7':'R1C6','Cabourg':'Vincennes','23/12/26':'24/12/26','2. Jiquel':'1. Jiquel','1. Autre':'1. Jiquel'}[mauvais],mauvais)
   self.assertEqual(self.run_poc(html),'FICHE_NON_INTERPRETABLE')
  self.assertFalse((self.cache/re.DOSSIER_REEMPLOI).exists())
 def test_22_cartouche_contradictoire_ne_complete_pas(self):
  self.pr['texte']=None
  self.assertEqual(self.run_poc(self.html()+self.cartouche().replace('Opposant','Favori')),'AVIS_REUTILISE')
  self.assertEqual(re.champs_combines(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap),{avis_geny.COLONNES[0]:'Opposant'})
 def repertoire_w01(self,jour=None,capture=None,link=None):
  from pmu_geny.echeances_production import AVIS_GENY_ETAT
  sauver(self.cache/AVIS_GENY_ETAT,{'jour':jour or self.day,'repertoire':{'capture':(capture or self.cap).isoformat(),'liens':{'vincennes|6|15:15:00':{'1':link or {'id':'2729792','nom':'Jiquel','course':'1706317'}}}}})
  # Reproduit un répertoire W02 encore présent mais expiré.
  from datetime import timedelta
  sauver(self.cache/'sources_geny/repertoires'/f'{self.day}.json',{'capture':(self.cap-timedelta(hours=13)).isoformat(),'liens':{}})
 def test_23_reemploi_du_repertoire_w01_sans_nouvelle_requete(self):
  from pmu_geny import geny_public
  self.repertoire_w01()
  self.h['geny']['url_geny']=self.source
  with patch.object(geny_public,'charger',return_value=(self.html(),{'http':200,'statut':'OK'})) as fetch, patch.object(geny_public,'historique',side_effect=ValueError('structure carrière non validée')), patch.object(geny_public,'datetime') as clock:
   clock.now.return_value=self.cap
   r=geny_public.collecter(self.h,self.cache/'out',cache_avis=self.cache)
  self.assertEqual(fetch.call_count,1)
  self.assertEqual(r['avis_reemploi'],'AVIS_REUTILISE')
  self.assertFalse(r['complet'])
  self.assertEqual(avis_geny.champs_sheet(self.cache,self.eng,'1',self.p,datetime.fromisoformat(self.c['depart']),self.cap)[avis_geny.COLONNES[1]],'Texte de test.')
  self.assertEqual(geny_public.liens_course(self.cache,self.eng,self.c,self.cap),{})
 def test_24_repertoire_w01_autre_date_ou_expire(self):
  from datetime import timedelta
  for jour,capture in (('2026-12-25',self.cap),(self.day,self.cap-timedelta(hours=12)),(self.day,self.cap+timedelta(seconds=1))):
   self.repertoire_w01(jour,capture)
   self.assertEqual(self.run_poc(),'LIAISON_NON_VERIFIEE')
 def test_25_repertoire_w01_identite_divergente(self):
  self.repertoire_w01(link={'id':'123456','nom':'Jiquel','course':'1706317'})
  self.assertEqual(self.run_poc(),'LIAISON_NON_VERIFIEE')
 def test_26_repertoire_w01_course_divergente(self):
  self.repertoire_w01(link={'id':'2729792','nom':'Jiquel','course':'123456'})
  self.assertEqual(self.run_poc(),'FICHE_NON_INTERPRETABLE')
 def test_27_repertoire_w01_n_affecte_pas_une_liaison_w02_valide(self):
  from pmu_geny.echeances_production import AVIS_GENY_ETAT
  sauver(self.cache/AVIS_GENY_ETAT,{'jour':self.day,'repertoire':{'capture':self.cap.isoformat(),'liens':{'vincennes|6|15:15:00':{'1':{'id':'123456','nom':'Autre','course':'123456'}}}}})
  self.assertEqual(self.run_poc(),'AVIS_REUTILISE')
 def test_28_repertoire_w01_invalide_ignorable(self):
  from pmu_geny.echeances_production import AVIS_GENY_ETAT
  self.repertoire_w01()
  (self.cache/AVIS_GENY_ETAT).write_text('{JSON invalide')
  self.assertEqual(self.run_poc(),'LIAISON_NON_VERIFIEE')
if __name__=='__main__':unittest.main()
