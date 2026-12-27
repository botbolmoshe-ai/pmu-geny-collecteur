from datetime import datetime, timezone
from copy import deepcopy
import unittest
from pmu_geny.valorisation_ml import confrontations_geny
from pmu_geny.ml_v19 import ACTIVE_FEATURES

NOW = datetime(2026, 12, 27, 10, tzinfo=timezone.utc)
COURSE = {'distance_m': 2100, 'discipline': 'TROT_ATTELE'}
PROFILS = {n: {'statut_np': 'PARTANT', 'nom': f'Test {n}'} for n in (1, 2, 3)}

def donnees():
    def row(cid, date, place, distance=2700, discipline='Attelé', lieu='Vincennes'):
        return dict(course_geny=cid, date=date, classement=place, distance_m=distance,
                    discipline=discipline, hippodrome=lieu)
    return {str(n): {'cheval_id': str(n), 'historique': {
        'identifiant_cheval': str(n), 'nom': f'Test {n}', 'complet': True,
        'extrait_utc': '2026-12-26T08:00:00+00:00',
        'source_url': f'https://www.geny.com/cheval/{n}-test',
        'performances': [row(100, '2026-12-12', str(n)), row(101, '2026-06-01', str(n), 2100)]
    }} for n in (1, 2, 3)}

def test_confrontations_exactes_et_proches_sans_double_compte():
    data = donnees()
    data['1']['historique']['performances'].append(deepcopy(data['1']['historique']['performances'][0]))
    result = confrontations_geny(COURSE, PROFILS, data, NOW)
    assert result[1]['exact']['rencontres'] == 2
    assert result[1]['near']['rencontres'] == result[1]['all']['rencontres'] == 4
    assert result[1]['all']['devances'] == 4
    assert result[1]['all']['adversaires_distincts'] == 2
    assert result[1]['all']['taux_lisse'] == 5/6

def test_capture_future_identite_ambigue_non_partant_sont_exclus():
    data = donnees()
    data['1']['historique']['extrait_utc'] = '2026-12-28T00:00:00Z'
    data['2']['historique']['identifiant_cheval'] = '999'
    assert confrontations_geny(COURSE, PROFILS, data, NOW) == {}
    data = donnees()
    data['2']['cheval_id'] = '1'
    assert confrontations_geny(COURSE, PROFILS, data, NOW) == {}
    assert set(confrontations_geny(COURSE, {**PROFILS, 3: {'statut_np': 'NON_PARTANT'}}, donnees(), NOW)) == {1, 2}

def test_rejet_course_discordante_date_du_jour_disqualification():
    data = donnees()
    data['1']['historique']['performances'][0]['hippodrome'] = 'Caen'
    data['1']['historique']['performances'][1]['classement'] = 'DAI'
    data['2']['historique']['performances'][1]['date'] = '2026-12-27'
    assert confrontations_geny(COURSE, PROFILS, data, NOW) == {}
    assert not any('geny' in f and 'confrontation' in f for f in ACTIVE_FEATURES)


class TestConfrontationsGeny(unittest.TestCase):
    def test_exact_et_proche(self):
        test_confrontations_exactes_et_proches_sans_double_compte()
    def test_identites(self):
        test_capture_future_identite_ambigue_non_partant_sont_exclus()
    def test_rejets(self):
        test_rejet_course_discordante_date_du_jour_disqualification()

    def test_fenetre_24m_complete_sans_alterer_12m(self):
        data = donnees()
        for n in (1, 2, 3):
            hist = data[str(n)]['historique']['performances']
            hist.append(dict(hist[1], course_geny=102, date='2025-08-03'))
            hist.append(dict(hist[1], course_geny=103, date='2024-01-03'))
        result = confrontations_geny(COURSE, PROFILS, data, NOW)
        recent = confrontations_geny(COURSE, PROFILS, donnees(), NOW)
        for n in (1, 2, 3):
            assert {k: v for k, v in result[n].items() if not k.endswith('_24m')} == {
                k: v for k, v in recent[n].items() if not k.endswith('_24m')}
            assert result[n]['near_24m']['rencontres'] == 6
            assert result[n]['exact_24m']['rencontres'] == 4
        for n in (1, 2, 3):
            hist = data[str(n)]['historique']['performances']
            hist[:] = [p for p in hist if p['date'] < '2026-01-01']
        result = confrontations_geny(COURSE, PROFILS, data, NOW)
        assert all('near' not in v and v['near_24m']['rencontres'] == 2 for v in result.values())

    def test_capture_candidat_ne_change_pas_les_entrees_actives(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from pmu_geny.ml_v19 import pmu_rows
        from pmu_geny.experience_ml import matrix
        import numpy as np
        course = {**COURSE, 'date': '2026-12-27', 'code': 'R1C7',
                  'depart': '2026-12-27T17:00:00+01:00', 'hippodrome': 'Vincennes',
                  'allocation_eur': 240000, 'nombre_declares': 3}
        raw = {'participants': [{'numPmu': n, 'nom': f'Test {n}', 'nonPartant': False,
                                 'idCheval': f'CHEVAL-{n}', 'age': 4} for n in (1, 2, 3)]}
        association = donnees()
        for link in association.values():
            link['historique']['statut'] = 'COMPLET'
            link['methode'] = 'ID_PMU_VERIFIE'
        with tempfile.TemporaryDirectory() as dossier, patch('pmu_geny.liaison_chevaux_v22.etablir', return_value=association):
            cache = Path(dossier)
            status, rows, _ = pmu_rows(cache, course, raw, NOW)
            assert status == 'OK'
            assert all('confrontations_geny_candidat' in h for h in rows)
            with patch('pmu_geny.valorisation_ml.confrontations_geny', return_value={}):
                status, avant, _ = pmu_rows(cache, course, raw, NOW)
            assert status == 'OK'
            assert [r['features'] for r in rows] == [r['features'] for r in avant]
            np.testing.assert_equal(matrix(rows, ACTIVE_FEATURES), matrix(avant, ACTIVE_FEATURES))
