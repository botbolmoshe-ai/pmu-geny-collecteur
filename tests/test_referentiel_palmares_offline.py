from datetime import date
import unittest

from pmu_geny.referentiel_chevaux import (
    CRITERES, ENTETES, COLONNES_PALMARES, SHEET_ID, filtres, palmares_documente,
    pourcentages, structure, valeurs,
)


def sortie(date_, classement, discipline='Attelé', lieu='Vincennes', distance=2700):
    return {'date': date_, 'classement': classement, 'discipline': discipline,
            'hippodrome': lieu, 'distance_m': distance}


class PalmaresReferentielTests(unittest.TestCase):
    def test_toutes_disciplines_doublons_np_dai_et_reserves(self):
        rows = [sortie('2026-01-01', '1er'), sortie('2026-01-01', '1', 'TROT_ATTELE',
                                                   'HIPPODROME DE PARIS-VINCENNES', '2 700'.replace(' ', '')),
                sortie('2026-01-02', '3', 'Monté'), sortie('2026-01-03', 'DAI'),
                sortie('2026-01-04', 'NP'), sortie('2026-01-05', None),
                sortie('2026-01-06', '1'), sortie('2026-01-06', '4'),
                sortie('2026-12-22', '1')]
        resultat = palmares_documente(rows, date(2026, 12, 21), 1)
        self.assertEqual(resultat[:6], (5, 3, 2, .4, 1, .2))
        self.assertIn('réserve', resultat[-1])
        self.assertIn('2 résultat(s)', resultat[-1])

    def test_aucun_resultat_connu_ne_fabrique_pas_un_taux_nul(self):
        resultat = palmares_documente([sortie('2026-01-01', '')], date(2026, 12, 21), 0)
        self.assertEqual(resultat[:6], (1, 0, None, None, None, None))
        self.assertIn('Aucun résultat connu', resultat[-1])

    def test_colonnes_et_formats_conserves_par_le_producteur(self):
        self.assertEqual(len(ENTETES), 28)
        self.assertEqual(ENTETES[21:], COLONNES_PALMARES)
        info = {'sheetId': SHEET_ID, 'gridProperties': {'columnCount': 31}}
        self.assertEqual(structure(info, 50)['updateSheetProperties']['properties']['gridProperties']['columnCount'], 31)
        self.assertEqual(filtres(SHEET_ID, 50)['setBasicFilter']['filter']['range']['endColumnIndex'], 28)
        self.assertEqual(valeurs([ENTETES], SHEET_ID, 50)['updateCells']['range']['endColumnIndex'], 28)
        formats = [f['repeatCell'] for f in pourcentages(SHEET_ID, 50)]
        self.assertEqual([f['range']['startColumnIndex'] for f in formats], [24, 26])
        self.assertEqual([f['range']['startRowIndex'] for f in formats], [len(CRITERES) + 1] * 2)
        self.assertTrue(all(f['cell']['userEnteredFormat']['numberFormat']['type'] == 'PERCENT'
                            for f in formats))
