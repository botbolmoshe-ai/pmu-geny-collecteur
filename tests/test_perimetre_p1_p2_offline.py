from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny import echeances_production as prod
from pmu_geny.perimetre_production import perimetre_du_jour
from pmu_geny.rapprochement_reunions import DELAI


class PerimetrePredictifTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.cache = Path(workspace.name)
        self.day = '2026-12-13'
        self.first = datetime.fromisoformat(f'{self.day}T14:00:00+01:00')
        self.reference = {'reference_utc': self.first.isoformat()}

        def course(n, priority):
            return {'code': f'R2C{n}', 'date': self.day, 'hippodrome': 'Hippodrome test',
                    'depart': (self.first + timedelta(minutes=10*(n-1))).isoformat(),
                    'priorite_metier': priority, 'top3_attendu': True, 'statut_pmu': 'PROGRAMMEE'}

        inventory = [course(1, 'P1'), course(2, 'P2'), course(3, 'P2'), course(4, None)]
        self.programme = {'programme': inventory[:3], 'inventaire_reunions': inventory,
                          'courses_jalons': inventory}
        self.certificats = {c['code']: {
            phase: {'version_jalons': prod.VERSION_JALONS,
                    'statut': 'PUBLIE_EN_RETARD',
                    'reference_utc': self.first.isoformat(),
                    'publication_utc': (self.first - offset + timedelta(minutes=10)).isoformat()}
            for phase, offset in prod.PHASES.items()} for c in inventory[1:]}
        self.programme_path = self.cache/'sources_pmu'/f'programme_{self.day}.json'

    def test_archives_hors_selection_exclues_du_denominateur(self):
        prod.sauver(self.programme_path, self.programme)
        prod.sauver(self.cache/'jalons/jours'/f'{self.day}.json', self.reference)
        for code, cert in self.certificats.items():
            prod.sauver(self.cache/'jalons'/f'{self.day}_{code}.json', cert)
        first, expected, _ = prod.jalons_du_jour(self.cache, self.day)
        self.assertEqual(set(expected), {'R2C1', 'R2C2', 'R2C3'})
        now = self.first + timedelta(hours=5)
        for phase in prod.PHASES:
            certified = {code for code in expected
                         if prod.preuve_jalon(self.certificats.get(code, {}).get(phase, {}), first, phase)}
            self.assertEqual(certified, {'R2C2', 'R2C3'})
            self.assertTrue(prod.preuve_jalon(self.certificats['R2C4'][phase], first, phase))
        reunion, = prod.reunions_du_jour(self.cache, self.day)
        last = self.programme['inventaire_reunions'][-1]
        self.assertEqual(reunion['dernier_depart'] + DELAI, prod.instant(last['depart']) + timedelta(minutes=30))
        scope = {row['course']['code']: row for row in perimetre_du_jour(self.cache, self.day, now)}
        self.assertTrue(scope['R2C1']['attendue'])
        self.assertFalse(scope['R2C4']['attendue'])
        self.assertTrue(scope['R2C4']['decouverte'])
        self.assertFalse(prod.filtre_evaluation(self.cache)(f'{self.day}_R2C4'))

    def test_kpi_predictif_exclut_les_publications_hors_selection(self):
        from pmu_geny.kpi_registre import calculer_kpi, totaux_reference

        prod.sauver(self.programme_path, self.programme)
        participants = {
            c['code']: {'course_key': c['code'], 'date_course': self.day, 'rncn': c['code'],
                        'numero': '1', 'cheval': 'Test', 'top3_direct_top3': 'OUI', 'ml_top3': 'OUI'}
            for c in self.programme['inventaire_reunions']
        }
        source = {'Courses & Prévisions': participants, 'Résultats & Analyse': {}}
        metrics = calculer_kpi(self.cache, source, self.first)
        self.assertEqual(metrics['Participations recensées'][0], 4)
        self.assertEqual(metrics['Partants sélectionnés TOP3 direct'][0], 3)
        self.assertEqual(metrics['Participations avec sélection ML publiée'][0], 3)
        self.assertEqual(totaux_reference(metrics)['Partants sélectionnés TOP3 direct'], 3)

    def test_audit_ecarte_intrus_et_selection_tardive_sans_modifier_les_certificats(self):
        from pmu_geny.audit_ml import audit_publications

        courses = self.programme['programme']
        inventaire = self.programme['inventaire_reunions']
        h3 = self.first - prod.PHASES['H3']
        doc = prod.document_programme({}, courses[:2], inventaire,
                                      (h3 - timedelta(minutes=1)).isoformat())
        doc = prod.document_programme(doc, courses, inventaire,
                                      (h3 + timedelta(minutes=1)).isoformat())
        prod.sauver(self.programme_path, doc)
        archives = {}
        for code, cert in self.certificats.items():
            path = self.cache/'jalons'/f'{self.day}_{code}.json'
            prod.sauver(path, cert)
            archives[path] = path.read_bytes()

        rapport = audit_publications(self.cache, self.first + timedelta(hours=5))
        h3_rejets = rapport['H3']['courses_rejetees']
        h2_rejets = rapport['H2']['courses_rejetees']
        self.assertEqual(h3_rejets[f'{self.day}_R2C4'], 'HORS_PERIMETRE_P1_P2')
        self.assertEqual(h2_rejets[f'{self.day}_R2C4'], 'HORS_PERIMETRE_P1_P2')
        self.assertEqual(h3_rejets[f'{self.day}_R2C3'], 'SELECTION_NON_EXIGIBLE_AU_JALON')
        self.assertEqual(h2_rejets[f'{self.day}_R2C3'], 'PODIUM_DEFINITIF_NON_PROUVE')
        self.assertEqual({path: path.read_bytes() for path in archives}, archives)

    def test_modification_apres_h3_et_apres_depart(self):
        archive = self.programme
        initial = [c for c in archive['programme'] if c['code'] != 'R2C3']
        first = self.first
        h3, h2 = (first - prod.PHASES[phase] for phase in ('H3', 'H2'))
        doc = prod.document_programme({}, initial, archive['inventaire_reunions'],
                                      (h3 - timedelta(minutes=1)).isoformat())
        changement = (h3 + timedelta(minutes=1)).isoformat()
        doc = prod.document_programme(doc, archive['programme'], archive['inventaire_reunions'], changement)
        idem = prod.document_programme(doc, archive['programme'], archive['inventaire_reunions'], h2.isoformat())
        self.assertEqual(doc['perimetre_predictif'], idem['perimetre_predictif'])
        self.assertEqual(prod.statut_selection(doc, 'R2C3', h3), 'SELECTION_MODIFIEE_APRES_LIMITE')
        self.assertEqual(prod.statut_selection(doc, 'R2C3', h2), 'EXIGIBLE')
        prod.sauver(self.cache/'jalons/jours'/f'{self.day}.json', {'reference_utc': first.isoformat()})
        prod.sauver(self.programme_path, doc)
        _, due, _ = prod.planifier_jalons(self.cache, self.day, h3 + timedelta(minutes=2))
        self.assertTrue(due)
        self.assertNotIn(f'{self.day}_R2C3', {item['course'] for item in due})
        _, due, _ = prod.planifier_jalons(self.cache, self.day, prod.instant(doc['programme'][-1]['depart']) + timedelta(hours=5))
        self.assertEqual(due, [])
