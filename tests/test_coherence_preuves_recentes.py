from datetime import datetime
import unittest

from pmu_geny.avis_direct import variables_pmu
from pmu_geny.profils_partants import sorties_verifiees
from pmu_geny.tandem_carriere import evaluer


class CoherencePreuvesRecentes(unittest.TestCase):
    def setUp(self):
        self.obs = datetime.fromisoformat('2026-12-29T11:55:00+01:00')
        self.course = dict(depart='2026-12-29T13:55:00+01:00', discipline='TROT_ATTELE',
                           hippodrome='Vincennes', distance_m=2700)
        self.profil = {'driver_jockey': 'Ch. Martens'}
        self.geny = [dict(date=date, classement=rang, discipline='Attelé', distance_m=2700,
                          hippodrome='Vincennes', driver_geny='Ch. Martens')
                     for date, rang in [('2026-11-12', '2'), ('2026-10-12', '3'), ('2026-09-20', '5')]]
        self.pmu = dict(date='2026-12-14', classement='4', discipline='TROT_ATTELE',
                        hippodrome='Cagnes-sur-Mer', distance_m=2700,
                        source_url='https://online.turfinfo.api.pmu.fr/rest/client/7/programme/14122026/R4/C3/participants',
                        course_pmu='2026-12-14_R4C3', verifie_utc='2026-12-14T18:00:00+01:00')
        self.lien = {'cheval_id': '2761944', 'methode': 'ID_PMU_VERIFIE', 'historique': {
            'identifiant_cheval': '2761944', 'statut': 'COMPLET',
            'source_url': 'https://www.geny.com/cheval/2761944',
            'extrait_utc': '2026-12-05T10:00:00+01:00', 'performances': self.geny + [self.pmu]}}

    def evaluer(self):
        return evaluer(self.course, self.profil, self.lien, self.obs)

    def test_pmu_recent_complete_forme_sans_inventer_driver(self):
        result = self.evaluer()
        self.assertEqual(result['jours_depuis_derniere_sortie_documentee'], 15)
        self.assertEqual(result['variables']['tandem_c_forme_sorties_120j'], 4)
        self.assertEqual(result['variables']['tandem_c_forme_podiums_120j'], .5)
        self.assertEqual((result['sorties'], result['podiums'], result['bonus_direct']), (3, 2, 0))
        sorties = sorties_verifiees(self.course, self.lien, self.obs)
        self.assertEqual((len(sorties), sorties[0].anciennete), (4, 15))

    def test_aucune_fuite_et_aucune_preuve_inventee(self):
        for invalide in ({'verifie_utc': '2026-12-29T12:00:00+01:00'},
                         {'verifie_utc': '2026-12-13T18:00:00+01:00'},
                         {'verifie_utc': None}, {'course_pmu': '2026-12-13_R4C3'},
                         {'source_url': 'https://unknown.example/participants'}):
            with self.subTest(invalide=invalide):
                self.lien['historique']['performances'] = self.geny + [{**self.pmu, **invalide}]
                self.assertEqual(self.evaluer()['jours_depuis_derniere_sortie_documentee'], 47)
                self.assertEqual(len(sorties_verifiees(self.course, self.lien, self.obs)), 3)

    def test_doublon_pmu_ne_compte_qu_une_fois(self):
        self.lien['historique']['performances'].append(self.pmu.copy())
        self.test_pmu_recent_complete_forme_sans_inventer_driver()

    def test_engagement_interessant_reconnu_sans_extrapolation(self):
        for phrase, attendu in (
            ('Il fait face à un engagement intéressant et ambitionnera une place parmi les cinq premiers.', .1),
            ('Ce n’est pas un engagement intéressant.', 0),
            ('Il vise une place parmi les cinq premiers.', 0),
            ('Engagement intéressant. Engagement idéal.', .1),
        ):
            with self.subTest(phrase=phrase):
                avis = {'chevaux': {'10': {'nom': 'Kompany Vincent', 'commentaire': phrase}}}
                self.assertEqual(variables_pmu(avis, 10, 'Kompany Vincent')['avis_pmu_score_texte'], attendu)
