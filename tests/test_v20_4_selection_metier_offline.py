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
    def test_trois_sites_en_apprentissage_sans_jalon_ni_perte_des_resultats(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pmu_geny.echeances_production import (document_programme, filtre_evaluation,
            reunions_du_jour, sauver, selection_predictive)

        noms = ['HIPPODROME DE GRAIGNES', 'Vire Normandie', 'Hippodrome de Chartres']
        courses, diag = self.run_prog([self.r(i, nom, [self.c(1, alloc=45000)])
                                        for i, nom in enumerate(noms, 1)])
        self.assertEqual(len(courses), 3)
        self.assertTrue(all(c['apprentissage_seul'] and not c['top3_attendu'] for c in courses))
        doc = document_programme({}, courses, diag['inventaire_reunions'], '2026-11-10T10:00:00+00:00')
        self.assertEqual(selection_predictive(doc), {})
        self.assertEqual(doc['courses_jalons'], [])
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            sauver(cache/'sources_pmu'/f'programme_{self.date}.json', doc)
            self.assertEqual(len(list(reunions_du_jour(cache, self.date))), 3)
            self.assertTrue(all(not r['attendues'] for r in reunions_du_jour(cache, self.date)))
            self.assertFalse(filtre_evaluation(cache)(f'{self.date}_R1C1'))
            self.assertTrue(filtre_evaluation(cache, apprentissage=True)(f'{self.date}_R1C1'))

    def test_exceptions_sportives_limitees_et_groupe_cite_dans_eligibilite(self):
        normal = self.c(1, alloc=50000)
        normal['conditions'] = ('Prix Test Course C 50.000. - Attelé. - 2.700 mètres. '
                                'Sont exclus les chevaux classés en Groupe I.')
        for c in (normal, {**normal, 'categorie': 'Groupe III'},
                  {**normal, 'libelle': 'Grand National du Trot des amateurs'}):
            self.assertTrue(niveau(c, {}, 'Graignes', 14)[2]['apprentissage_seul'])
        for c in ({**normal, 'groupe': {'code': 'G2'}},
                  {**normal, 'libelle': 'Grand National du Trot'},
                  {**normal, 'allocation': 100000}):
            self.assertFalse(niveau(c, {}, 'Graignes', 14)[2].get('apprentissage_seul'))
        self.assertFalse(niveau(normal, {}, 'Cabourg', 14)[2].get('apprentissage_seul'))

    def test_capture_pmu_reservee_au_ml_sans_pronostic_ni_cotes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from pmu_geny.auto_v18 import run
        now = datetime(2026, 11, 10, 12, 0, tzinfo=ZoneInfo('Europe/Paris'))
        c = self.c(1, alloc=25000)
        c['distance'] = 2500
        programme = {'reunions': [self.r(1, 'Chartres', [c])]}
        participants = {'participants': []}
        with TemporaryDirectory() as tmp, patch(
                'pmu_geny.auto_v18.get_json', side_effect=[programme, participants]), patch(
                'pmu_geny.ml_v19.snapshot_pmu', return_value='CAPTURE_PMU') as capture, patch(
                'pmu_geny.ml_v19.predict_pmu') as prediction, patch(
                'pmu_geny.cotes_v19.collecter') as cotes:
            cache = Path(tmp)
            run(cache, self.date, [], 0, max_discoveries=0, production=True, now=now)
            capture.assert_called_once()
            self.assertTrue(capture.call_args.args[1]['apprentissage_seul'])
            prediction.assert_not_called()
            cotes.assert_not_called()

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
