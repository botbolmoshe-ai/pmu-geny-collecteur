from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pmu_geny import historiques_incrementaux as hi
from pmu_geny.controle_historique import classifier


class EcartResiduelTests(unittest.TestCase):
    def test_reserve_apres_deux_lectures_sans_creer_de_sortie(self):
        for origine, ecart, isolees, attendu in (
            ('partant_w02', 1, [{'motif': 'DATE_NON_VERIFIEE'}], True),
            ('stock_w03', 2, [], True),
            ('stock_w03', 2, [{'motif': 'DISTANCE_NON_VERIFIEE'}], True),
            ('stock_w03', 3, [], False),
        ):
            with self.subTest(origine=origine, ecart=ecart, isolees=isolees):
                with TemporaryDirectory() as dossier:
                    cache = Path(dossier)
                    chemin = cache / 'historique_geny.json'
                    sortie = {'date': '2026-10-10', 'hippodrome': 'Vincennes',
                              'discipline': 'Attelé', 'distance_m': '2850',
                              'classement': '2', 'course_geny': '123456'}
                    doc = {'identifiant_cheval': '12345', 'nombre_extrait': 1,
                           'nombre_annonce_geny': 1 + ecart, 'performances': [sortie],
                           'performances_isolees': isolees, 'extrait_utc': '2026-10-12T10:00:00+00:00',
                           'source_url': 'https://www.geny.com/cheval/12345-test'}
                    report = {'statut': 'PARTIEL_HISTORIQUE', 'identite_verifiee': True,
                              'dossier': dossier, 'geny': {'id': '12345', 'nom': 'Test'}}
                    hi.ecrire(chemin, doc)
                    params = {origine: True, 'collecte_independante': True}
                    cheval = {'id': '12345', 'nom': 'Test'}
                    premier, preuve = hi.traiter_ecart_unitaire(cache, cheval, report, **params)
                    self.assertFalse(premier.get('complet'))
                    if not attendu:
                        self.assertIsNone(preuve)
                        continue
                    self.assertIsNotNone(preuve)
                    cheval['dernier_echec_collecte'] = {'preuve_ecart_unitaire': preuve}
                    meme, _ = hi.traiter_ecart_unitaire(cache, cheval, report, **params)
                    self.assertFalse(meme.get('complet'))
                    doc['extrait_utc'] = '2026-10-13T10:00:00+00:00'
                    hi.ecrire(chemin, {**doc, 'performances': [{**sortie, 'classement': '3'}]})
                    different, _ = hi.traiter_ecart_unitaire(cache, cheval, report, **params)
                    self.assertFalse(different.get('complet'))
                    hi.ecrire(chemin, doc)
                    with patch.object(hi, 'capture_valide', return_value={'statut': 'COMPLET'}):
                        protege, _ = hi.traiter_ecart_unitaire(cache, cheval, report, **params)
                    self.assertEqual(protege['diagnostic_tolerance_ecart'], 'CAPTURE_COMPLETE_DEJA_DISPONIBLE')
                    resultat, _ = hi.traiter_ecart_unitaire(cache, cheval, report, **params)
                    self.assertEqual(resultat['motifs'], ['HISTORIQUE_VALIDE_AVEC_RESERVE'])
                    publie = hi.lire(chemin)
                    self.assertEqual(publie['performances'], [sortie])
                    self.assertEqual(publie['tolerance_ecart_unitaire']['ecart'], ecart)
                    self.assertEqual(classifier(publie), ('COMPLET', []))
