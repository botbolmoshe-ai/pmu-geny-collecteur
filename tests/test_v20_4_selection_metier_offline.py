import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pmu_geny.auto_v18 import programme_diagnostic
from pmu_geny.selection_metier_v20_4 import niveau,discipline_course
from pmu_geny.planification_v20_2 import selectionner_courses

class SelectionTrotTest(unittest.TestCase):
    def setUp(self):
        self.date='2026-11-10'
        self.time=int(datetime(2026,11,10,15,30,tzinfo=ZoneInfo('Europe/Paris')).timestamp()*1000)
    def c(self,n,disc='TROT_ATTELE',nb=14,alloc=21000):
        return {'numOrdre':n,'heureDepart':self.time,'nombreDeclaresPartants':nb,'libelle':'Prix test',
                'specialite':disc,'allocation':alloc}
    def run_prog(self,reunions):
        return programme_diagnostic({'reunions':reunions},self.date)
    def r(self,rno,hip,courses,**kwargs):
        return {'numOfficiel':rno,'pays':'FRA','hippodrome':{'libelleLong':hip},'courses':courses,**kwargs}
    def test_trot_exclusive_et_priorites(self):
        courses,diag=self.run_prog([
            self.r(1,'Vincennes',[self.c(1),self.c(2,'PLAT')]),
            self.r(2,'Caen',[self.c(1,'TROT_MONTE'),self.c(2,'OBSTACLE')]),
            self.r(3,'Fontainebleau',[self.c(1)])])
        self.assertEqual([(c['code'],c['priorite_metier']) for c in courses],[('R1C1','P1'),('R2C1','P2')])
        self.assertEqual(diag['courses_p1'],1)
        self.assertEqual(diag['courses_p2'],1)
        self.assertEqual(diag['exclusions']['metier_hors_trot'],2)
        self.assertEqual(diag['exclusions']['metier_hippodrome_hors_selection'],1)
        self.assertEqual(len(diag['decisions_metier']),5)
    def test_absence_discipline_pas_deduction_depuis_nom(self):
        course=self.c(1);course.pop('specialite');course['libelle']='Grand Prix de Trot'
        output,diag=self.run_prog([self.r(1,'Vincennes',[course])])
        self.assertEqual(output,[])
        self.assertEqual(diag['exclusions']['metier_discipline_inconnue'],1)
    def test_specialite_unique_reunion(self):
        course=self.c(1);course.pop('specialite')
        output,_=self.run_prog([self.r(1,'Vincennes',[course],specialites=['TROT_ATTELE'])])
        self.assertEqual(len(output),1)
    def test_mix_reunion_non_suffisant(self):
        course=self.c(1);course.pop('specialite')
        output,_=self.run_prog([self.r(1,'Vincennes',[course],specialites=['TROT_ATTELE','PLAT'])])
        self.assertEqual(output,[])
    def test_depart_hors_plage(self):
        outside=self.c(1)
        outside['heureDepart']=int(datetime(2026,11,10,22,15,tzinfo=ZoneInfo('Europe/Paris')).timestamp()*1000)
        output,diag=self.run_prog([self.r(1,'Vincennes',[outside])])
        self.assertEqual(output,[])
        self.assertEqual(diag['exclusions']['depart_hors_plage_07_21'],1)
    def test_limites_07_21_paris(self):
        cases=[(6,59,False),(7,0,True),(7,30,True),(19,30,True),(21,0,True),(21,1,False)]
        for h,m,expected in cases:
            with self.subTest(hour=h,minute=m):
                course=self.c(1)
                course['heureDepart']=int(datetime(2026,11,10,h,m,tzinfo=ZoneInfo('Europe/Paris')).timestamp()*1000)
                output,diag=self.run_prog([self.r(1,'Vincennes',[course])])
                self.assertEqual(bool(output),expected)
    def test_groupe_et_allocation(self):
        c=self.c(1,alloc=41000)
        tier,reason,_=niveau(c,{},'Fontainebleau',14)
        self.assertEqual((tier,reason),('P1','ALLOCATION_ELEVEE'))
        c['allocation']=9000;c['categorie']='Groupe III'
        self.assertEqual(niveau(c,{},'Fontainebleau',14)[0],'P1')
    def test_trois_sites_exclus_meme_pour_un_groupe_ou_grand_prix(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pmu_geny.echeances_production import document_programme, filtre_evaluation, reunions_du_jour, sauver
        from pmu_geny.garde_avis import avant_depart
        from pmu_geny.preparation_prochaines import courses_preparees

        noms = ['HIPPODROME DE GRAIGNES', 'Vire Normandie', 'Hippodrome de Chartres']
        courses, diag = self.run_prog([self.r(i, nom, [
            {**self.c(1, alloc=120000), 'groupe': 'Groupe I', 'libelle': 'Grand National du Trot'},
        ]) for i, nom in enumerate(noms, 1)] + [self.r(4, 'Vincennes', [self.c(1)])])
        self.assertEqual([c['code'] for c in courses], ['R4C1'])
        self.assertEqual(diag['exclusions']['metier_hippodrome_exclu'], 3)
        # Relecture d'un ancien programme qui considérait les trois réunions comme éligibles.
        anciens = [{**c, 'priorite_metier': 'P1', 'top3_attendu': True} for c in diag['inventaire_reunions']]
        doc = document_programme({}, anciens, anciens, '2026-11-10T10:00:00+00:00')
        self.assertEqual([c['code'] for c in doc['courses_jalons']], ['R4C1'])
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            sauver(cache/'sources_pmu'/f'programme_{self.date}.json', doc)
            self.assertEqual([r['reunion'] for r in reunions_du_jour(cache, self.date)], [f'{self.date}_R4'])
            self.assertFalse(filtre_evaluation(cache)(f'{self.date}_R1C1'))
            self.assertFalse(avant_depart(cache, anciens[0], datetime.fromisoformat('2026-11-10T11:00:00+00:00')))
            tardive = {**anciens[0], 'depart': '2026-11-10T22:00:00+01:00'}
            self.assertEqual(courses_preparees({'inventaire_reunions': [tardive]}, {}), {})

    def test_w01_ne_charge_pas_les_partants_exclus_ni_un_snapshot(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pmu_geny.auto_v18 import run
        now = datetime(2026, 11, 10, 12, 0, tzinfo=ZoneInfo('Europe/Paris'))
        programme = {'reunions': [self.r(1, 'Chartres', [self.c(1, alloc=25000)])]}
        with TemporaryDirectory() as tmp, patch(
                'pmu_geny.auto_v18.get_json', return_value=programme) as get, patch(
                'pmu_geny.ml_v19.snapshot_pmu') as capture:
            run(Path(tmp), self.date, [], 0, max_discoveries=0, production=True, now=now)
            self.assertFalse(any('/participants' in call.args[0] for call in get.call_args_list))
            capture.assert_not_called()

    def test_ml_exclut_les_captures_anciennes_sans_effacer_les_carrieres(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pmu_geny.ml_v19 import dataset, save
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            date = self.date
            lieux = {1:'Graignes', 2:'Vire Normandie', 3:'Chartres', 4:'Vincennes'}
            save(p/'sources_pmu'/f'programme_{date}.json', {'inventaire_reunions': [
                {'code': f'R{n}C1', 'hippodrome': lieu} for n, lieu in lieux.items() if n != 2]})
            for n in lieux:
                code = f'R{n}C1'
                key = f'{date}_{code}.json'
                save(p/'ml/instantanes'/key, {'date':date, 'code':code,
                    'capture_utc':date+'T12:00:00+00:00', 'depart':date+'T13:00:00+00:00',
                    'chevaux':[{'numero':m,'features':{'pmu_score_direct':m}} for m in range(1,5)]})
                save(p/'arrivees'/key, {'verifie_utc':date+'T14:00:00+00:00',
                    'arrivee':[{'numero':m,'rang':m} for m in range(1,4)]})
                if n == 2:
                    save(p/'sorties_pmu'/key, {'hippodrome':lieux[n]})
            histoire = p/'historiques'/'123'/'historique_geny.json'
            save(histoire, {'performances':[{'hippodrome':'Graignes'}]})
            avant = histoire.read_bytes()
            lignes, nombre = dataset(p, datetime.fromisoformat(date+'T15:00:00+00:00'))
            self.assertEqual(nombre, 1)
            self.assertEqual({r['course'] for r in lignes}, {f'{date}_R4C1'})
            self.assertEqual(len(list((p/'ml/instantanes').glob('*.json'))), 4)
            self.assertEqual(histoire.read_bytes(), avant)

    def test_nouveau_perimetre_tout_vincennes_seuil_strict_et_exceptions(self):
        def retenu(nom, alloc, **champs):
            c = {**self.c(1, alloc=alloc), **champs}
            return niveau(c, {}, nom, c['nombreDeclaresPartants'], jour='2026-12-16')[:2]
        self.assertEqual(retenu('Paris-Vincennes', 12000), ('P1', 'VINCENNES'))
        self.assertEqual(retenu('Paris-Vincennes', 32000, specialite='TROT_MONTE'), ('P1', 'VINCENNES'))
        self.assertEqual(retenu('Lyon-Parilly', 40001, nombreDeclaresPartants=7), ('P1', 'ALLOCATION_SUPERIEURE_40000'))
        self.assertIsNone(retenu('Lyon-Parilly', 40000)[0])
        self.assertIsNone(retenu('Nantes', 30000)[0])
        self.assertIsNone(retenu('Chartres', 120000, groupe='I')[0])
        self.assertIsNone(retenu('Paris-Vincennes', 50000, specialite='PLAT')[0])
        self.assertEqual(retenu('Nantes', 35000, paris=[{'typePari': 'QUINTE_PLUS'}]), ('P1', 'QUINTE_PLUS'))
        self.assertEqual(retenu('Mauquenchy', 39000, libelle='Grand National du Trot'), ('P1', 'GRAND_NATIONAL_DU_TROT'))
        self.assertEqual(retenu('Enghien', 39000, groupe={'code': 'G2'}), ('P1', 'GROUPE_I_II'))
        self.assertIsNone(retenu('Caen', 32000, conditions='Course B - Attelé. - Exclus les placés en Groupe I.')[0])

    def test_nouveau_perimetre_choisit_uniquement_les_courses_retenues_dans_la_reunion(self):
        from pmu_geny.echeances_production import document_programme, reunions_du_jour
        self.date = '2026-12-16'
        self.time = int(datetime(2026, 12, 16, 15, 30, tzinfo=ZoneInfo('Europe/Paris')).timestamp()*1000)
        tardive = {**self.c(2, alloc=40000), 'heureDepart': self.time+3600000}
        courses, diag = self.run_prog([self.r(1, 'Nantes', [self.c(1, alloc=40001), tardive]),
                                      self.r(2, 'Vincennes', [{**self.c(1, alloc=25000), 'heureDepart': self.time+7*3600000}]),
                                      self.r(3, 'Caen', [self.c(1, alloc=22000)])])
        self.assertEqual([c['code'] for c in courses], ['R1C1', 'R2C1'])
        doc = document_programme({}, courses, diag['inventaire_reunions'], '2026-12-16T10:00:00+00:00')
        reunions = list(reunions_du_jour(None, self.date, programme=doc))
        self.assertEqual([[c['code'] for c in r['courses']] for r in reunions], [['R1C1'], ['R2C1']])
        self.assertEqual(reunions[0]['dernier_depart'].isoformat(), '2026-12-16T15:30:00+00:00')

    def test_p2_seuil(self):
        self.assertIsNone(niveau(self.c(1,nb=7),{},'Caen',7)[0])
        self.assertIsNone(niveau(self.c(1,alloc=9000),{},'Caen',14)[0])
    def test_horaire_prioritaire_puis_p1(self):
        t=datetime(2026,11,10,14,0,tzinfo=ZoneInfo('Europe/Paris'))
        def horse(code,hours,tier):return {'code':code,'depart':(t+timedelta(hours=hours)).isoformat(),'priorite_metier':tier}
        courses=[horse('R1C1',1.5,'P2'),horse('R2C1',1.5,'P1'),horse('R3C1',0.5,'P2')]
        selected=selectionner_courses(courses,t,'2026-11-10',[],True,{})
        self.assertEqual([c['code'] for c in selected],['R3C1','R2C1','R1C1'])
if __name__=='__main__': unittest.main()
