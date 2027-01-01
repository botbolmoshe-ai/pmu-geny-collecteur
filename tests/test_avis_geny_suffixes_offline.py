"""Répertoire réel du 1er janvier : suffixes PMU GER/ITY omis par Geny."""
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from pmu_geny import avis_futurs as a, avis_geny
from pmu_geny.echeances_production import sauver


class SuffixesAvisGeny(unittest.TestCase):
    def test_identite_unique_et_pays_non_contradictoire(self):
        partants = {'4': {'nom': 'MILLE FLEURS (GER)'}, '14': {'nom': 'GAGA LADY (ITY)'}}
        liens = {'4': {'nom': 'Mille Fleurs', 'id': '2870494'}, '14': {'nom': 'Gaga Lady', 'id': '2824119'}}
        for numero in partants:
            self.assertTrue(a.nom_avis_geny(partants[numero]['nom'], liens[numero], partants, liens))
        self.assertFalse(a.nom_avis_geny('MILLE FLEURS (GER)', dict(liens['4'], nationalite_geny='IT'), partants, liens))
        self.assertFalse(a.nom_avis_geny('MILLE FLEURS (XXX)', liens['4'], partants, liens))
        self.assertFalse(a.nom_avis_geny('MILLE FLEURS (GER)', liens['4'], partants | {'8': {'nom':'MILLE FLEURS (ITY)'}}, liens))
        self.assertFalse(a.nom_avis_geny('MILLE FLEURS (GER)', liens['4'], partants, liens | {'8': {'nom':'Mille Fleurs'}}))
        self.assertFalse(a.nom_avis_geny('MILLE FLEURS (GER)', liens['14'], partants, liens))

    def test_boucle_individuelle_reprend_les_deux_fiches_sans_modifier_identite_pmu(self):
        jour = '2027-01-01'; code = 'R1C7'; now = datetime.fromisoformat(jour+'T07:15:00+01:00')
        course = dict(date=jour, code=code, hippodrome='Vincennes', depart=jour+'T15:50:00+01:00', phase_avis='H10', priorite_metier='P1')
        cases = [('4','MILLE FLEURS (GER)','Mille Fleurs',2870494,'DE'),('14','GAGA LADY (ITY)','Gaga Lady',2824119,'IT')]
        with TemporaryDirectory() as dossier:
            cache=Path(dossier); liens={}; pmu={}; pages={}; appels=[]
            for no,nom,source,ident,pays in cases:
                slug=source.lower().replace(' ','-'); route=f'cheval/{ident}-{slug}/course/1707737'
                liens[no]={'nom':source,'id':str(ident),'course':'1707737','url_geny':f'https://www.geny.com/cheval/{ident}-{slug}'}
                pmu[no]={'nom':nom,'id_pmu':nom,'statut_np':'PARTANT'}
                part=dict(id=ident,numero=int(no),etatParticipation='PARTANT',cheval={'id':ident,'nom':source,'nationaliteIso':pays},course={'id':1707737},reunion={'dateReunion':jour,'hippodrome':{'nom':'Vincennes'}})
                avis=dict(typeSelection='SEL_GROUPE_3',idParticipationCourse=ident,texte={'idParticipation':ident,'bloc':[{'id':'crible_long','commentaire':'Texte simulé'}]})
                doc={'queryKey':['ficheCheval',ident],'state':{'status':'success','data':{'participation':part,'pronostic':avis}}}
                pages[route]='<script>self.__next_f.push('+json.dumps([1,'1:'+json.dumps(doc)+'\n'])+')</script>'
            sauver(cache/'partants_actuels'/f'{jour}_{code}.json',{'chevaux':pmu})
            sauver(cache/'sources_geny/repertoires'/f'{jour}.json',{'capture':now.isoformat(),'liens':{'vincennes|7|15:50:00':liens}})
            def fetch(route):
                appels.append(route); return pages[route],{'http':200,'statut':'OK'}
            a.geny(cache,[course],lambda:now,fetch=fetch,sleep=lambda _:None,individuel_only=True)
            self.assertEqual(len(appels),2)
            docs=[json.loads(p.read_text()) for p in (cache/avis_geny.DOSSIER).glob('*.json')]
            self.assertEqual({d['cheval'] for d in docs}, {x[1] for x in cases})
            self.assertTrue(all(d[avis_geny.COLONNES[1]]=='Texte simulé' for d in docs))
            a.geny(cache,[course],lambda:now,fetch=fetch,sleep=lambda _:None,individuel_only=True)
            self.assertEqual(len(appels),2)
            html=pages[appels[0]]; ident=cases[0][3] if '2870494' in appels[0] else cases[1][3]
            case=next(x for x in cases if x[3]==ident)
            args=dict(identifiant=ident,course_id='1707737',jour=jour,hippodrome='Vincennes',numero=case[0],nom=case[2])
            self.assertIsNone(avis_geny.extraire_fiche_structuree(html,**args,pays_attendu='FR'))
            self.assertIsNone(avis_geny.extraire_fiche_structuree(html,**(args|{'course_id':'1700000'}),pays_attendu=case[4]))
            self.assertIsNone(avis_geny.extraire_fiche_structuree('<h1>Cartouche sans preuve</h1>',**args,pays_attendu=case[4]))
