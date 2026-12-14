from datetime import datetime
from unittest.mock import patch
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.echeances_production import sauver
from pmu_geny.validation_ml_attele import (
    CHAMPS, corpus, direct_apparie, entrainer, evaluer,
    prevoir_a_venir,
)


class ValidationMLAtteleTest(unittest.TestCase):
    def test_comparaison_sans_fuite_et_sur_le_meme_releve(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, sortie = root / 'archives', root / 'validation'
            sortie.mkdir()
            cle = '2026-12-01_R1C1'
            observation = '2026-12-01T10:00:00+00:00'
            capture = '2026-12-01T10:01:00+00:00'
            depart = '2026-12-01T12:00:00+00:00'
            arrivee = '2026-12-01T12:05:00+00:00'
            chevaux = [
                {'numero': n, 'nom': f'CHEVAL {n}',
                 'features': {**dict.fromkeys(CHAMPS, n), 'discipline_montee': 0}}
                for n in range(1, 5)
            ]
            sauver(source / 'ml/instantanes' / f'{cle}.json', {
                'date': '2026-12-01', 'code': 'R1C1', 'depart': depart, 'capture_utc': capture,
                'observation_utc': observation, 'source': 'PMU_API_PARTICIPANTS',
                'features_schema': 'pmu-podium-v34', 'chevaux': [
                    {**h, 'features': {**h['features'], 'meteo_pluie_mm': 1.0}} for h in chevaux],
            })
            resultat = {
                'source': 'PMU_API_PARTICIPANTS', 'verifie_utc': arrivee,
                'podium_definitif_pmu': [1, 2, 3], 'statuts_participation': dict.fromkeys('1234', 'PARTANT'),
                'arrivee': [{'numero': n, 'rang': n} for n in range(1, 5)],
            }
            sauver(source / 'arrivees' / f'{cle}.json', resultat)
            path = source / 'pronostics' / 'direct.json'
            sauver(path, {
                'date': '2026-12-01', 'course': 'R1C1', 'depart': depart, 'calcul_utc': capture,
                'donnees_observees_utc': observation, 'classement_complet': chevaux, 'top3': chevaux[:3],
            })
            cert = {'calcul_utc': capture, 'publication_utc': capture, 'lecture_sheets_utc': capture,
                    'capture_partants_utc': observation, 'fichier': 'pronostics/direct.json',
                    'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            jalon = source / 'jalons' / f'{cle}.json'
            sauver(jalon, {'H3': {'versions': {'direct': cert}}})
            now = datetime.fromisoformat('2026-12-01T13:00:00+00:00')
            admises, _ = corpus(source, now)
            rows = admises[cle][0]
            self.assertTrue(all('meteo_pluie_mm' not in row['features'] for row in rows))
            self.assertIsNotNone(direct_apparie(source, cle, rows))

            labels_anterieurs = [{**r, 'verifie_utc': '2026-11-30T12:05:00+00:00'} for r in rows]
            modele = entrainer(labels_anterieurs, 'test', sortie, 'reference')
            modele['fige_utc'] = '2026-12-01T09:00:00+00:00'
            mesure = evaluer(source, admises, {'reference': modele}, sortie)[cle]
            self.assertEqual(len(mesure['top3_reference']), 3)
            self.assertEqual(mesure['direct'], 3)
            self.assertEqual(mesure['reference_sha256'], modele['modele_sha256'])
            avant_depart = datetime.fromisoformat('2026-12-01T11:00:00+00:00')
            with patch('pmu_geny.validation_ml_attele.datetime') as horloge:
                horloge.now.return_value = avant_depart
                obtenu = prevoir_a_venir(source, sortie, {'reference': modele}, avant_depart)
            self.assertEqual(obtenu[cle]['top3_ml'], mesure['top3_reference'])
            self.assertNotIn(cle, prevoir_a_venir(source, sortie, {'reference': modele}, now))
            modele['fige_utc'] = observation
            self.assertEqual(evaluer(source, admises, {'reference': modele}, sortie), {})

            cert['capture_partants_utc'] = capture
            sauver(jalon, {'H3': {'versions': {'direct': cert}}})
            self.assertIsNone(direct_apparie(source, cle, rows))

            resultat['statuts_participation']['4'] = 'NON_PARTANT'
            sauver(source / 'arrivees' / f'{cle}.json', resultat)
            admises, rejets = corpus(source, now)
            self.assertEqual(admises, {})
            self.assertEqual(rejets['PARTANTS_MODIFIES_APRES_CAPTURE'], 1)
