"""Le répertoire W02 encore valide alimente le flux individuel sans réseau superflu."""
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pmu_geny import avis_futurs, avis_geny, geny_public
from pmu_geny.echeances_production import sauver


class RepertoireCommun(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.jour = '2026-12-24'
        self.now = datetime.fromisoformat('2026-12-23T18:15:50+01:00')
        self.course = dict(date=self.jour, code='R1C6', hippodrome='Vincennes',
                           depart=f'{self.jour}T15:15:00+01:00', priorite_metier='P1',
                           reprise_avis_j1=True, limite_avis_utc=f'{self.jour}T10:11:00+01:00')
        self.path = self.cache / geny_public.DOSSIER / f'{self.jour}.json'
        self.roster = {'1': {'nom': 'Test Cheval', 'id_pmu': '99999', 'statut_np': 'PARTANT'}}
        self.link = {'id': '2729792', 'nom': 'Test Cheval',
                     'url_geny': 'https://www.geny.com/cheval/2729792-test-cheval', 'course': '1706317'}
        sauver(self.cache/'partants_actuels'/f'{self.jour}_R1C6.json', {'chevaux':self.roster})

    def index(self, age, link=None):
        sauver(self.path, {'capture': (self.now-age).isoformat(),
                          'liens': {'vincennes|6|15:15:00': {'1': link or self.link}}})

    def run_passage(self, *, individual=True, refusal=False):
        calls=[]
        def fetch(route):
            calls.append(route)
            if refusal:
                return '', {'http':429,'statut':'ACCES_LIMITE_429','refus':'429'}
            return '<html>document</html>', {'http':200,'statut':'OK'}
        with patch.object(geny_public, 'repertoire', return_value={}), \
             patch.object(avis_geny, 'extraire_fiche_structuree', return_value={
                 avis_geny.COLONNES[0]: 'Favori', avis_geny.COLONNES[1]: 'Commentaire test'}), \
             patch.object(avis_geny, 'completer_cartouche', side_effect=lambda html, valeurs, **kw: valeurs), \
             patch.object(avis_geny, 'enregistrer') as write, patch.object(avis_futurs, 'journaliser_refus'):
            avis_futurs.geny(self.cache, [self.course], lambda:self.now, fetch=fetch,
                             sleep=lambda _:None, individuel_only=individual)
            return calls, write.call_count

    def test_ancien_repertoire_valide_meme_preuve_w02(self):
        self.index(timedelta(hours=11, minutes=39))
        self.assertEqual(len(geny_public.liens_course(self.cache, f'{self.jour}_R1C6', self.course, self.now)), 1)
        self.assertEqual(self.run_passage(), (['cheval/2729792-test-cheval/course/1706317'], 1))
        self.assertEqual(self.run_passage(individual=False), (['chevaux/'+self.jour], 0))

    def test_repertoire_expire_sans_lien(self):
        self.index(timedelta(hours=12))
        self.assertEqual(self.run_passage(), (['chevaux/'+self.jour], 0))

    def test_repertoire_lu_par_w01_reutilise_sans_questionner_geny(self):
        calls = []
        def fetch(route):
            calls.append(route)
            return '<html>document</html>', {'http': 200, 'statut': 'OK'}
        with patch.object(geny_public, 'repertoire', return_value={
                'vincennes|6|15:15:00': {'1': self.link}}), \
             patch.object(avis_geny, 'extraire_fiche_structuree', return_value={
                avis_geny.COLONNES[0]: 'Favori'}), \
             patch.object(avis_geny, 'completer_cartouche', side_effect=lambda html, valeurs, **kw: valeurs):
            avis_futurs.geny(self.cache, [self.course], lambda:self.now, fetch=fetch,
                             sleep=lambda _:None, individuel_only=True)
            self.now += timedelta(hours=2)
            avis_futurs.geny(self.cache, [self.course], lambda:self.now, fetch=fetch,
                             sleep=lambda _:None, individuel_only=True)
        self.assertEqual(calls, ['chevaux/'+self.jour,
                         'cheval/2729792-test-cheval/course/1706317',
                         'cheval/2729792-test-cheval/course/1706317'])

    def test_refus_ou_pause_ne_sont_pas_contournes(self):
        self.index(timedelta(hours=13))
        self.assertEqual(self.run_passage(refusal=True), (['chevaux/'+self.jour],0))
        self.index(timedelta(hours=1))
        self.assertEqual(self.run_passage(), ([],0))

    def test_aucun_lien_si_mauvaise_identite(self):
        self.index(timedelta(hours=10), dict(self.link, nom='Autre cheval'))
        self.assertEqual(self.run_passage(), ([],0))

    def test_apres_h2_aucune_requete(self):
        self.now=datetime.fromisoformat(f'{self.jour}T10:12:00+01:00')
        self.index(timedelta(hours=1))
        self.assertEqual(self.run_passage(), ([],0))

if __name__ == '__main__': unittest.main()
