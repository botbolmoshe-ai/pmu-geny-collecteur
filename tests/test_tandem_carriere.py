from datetime import datetime
import unittest

from pmu_geny.tandem_carriere import BONUS_MAX, candidat_direct, evaluer


class TandemCarriere(unittest.TestCase):
    def setUp(self):
        self.obs = datetime.fromisoformat('2026-12-20T11:24:00+01:00')
        self.course = dict(depart='2026-12-20T15:15:00+01:00', discipline='TROT_ATTELE',
                           hippodrome='Vincennes', distance_m=2700)
        self.profil = {'driver_jockey': 'A. Barrier'}
        self.link = {'cheval_id': '2769209', 'methode': 'ID_PMU_VERIFIE', 'historique': {
            'identifiant_cheval': '2769209', 'statut': 'COMPLET',
            'source_url': 'https://www.geny.com/cheval/2769209-kiss-me-again',
            'extrait_utc': '2026-12-19T10:00:00+01:00',
            'performances': []}}

    def ajouter(self, jour, driver='A. Barrier', rang='1', **kw):
        self.link['historique']['performances'].append({
            **dict(date=jour, driver_geny=driver, discipline='Attelé', hippodrome='Vincennes', distance_m=2700, classement=rang), **kw})

    def test_carriere_et_distinctions_hippiques(self):
        self.ajouter('2025-01-15')
        self.ajouter('2026-10-16')
        self.ajouter('2026-11-15', rang='3', distance_m=2850)
        self.ajouter('2026-10-16')  # répétition exacte
        self.ajouter('2026-11-17', driver='K. Champenois', rang='8')
        self.ajouter('2026-11-18', driver='K. Champenois', rang='3')
        self.ajouter('2026-11-19', driver='K. Champenois', rang='8')
        self.ajouter('2026-11-20', discipline='Monté')
        self.ajouter('2026-11-21', rang='NP')
        self.ajouter('2026-12-19', course_pmu='2026-12-19_R1C1')
        self.ajouter('2026-12-20')  # jour de la prédiction : exclusion
        a = evaluer(self.course, self.profil, self.link, self.obs)
        self.assertEqual((a['sorties'], a['victoires'], a['podiums'], a['sorties_parcours']), (3, 2, 3, 2))
        self.assertEqual(a['variables']['tandem_c_leader_victoires'], 1)
        self.assertGreater(a['bonus_direct'], 0)
        self.assertLessEqual(a['bonus_direct'], BONUS_MAX)

    def test_inconnu_non_assimile_a_zero_et_capture_future_refusee(self):
        self.ajouter('2026-10-16')
        self.assertEqual(evaluer(self.course, {'driver_jockey': 'P.Y. Verva'}, self.link, self.obs), {})
        self.link['historique']['extrait_utc'] = '2026-12-20T11:25:00+01:00'
        self.assertEqual(evaluer(self.course, self.profil, self.link, self.obs), {})

    def test_ambiguite_ecartee_et_bonus_isole_du_direct(self):
        self.ajouter('2026-10-16')
        self.ajouter('2026-10-16', rang='3')
        self.assertEqual(evaluer(self.course, self.profil, self.link, self.obs), {})
        lignes = [{'numero': i, 'score_direct': s} for i, s in enumerate((2.8, 2.7, 2.6, 2.5), 1)]
        lignes[3]['tandem_carriere'] = {'bonus_direct': BONUS_MAX}
        self.assertEqual(candidat_direct(lignes, {})['top3'], [1, 2, 4])
        self.assertEqual(lignes[3]['score_direct'], 2.5)


    def test_age_et_forme_nuancent_le_bonus_sans_modifier_le_score_actif(self):
        for day in ('2023-10-10', '2023-10-20', '2023-11-10'):
            self.ajouter(day)
        for day in ('2026-10-10', '2026-10-20', '2026-11-10'):
            self.ajouter(day, driver='K. Champenois', rang='8')
        profil = dict(self.profil, age_ans=9)
        result = evaluer(self.course, profil, self.link, self.obs)
        self.assertEqual(result['age_dernier_podium_tandem'], 6)
        self.assertEqual(result['variables']['tandem_c_ecart_age_dernier_podium'], 3)
        self.assertEqual(result['variables']['tandem_c_forme_podiums_120j'], 0)
        self.assertGreater(result['bonus_direct'], result['bonus_direct_age_forme'])
        self.assertGreater(result['bonus_direct_age_forme'], 0)

    def test_pas_de_malus_par_age_actuel_ou_si_forme_non_documentee(self):
        for day in ('2026-10-10', '2026-10-20', '2026-11-10'):
            self.ajouter(day)
        for day in ('2026-10-11', '2026-10-21', '2026-11-11'):
            self.ajouter(day, driver='K. Champenois', rang='8')
        for age in (5, 10, None):
            result = evaluer(self.course, dict(self.profil, age_ans=age), self.link, self.obs)
            self.assertEqual(result['bonus_direct'], result['bonus_direct_age_forme'])
        self.link['historique']['extrait_utc'] = '2026-11-12T10:00:00+01:00'
        result = evaluer(self.course, dict(self.profil, age_ans=10), self.link, self.obs)
        self.assertNotIn('tandem_c_forme_podiums_120j', result['variables'])
        self.assertEqual(result['bonus_direct'], result['bonus_direct_age_forme'])


    def test_preparation_attribuee_nuance_le_bonus_sans_double_malus(self):
        for day in ('2026-03-10', '2026-04-20', '2026-05-10'):
            self.ajouter(day)
        for day in ('2026-03-11', '2026-04-21', '2026-05-11'):
            self.ajouter(day, driver='K. Champenois', rang='8')
        profil = dict(self.profil, age_ans=6)
        neutre = evaluer(self.course, profil, self.link, self.obs)
        objectif = evaluer(self.course, profil, self.link, self.obs, preparation='OBJECTIF_COURSE')
        transition = evaluer(self.course, profil, self.link, self.obs, preparation='TRANSITION')
        deja = evaluer(self.course, profil, self.link, self.obs, preparation='TRANSITION',
                       transition_deja_comptee=True)
        self.assertGreater(objectif['bonus_direct_age_forme'], neutre['bonus_direct_age_forme'])
        self.assertLess(transition['bonus_direct_age_forme'], neutre['bonus_direct_age_forme'])
        self.assertEqual(deja['bonus_direct_age_forme'], neutre['bonus_direct_age_forme'])
        self.assertEqual(objectif['bonus_direct'], transition['bonus_direct'])
