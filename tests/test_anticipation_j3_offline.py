from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pmu_geny import auto_v18
from pmu_geny.echeances_production import lire
from pmu_geny.incidents_preparation import lignes
from pmu_geny.planification_v20_2 import decision_autorisee
from pmu_geny.sync_google_sheets import source_rows


class AnticipationTests(TestCase):
    def test_j3_echec_premiere_course_puis_direct_et_publication_source(self):
        now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        jour = '2026-12-17'
        courses = [{'date': jour, 'code': f'R1C{n}', 'depart': f'{jour}T1{n + 2}:00:00+01:00',
                    'nom': f'Prix {n}', 'hippodrome': 'Vincennes', 'discipline': 'TROT_ATTELE',
                    'nombre_declares': 4, 'priorite_metier': 'P1', 'top3_attendu': True}
                   for n in (1, 2)]
        partants = {'participants': [{'numPmu': n, 'nomCheval': f'Cheval {n}',
                                      'musique': '1a2a3a', 'nonPartant': False}
                                     for n in range(1, 5)]}

        def pmu(url):
            if url.endswith('/R1/C1/participants'):
                raise TimeoutError('PMU indisponible sur R1C1')
            return partants if url.endswith('/R1/C2/participants') else {}

        with TemporaryDirectory() as dossier:
            cache = Path(dossier)
            with (patch.object(auto_v18, 'get_json', side_effect=pmu) as requetes,
                  patch.object(auto_v18, 'programme_diagnostic', return_value=(courses, {})),
                  patch('pmu_geny.contexte_meteo_v20.collecter_meteo', return_value='TEST'),
                  patch('pmu_geny.sources_experts_v23.collecter', return_value='TEST')):
                kwargs = dict(max_discoveries=0, production=True, anticipation=True)
                auto_v18.run(cache, jour, [], 0, now=now, **kwargs)
                self.assertEqual([x.args[0].split('/')[-2] for x in requetes.call_args_list[1:]], ['C1', 'C2'])
                self.assertFalse((cache/'pronostics'/f'{jour}_R1C1_direct.json').exists())
                path = cache/'pronostics'/f'{jour}_R1C2_direct.json'
                self.assertEqual(len(lire(path)['top3']), 3)
                rows = source_rows(cache, now=now)['Courses & Prévisions']
                self.assertEqual(sum(r.get('rncn') == 'R1C2' and r.get('top3_direct_top3') == 'OUI'
                                     for r in rows.values()), 3)
                self.assertFalse((cache/'ml'/'instantanes'/f'{jour}_R1C2.json').exists())
                self.assertTrue(any(row[2] == f'{jour}_R1C1' and row[6] == 'À reprendre'
                                    for row in lignes(cache, now)))
                requetes.side_effect = lambda url: partants if url.endswith('/participants') else {}
                auto_v18.run(cache, jour, [], 0, now=now + timedelta(hours=2), **kwargs)
                self.assertTrue(any(row[2] == f'{jour}_R1C1' and row[6] == 'Résolu'
                                    for row in lignes(cache, now)))

    def test_historique_eligibilite_fraicheur_et_horizon(self):
        from pmu_geny.historiques_incrementaux import historique_interrogeable

        now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        j3 = (now + timedelta(days=3)).isoformat()
        j4 = (now + timedelta(days=4)).isoformat()
        recent = (now - timedelta(hours=23, minutes=59)).isoformat()
        ancien = (now - timedelta(hours=24)).isoformat()
        self.assertFalse(historique_interrogeable({'historique_complet_au_utc': recent,
                                                   'depart_a_venir_utc': j3}, now))
        self.assertTrue(historique_interrogeable({'historique_complet_au_utc': ancien,
                                                  'depart_a_venir_utc': j3}, now))
        self.assertFalse(historique_interrogeable({'historique_complet_au_utc': ancien,
                                                   'depart_a_venir_utc': j4}, now))
        self.assertFalse(historique_interrogeable({'historique_complet_au_utc': ancien}, now))
        self.assertTrue(historique_interrogeable({'depart_a_venir_utc': j4}, now))

    def test_fenetre_anticipation_j3_arret_strict_au_depart(self):
        now = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        j3 = now + timedelta(days=3)
        j4 = now + timedelta(days=4)
        self.assertTrue(decision_autorisee(now, '2026-12-17', j3, anticipation=True))
        self.assertFalse(decision_autorisee(now, '2026-12-17', j3))
        self.assertFalse(decision_autorisee(j3, '2026-12-17', j3, anticipation=True))
        self.assertFalse(decision_autorisee(now, '2026-12-18', j4, anticipation=True))
