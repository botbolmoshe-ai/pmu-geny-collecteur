from datetime import datetime, timezone, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from pmu_geny.crack_series import charger, pour_cheval, SOURCE
from pmu_geny.profils_hiver import classer

NOW = datetime(2027, 1, 1, 14, tzinfo=timezone.utc)

def snapshot():
    return dict(source=SOURCE, capture_utc='2027-01-01T12:21:21Z', chevaux=[
        dict(rang=n, nom='Cheval '+str(n), points=5000+n, sorties=12, id_geny=str(20000+n))
        for n in range(1,101)])

class CrackSeriesTests(unittest.TestCase):
    def test_releve_date_et_rapprochement(self):
        with TemporaryDirectory() as d:
            cache = Path(d)
            p = cache/'crack_series'/'2027-01-01.json'
            p.parent.mkdir()
            doc = snapshot()
            p.write_text(json.dumps(doc))
            classement = charger(cache, NOW)
            self.assertEqual(len(classement), 100)
            self.assertEqual(pour_cheval(classement, '20003', 'CHEVAL 3')['rang'], 3)
            self.assertIsNone(pour_cheval(classement, '20003', 'Cheval 4'))
            self.assertFalse(charger(cache, NOW-timedelta(days=1)))
            self.assertFalse(charger(cache, NOW+timedelta(days=15)))
            doc['chevaux'][2]['nom'] = doc['chevaux'][3]['nom']
            p.write_text(json.dumps(doc))
            self.assertEqual(len(charger(cache, NOW)), 98)
            doc['chevaux'].pop()
            p.write_text(json.dumps(doc))
            self.assertFalse(charger(cache, NOW))

    def test_top10_ne_remplace_pas_palmares(self):
        row = dict(snapshot()['chevaux'][2], capture_utc=snapshot()['capture_utc'])
        profil, indices = classer('20003', [], [], NOW, crack_series=row)
        self.assertEqual(profil, 'Candidat Crack')
        self.assertIn('rang 3/100', indices)
        proof = (2,'2026-12-20','Prix de Vincennes','Monté',3,'preuve')
        self.assertEqual(classer('20003', [], [proof], NOW, crack_series=row)[0], 'Crack confirmé')
        self.assertEqual(classer('2678896', [], [], NOW, crack_series=row)[0], 'Grand Champion')
        self.assertEqual(classer('20011', [], [], NOW, crack_series={**row,'rang':11})[0], 'Données insuffisantes')
