from datetime import datetime

import pytest

from pmu_geny import avis_futurs
from pmu_geny.echeances_production import identite_course, sauver


@pytest.mark.parametrize(
    'statut,publication,identite_ml,bloque',
    [
        ('PUBLIE_A_TEMPS', '2026-12-19T10:49:00+01:00', True, True),
        ('PUBLIE_EN_RETARD', '2026-12-19T10:55:00+01:00', True, True),
        ('INCOMPLET', '2026-12-19T10:49:00+01:00', True, False),
        ('PUBLIE_A_TEMPS', '2026-12-19T11:01:00+01:00', True, False),
        ('PUBLIE_A_TEMPS', '2026-12-19T10:49:00+01:00', False, False),
    ],
)
def test_programme_avis_cloture_seulement_par_h2_certifie(
    tmp_path, monkeypatch, statut, publication, identite_ml, bloque
):
    now = datetime.fromisoformat('2026-12-19T11:00:00+01:00')
    cagnes = dict(date='2026-12-19', code='R2C5', hippodrome='CAGNES/MER',
                  nom='PRIX OURASI', discipline='TROT_ATTELE', distance_m=2925,
                  depart='2026-12-19T12:47:00+01:00')
    vincennes = dict(cagnes, code='R1C1', hippodrome='VINCENNES',
                     nom='PRIX DE GUERET', distance_m=2850, depart='2026-12-19T13:23:00+01:00')
    sauver(tmp_path / 'sources_pmu/programme_2026-12-19.json', {'programme': [cagnes, vincennes]})
    monkeypatch.setattr(avis_futurs, 'avant_depart', lambda *args: True)
    ids = identite_course(cagnes)
    preuve = {'statut': statut, 'publication_utc': publication,
              'versions': {'direct': {'programme_pmu': {'identite': ids}}}}
    if identite_ml:
        preuve['versions']['ml'] = preuve['versions']['direct']
    sauver(tmp_path / 'jalons/2026-12-19_R2C5.json', {'H2': preuve})
    sauver(tmp_path / 'jalons/2026-12-19_R1C1.json', {'H3': preuve})
    assert [c['code'] for c in avis_futurs.programme(tmp_path, now)] == (
        ['R1C1'] if bloque else ['R2C5', 'R1C1']
    )
