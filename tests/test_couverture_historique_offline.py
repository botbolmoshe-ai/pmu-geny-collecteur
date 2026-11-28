from datetime import date, datetime, timezone
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.couverture_historique import actualiser, cutoff, mesurer
from pmu_geny.historiques_incrementaux import ecrire
from pmu_geny.resultats_v18 import enregistrer_resultats


class CouvertureHistoriqueTests(unittest.TestCase):
    jour = '2026-11-20'
    depart = '2026-11-20T16:00:00+01:00'
    observe = '2026-11-20T17:00:00+01:00'

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.course = {'date': self.jour, 'code': 'R1C1', 'depart': self.depart, 'nombre_declares': 4}
        self.cutoff = cutoff(date.fromisoformat(self.jour))

    def programme(self, courses):
        ecrire(self.cache / 'sources_pmu' / f'programme_{self.jour}.json',
               {'date_controle_utc': self.observe, 'programme': courses[:1], 'courses_jalons': courses})

    def fiche(self, code, chevaux, capture=None, jour=None):
        jour = jour or self.jour
        ecrire(self.cache / 'partants_actuels' / f'{jour}_{code}.json',
               {'date': jour, 'course': code, 'capture_utc': capture or self.observe, 'chevaux': chevaux})

    def historique(self, ident, nom, *, complet=True, extrait=None):
        folder = 'historiques' if complet else 'historiques_partiels'
        ecrire(self.cache / folder / ident / 'historique_geny.json', {
            'nom': nom, 'statut': 'COMPLET' if complet else 'PARTIEL',
            'identite_verifiee': True, 'extrait_utc': extrait or self.observe,
            'source_url': f'https://www.geny.com/cheval/{ident}',
            'nombre_annonce_geny': 1, 'nombre_extrait': 1 if complet else 0,
            'performances': [{'date': '2026-11-01', 'hippodrome': 'Vincennes',
                              'discipline': 'Attelé', 'distance_m': 2700, 'classement': '1'}] if complet else [],
        })

    def fixture(self, capture=None):
        chevaux = {str(n): {'nom': f'Cheval {n}', 'id_pmu': f'PMU-{n}', 'age_ans': 5,
                             'statut_np': 'NON_PARTANT' if n == 4 else 'PARTANT'} for n in range(1, 5)}
        self.programme([self.course, {**self.course, 'code': 'R1C2', 'nombre_declares': 1}])
        self.fiche('R1C1', chevaux, capture=capture)
        self.fiche('R1C2', {'8': chevaux['1']}, capture=capture)
        self.fiche('R1C1', {'1': {**chevaux['1'], 'nom': 'Demain', 'id_pmu': 'DEMAIN'}}, jour='2026-11-21')
        self.historique('1001', 'Cheval 1')
        self.historique('1002', 'Cheval 2', complet=False)
        self.historique('1003', 'Cheval 3', extrait='2026-11-20T21:30:00+01:00')
        self.historique('1004', 'Cheval 4')

    def test_doublon_np_partiel_et_j_plus_un(self):
        self.fixture()
        row = mesurer(self.cache, self.cutoff, figer=True)
        self.assertEqual((row['partants'], row['historiques_complets']), (3, 1))
        self.assertAlmostEqual(row['taux'], 100 / 3)
        self.assertEqual(row['fige_paris'], '2026-11-20T21:00:00+01:00')

    def test_pas_de_taux_sur_programme_vide_ou_liste_incomplete(self):
        now = datetime.fromisoformat(self.observe)
        self.programme([])
        self.assertIsNone(mesurer(self.cache, now))
        self.fixture()
        (self.cache / 'partants_actuels' / f'{self.jour}_R1C2.json').unlink()
        self.assertIsNone(mesurer(self.cache, now))

    def test_arrivee_confirme_un_non_partant_tardif(self):
        self.fixture(capture='2026-11-20T15:00:00+01:00')
        self.programme([self.course])
        self.assertIsNone(mesurer(self.cache, self.cutoff, figer=True))
        self.assertEqual(mesurer(self.cache, self.cutoff)['partants'], 3)
        podium = [1, 2, 4]
        raw = {'participants': [
            {'numPmu': n, 'nonPartant': n == 3, 'ordreArrivee': podium.index(n) + 1 if n in podium else 0}
            for n in range(1, 5)
        ]}
        self.assertEqual(enregistrer_resultats(self.cache, {**self.course, 'podium_definitif_pmu': podium},
                                               raw, observe=self.observe), 'ARRIVEE_ENREGISTREE')
        row = mesurer(self.cache, self.cutoff, figer=True)
        self.assertEqual((row['partants'], row['historiques_complets']), (3, 2))

    def test_revision_avant_21h_et_immutabilite(self):
        self.fixture()

        def commit(stamp):
            env = {**os.environ, 'GIT_AUTHOR_NAME': 'Test PMU', 'GIT_COMMITTER_NAME': 'Test PMU',
                   'GIT_AUTHOR_EMAIL': 'pmu@example.test', 'GIT_COMMITTER_EMAIL': 'pmu@example.test',
                   'GIT_AUTHOR_DATE': stamp, 'GIT_COMMITTER_DATE': stamp}
            subprocess.run(['git', 'add', '.'], cwd=self.cache, check=True)
            subprocess.run(['git', 'commit', '-qm', 'Données de test'], cwd=self.cache, env=env, check=True)

        subprocess.run(['git', 'init', '-q', self.cache], check=True)
        commit('2026-11-20T20:55:00+01:00')
        self.historique('1002', 'Cheval 2')
        commit('2026-11-20T21:05:00+01:00')
        now = datetime.fromisoformat('2026-11-20T21:10:00+01:00')
        first = actualiser(self.cache, 'HEAD', now, root=self.cache)
        self.assertEqual(first['figes'][0]['historiques_complets'], 1)
        self.assertIsNone(first['provisoire'])
        self.historique('1003', 'Cheval 3')
        commit('2026-11-20T21:15:00+01:00')
        self.assertEqual(actualiser(self.cache, 'HEAD', now.replace(minute=20), root=self.cache), first)

    def test_heure_de_paris_change_avec_la_saison(self):
        self.assertEqual(cutoff(date(2026, 7, 1)).astimezone(timezone.utc).hour, 19)
        self.assertEqual(cutoff(date(2026, 11, 1)).astimezone(timezone.utc).hour, 20)
