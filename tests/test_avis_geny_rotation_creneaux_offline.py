"""Recette du pilotage complet, sans appel fournisseur ni écriture Sheets."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pmu_geny import avis_futurs as a, avis_geny
from pmu_geny.echeances_production import lire, sauver
from pmu_geny.publier_avis_cibles import candidats


class RotationGeny(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.day = '2026-12-31'
        self.courses = []
        index = {}
        for i, size in ((1, 13), (2, 12)):
            code = f'R1C{i}'
            heure = f'1{i+1}:15:00'
            course = dict(date=self.day, code=code, hippodrome='VINCENNES',
                          nom=f'PRIX TEST {i}', discipline='TROT_ATTELE', distance_m=2700,
                          allocation_eur=52000, depart=f'{self.day}T{heure}+01:00')
            self.courses.append(course)
            rep, profils = {}, {}
            for n in range(1, size+1):
                ident = 2800000 + i*100+n
                nom = f'TEST{i}-{n}'
                rep[str(n)] = dict(id=str(ident), nom=nom, course=str(1700000+i),
                                   url_geny=f'https://www.geny.com/cheval/{ident}-test{i}-{n}')
                profils[str(n)] = dict(nom=nom, statut_np='PARTANT', id_pmu=str(ident))
            sauver(self.cache/'partants_actuels'/f'{self.day}_{code}.json',
                   {'capture_utc': '2026-12-30T18:00:00+01:00','chevaux': profils})
            index[f'vincennes|{i}|{heure}'] = rep
        self.index = index
        sauver(self.cache/'sources_pmu'/f'programme_{self.day}.json',
               {'date_controle_utc': '2026-12-30T18:00:00+01:00', 'programme': self.courses})
        sauver(self.cache/'sources_pmu/programme_2026-12-30.json',
               {'date_controle_utc':'2026-12-30T18:00:00+01:00','programme': [],
                'inventaire_reunions':[{'code':'R5C1','hippodrome':'AUTRE'}]})
        self.calls = []
        self.counts = []
        self.original = a.geny

    def run_slot(self, stamp, refuse=False):
        now = datetime.fromisoformat(stamp)
        sauver(self.cache/'sources_geny/repertoires'/f'{self.day}.json', {'capture':stamp,'liens':self.index})
        previous = len(self.calls)
        def fetch(route):
            self.calls.append(route)
            if refuse and len(self.calls) == previous+5:
                return '', {'http':429,'statut':'ACCES_LIMITE_429','refus':'429'}
            return '<html>fiche individuelle</html>', {'http':200,'statut':'OK'}
        def collect(cache, courses, clock, **kwargs):
            self.original(cache,courses,clock,fetch=fetch,sleep=lambda _:None,**kwargs)
        values={avis_geny.COLONNES[0]: next(iter(avis_geny.STATUTS)), avis_geny.COLONNES[1]:'Commentaire test'}
        with patch.object(a,'Path', return_value=self.cache), patch.object(a,'datetime') as clock, \
             patch.object(a,'geny',side_effect=collect), patch.object(a,'journaliser_refus'), \
             patch.object(a,'profil_preparation_disponible',return_value=True), \
             patch.object(avis_geny,'extraire_engagement',return_value=(values,True)), \
             patch('pmu_geny.persistance_production.publier'), patch('sys.argv',['avis_futurs','geny']):
            clock.now.return_value = now
            a.main()
        self.counts.append(len(self.calls)-previous)

    def test_j1_reprise_multiple_apres_pause_et_sans_doublon(self):
        self.run_slot('2026-12-30T18:15:00+01:00', refuse=True)
        self.run_slot('2026-12-30T18:45:00+01:00') # pause fournisseur préservée
        self.run_slot('2026-12-30T19:15:00+01:00')
        self.run_slot('2026-12-30T19:45:00+01:00')
        self.run_slot('2026-12-30T20:15:00+01:00')
        self.run_slot('2026-12-30T20:45:00+01:00')
        self.assertEqual(self.counts,[5,0,10,10,1,0])
        self.assertEqual(len(set(self.calls)),25) # seul le refus est retenté
        self.assertEqual(len(list((self.cache/avis_geny.DOSSIER).glob('*.json'))),25)
        # Le writer ordinaire voit les 25 valeurs sourcées, sans requête Geny.
        with patch('pmu_geny.publier_avis_cibles.profil_preparation_disponible',return_value=True):
            self.assertEqual(len(candidats(self.cache,'geny',datetime.fromisoformat('2026-12-30T20:50:00+01:00'))),25)

    def test_jour_reprise_phase_et_cloture_h2(self):
        for heure in ('06:15','06:45','07:15','07:45','10:15'):
            self.run_slot(f'{self.day}T{heure}:00+01:00')
        self.assertEqual(self.counts,[10,10,5,0,0])
        self.assertEqual(len(set(self.calls)),25)
        self.assertEqual(len(list((self.cache/avis_geny.DOSSIER).glob('*.json'))),25)

    def test_ancien_recu_sans_releve_et_jalon_sans_progression(self):
        self.run_slot('2026-12-30T18:15:00+01:00')
        etat = lire(self.cache/a.ETAT)
        for essai in etat['essais'].values():
            essai.pop('releve_utc')
        sauver(self.cache/a.ETAT,etat)
        self.run_slot('2026-12-30T18:45:00+01:00')
        self.assertEqual(self.counts,[10,10])
        recu = lire(self.cache/a.ANTICIPATION['geny'])
        recu['continuation_geny_utc']='2026-12-30T19:15:00+01:00'
        sauver(self.cache/a.ANTICIPATION['geny'],recu)
        self.run_slot('2026-12-30T19:45:00+01:00')
        self.assertEqual(self.counts,[10,10,0])

    def test_w02_reserve_only_eligible_predeparture_slot(self):
        def priorite(heure):
            with patch.object(a, 'profil_preparation_disponible', return_value=True):
                return a.priorite_avis_geny(self.cache, datetime.fromisoformat(f'{self.day}T{heure}:00+01:00'))
        self.assertEqual(priorite('07:05'), ['R1C1', 'R1C2'])
        # Un refus W02 à 07:06 bloque normalement le créneau 07:15.
        sauver(self.cache/'etat_persistant.json', {'dernier_blocage_geny': {
            'utc': '2026-12-31T07:06:00+01:00', 'code':'403'}})
        self.assertEqual(priorite('07:10'), [])
        self.assertEqual(priorite('07:35'), ['R1C1', 'R1C2'])
        self.run_slot(f'{self.day}T07:45:00+01:00')
        self.assertEqual(priorite('08:05'), ['R1C1', 'R1C2'])
        self.run_slot(f'{self.day}T08:15:00+01:00')
        self.run_slot(f'{self.day}T08:45:00+01:00')
        self.assertEqual(priorite('09:05'), [])
        self.assertEqual(priorite('10:05'), []) # H2 à 10:15
