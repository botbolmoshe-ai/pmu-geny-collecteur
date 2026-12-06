from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.statistiques_driver import ArchivesDriver, _identite_statistique
from pmu_geny.sync_google_sheets import load_json


class StatistiquesDriverTest(unittest.TestCase):
    def test_abreviations_explicites_sans_alias(self):
        self.assertIsNotNone(_identite_statistique('P.PH. PLOQUIN'))
        self.assertEqual(_identite_statistique('P.PH. PLOQUIN'), _identite_statistique('P.-Ph. Ploquin'))
        self.assertNotEqual(_identite_statistique('P.PH. PLOQUIN'), _identite_statistique('P. Ploquin'))
        self.assertNotEqual(_identite_statistique('PH. BOUTIN'), _identite_statistique('Philippe Boutin'))


    def test_pmu_avant_course_et_affinite_geny_sans_fusion_d_identites(self):
        with TemporaryDirectory() as directory:
            cache = Path(directory)
            previous = {'priorite_metier': 'P1', 'discipline': 'TROT_ATTELE',
                        'depart': '2026-12-03T13:00:00+01:00'}
            current = {**previous, 'depart': '2026-12-06T15:00:00+01:00'}
            now = datetime.fromisoformat('2026-12-06T12:00:00+01:00')

            def save(folder, data):
                path = cache / folder / '2026-12-03_R1C1.json'
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps({'date': '2026-12-03', 'course': 'R1C1',
                                           'source': 'PMU_API_PARTICIPANTS', **data}))

            save('arrivees', {
                'verifie_utc': '2026-12-03T14:00:00+01:00', 'podium_definitif_pmu': [1, 2, 3],
                'arrivee': [{'numero': n, 'rang': n} for n in (1, 2, 3)],
                'statuts_participation': {str(n): 'PARTANT' for n in (1, 2, 3, 4)},
            })
            profil = {'driver_jockey': 'B. ROCHARD', 'id_pmu': 'CHEVAL-MERE-PERE', 'statut_np': 'PARTANT'}
            save('partants_actuels', {'capture_utc': '2026-12-03T12:00:00+01:00', 'chevaux': {'4': profil}})
            archives = ArchivesDriver(cache, now, load_json, lambda *_: previous)
            self.assertEqual(archives.champs(current, profil, {}, now), {
                'driver_courses_90j': 1, 'driver_podium_pct_90j': 0.0, 'tandem_courses_365j': 1,
                'tandem_podium_pct_365j': 0.0, 'tandem_source': 'PMU · P1/P2',
            })
            hist = {'extrait_utc': '2026-12-05T13:00:00+01:00', 'source_url': 'https://www.geny.com/cheval/123',
                    'performances': [
                        {'date': jour, 'driver_geny': driver, 'discipline': discipline, 'classement': rang}
                        for jour, driver, discipline, rang in [
                            ('2026-11-15', 'B. Rochard', 'Attelé', '1'),
                            ('2026-11-16', 'B. Rochard', 'Attelé', 'DAI'),
                            ('2026-11-17', 'Benjamin Rochard', 'Attelé', '1'),
                            ('2026-11-18', 'B. Brochard', 'Attelé', '1'),
                            ('2026-11-19', 'B. Rochard', 'Monté', '1'),
                            ('2026-12-07', 'B. Rochard', 'Attelé', '1'),
                        ]
                    ]}
            lien = {'methode': 'NOM_EXACT_ET_ID_GENY_CONFIRME', 'cheval_id': '123', 'historique': hist}
            fields = archives.champs(current, profil, lien, now)
            self.assertEqual(fields['tandem_courses_365j'], 2)
            self.assertEqual(fields['tandem_podium_pct_365j'], 50)
            self.assertEqual(fields['tandem_source'], 'GENY · HISTORIQUE LIÉ')
            self.assertEqual(archives.champs(current, {**profil, 'driver_jockey': 'B. BROCHARD'}, {}, now),
                             {'tandem_source': 'AUCUNE_COURSE_COMMUNE_ATTESTEE'})
            self.assertEqual(archives.champs({**current, 'priorite_metier': 'P3'}, profil, lien, now), {})
