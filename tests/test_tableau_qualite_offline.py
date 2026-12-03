import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from dashboard.trot_analytics.quality_schema import AXES, HEADERS, SOURCE_HEADERS
from pmu_geny.moteur_sheets import SynchroniseurSheets
from pmu_geny.tableau_qualite import tableau
from test_v26_chaine_offline import Response, SheetsSession


class Registre(SheetsSession):
    def post(self, url, **kwargs):
        requests = kwargs['json'].get('requests')
        if not requests or not any('updateCells' in r for r in requests):
            return super().post(url, **kwargs)
        self.writes.append((url, kwargs['json']))
        for request in requests:
            if 'duplicateSheet' in request:
                duplicate = request['duplicateSheet']
                source = list(self.tables)[duplicate['sourceSheetId']]
                self.tables[duplicate['newSheetName']] = [row[:] for row in self.tables[source]]
            if 'updateCells' in request and request['updateCells']['fields'].startswith('userEnteredValue'):
                update = request['updateCells']
                name = list(self.tables)[update['range']['sheetId']]
                self.tables[name] = [
                    [next(iter(c.get('userEnteredValue', {}).values()), '') for c in row['values']]
                    for row in update['rows']
                ]
        return Response({})


class TableauQualiteTests(unittest.TestCase):
    def test_remplacement_sauvegarde_et_republication_sans_anciennes_lignes(self):
        tab = 'Data Quality & KPI'
        session = Registre()
        old = [SOURCE_HEADERS, ['Ancien', 'À retirer', 42, '=1+2', 17]]
        session.tables[tab] = old
        with TemporaryDirectory() as temp:
            engine = SynchroniseurSheets(temp, 'test', session=session)
            source = {'Courses & Prévisions': {}, 'Résultats & Analyse': {}}
            sheet_id = engine.metadata()[tab]['sheetId']
            engine._synchroniser_kpi(engine.metadata(), source)
            self.assertEqual(engine.metadata()[tab]['sheetId'], sheet_id)
            self.assertEqual(session.tables['Sauvegarde KPI avant refonte'], old)
            self.assertEqual(session.tables[tab][0], HEADERS)
            self.assertEqual(list(dict.fromkeys(r[0] for r in session.tables[tab][1:])), list(AXES))
            self.assertEqual(len(session.writes), 1)
            engine._synchroniser_kpi(engine.metadata(), source)
            self.assertEqual(len(session.writes), 1)
            session.tables[tab].append(old[1])
            engine._synchroniser_kpi(engine.metadata(), source)
            self.assertNotIn(old[1], session.tables[tab])
            self.assertEqual(len(session.writes), 2)
            self.assertNotIn('duplicateSheet', session.writes[-1][1]['requests'][0])

    def test_delta_seulement_sur_definition_et_date_identiques(self):
        now = datetime(2026, 12, 3, 10, tzinfo=timezone.utc)
        source = {'Courses & Prévisions': {}, 'Résultats & Analyse': {}}
        with TemporaryDirectory() as tmp:
            row = next(r for r in tableau(Path(tmp), source, now) if r[1] == 'IPR en parallèle')
            history = [[], ['', '2026-12-02', '', row[0], row[1], .1, row[3]],
                       ['', '2026-11-30', '', row[0], row[1], .4, 'Autre définition']]
            current = next(r for r in tableau(Path(tmp), source, now, history) if r[1] == row[1])
            self.assertEqual(current[9:14], [.1, '', '', 'Hausse', .2])
            self.assertEqual(current[16], '██░░░░░░░░')

    def test_direct_applique_uniquement_un_tandem_etaye(self):
        from pmu_geny.experience_classement_ml import reclasser_direct
        p = {'direct': [1, 2, 3, 4], 'scores_direct': {1: 4, 2: 3, 3: 2, 4: 1.9}}
        features = {'tandem_courses': 3, 'tandem_podium_lisse': .9, 'driver_score': .3}
        rows = [{'numero': i, 'features': features if i == 4 else {}} for i in p['direct']]
        self.assertEqual(reclasser_direct(p, rows, 'tandem'), ([1, 2, 4], 1))
        self.assertEqual(reclasser_direct(p, rows, 'ferrure'), (None, 0))
        self.assertEqual(p['direct'], [1, 2, 3, 4])
