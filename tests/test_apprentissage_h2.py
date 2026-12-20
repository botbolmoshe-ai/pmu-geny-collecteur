from datetime import datetime
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.apprentissage_h2 import VERSION, SOURCE
from pmu_geny.echeances_production import VERSION_JALONS, sauver
from pmu_geny.ml_v19 import MODEL_SCHEMA, dataset, pmu_rows


class ApprentissageH2Tests(unittest.TestCase):
    def setUp(self):
        dossier = TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.cache = Path(dossier.name)
        self.key = '2026-12-22_R1C1'
        self.day = self.key[:10]
        self.depart = self.day + 'T13:55:00+01:00'
        self.heure_h2 = self.day + 'T11:55:00+01:00'
        self.observation = self.day + 'T11:55:30+01:00'
        self.calcul = self.day + 'T11:55:40+01:00'
        self.publication = self.day + 'T11:56:30+01:00'
        self.now = datetime.fromisoformat(self.day + 'T15:00:00+01:00')
        self.reference = dict(date=self.day, code='R1C1', hippodrome='Vincennes',
                              nom='Prix de la Tremblade', discipline='TROT_ATTELE', distance_m=2850)
        self.archive = self.cache / 'jalons' / self.key / 'H2_ml_test.json'
        self.jalons = self.cache / 'jalons' / f'{self.key}.json'
        self.depart_photo = self.cache / 'ml' / 'instantanes' / f'{self.key}.json'
        self.hors_h2()

    def sorties(self, avis, nums=(1, 2, 3, 4)):
        return [dict(numero=n, nom='Cheval '+str(n), cheval_id=str(n),
                     features={'avis_pmu_score_texte': avis}) for n in nums]

    def hors_h2(self):
        sauver(self.depart_photo, {**self.reference, 'depart': self.depart,
            'capture_utc': self.day + 'T09:55:00+01:00',
            'features_schema': MODEL_SCHEMA, 'source': SOURCE, 'chevaux': self.sorties(0)})
        sauver(self.cache / 'arrivees' / f'{self.key}.json', {
            'date': self.day, 'course': 'R1C1', 'hippodrome': 'Vincennes', 'source': SOURCE,
            'verifie_utc': self.day + 'T14:10:00+01:00', 'podium_definitif_pmu': [1, 2, 3],
            'arrivee': [{'numero': i, 'rang': i} for i in (1, 2, 3)]})
        sauver(self.cache / 'jalons' / 'jours' / f'{self.day}.json', {'reference_utc': self.depart})

    def h2(self, *, contrat=True, photo=None, publication=None, avis_observes=None):
        rows = self.sorties(1) if photo is None else photo
        doc = {'date': self.day, 'course': 'R1C1', 'depart': self.depart, 'calcul_utc': self.calcul,
               'donnees_observees_utc': self.observation, 'entrees_modele': rows,
               'classement_complet': rows, 'top3': rows[:3]}
        if avis_observes:
            doc['avis_observes_utc'] = avis_observes
        if contrat:
            doc.update(contrat_entrees_apprentissage=VERSION, source_entrees_apprentissage=SOURCE,
                       schema_entrees_apprentissage=MODEL_SCHEMA)
        sauver(self.archive, doc)
        horaire = publication or self.publication
        proof = {'fichier': str(self.archive.relative_to(self.cache)),
                 'sha256': hashlib.sha256(self.archive.read_bytes()).hexdigest(),
                 'calcul_utc': self.calcul, 'publication_utc': horaire, 'lecture_sheets_utc': horaire,
                 'capture_partants_utc': self.observation,
                 'programme_pmu': {'identite': self.reference, 'depart': self.depart}}
        sauver(self.jalons, {'H2': {'reference_utc': self.depart, 'echeance': self.heure_h2,
                                    'publication_utc': horaire, 'version_jalons': VERSION_JALONS,
                                    'statut': 'PUBLIE_A_TEMPS', 'versions': {'ml': proof}}})

    def test_prefere_h2_une_seule_fois_sans_reecrire_la_premiere_photo(self):
        ancienne = self.depart_photo.read_bytes()
        self.h2(photo=self.sorties(1, (1, 2, 3)))
        rows, n = dataset(self.cache, self.now)
        self.assertEqual((n, len(rows)), (1, 3))
        self.assertTrue(all(r['capture_qualifiante'] and r['photo_apprentissage'] == 'H2_CERTIFIE' for r in rows))
        self.assertEqual(rows[0]['features']['avis_pmu_score_texte'], 1)
        self.assertEqual(self.depart_photo.read_bytes(), ancienne)
        self.depart_photo.unlink()
        self.assertEqual(dataset(self.cache, self.now)[1], 1)

    def test_aucun_h2_historique_non_marque_ni_course_sans_arrivee(self):
        self.h2(contrat=False)
        rows, n = dataset(self.cache, self.now)
        self.assertEqual((n, len(rows)), (1, 4))
        self.assertEqual(rows[0]['features']['avis_pmu_score_texte'], 0)
        self.h2()
        avant_arrivee = datetime.fromisoformat(self.day + 'T14:00:00+01:00')
        self.assertEqual(dataset(self.cache, avant_arrivee), ([], 0))

    def test_repli_si_photo_tardive_incomplete_alteree_ou_certificat_invalide(self):
        for cas in ('tardive', 'incomplete', 'alteree', 'illisible'):
            with self.subTest(cas=cas):
                if cas == 'tardive':
                    self.h2(publication=self.day + 'T14:05:00+01:00')
                elif cas == 'incomplete':
                    self.h2(photo=self.sorties(1, (1, 2, 4)))
                else:
                    self.h2()
                    mauvais = self.archive if cas == 'alteree' else self.jalons
                    mauvais.write_text('{', encoding='utf-8')
                rows, n = dataset(self.cache, self.now)
                self.assertEqual((n, len(rows)), (1, 4))
                self.assertEqual(rows[0]['features']['avis_pmu_score_texte'], 0)

    def test_ml_inclut_un_commentaire_recu_entre_partants_et_calcul(self):
        course = {**self.reference, 'depart': self.depart, 'nombre_declares': 3}
        raw = {'participants': [{'numPmu': n, 'nom': f'Cheval {n}', 'nonPartant': False}
                                for n in (1, 2, 3)]}
        capture = datetime.fromisoformat(self.observation)
        avis_at = self.day + 'T11:55:35+01:00'
        sauver(self.cache / 'avis_experts' / f'{self.key}.json',
               {'version': 23, 'date': self.day, 'course': 'R1C1', 'sources': {'pmu': {
                   'capture_utc': avis_at, 'chevaux': {'1': {'nom': 'Cheval 1',
                                        'commentaire': 'En grande forme'}}}}})
        avant = pmu_rows(self.cache, course, raw, capture)
        apres = pmu_rows(self.cache, course, raw, capture, observation_avis=datetime.fromisoformat(avis_at))
        invalide = pmu_rows(self.cache, course, raw, capture, observation_avis=datetime.fromisoformat(self.depart))
        self.assertEqual((avant[0], apres[0], invalide[0]), ('OK', 'OK', 'OK'))
        self.assertNotIn('avis_pmu_score_texte', avant[1][0]['features'])
        self.assertIn('avis_pmu_score_texte', apres[1][0]['features'])
        self.assertNotIn('avis_pmu_score_texte', invalide[1][0]['features'])

    def test_photo_h2_reutilise_l_heure_reelle_des_avis_sans_fuite(self):
        avis_at = self.day + 'T11:55:35+01:00'
        self.h2(avis_observes=avis_at)
        self.assertEqual(dataset(self.cache, self.now)[0][0]['observation_utc'], avis_at)
        self.h2(avis_observes=self.day + 'T11:56:01+01:00')
        self.assertEqual(dataset(self.cache, self.now)[0][0]['features']['avis_pmu_score_texte'], 0)
