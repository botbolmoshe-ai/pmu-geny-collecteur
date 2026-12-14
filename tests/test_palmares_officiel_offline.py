from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pmu_geny.echeances_production import sauver
from pmu_geny.palmares_officiel import charger_palmares
from pmu_geny.profils_partants import afficher_profils


class PalmaresOfficielTest(TestCase):
    def test_podium_atteste_sans_promouvoir_une_identite_par_nom_seul(self):
        with TemporaryDirectory() as dossier:
            cache = Path(dossier)
            jour, code = '2026-12-13', 'R1C4'
            nom = f'{jour}_{code}.json'
            depart, fin = f'{jour}T15:00:00+01:00', f'{jour}T15:05:00+01:00'
            source = 'https://online.turfinfo.api.pmu.fr/rest/client/1/programme/13122026/R1/C4/participants'
            sauver(cache/'sources_pmu'/f'programme_{jour}.json', {'programme': [{
                'code': code, 'nom': 'Prix Exemple', 'depart': depart, 'hippodrome': 'Vincennes',
                'discipline': 'TROT_ATTELE', 'parametres_pmu': {'conditions': 'Attelé. Groupe I.'}}]})
            sauver(cache/'sorties_pmu'/nom, {'course': nom[:-5], 'date': jour,
                'hippodrome': 'Vincennes', 'discipline': 'TROT_ATTELE', 'depart': depart, 'source': source,
                'sorties': [
                    {'id_geny': '123456', 'id_pmu': 'A', 'nom': 'Astre',
                     'numero': 8, 'rang': 1, 'methode_identite': 'ID_PMU_VERIFIE', 'verifie_utc': fin},
                    {'id_geny': '234567', 'id_pmu': 'B', 'nom': 'Belle',
                     'numero': 9, 'rang': 2, 'methode_identite': 'NOM_EXACT_UNIQUE', 'verifie_utc': fin}]})
            arrivee = {'date': jour, 'course': code, 'source': 'PMU_API_PARTICIPANTS', 'verifie_utc': fin,
                       'podium_definitif_pmu': [8, 9, 10],
                       'arrivee': [{'numero': n, 'rang': i} for i, n in enumerate((8, 9, 10), 1)]}
            sauver(cache/'arrivees'/nom, arrivee)
            now = datetime.fromisoformat(fin)
            preuves = charger_palmares(cache, now)
            self.assertEqual(list(preuves), [('123456', 'ASTRE')])
            signal = {'version_profils': 'test', 'calcule_sur_releve_utc': fin,
                      'sorties_verifiees': 1, 'sorties_observees': 1, 'performeur_regulier': True}
            profil, indices = afficher_profils(signal, preuves['123456', 'ASTRE'])
            self.assertEqual(profil, 'Performeur régulier')
            self.assertIn('Palmarès officiel PMU', indices)
            self.assertEqual(charger_palmares(cache, datetime.fromisoformat(depart)), {})
            arrivee['podium_definitif_pmu'] = [9, 8, 10]
            sauver(cache/'arrivees'/nom, arrivee)
            self.assertEqual(charger_palmares(cache, now), {})
