import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny import avis_zeturf as avis
from pmu_geny.echeances_production import instant
from pmu_geny.sync_google_sheets import plan_sheet


class AvisZeturfTests(unittest.TestCase):
    def test_jalon_identite_et_contenu(self):
        engagement = '2026-12-08_R1C1'
        depart = instant('2026-12-08T12:55:00Z')
        with TemporaryDirectory() as temporaire:
            cache = Path(temporaire)
            dossier = cache / avis.DOSSIER / engagement
            dossier.mkdir(parents=True)
            releve = {
                'version': 1, 'engagement': engagement,
                'url': 'https://www.zeturf.fr/fr/course-du-jour/2026-12-08/R1C1-vincennes-exemple',
                'capture_utc': '2026-12-08T09:30:00Z',
                'chevaux': {'1': {'nom': 'Étoile d’Or', 'commentaire': 'Il retrouve son parcours favori.'},
                            '4': {'nom': 'Sans avis', 'commentaire': 'Tous les paramètres sont réunis.'}},
            }
            (dossier / 'premier.json').write_text(json.dumps(releve), encoding='utf-8')
            releve['capture_utc'] = '2026-12-08T10:15:00Z'
            # Un relevé limité aux bruits d'écurie ne doit pas masquer l'avis précédent.
            releve['chevaux']['1'].pop('commentaire')
            releve['chevaux']['1']['bruit_ecurie'] = 'Elle est idéalement engagée.'
            (dossier / 'second.json').write_text(json.dumps(releve), encoding='utf-8')
            releve['capture_utc'] = '2026-12-08T13:15:00Z'
            releve['chevaux']['1']['commentaire'] = 'Elle a gagné.'
            (dossier / 'tardif.json').write_text(json.dumps(releve), encoding='utf-8')

            h3 = avis.observations(cache, engagement, depart, instant('2026-12-08T09:55:00Z'))
            h2 = avis.observations(cache, engagement, depart, instant('2026-12-08T10:55:00Z'))
            apres = avis.observations(cache, engagement, depart, instant('2026-12-08T14:00:00Z'))
            ancien = avis.champs_partant(h3, 1, "Etoile d'Or")
            nouveau = avis.champs_partant(h2, 1, "Etoile d'Or")
            self.assertIn(avis.COMMENTAIRE, ancien)
            self.assertNotIn(avis.BRUIT, ancien)
            self.assertIn(avis.BRUIT, nouveau)
            self.assertEqual(nouveau[avis.COMMENTAIRE], ancien[avis.COMMENTAIRE])
            self.assertIn('09:30:00+00:00', nouveau[avis.SOURCE])
            self.assertIn('10:15:00+00:00', nouveau[avis.SOURCE])
            self.assertEqual(h2, apres)
            self.assertFalse(avis.champs_partant(h2, 1, 'Autre cheval'))
            self.assertFalse(avis.champs_partant(h2, 4, 'Sans avis'))
            self.assertEqual(avis.variables(nouveau)['zeturf_ecurie_engagement'], 1)
            self.assertNotIn('zeturf_ecurie_engagement', avis.variables(ancien))

    def test_suffixe_pays_pmu_avec_numero_et_identite_unique(self):
        champs = {avis.COMMENTAIRE: 'Texte sourcé', avis.SOURCE: 'preuve'}
        releves = {('9', 'JUSTALADY'): champs}
        self.assertEqual(avis.champs_partant(releves, 9, 'JUST A LADY (DEN)'), champs)
        self.assertEqual(avis.champs_partant(releves, 9, 'Just a Lady'), champs)
        self.assertFalse(avis.champs_partant(releves, 8, 'JUST A LADY (DEN)'))
        self.assertFalse(avis.champs_partant(releves, 9, 'JUST A LADY (XYZ)'))
        self.assertFalse(avis.champs_partant(releves, 9, 'AUTRE (DEN)'))
        self.assertFalse(avis.champs_partant({('9', 'JUSTALADYGER'): champs}, 9, 'JUST A LADY (DEN)'))
        self.assertFalse(avis.champs_partant({**releves, ('9', 'AUTRE'): champs}, 9, 'JUST A LADY (DEN)'))

    def test_entetes_crees_avec_un_releve(self):
        cle = ['course_key', 'numero']
        partant = {'course_key': 'course', 'numero': '1'}
        sans, *_ = plan_sheet(cle, [], {'course|1': partant}, 'Courses & Prévisions')
        avec, *_ = plan_sheet(cle, [], {'course|1': {**partant, avis.SOURCE: 'preuve',
                                                     avis.COMMENTAIRE: 'Avis'}}, 'Courses & Prévisions')
        self.assertTrue(set(avis.LIBELLES).isdisjoint(sans))
        self.assertTrue(avis.LIBELLES.keys() <= set(avec))
