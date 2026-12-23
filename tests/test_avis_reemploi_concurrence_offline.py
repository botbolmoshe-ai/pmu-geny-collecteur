import subprocess,tempfile,unittest
from datetime import datetime
from pathlib import Path
from pmu_geny import avis_geny as ag,persistance_production as pers,avis_reemploi as re

class Concurrence(unittest.TestCase):
 def test_deux_producteurs_meme_cheval_deux_fichiers_conserves(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp)/'code';root.mkdir();remote=Path(tmp)/'remote.git'
   def git(*args):return subprocess.check_output(['git',*args],cwd=root,text=True).strip()
   subprocess.run(['git','init','-q','--bare',str(remote)],check=True)
   git('init','-q');git('config','user.name','Test');git('config','user.email','test@example.invalid')
   (root/'garde.json').write_text('{}');git('add','.');git('commit','-qm','initial');git('remote','add','origin',str(remote));git('push','-q','origin','HEAD:pmu-data')
   head=git('rev-parse','HEAD')
   w01,w02=Path(tmp)/'a',Path(tmp)/'b'
   pers.restaurer(w01,root);pers.restaurer(w02,root)
   h={'nom':'Jiquel','id_pmu':'pmu-1'};key='2026-12-24_R1C6';u='https://www.geny.com/cheval/2729792-jiquel';a=datetime.fromisoformat('2026-12-23T09:00:00+01:00');b=datetime.fromisoformat('2026-12-23T09:30:00+01:00')
   ag.enregistrer(w01,key,'1',h,{ag.COLONNES[0]:'Opposant',ag.COLONNES[1]:'ancien commentaire'},u,a)
   ag.enregistrer(w02,key,'1',h,{ag.COLONNES[1]:'nouveau commentaire'},u,b,dossier=re.DOSSIER_REEMPLOI)
   self.assertEqual(pers.publier(w01,root,chemins=(ag.DOSSIER,)),'SAUVEGARDE')
   self.assertEqual(pers.publier(w02,root,chemins=(re.DOSSIER_REEMPLOI,)),'SAUVEGARDE')
   fresh=Path(tmp)/'c';pers.restaurer(fresh,root)
   self.assertEqual(ag.champs_sheet(fresh,key,'1',h,datetime.fromisoformat('2026-12-24T15:15:00+01:00'),b),{ag.COLONNES[0]:'Opposant',ag.COLONNES[1]:'nouveau commentaire'})
   self.assertEqual(git('rev-parse','HEAD'),head)
   # Before the new capture, no leakage of later evidence.
   self.assertEqual(ag.champs_sheet(fresh,key,'1',h,datetime.fromisoformat('2026-12-24T15:15:00+01:00'),a),{ag.COLONNES[0]:'Opposant',ag.COLONNES[1]:'ancien commentaire'})
if __name__=='__main__':unittest.main()
