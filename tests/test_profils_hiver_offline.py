from datetime import datetime, timezone
import unittest

from pmu_geny.profils_hiver import classer, categorie_course, compte_sorties, preuves_geny

NOW = datetime(2026, 12, 21, 20, tzinfo=timezone.utc)


def serie(rangs, *, mois='12', discipline='Attelé'):
    return [dict(date_course_historique=f'2026-{mois}-{i:02d}', hippodrome='Vincennes',
                 discipline=discipline, distance_m=2700, classement=rang)
            for i, rang in enumerate(rangs, start=1)]


class ProfilsHiverTests(unittest.TestCase):
    def test_podium_groupe_i_et_candidate_distincts(self):
        preuve = (2, '2026-12-20', 'Prix de Vincennes', 'TROT_MONTE', 3, 'preuve1')
        candidat = (1, '2026-12-13', 'Prix du Bourbonnais', 'TROT_ATTELE', 8, 'preuve2')
        self.assertEqual(classer('12345', [], [candidat], NOW)[0], 'Candidat Crack')
        self.assertEqual(classer('12345', [], [candidat, preuve], NOW)[0], 'Crack confirmé')
        self.assertIn('Monté', classer('12345', [], [preuve], NOW)[1])
        self.assertEqual(classer('2678896', [], [candidat], NOW)[0], 'Grand Champion')
        self.assertEqual(classer('2609226', [], [candidat], NOW)[0], 'Crack confirmé')
        self.assertEqual(categorie_course('Prix Ténor de Baune - Amérique Races Q4'), 'prix tenor de baune')

    def test_champion_sans_compter_deux_sources_ou_disciplines(self):
        a = (2, '2025-01-26', 'Prix d’Amérique', 'Attelé', 1, 'source1')
        b = (2, '2026-01-25', 'Prix d’Amérique', 'TROT_ATTELE', 1, 'source2')
        self.assertEqual(classer('12345', [], [a, b], NOW)[0], 'Grand Champion')
        self.assertEqual(classer('12345', [], [a, (*a[:-1], 'source3')], NOW)[0], 'Crack confirmé')
        monte = (2, '2026-01-18', 'Prix de Cornulier', 'Monté', 1, 'source3')
        self.assertEqual(classer('12345', [], [a, monte], NOW)[0], 'Crack confirmé')
        self.assertEqual(classer('12345', [], [a, b, (*b[:4], 2, 'conflicting')], NOW)[0], 'Crack confirmé')
        self.assertEqual(classer('12345', serie([9]*10), [a,b], NOW)[0], 'Grand Champion')

    def test_regularite_12_mois_ou_sans_melanger_monte(self):
        self.assertEqual(classer('12345', serie([1]*3+[9]*7), [], NOW)[0], 'Performeur Régulier')
        self.assertEqual(classer('12345', serie([2]*5+[9]*5), [], NOW)[0], 'Performeur Régulier')
        self.assertEqual(classer('12345', serie([1]*3+[9]*7, discipline='Monté'), [], NOW)[0],
                         'Évalué · aucun profil confirmé')

    def test_possible_gagnant_strict_et_taille_documentee(self):
        self.assertEqual(classer('12345', serie([2]*7+[9]*3, discipline='Monté'), [], NOW)[0],
                         'Possible Gagnant')
        self.assertEqual(classer('12345', serie([1]*2, discipline='Monté'), [], NOW)[0], 'Données insuffisantes')
        self.assertEqual(classer('12345', serie([2]*13+[9]*7, discipline='Monté'), [], NOW)[0],
                         'Évalué · aucun profil confirmé')
        self.assertEqual(compte_sorties(serie([1, 'NP', 'Dai', '']), '2026-12-21'), (3, 1, 1, 2))

    def test_actualisation_ciblee_apres_arrivee(self):
        from pmu_geny.sync_profils_hiver import planifier

        valeurs = [[] for _ in range(6)] + [
            ['ID Geny', 'Cheval', 'Nature du cheval', 'Profil · Indices', 'Profil · Relevé Paris', 'ID PMU'],
            ['12345', 'Étoile', '', '', '', 'PMU1'],
            ['23456', 'Autre', '', '', '', 'PMU2'],
        ]
        anciens = [dict(x, identifiant_cheval='12345') for x in serie([1]*3 + [9]*6)]
        sortie = dict(date_course_historique='2026-12-21', hippodrome='Vincennes',
                      discipline='Attelé', distance_m=2700, classement=4, cheval='ETOILE',
                      identifiant_cheval='12345', cle_sortie_pmu='PMU|2026-12-21_R1C1|PMU1',
                      id_cheval_pmu='PMU1', sortie_pmu_verifiee_utc='2026-12-21T18:00:00Z')
        self.assertEqual(compte_sorties(anciens + [sortie], '2026-12-21')[0], 9)
        self.assertEqual(compte_sorties(anciens + [sortie], '2026-12-21', observation=NOW)[0], 10)
        changements = planifier(valeurs, {}, anciens + [sortie], {'2026-12-21_R1C1'}, NOW)
        self.assertEqual([(i, c[0]) for i, c in changements], [(8, 'Performeur Régulier')])
        valeurs[7][2:5] = changements[0][1]
        self.assertEqual(planifier(valeurs, {}, anciens + [sortie], {'2026-12-21_R1C1'}, NOW), [])
        valeurs[7][5] = 'AUTRE'
        self.assertEqual(planifier(valeurs, {}, anciens + [sortie], {'2026-12-21_R1C1'}, NOW), [])

    def test_provenance_et_groupe_i_seul(self):
        row = dict(serie([3])[0], date_course_historique='2026-12-20', discipline='Monté',
                   groupe_geny='Groupe I', url_source_geny='https://www.geny.com/cheval/12345-exemple')
        self.assertEqual(len(preuves_geny('12345', [row], '2026-12-21')), 1)
        self.assertEqual(len(preuves_geny('12345', [dict(row, hippodrome='Enghien', date_course_historique='2024-08-20')], '2026-12-21')), 1)
        for variante in (dict(groupe_geny='Groupe II'), dict(hippodrome=''),
                         dict(url_source_geny='https://www.geny.com/cheval/12346-autre'),
                         dict(date_course_historique='2027-01-20')):
            self.assertEqual(preuves_geny('12345', [dict(row, **variante)], '2026-12-21'), [])


if __name__ == '__main__':
    unittest.main()
