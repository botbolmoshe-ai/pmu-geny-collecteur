from datetime import datetime
import unittest

from pmu_geny.records_parcours import calculer, comparer, candidat_direct


class RecordsParcoursTests(unittest.TestCase):
    def setUp(self):
        self.obs = datetime.fromisoformat('2026-12-20T13:00:00+01:00')
        self.course = dict(depart='2026-12-20T15:15:00+01:00',
                           hippodrome='HIPPODROME DE PARIS-VINCENNES', discipline='TROT_ATTELE',
                           distance_m=2700, parametres_pmu={'parcours': 'GRANDE PISTE'})
        self.base = dict(hippodrome='Vincennes', discipline='Attelé', distance_m='2 700',
                         piste_geny='GP', classement='7', chrono="1'12''3")

    def link(self, *rows, **doc):
        return dict(cheval_id='12345', methode='NOM_EXACT_UNIQUE', historique={
            'identifiant_cheval': '12345', 'source_url': 'https://www.geny.com/cheval/12345',
            'extrait_utc': '2026-12-19T13:30:00+01:00', 'statut': 'COMPLET',
            'performances': rows, **doc})

    def test_record_ancien_distinct_du_chrono_recent_et_sans_fuite(self):
        b = self.base
        rows = [dict(b, date='2025-05-30'), dict(b, date='2026-12-10', chrono="1'13''0"),
                dict(b, date='2026-12-18', chrono="1'09''0", piste_geny='PP'),
                dict(b, date='2026-12-17', chrono="1'09''1", distance_m='2850'),
                dict(b, date='2026-12-16', chrono="1'09''2", discipline='Monté'),
                dict(b, date='2026-12-15', chrono="1'09''3", classement='Dai'),
                dict(b, date='2026-12-20', chrono="1'10''5"),
                dict(b, date='2026-12-14', chrono="1'12''0"), dict(b, date='2026-12-14', chrono="1'11''9")]
        result = calculer(self.course, self.link(*rows), self.obs)
        self.assertEqual(result['chrono_record_sec_km'], 72.3)
        self.assertEqual(result['chrono_record_nb_sorties'], 2)
        self.assertEqual(result['chrono_parcours_recent_sec_km'], 73.)
        self.assertEqual(result['chrono_parcours_recent_nb_sorties'], 1)

    def test_preuve_historique_et_mode(self):
        row = dict(self.base, date='2026-12-10')
        self.assertEqual(calculer(self.course, self.link(row), self.obs, recul_m=25), {})
        self.assertEqual(calculer(self.course, self.link(row, extrait_utc='2026-12-20T15:16:00+01:00'), self.obs), {})
        self.assertEqual(calculer(self.course, self.link(row, identifiant_cheval='999'), self.obs), {})
        auto = dict(self.course, parametres_pmu={'parcours':'GP', 'typeDepart':'AUTOSTART'})
        self.assertEqual(calculer(auto, self.link(row), self.obs), {})
        row['depart_trot'] = {'mode': 'Autostart'}
        self.assertEqual(calculer(auto, self.link(row), self.obs)['chrono_record_sec_km'], 72.3)

    def test_lot_incomplet_ne_transforme_pas_les_absences_en_chronos_lents(self):
        records = {1:{'chrono_record_sec_km':72.1}, 2:{'chrono_record_sec_km':72.3},
                   3:{'chrono_record_sec_km':72.8}}
        self.assertEqual(comparer(records, 7), {})
        result = comparer(records, 5)
        self.assertNotIn(4, result)
        self.assertEqual(result[1]['chrono_ecart_mediane_lot_sec_km'], -.2)
        self.assertEqual(result[3]['chrono_record_couverture_lot'], .6)
        classement = [{'numero': i, 'score_direct': 3. - i/10} for i in range(1, 6)]
        self.assertEqual(candidat_direct(classement, {}, records)['top3'], [1,2,3])
        self.assertTrue(all('record_parcours' not in row for row in classement))
