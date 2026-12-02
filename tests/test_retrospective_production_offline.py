from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.echeances_production import lire, planifier, sauver
from pmu_geny.retrospective_production import SUIVI_RECETTE, arreter_recette, bilan_a_produire, cloturer, enregistrer_cycle, fichier


class RetrospectiveProductionTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        self.jour = '2026-12-01'
        self.now = datetime(2026, 12, 1, 23, 5, tzinfo=timezone.utc)

    def test_tick_de_cloture_distinct_de_la_preparation_et_reprise_bornee(self):
        sauver(self.cache/'sources_pmu/programme_2026-12-02.json', {'date_controle_utc': self.now.isoformat()})
        self.assertEqual(planifier(self.cache, self.now)['mode'], 'BILAN')
        self.assertEqual(planifier(self.cache, self.now)['date_bilan'], self.jour)
        cloturer(self.cache, self.jour, self.now)
        path = self.cache/fichier(self.jour)
        sauver(path, {**lire(path), 'dernier_audit_utc': self.now.isoformat(), 'tentatives_audit': 1})
        self.assertFalse(bilan_a_produire(self.cache, self.now.date(), self.now + timedelta(minutes=59)))
        self.assertTrue(bilan_a_produire(self.cache, self.now.date(), self.now + timedelta(hours=1)))
        sauver(path, {**lire(path), 'tentatives_audit': 3})
        self.assertFalse(bilan_a_produire(self.cache, self.now.date(), self.now + timedelta(hours=1)))

    def test_relecture_absente_ou_tardive_et_origine_manuelle_ecartent_la_journee(self):
        run = self.now - timedelta(hours=10)
        plan = {'date': self.jour, 'mode': 'JALONS', 'plan_utc': run.isoformat(),
                'jalons_dus': [{'phase': 'H3', 'course': f'{self.jour}_R1C1'}]}
        sauver(self.cache/'qualite/dernier_controle_production.json', {
            'plan': {**plan, 'plan_utc': (run - timedelta(hours=1)).isoformat()}, 'publication_reussie': True})
        for _ in range(2):
            enregistrer_cycle(self.cache, plan, run, run_id='42', tentative='1',
                              source='MANUEL_OU_NON_ATTESTE', etapes={'persistance': 'success'})
        bilan = cloturer(self.cache, self.jour, self.now)
        self.assertEqual(len(bilan['cycles']), 1)
        self.assertIsNone(bilan['cycles']['42.1']['publication_reussie'])
        self.assertIn('H3_HORS_TOLERANCE_OU_NON_PROUVE', bilan['alertes'])
        self.assertIn('INTERVENTION_MANUELLE_OU_ORIGINE_NON_PROUVEE', bilan['alertes'])

    def test_arret_conserve_les_preuves_et_ne_relance_pas_le_compteur(self):
        path = self.cache / SUIVI_RECETTE
        origine = {'statut': 'EN_COURS', 'jours': {self.jour: 'ECARTS_OU_PREUVES_MANQUANTES'},
                   'conformes': 0, 'attendus': 7}
        sauver(path, origine)
        arreter_recette(self.cache, self.now)
        archive = lire(path)
        self.assertEqual(archive, {**origine, 'statut': 'ARRETEE', 'arret_utc': self.now.isoformat()})
        sauver(self.cache / fichier('2026-12-02'), {'statut': 'CONFORME'})
        arreter_recette(self.cache, self.now + timedelta(days=1))
        self.assertEqual(lire(path), archive)

    def test_audit_manuel_reste_une_intervention_apres_une_reprise_automatique(self):
        sauver(self.cache/fichier(self.jour), {
            'audits': {'41.1': {'source': 'MANUEL_OU_NON_ATTESTE'},
                       '42.1': {'source': 'AUTOMATIQUE'}},
            'verification_vues': {'run': '42', 'sheets': True, 'streamlit': True, 'integrite': True},
        })
        bilan = cloturer(self.cache, self.jour, self.now)
        self.assertIn('INTERVENTION_MANUELLE_OU_ORIGINE_NON_PROUVEE', bilan['alertes'])
        self.assertNotIn('COHERENCE_SHEETS_STREAMLIT_OU_INTEGRITE_NON_PROUVEE', bilan['alertes'])
