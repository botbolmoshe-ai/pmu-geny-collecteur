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
                      nom='PRIX OURASI', discipline='TROT_ATTELE', distance_m=2925, allocation_eur=50000,
                      depart='2026-12-19T12:47:00+01:00')
        vincennes = dict(cagnes, code='R1C1', hippodrome='VINCENNES',
                         nom='PRIX DE GUERET', distance_m=2850, depart='2026-12-19T13:23:00+01:00')
        sauver(dossier / 'sources_pmu/programme_2026-12-19.json', {'programme': [cagnes, vincennes]})
        sauver(dossier / 'jalons/jours/2026-12-19.json', {'reference_utc': '2026-12-19T14:00:00+01:00'})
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

            self.assertEqual(courses_a('02:46'), [])
            self.assertEqual(courses_a('02:47'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('08:47'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('09:47'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('10:46'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('10:47'), [])
            sauver(cache / 'jalons/jours' / f'{day}.json',
                   {'reference_utc': f'{day}T12:50:00+01:00'})
            self.assertEqual(courses_a('02:49'), [])
            self.assertEqual(courses_a('02:50'), ['R2C5', 'R1C9'])
            self.assertEqual(courses_a('10:50'), [])

            def phase_a(heure):
                now = datetime.fromisoformat(f'{day}T{heure}:00+01:00')
                return avis_futurs.preparation_jour(cache, 'geny', now)

            with patch.object(avis_futurs, 'profil_preparation_disponible', return_value=True), \
                 patch.object(avis_futurs, 'commentaire_incomplet', side_effect=lambda *a: a[2]['code'] == 'R1C9'):
                self.assertEqual([c['code'] for c in phase_a('06:15')[1]], ['R1C9'])
                self.assertEqual(phase_a('08:49')[0], 'H10')
                sauver(cache / avis_futurs.PASSAGES_JOUR['geny'],
                       {'date_cible': day, 'passages': {'H10': f'{day}T06:15:00+01:00'}})
                self.assertFalse(phase_a('08:49')[1])
                self.assertEqual(phase_a('08:50')[0], 'H4')
                self.assertEqual(phase_a('09:50')[0], 'H3')
                sauver(cache / avis_futurs.ETAT, {'pause': f'{day}T10:25:00+01:00'})
                self.assertFalse(phase_a('10:24')[1])
                self.assertEqual(phase_a('10:25')[0], 'H3')
                self.assertFalse(phase_a('10:50')[1])



class RepriseAvisJ1Tests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.date = '2026-12-22'
        self.recu = {'date_cible': self.date, 'controle_utc': '2026-12-21T07:15:00+01:00'}
        self.courses = [
            dict(date=self.date, code=f'R1C{i}', hippodrome='VINCENNES',
                 nom=f'PRIX TEST {i}', discipline='TROT_ATTELE', distance_m=2700,
                 allocation_eur=52000, depart=f'{self.date}T1{i+3}:00:00+01:00', nombre_declares=2)
            for i in (1, 2)
        ]
        sauver(self.cache / 'sources_pmu/programme_2026-12-21.json',
               {'date_controle_utc': '2026-12-21T06:00:00+01:00', 'programme': [],
                'inventaire_reunions': [{'code': 'R2C1', 'hippodrome': 'AUTRE'}]})
        sauver(self.cache / f'sources_pmu/programme_{self.date}.json',
               {'date_controle_utc': '2026-12-21T06:00:00+01:00', 'programme': self.courses})
        for i in (1, 2):
            sauver(self.cache / f'partants_actuels/{self.date}_R1C{i}.json',
                   {'capture_utc': '2026-12-21T07:00:00+01:00',
                    'chevaux': {'1': {'nom': 'Éclair', 'statut_np': 'PARTANT'},
                                '2': {'nom': 'Absent', 'statut_np': 'NON_PARTANT'}}})

    def reprise(self, source, heure):
        now = datetime.fromisoformat('2026-12-21T' + heure + ':00+01:00')
        return avis_futurs.preparation_j1(self.cache, source, now)

    def test_geny_commentaire_sans_statut_ne_solde_pas_course(self):
        from pmu_geny import avis_geny
        sauver(self.cache / avis_geny.DOSSIER / f'{self.date}_R1C1_1.json', {
            'capture_utc': '2026-12-21T07:15:00+01:00', 'cheval': 'ECLAIR',
            avis_geny.COLONNES[1]: 'Commentaire avéré'})
        now = datetime.fromisoformat('2026-12-21T18:15:00+01:00')
        self.assertTrue(avis_futurs.commentaire_incomplet(
            self.cache, 'geny', self.courses[0], datetime.fromisoformat(self.courses[0]['depart']), now))

    def test_geny_statut_seul_ne_solde_pas_course_et_reprise_unique(self):
        receipt = self.cache / avis_futurs.ANTICIPATION['geny']
        self.assertEqual(len(self.reprise('geny', '07:15')), 2)
        sauver(receipt, self.recu)
        from pmu_geny import avis_geny
        for i in (1, 2):
            doc = {'capture_utc': '2026-12-21T07:15:00+01:00', 'cheval': 'ECLAIR',
                   avis_geny.COLONNES[0]: next(iter(avis_geny.STATUTS))}
            if i == 1:
                doc[avis_geny.COLONNES[1]] = 'Commentaire avéré'
            sauver(self.cache / avis_geny.DOSSIER / f'{self.date}_R1C{i}_1.json', doc)
        self.assertFalse(self.reprise('geny', '17:59'))
        sauver(self.cache / avis_futurs.ETAT, {'pause': '2026-12-21T18:35:00+01:00'})
        self.assertFalse(self.reprise('geny', '18:15'))
        routes = self.reprise('geny', '18:45')
        self.assertEqual([(c['code'], c['reprise_avis_j1']) for c in routes], [('R1C2', True)])
        sauver(receipt, dict(self.recu, reprise_soir_utc='2026-12-21T18:45:00+01:00'))
        self.assertFalse(self.reprise('geny', '19:15'))

    def test_zeturf_preuve_publiee_exclut_course_complete(self):
        from pmu_geny import avis_zeturf
        sauver(self.cache / avis_futurs.ANTICIPATION['zeturf'], self.recu)
        for i in (1, 2):
            key = f'{self.date}_R1C{i}'
            sauver(self.cache / avis_zeturf.DOSSIER / key / '20261221T061500000000Z.json',
                   {'version': 1, 'engagement': key, 'capture_utc': '2026-12-21T07:15:00+01:00',
                    'url': f'https://www.zeturf.fr/fr/course-du-jour/{self.date}/R1C{i}-vincennes-prix-test',
                    'chevaux': {'1': {'nom': 'ECLAIR',
                                      ('commentaire' if i == 1 else 'bruit_ecurie'): 'Texte sourcé recevable'}}})
        from pmu_geny import collecte_zeturf
        sauver(self.cache / collecte_zeturf.ETAT, {'pause_jusque': '2026-12-21T18:40:00+01:00'})
        self.assertFalse(self.reprise('zeturf', '18:25'))
        self.assertEqual([c['code'] for c in self.reprise('zeturf', '18:55')], ['R1C2'])

    def test_zeturf_soir_apres_journee_avec_courses_et_publication(self):
        from pmu_geny import avis_zeturf, collecte_zeturf
        from pmu_geny.publier_avis_cibles import courses_admissibles
        c = dict(self.courses[0], date='2026-12-21', depart='2026-12-21T18:10:00+01:00')
        sauver(self.cache / 'sources_pmu/programme_2026-12-21.json',
               {'date_controle_utc': '2026-12-21T06:00:00+01:00', 'programme': [c]})
        self.assertFalse(self.reprise('zeturf', '18:05'))
        key = f'{self.date}_R1C1'
        sauver(self.cache / avis_zeturf.DOSSIER / key / '20261221T061500000000Z.json',
               {'version': 1, 'engagement': key, 'capture_utc': '2026-12-21T07:15:00+01:00',
                'url': f'https://www.zeturf.fr/fr/course-du-jour/{self.date}/R1C1-vincennes-prix-test',
                'chevaux': {'1': {'nom': 'Éclair', 'commentaire': 'Texte vérifié'}}})
        self.assertEqual([x['code'] for x in self.reprise('zeturf', '18:25')], ['R1C2'])
        self.assertEqual([x['code'] for x in self.reprise('geny', '18:25')], ['R1C1', 'R1C2'])
        now = datetime.fromisoformat('2026-12-21T18:25:00+01:00')
        self.assertEqual([x['date'] for x in courses_admissibles(self.cache, now, 'zeturf')],
                         [self.date, self.date])
        self.assertEqual([x['date'] for x in courses_admissibles(self.cache, now, 'geny')],
                         [self.date, self.date])
        sauver(self.cache / collecte_zeturf.ETAT, {'pause_jusque': '2026-12-21T18:40:00+01:00'})
        self.assertFalse(self.reprise('zeturf', '18:25'))
        sauver(self.cache / avis_futurs.ANTICIPATION['zeturf'],
               dict(self.recu, controle_utc='2026-12-21T18:45:00+01:00'))
        self.assertFalse(self.reprise('zeturf', '19:25'))

    def test_main_soiree_zeturf_utilise_recu_j1_sans_collecte_du_jour(self):
        now = datetime.fromisoformat('2026-12-21T18:25:00+01:00')
        c = dict(self.courses[0], date='2026-12-21', depart='2026-12-21T16:10:00+01:00')
        sauver(self.cache / 'sources_pmu/programme_2026-12-21.json',
               {'date_controle_utc': '2026-12-21T06:00:00+01:00', 'programme': [c]})
        with patch.object(avis_futurs, 'Path', return_value=self.cache), \
             patch.object(avis_futurs, 'datetime') as horloge, \
             patch.object(avis_futurs, 'zeturf') as collecter, \
             patch('pmu_geny.persistance_production.publier'), \
             patch.dict('os.environ', {'ZETURF_COLLECTE_AUTORISEE': 'true'}), \
             patch('sys.argv', ['avis_futurs','zeturf']):
            horloge.now.return_value = now
            avis_futurs.main()
            avis_futurs.main()
        collecter.assert_called_once()
        self.assertEqual([x['date'] for x in collecter.call_args.args[1]], [self.date, self.date])
        from pmu_geny.echeances_production import lire
        self.assertEqual(lire(self.cache / avis_futurs.ANTICIPATION['zeturf'])['date_cible'], self.date)
        self.assertFalse((self.cache / avis_futurs.PASSAGES_JOUR['zeturf']).exists())

    def test_geny_soir_apres_courses_seuls_manquants_pause_et_publication(self):
        from pmu_geny import avis_geny
        from pmu_geny.publier_avis_cibles import candidats
        c = dict(self.courses[0], date='2026-12-21', depart='2026-12-21T18:10:00+01:00')
        sauver(self.cache / 'sources_pmu/programme_2026-12-21.json',
               {'date_controle_utc': '2026-12-21T06:00:00+01:00', 'programme': [c]})
        self.assertFalse(self.reprise('geny', '18:05'))
        sauver(self.cache / avis_geny.DOSSIER / f'{self.date}_R1C1_1.json', {
            'capture_utc': '2026-12-21T07:15:00+01:00', 'cheval': 'ECLAIR',
            avis_geny.COLONNES[0]: next(iter(avis_geny.STATUTS)),
            avis_geny.COLONNES[1]: 'Commentaire avéré'})
        sauver(self.cache / avis_futurs.ETAT, {'pause': '2026-12-21T18:35:00+01:00'})
        self.assertFalse(self.reprise('geny', '18:15'))
        now = datetime.fromisoformat('2026-12-21T18:45:00+01:00')
        self.assertEqual([x['code'] for x in self.reprise('geny', '18:45')], ['R1C2'])
        self.assertTrue(candidats(self.cache, 'geny', now))
        with patch.object(avis_futurs, 'Path', return_value=self.cache), \
             patch.object(avis_futurs, 'datetime') as horloge, \
             patch.object(avis_futurs, 'geny') as collecter, \
             patch('pmu_geny.persistance_production.publier'), \
             patch('sys.argv', ['avis_futurs','geny']):
            horloge.now.return_value = now
            avis_futurs.main()
            avis_futurs.main()
        collecter.assert_called_once()
        self.assertEqual([x['code'] for x in collecter.call_args.args[1]], ['R1C2'])
        self.assertTrue(collecter.call_args.kwargs['individuel_only'])
        self.assertFalse((self.cache / avis_futurs.PASSAGES_JOUR['geny']).exists())

    def test_zeturf_reprend_uniquement_courses_non_visitees_du_soir(self):
        from pmu_geny import collecte_zeturf
        stamp = '2026-12-21T18:25:00+01:00'
        sauver(self.cache / avis_futurs.ANTICIPATION['zeturf'],
               dict(self.recu, controle_utc=stamp, courses_a_verifier=['R1C1', 'R1C2']))
        sauver(self.cache / collecte_zeturf.ETAT, {'courses': {
            f'{self.date}_R1C1': {'tentative_utc': stamp, 'statut': 'AUCUN_AVIS'}}})
        reprise = self.reprise('zeturf', '19:25')
        self.assertEqual([x['code'] for x in reprise], ['R1C2'])
        self.assertTrue(reprise[0]['continuation_avis_j1'])
        sauver(self.cache / collecte_zeturf.ETAT, {'courses': {
            f'{self.date}_R1C1': {'tentative_utc': stamp},
            f'{self.date}_R1C2': {'tentative_utc': '2026-12-21T19:25:00+01:00'}}})
        self.assertFalse(self.reprise('zeturf', '19:55'))

    def test_quota_zeturf_dix_courses_et_arret_refus(self):
        now = datetime.fromisoformat('2026-12-21T07:25:00+01:00')
        courses = [dict(self.courses[0], code=f'R1C{i}') for i in range(1, 13)]
        with patch.object(avis_futurs, 'avis_ouvert', return_value=True), \
             patch.object(avis_futurs.collecte_zeturf, 'collecter', return_value='AUCUN_AVIS') as collecter:
            avis_futurs.zeturf(self.cache, courses, lambda: now, True, sleep=lambda _: None)
            self.assertEqual(collecter.call_count, 10)
            collecter.reset_mock()
            collecter.side_effect = ['AUCUN_AVIS', 'HTTP_429']
            avis_futurs.zeturf(self.cache, courses, lambda: now, True, sleep=lambda _: None)
            self.assertEqual(collecter.call_count, 2)

    def test_premier_passage_geny_ne_consomme_pas_recu_en_pause(self):
        sauver(self.cache / avis_futurs.ETAT, {'pause': '2026-12-21T08:35:00+01:00'})
        self.assertFalse(self.reprise('geny', '07:15'))
        self.assertTrue(self.reprise('geny', '08:45'))

    def test_pas_de_double_passage_si_le_premier_a_deja_eu_lieu_le_soir(self):
        sauver(self.cache / avis_futurs.ANTICIPATION['geny'],
               dict(self.recu, controle_utc='2026-12-21T18:15:00+01:00'))
        self.assertFalse(self.reprise('geny', '18:45'))
