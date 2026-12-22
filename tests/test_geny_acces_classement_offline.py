"""Contrôles sans réseau : détection 403/429 de Geny et lecture des classements."""
import unittest
from pathlib import Path

from pmu_geny.collecte_geny_v4 import diagnostic_acces, lire_classement, parse_career
from pmu_geny.controle_historique import classifier

FIXTURE_403 = Path(__file__).resolve().parent / 'fixtures' / 'diagnostic_geny_403.html'


class TestAccesGeny(unittest.TestCase):
    def test_lecteurs_http_sans_importer_playwright(self):
        import subprocess
        import sys
        script = """
import builtins
from pathlib import Path
from unittest.mock import Mock, patch
imp = builtins.__import__
def sans_navigateur(name, *args, **kwargs):
    if name == 'playwright' or name.startswith('playwright.'):
        raise AssertionError('Import navigateur inutile pour les avis HTTP')
    return imp(name, *args, **kwargs)
builtins.__import__ = sans_navigateur
from pmu_geny import avis_futurs, geny_public
from pmu_geny.collecte_geny_v4 import diagnostic_acces
assert diagnostic_acces(200, 'Trop de requêtes - Geny', '', '') == 'ACCES_LIMITE_429'
def reponse(args, **kwargs):
    Path(args[args.index('--output') + 1]).write_text('<title>Fiche publique</title>')
    return Mock(stdout=b'200', returncode=0)
with patch.object(geny_public.subprocess, 'run', side_effect=reponse) as appel:
    html, meta = geny_public.charger('cheval/12345-exemple')
    assert html and meta['statut'] == 'OK'
    appel.assert_called_once()
"""
        result = subprocess.run([sys.executable, '-c', script], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refus_403_et_limitation_429(self):
        raw = FIXTURE_403.read_text(encoding='utf-8')
        self.assertEqual(diagnostic_acces(200, 'Accès refusé - Geny', '403\nAccès refusé', raw), 'ACCES_REFUSE_403')
        self.assertEqual(diagnostic_acces(200, 'Accès refusé - Geny', '403\nAccès refusé',
                                          "dataLayer.push({ event: 'error_page', error_status: '403' });"),
                         'ACCES_REFUSE_403')
        self.assertEqual(diagnostic_acces(403, 'Erreur', '', ''), 'ACCES_REFUSE_403')
        self.assertEqual(diagnostic_acces(200, 'Trop de requêtes - Geny', '429\nTrop de requêtes', ''),
                         'ACCES_LIMITE_429')

    def test_carriere_detectee_ou_non(self):
        self.assertEqual(diagnostic_acces(200, 'Fiche cheval', 'CARRIÈRE\n sur 2 courses', ''), 'CARRIERE_ACCESSIBLE')
        self.assertEqual(diagnostic_acces(200, 'Fiche cheval', 'RECORDS seulement', ''), 'CARRIERE_NON_DETECTEE')

    def test_classification_d_un_refus(self):
        self.assertEqual(classifier({'statut': 'ACCES_REFUSE_403', 'nombre_extrait': 0})[0], 'ACCES_REFUSE_403')


class TestClassements(unittest.TestCase):
    def test_lire_classement(self):
        self.assertEqual(lire_classement(['138', '12e']), '12')
        self.assertEqual(lire_classement(['17.1', '6e']), '6')
        self.assertEqual(lire_classement(['17.1', '6', 'e']), '6')
        self.assertEqual(lire_classement(['4.6', 'Dai']), 'Dai')
        self.assertEqual(lire_classement(['36.2', 'Di']), 'Di')
        self.assertEqual(lire_classement(['10.8', '2', 'e']), '2')
        self.assertEqual(lire_classement(['13 500 €', '4.6']), '')
        self.assertEqual(lire_classement(['36.2']), '')

    def test_parse_career_exclut_les_qualifications(self):
        body = ('CARRIÈRE\nsur 2 courses\nToutes\nDate\nHippodrome\n'
                '10/11/26\nVincennes\n17/10/26\nLa Capelle\n'
                '15/05\n2026\nGrosbois\nQualification\n')
        rows = [
            "10/11/26 | Vincennes | Attelé | 2850 | PP | G | - | Dur | Crse D | 33 000 € | J. Vanmeerbeck | 1'24''5 | 138 | 12e",
            "17/10/26 | La Capelle | Attelé | 2000 | G | - | Dur | Crse F | 12 500 € | J. Vanmeerbeck | 1'19''7 | 17.1 | 6e",
            "15/05/26 | Grosbois | Attelé | 2000 | Qualification | 1'20''6",
        ]
        res = parse_career(body, rows)
        self.assertEqual(res['nombre_annonce_geny'], 2)
        self.assertEqual(res['nombre_extrait'], 2)
        self.assertEqual([x['classement'] for x in res['performances']], ['12', '6'])
        self.assertTrue(res['complet'])
        self.assertEqual(res['blocs_qualification_exclus'], 1)


if __name__ == '__main__':
    unittest.main()
