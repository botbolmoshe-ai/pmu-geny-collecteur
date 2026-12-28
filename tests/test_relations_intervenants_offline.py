import unittest
from pmu_geny.relations_intervenants import Rapprochement, relations

class RelationsIntervenantsTest(unittest.TestCase):
    def test_accent_alias_et_initiales_composees(self):
        r = Rapprochement(['Éric Raffin', 'Jean-Michel Bazire', 'Charles Thomain'])
        self.assertEqual(r.relation('E. RAFFIN', 'Éric Raffin'), 'ALIAS_UNIQUE')
        self.assertEqual(r.relation('J.M. BAZIRE', 'Jean Michel Bazire'), 'ALIAS_UNIQUE')
        self.assertEqual(r.relation('J.-M. BAZIRE', 'Jean Michel Bazire'), 'ALIAS_UNIQUE')
        self.assertEqual(r.relation('CH. THOMAIN', 'Charles Thomain'), 'ALIAS_UNIQUE')
        self.assertEqual(r.relation('CH. THOMAIN', 'CL. THOMAIN'), 'DISTINCT')

    def test_ambiguite_nom_et_entite(self):
        r = Rapprochement(['Matthieu Abrivard', 'Maxime Abrivard'])
        self.assertEqual(r.relation('M. ABRIVARD', 'Matthieu Abrivard'), 'AMBIGU')
        self.assertEqual(r.relation('M. ABRIVARD', 'M. ABRIVARD'), 'AMBIGU')
        self.assertEqual(r.relation('ABRIVARD', 'Matthieu Abrivard'), 'INCONNU')
        self.assertEqual(r.relation('Matthieu Abrivard', 'Ecurie Matthieu Abrivard'), 'ENTITE_NON_RAPPROCHEE')
        self.assertEqual(r.relation('E. DUBOIS', 'Sté. Ent. Etienne DUBOIS'), 'ENTITE_NON_RAPPROCHEE')
        self.assertEqual(r.relation('C. THOMAIN', 'CH. THOMAIN'), 'AMBIGU')
        self.assertEqual(r.relation('J. BAZIRE', 'J.M. BAZIRE'), 'AMBIGU')
        self.assertEqual(r.relation('J. BAZIRE', 'Jean-Michel Bazire'), 'AMBIGU')

    def test_triple_relation_sans_modification(self):
        p = {'driver_jockey':'M. Mottier', 'entraineur':'Mathieu Mottier', 'proprietaire':'Ecurie Mottier'}
        self.assertEqual(relations(p, Rapprochement(p.values())), {
            'driver_entraineur':'ALIAS_UNIQUE', 'driver_proprietaire':'ENTITE_NON_RAPPROCHEE',
            'entraineur_proprietaire':'ENTITE_NON_RAPPROCHEE'})
        self.assertEqual(p['entraineur'], 'Mathieu Mottier')

    def test_un_alias_devient_ambigu_avec_nouvelle_preuve(self):
        r = Rapprochement(['Mathieu Mottier'])
        self.assertEqual(r.relation('M. MOTTIER', 'Mathieu Mottier'), 'ALIAS_UNIQUE')
        r.ajouter('Michel Mottier')
        self.assertEqual(r.relation('M. MOTTIER', 'Mathieu Mottier'), 'AMBIGU')

    def test_audit_chronologie_et_aucune_reecriture(self):
        import json
        from datetime import datetime
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from pmu_geny.analyse_relations_intervenants import audit
        with TemporaryDirectory() as d:
            root = Path(d)
            def write(path, data):
                p = root/path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(data))
            day = '2026-12-27'
            dep = day+'T13:00:00+00:00'
            source = 'PMU_API_PARTICIPANTS'
            write('sources_pmu/programme_'+day+'.json', {'programme':[
                {'code':c,'discipline':'TROT_ATTELE','depart':dep} for c in ('R1C1','R1C2')]})
            for code, time in [('R1C1','12:00:00'),('R1C2','15:00:00')]:
                key = day+'_'+code+'.json'
                write('partants_actuels/'+key, {'date':day,'course':code,'source':source,
                    'capture_utc':day+'T'+time+'+00:00','chevaux':{'1':{'nom':'A','driver_jockey':'M. Mottier',
                    'entraineur':'Mathieu Mottier','proprietaire':'Ecurie Mottier'}}})
                write('arrivees/'+key, {'date':day,'course':code,'source':source,
                    'verifie_utc':day+'T14:00:00+00:00','podium_definitif_pmu':[1,2,3],
                    'statuts_participation':{'1':'PARTANT'},'noms_pmu':{'1':'A'}})
            before = {p: p.read_bytes() for p in root.rglob('*.json')}
            out = audit(root, datetime.fromisoformat(day+'T16:00:00+00:00'))
            self.assertEqual(out['courses_exploitables'], 1)
            self.assertEqual(out['rejets_course']['chronologie_non_attestee'], 1)
            self.assertEqual(out['relations']['driver_entraineur']['ALIAS_UNIQUE']['victoires'], 1)
            self.assertEqual(before, {p: p.read_bytes() for p in root.rglob('*.json')})
