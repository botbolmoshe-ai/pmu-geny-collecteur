from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pmu_geny import historiques_incrementaux as inc
from pmu_geny.controle_transmission_geny import controler


class TransmissionGenyTests(TestCase):
    def test_isole_le_perimetre_et_detecte_les_partants_absents(self):
        day = '2026-12-14'
        now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
        with TemporaryDirectory() as temp:
            cache = Path(temp)
            cagnes = {'code': 'R4C3', 'priorite_metier': 'P1'}
            nantes = {'code': 'R5C1', 'priorite_metier': 'P2'}
            tardive = {'code': 'R1C8', 'priorite_metier': 'P1', 'depart': day + 'T21:40:00+01:00'}
            inc.ecrire(cache / 'sources_pmu' / f'programme_{day}.json', {
                'programme': [cagnes, nantes],
                'inventaire_reunions': [cagnes, nantes, tardive, {'code': 'R4C1', 'priorite_metier': None}],
            })
            inc.ecrire(cache / inc.QUEUE, {'chevaux': {'a': {
                'engagement': day + '_R5C1', 'numero': '1', 'nom': 'Étoile',
                'prochain_essai_utc': day + 'T09:00:00+00:00',
                'dernier_echec_collecte': {'statut': 'ACCES_REFUSE_403'},
            }, 'b': {'engagement': day + '_R5C1', 'numero': '2', 'nom': 'Autre'}}})
            def partant(code, numero, nom, statut='PARTANT'):
                return {'date_course': day, 'rncn': code, 'numero': numero,
                        'cheval': nom, 'non_partant': statut}
            rows = [partant('R4C1', 1, 'Hors périmètre'), partant('R4C3', 1, 'Prioritaire'),
                    partant('R5C1', 1, 'ETOILE'), partant('R5C1', 2, 'Homonyme'),
                    partant('R1C8', 1, 'Tardive'), partant('R4C1', 2, 'Absent', 'NON_PARTANT')]
            self.assertEqual(controler(cache, rows, day, now), {
                'R4C1': {'Hors périmètre W02': 1}, 'R4C3': {'Absent de la file W02': 1},
                'R5C1': {'ACCES_REFUSE_403': 1, 'Absent de la file W02': 1},
                'R1C8': {'Absent de la file W02': 1},
            })
            (cache / inc.QUEUE).unlink()
            self.assertEqual(controler(cache, rows, day, now)['R4C3'], {'File W02 non vérifiable': 1})
            (cache / inc.QUEUE).write_text('{', encoding='utf-8')
            self.assertEqual(controler(cache, rows, day, now)['R4C3'], {'File W02 non vérifiable': 1})
