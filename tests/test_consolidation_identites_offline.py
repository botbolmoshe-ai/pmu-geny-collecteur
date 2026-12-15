from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pmu_geny.historiques_incrementaux import ecrire
from pmu_geny.identites_chevaux import IndexGeny
from pmu_geny.liaison_chevaux_v22 import nom_geny_concordant


class ConsolidationIdentites(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.now = datetime.now(timezone.utc)
        self.nom = 'Éclair du Nord'
        self.id = '123456'
        self.fiche = {'id': self.id, 'nom': self.nom, 'nationalite_geny': 'BE',
                      'url_geny': 'https://www.geny.com/cheval/123456-eclair'}
        self.cheval = {'nom': 'ECLAIR DU NORD (BEL)', 'id': self.id, 'geny': self.fiche,
                       'id_pmu': 'pmu-eclair', 'preuve_identite': 'COURSE_GENY_VERIFIEE',
                       'annee_naissance_pmu': 2020, 'vu_utc': self.now.isoformat()}

    def file(self, horse, folder='collecte_incrementale'):
        ecrire(self.cache / folder / 'etat.json', {'chevaux': {'test': horse}})

    def test_file_reutilisee_commune_et_association_stable(self):
        self.file(self.cheval)
        self.assertFalse(IndexGeny(self.cache, lire_files=False).resoudre(self.cheval['nom'])[0])
        index = IndexGeny(self.cache, observation=self.now)
        for name in ('ECLAIR DU NORD (BEL)', 'ÉCLAIR-DU-NORD', 'Eclair du nord'):
            lien, methode = index.resoudre(name, id_pmu='pmu-eclair', annee=2020)
            self.assertEqual((lien['id'], methode), (self.id, 'ID_PMU_VERIFIE'))
        self.assertFalse(index.resoudre('Éclair du Nord (GER)')[0])
        self.assertFalse(index.resoudre(self.cheval['nom'], id_pmu='pmu-eclair', annee=2021)[0])
        self.assertFalse(IndexGeny(self.cache, observation=self.now - timedelta(seconds=1))
                         .resoudre(self.cheval['nom'])[0])
        self.assertFalse((self.cache / 'sources_geny').exists())

    def test_liens_candidats_et_mauvaise_source_non_reutilises(self):
        for change in ({'preuve_identite': 'NOM_EXACT_UNIQUE'}, {'conflit_identite': True},
                       {'id': '999999'}, {'geny': {**self.fiche, 'url_geny': 'https://example.com/cheval/123456'}},
                       {'geny': {**self.fiche, 'nationalite_geny': 'DE'}}):
            self.file(self.cheval | change)
            self.assertFalse(IndexGeny(self.cache).resoudre(self.cheval['nom'])[0], change)

    def test_deux_preuves_pmu_incompatibles_ne_sont_pas_departagees(self):
        self.file(self.cheval)
        self.file(self.cheval | {'id': '654321', 'geny': self.fiche | {
            'id': '654321', 'url_geny': 'https://www.geny.com/cheval/654321'}}, 'rattrapage_historiques')
        index = IndexGeny(self.cache)
        self.assertEqual(index.resoudre(self.cheval['nom'], id_pmu='pmu-eclair'), ({}, 'NOM_AMBIGU'))

    def test_suffixe_neutralise_uniquement_sur_preuve_du_pays(self):
        for suffix, country in [('BEL', 'BE'), ('GER', 'DE'), ('NOR', 'NO')]:
            self.assertTrue(nom_geny_concordant(f'Éclair du Nord ({suffix})',
                                               self.fiche | {'nationalite_geny': country}))
        self.assertFalse(nom_geny_concordant('Éclair du Nord (G)', self.fiche))
        self.assertFalse(nom_geny_concordant('Éclair du Nord (BEL)', self.fiche | {'nationalite_geny': None}))

    def test_alias_atteste_ne_rend_pas_le_nom_de_base_ambigu(self):
        self.file(self.cheval)
        snapshots = [{'nom': self.cheval['nom'], 'id': self.id, 'source_url': self.fiche['url_geny']}]
        index = IndexGeny(self.cache, observations=snapshots)
        self.assertEqual(index.resoudre(self.nom)[0]['id'], self.id)
        index.ajouter('Autre cheval', self.id, self.fiche['url_geny'], 'CAPTURE_GENY')
        self.assertEqual(index.resoudre(self.nom), ({}, 'NOM_AMBIGU'))

    def test_audit_ne_compte_pas_deux_engagements_pour_le_meme_pmu(self):
        from pmu_geny.audit_referentiel_geny import auditer

        self.file(self.cheval)
        for event in ('2026-12-13_R1C1', '2026-12-14_R1C1'):
            ecrire(self.cache / 'partants_actuels' / (event + '.json'), {
                'source': 'PMU_API_PARTICIPANTS', 'capture_utc': self.now.isoformat(),
                'chevaux': {'8': {**self.cheval, 'statut_np': 'PARTANT', 'age_ans': 6},
                            '9': {'nom': 'Non partant', 'statut_np': 'NON_PARTANT'}}})
        lignes = auditer(self.cache, self.now)
        self.assertEqual(list(lignes), ['PMU:pmu-eclair'])
        self.assertEqual(lignes['PMU:pmu-eclair']['engagements'], 2)
        self.assertEqual(lignes['PMU:pmu-eclair']['id_geny'], self.id)
        self.assertEqual(lignes['PMU:pmu-eclair']['etat'], 'A_VERIFIER')

    def test_vue_du_stock_relie_une_ancienne_entree_sans_coordonnees(self):
        from dashboard.trot_analytics.correspondance_geny import CHAMP, CONFIRMEE
        from pmu_geny.reconciliation_historiques import ReconciliationHistoriques

        self.file(self.cheval)
        ancien = {'nom': 'Éclair du Nord (BEL)', 'id_pmu': 'pmu-eclair'}
        self.file(ancien, 'rattrapage_historiques')
        view = ReconciliationHistoriques(self.cache, [], now=self.now)
        entry = view.stock()['test']
        self.assertEqual((entry[CHAMP], entry['_id_geny_correspondance']), (CONFIRMEE, self.id))
        self.assertEqual(entry['historique_statut'], 'GENY_IDENTIFIE_CARRIERE_MANQUANTE')
        self.assertNotEqual(view.stock_entry(ancien | {'conflit_identite': True})[CHAMP], CONFIRMEE)
        self.assertNotEqual(view.stock_entry(ancien | {'identifiant_externe_non_reconcilie': True})[CHAMP], CONFIRMEE)

    def test_repertoire_archive_deja_enregistre_reutilise_avec_le_meme_partant_pmu(self):
        from pmu_geny.echeances_production import PARIS
        from pmu_geny.geny_public import cle_course

        depart = self.now - timedelta(days=1)
        local = depart.astimezone(PARIS)
        day = local.date().isoformat()
        event = day + '_R2C5'
        nom = 'ECLAIR DU NORD'
        fiche = self.fiche | {'preuve': 'REPERTOIRE_GENY', 'course': '456789'}
        horse = self.cheval | {'nom': nom, 'engagement': event, 'numero': '3',
                               'geny': fiche, 'preuve_identite': ''}
        self.file(horse)
        ecrire(self.cache / 'orchestration' / (day + '.json'), {'courses': {
            'R2C5': {'depart': depart.isoformat(), 'hippodrome': 'Le Mans'}}})
        key = cle_course('Le Mans', 5, local.strftime('%H:%M:%S'))
        ecrire(self.cache / 'sources_geny/repertoires' / (day + '.json'), {
            'capture': depart.isoformat(), 'liens': {key: {'3': fiche}}})
        path = self.cache / 'partants_actuels' / (event + '.json')
        runner = {'nom': nom, 'id_pmu': 'pmu-eclair', 'statut_np': 'PARTANT'}
        ecrire(path, {'source': 'PMU_API_PARTICIPANTS', 'capture_utc': depart.isoformat(),
                      'chevaux': {'3': runner}})
        self.assertEqual(IndexGeny(self.cache).resoudre(nom, id_pmu='pmu-eclair')[0]['id'], self.id)
        ecrire(path, {'source': 'PMU_API_PARTICIPANTS', 'capture_utc': depart.isoformat(),
                      'chevaux': {'3': runner | {'statut_np': 'NON_PARTANT'}}})
        self.assertFalse(IndexGeny(self.cache).resoudre(nom)[0])
