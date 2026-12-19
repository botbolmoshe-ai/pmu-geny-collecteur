from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pmu_geny import avis_futurs
from pmu_geny.echeances_production import identite_course, sauver


class AvisApresH2Tests(unittest.TestCase):
    def test_programme_avis_cloture_seulement_par_h2_certifie(self):
        for statut, publication, identite_ml, bloque in (
            ('PUBLIE_A_TEMPS', '2026-12-19T10:49:00+01:00', 'valide', True),
            ('PUBLIE_EN_RETARD', '2026-12-19T10:55:00+01:00', 'valide', True),
            ('INCOMPLET', '2026-12-19T10:49:00+01:00', 'valide', False),
            ('PUBLIE_A_TEMPS', '2026-12-19T11:01:00+01:00', 'valide', False),
            ('PUBLIE_A_TEMPS', '2026-12-19T10:49:00+01:00', 'absente', False),
            ('PUBLIE_A_TEMPS', '2026-12-19T10:49:00+01:00', 'divergente', False),
        ):
            with self.subTest(statut=statut, publication=publication, identite_ml=identite_ml):
                with TemporaryDirectory() as dossier, patch.object(avis_futurs, 'avant_depart', return_value=True):
                    self.verifier_programme(Path(dossier), statut, publication, identite_ml, bloque)

    def verifier_programme(self, dossier, statut, publication, identite_ml, bloque):
        now = datetime.fromisoformat('2026-12-19T11:00:00+01:00')
        cagnes = dict(date='2026-12-19', code='R2C5', hippodrome='CAGNES/MER',
                      nom='PRIX OURASI', discipline='TROT_ATTELE', distance_m=2925,
                      depart='2026-12-19T12:47:00+01:00')
        vincennes = dict(cagnes, code='R1C1', hippodrome='VINCENNES',
                         nom='PRIX DE GUERET', distance_m=2850, depart='2026-12-19T13:23:00+01:00')
        sauver(dossier / 'sources_pmu/programme_2026-12-19.json', {'programme': [cagnes, vincennes]})
        ids = identite_course(cagnes)
        preuve = {'statut': statut, 'publication_utc': publication,
                  'versions': {'direct': {'programme_pmu': {'identite': ids}}}}
        if identite_ml != 'absente':
            ml = ids if identite_ml == 'valide' else dict(ids, nom='AUTRE PRIX')
            preuve['versions']['ml'] = {'programme_pmu': {'identite': ml}}
        sauver(dossier / 'jalons/2026-12-19_R2C5.json', {'H2': preuve})
        sauver(dossier / 'jalons/2026-12-19_R1C1.json', {'H3': preuve})
        self.assertEqual([c['code'] for c in avis_futurs.programme(dossier, now)],
                         ['R1C1'] if bloque else ['R2C5', 'R1C1'])


    def test_preparation_du_h2_commun_ouvre_les_courses_retenues_plus_tardives(self):
        day = '2026-12-19'
        cagnes = dict(date=day, code='R2C5', hippodrome='CAGNES/MER',
                      nom='PRIX OURASI', discipline='TROT_ATTELE', distance_m=2925,
                      allocation_eur=50000, depart=f'{day}T12:47:00+01:00')
        tardive = dict(cagnes, code='R1C9', hippodrome='VINCENNES',
                       nom='PRIX TARDIF', depart=f'{day}T18:14:00+01:00')
        hors_prevision = dict(tardive, code='R1C10', top3_attendu=False)
        with TemporaryDirectory() as dossier, patch.object(avis_futurs, 'avant_depart', return_value=True):
            cache = Path(dossier)
            sauver(cache / 'sources_pmu' / f'programme_{day}.json',
                   {'programme': [cagnes, tardive],
                    'inventaire_reunions': [cagnes, tardive, hors_prevision]})

            def courses_a(heure):
                now = datetime.fromisoformat(f'{day}T{heure}:00+01:00')
                return [c['code'] for c in avis_futurs.programme(cache, now)]

            self.assertEqual(courses_a('09:46'), [])
            self.assertEqual(courses_a('09:47'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('10:46'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('10:47'), ['R2C5'])
            sauver(cache / 'jalons/jours' / f'{day}.json',
                   {'reference_utc': f'{day}T12:50:00+01:00'})
            self.assertEqual(courses_a('09:49'), ['R2C5'])
            self.assertEqual(courses_a('09:50'), ['R2C5', 'R1C9'])
