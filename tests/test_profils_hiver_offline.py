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
        profil, indices = classer('12345', serie([1]*3+[9]*7, discipline='Monté'), [], NOW)
        self.assertEqual(profil, 'Performeur Régulier')
        self.assertIn('10 sorties monté', indices)
        self.assertEqual(classer('12345', serie([1]*2+[9]*3) + serie([1]*2+[9]*3, discipline='Monté'), [], NOW)[0],
                         'Évalué · aucun profil confirmé')
        impala = serie([1]*9+[2]*2+['Dai'], discipline='Monté') + serie([11])
        profil, indices = classer('2736637', impala, [], NOW)
        self.assertEqual(profil, 'Performeur Régulier')
        self.assertIn('9 victoire(s), 11 podium(s) / 12 sorties monté', indices)

    def test_taux_carriere_ne_qualifie_pas_un_gagnant_permanent(self):
        profil, indices = classer('12345', serie([2]*7+[9]*3, discipline='Monté'), [], NOW)
        self.assertEqual(profil, 'Performeur Régulier')
        self.assertIn('7/10 podiums', indices)
        self.assertNotIn('Possible Gagnant', indices)
        self.assertEqual(classer('12345', serie([1]*2, discipline='Monté'), [], NOW)[0], 'Données insuffisantes')
        self.assertEqual(classer('12345', serie([2]*13+[9]*7, discipline='Monté'), [], NOW)[0],
                         'Performeur Régulier')
        self.assertEqual(compte_sorties(serie([1, 'NP', 'Dai', '']), '2026-12-21'), (3, 1, 1, 2))

    def test_actualisation_ciblee_apres_arrivee(self):
        from pmu_geny.sync_profils_hiver import planifier

        from pmu_geny.referentiel_chevaux import ENTETES
        from pmu_geny.sorties_pmu import ATTENTE
        valeurs = [[] for _ in range(6)] + [
            list(ENTETES),
            ['12345', 'Étoile', '', '', '', 'PMU1'] + [''] * 10 +
            ['Complet', 9, '09/12/2026', '', '', 9, 9, 3, 3/9, 3, 3/9, ''],
            ['23456', 'Autre', '', '', '', 'PMU2'],
        ]
        anciens = [dict(x, identifiant_cheval='12345') for x in serie([1]*3 + [9]*6)]
        sortie = dict(date_course_historique='2026-12-21', hippodrome='Vincennes',
                      discipline='Attelé', distance_m=2700, classement=4, cheval='ETOILE',
                      identifiant_cheval='12345', cle_sortie_pmu='PMU|2026-12-21_R1C1|PMU1',
                      id_cheval_pmu='PMU1', sortie_pmu_verifiee_utc='2026-12-21T18:00:00Z',
                      statut_verification=ATTENTE)
        self.assertEqual(compte_sorties(anciens + [sortie], '2026-12-21')[0], 9)
        self.assertEqual(compte_sorties(anciens + [sortie], '2026-12-21', observation=NOW)[0], 10)
        changements = planifier(valeurs, {}, anciens + [sortie], {'2026-12-21_R1C1'}, NOW)
        self.assertEqual([(i, col) for i, col, c in changements], [(8, 2), (8, 17), (8, 21)])
        self.assertEqual(changements[0][2][0], 'Performeur Régulier')
        self.assertEqual(changements[1][2], [10, '21/12/2026'])
        self.assertEqual(changements[2][2][:6], [10, 10, 3, .3, 3, .3])
        self.assertIn('1 sortie(s) officielle(s) PMU complémentaire(s)', changements[2][2][-1])
        for i, col, champs in changements:
            valeurs[i-1][col:col+len(champs)] = champs
        self.assertEqual(planifier(valeurs, {}, anciens + [sortie], {'2026-12-21_R1C1'}, NOW), [])
        # Une projection amputée ne réduit pas un palmarès déjà publié.
        self.assertFalse(any(col in (17, 21) for _, col, _ in
            planifier(valeurs, {}, anciens[:3] + [sortie], {'2026-12-21_R1C1'}, NOW)))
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
