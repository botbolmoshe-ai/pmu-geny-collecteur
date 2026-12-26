"""Recette sans réseau : neuf courses, 123 partants, budget fixe et refus."""
import json
import io
from contextlib import redirect_stdout
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pmu_geny import avis_futurs, avis_geny
from pmu_geny.echeances_production import sauver

JOUR='2026-12-24'
EFFECTIFS=(16,13,13,13,8,16,18,13,13)
HEURES=('12:11','12:48','13:23','13:58','14:33','15:15','15:50','16:25','17:02')
PHASES=(('J1','2026-12-23T07:15:00+01:00'),('J1 soir','2026-12-23T18:15:00+01:00'),
        ('H10','2026-12-24T07:15:00+01:00'),('H4','2026-12-24T08:15:00+01:00'),
        ('H3','2026-12-24T09:15:00+01:00'))

class BoucleIndividuelle(unittest.TestCase):
    def simuler(self, individuel, refus=False, *, statut_seul=False, limite_passage=None):
        with TemporaryDirectory() as dossier:
            cache=Path(dossier); courses=[]; index={}; fiches={}
            for i,(effectif,heure) in enumerate(zip(EFFECTIFS,HEURES),1):
                code=f'R1C{i}'; cid=1700000+i
                courses.append(dict(date=JOUR,code=code,hippodrome='Vincennes',
                    nom=f'PRIX TEST {i}',distance_m=2700,discipline='TROT_ATTELE',
                    depart=f'{JOUR}T{heure}:00+01:00',priorite_metier='P1'))
                rep={}; pmu={}
                for n in range(1,effectif+1):
                    gid=2800000+i*100+n; pid=gid+10000000; nom=f'TEST{i}-{n}'
                    url=f'https://www.geny.com/cheval/{gid}-test{i}-{n}'
                    rep[str(n)]={'id':str(gid),'nom':nom,'url_geny':url,'course':str(cid)}
                    pmu[str(n)]={'nom':nom,'id_pmu':str(gid),'statut_np':'PARTANT'}
                    route=url.split('.com/',1)[1]+f'/course/{cid}'
                    part=dict(id=pid,numero=n,etatParticipation='PARTANT',cheval={'id':gid,'nom':nom},
                              course={'id':cid},reunion={'dateReunion':JOUR,'hippodrome':{'nom':'Vincennes'}})
                    avis=dict(typeSelection='SEL_GROUPE_3',idParticipationCourse=pid,
                              texte=None if statut_seul else {'idParticipation':pid,'bloc':[{'id':'crible_long','commentaire':'Texte simulé'}]})
                    doc={'queryKey':['ficheCheval',gid],'state':{'status':'success','data':{'participation':part,'pronostic':avis}}}
                    fiches[route]='<script>self.__next_f.push('+json.dumps([1,'1:'+json.dumps(doc)+'\n'])+')</script>'
                index[f'vincennes|{i}|{heure}:00']=rep
                sauver(cache/'partants_actuels'/f'{JOUR}_{code}.json',{'chevaux':pmu})
            appels=[]; par_passage=[]
            for phase,stamp in PHASES:
                now=datetime.fromisoformat(stamp)
                sauver(cache/'sources_geny/repertoires'/f'{JOUR}.json',{'capture':stamp,'liens':index})
                n=len(appels)
                def fetch(route):
                    appels.append(route)
                    if refus and len(appels)==3:
                        return '',{'http':429,'statut':'ACCES_LIMITE_429','refus':'429',
                                   'reprise_au_plus_tot_utc':'2026-12-24T12:00:00+01:00'}
                    if limite_passage is not None and len(appels)-n > limite_passage:
                        return '', {'http':429,'statut':'ACCES_LIMITE_429','refus':'429'}
                    if route.startswith('course/'):
                        return '<html>Collectif sans crible</html>',{'http':200,'statut':'OK'}
                    return fiches[route],{'http':200,'statut':'OK'}
                cp=[dict(c,phase_avis=phase,reprise_avis_j1=(phase=='J1 soir'),
                         limite_avis_utc='2026-12-24T10:11:00+01:00') for c in courses]
                with patch.object(avis_futurs,'journaliser_refus'):
                    avis_futurs.geny(cache,cp,lambda:now,fetch=fetch,sleep=lambda _:None,
                                     individuel_only=individuel)
                par_passage.append(len(appels)-n)
            b=len(appels)
            avis_futurs.geny(cache,cp,lambda:datetime.fromisoformat('2026-12-24T10:12:00+01:00'),
                             fetch=lambda r:appels.append(r),sleep=lambda _:None,individuel_only=individuel)
            self.assertEqual(len(appels),b)
            couverture={}
            for f in (cache/'avis_geny').glob('*.json'):
                if json.loads(f.read_text()).get(avis_geny.COLONNES[1]):
                    code=f.stem.split('_')[1]
                    couverture[code]=couverture.get(code,0)+1
            return appels,par_passage,couverture

    def test_budget_et_neuf_courses(self):
        ancien=self.simuler(False)
        nouveau=self.simuler(True)
        self.assertEqual(ancien[1],[10,10,9,10,10])
        self.assertEqual(nouveau[1],[10]*5)
        self.assertEqual(sum(ancien[2].values()),24)
        self.assertEqual(sum(nouveau[2].values()),50)
        self.assertEqual(len(nouveau[2]),9)
        self.assertEqual(len(set(nouveau[0])),50)
        self.assertTrue(all(x.startswith('cheval/') for x in nouveau[0]))

    def test_traces_par_etape_sans_modifier_le_nombre_de_lectures(self):
        sortie = io.StringIO()
        with redirect_stdout(sortie):
            appels, passages, couverture = self.simuler(True, True)
        journal = sortie.getvalue()
        self.assertIn('AVIS_GENY_REPERTOIRE', journal)
        self.assertIn('ecarts', journal)
        self.assertIn('octets', journal)
        self.assertIn('lecture structure statut True commentaire True enregistrement_modifie True', journal)
        self.assertIn('verdict ACCES_LIMITE_429', journal)
        self.assertEqual(len(appels), 3)
        self.assertEqual(sum(couverture.values()), 2)

    def test_rotation_memorise_lectures_sans_commentaire(self):
        # Comme le 26/12 : les fiches accessibles ne livrent qu'un statut,
        # et le passage suivant est borné par un refus. Les courses non lues
        # doivent avoir leur chance lors des créneaux ordinaires suivants.
        appels, passages, couverture = self.simuler(True, statut_seul=True, limite_passage=5)
        self.assertEqual(passages, [6]*5)
        self.assertEqual(couverture, {})
        offset = 0
        courses_lues = set()
        for i, n in enumerate(passages):
            courses_lues.update(route.rsplit('/',1)[1] for route in appels[offset:offset+n-1])
            offset += n
            if i == 1:
                self.assertEqual(len(courses_lues), 9)
        self.assertEqual(len(courses_lues), 9)

    def test_refus_arrete_et_preserve_resultats(self):
        appels,passages,couverture=self.simuler(True,True)
        self.assertEqual(passages,[3,0,0,0,0])
        self.assertEqual(sum(couverture.values()),2)
        self.assertEqual(len(appels),3)

if __name__=='__main__':unittest.main()
