from datetime import datetime, timezone
from unittest import TestCase

from dashboard_nicegui.performance import common, evaluate, winner_metrics


class WinnerPerformanceTests(TestCase):
    def test_order_official_arrival_and_predeparture_cutoff(self):
        key = '2026-12-13|VINCENNES|R1C1'
        result = {
            'Clé course (technique)': key,
            'Évaluation · État': 'EVALUE',
            'État de l’arrivée PMU': 'ARRIVEE_OFFICIELLE',
            'Départ (Paris)': '2026-12-13T13:00:00+01:00',
            'Arrivée · Vérifiée UTC': '2026-12-13T12:15:00Z',
            'Arrivée · N° officiels': '7,5,1',
            'TOP3 direct · Chevaux': '5,7,9',
            'TOP3 direct · Heure calcul UTC': '2026-12-13T11:00:00Z',
            'TOP3 direct · Chevaux à l’arrivée (0–3)': 2,
            'TOP3 ML · Chevaux': '7,1,6',
            'TOP3 ML · Heure calcul UTC': '2026-12-13T12:00:00Z',
            'TOP3 ML · Chevaux à l’arrivée (0–3)': 2,
            'ML · Statut': 'ML_EXPERIMENTAL_ENTRAINE_NON_CALIBRE',
        }
        courses = [{
            'Clé course (technique)': key,
            'Discipline': 'TROT_ATTELE',
            'Cotes · Sélection': 'OUI',
            'N°': number,
            'Cotes · Rang': rank,
            'Cotes · Relevé UTC': '2026-12-13T11:55:00Z',
            'TOP3 cotes · Calcul UTC': '2026-12-13T11:56:00Z',
        } for rank, number in enumerate((7, 5, 1), 1)]
        args = (courses, '2026-12-13', '2026-12-13')
        now = datetime(2026, 12, 13, 13, tzinfo=timezone.utc)
        rows = evaluate([result], *args, now=now)
        self.assertEqual(winner_metrics(rows, 'Direct'), {'n': 1, 'first': 0, 'top3': 1})
        self.assertEqual(winner_metrics(rows, 'Cotes'), {'n': 1, 'first': 1, 'top3': 1})
        self.assertEqual(winner_metrics(rows, 'ML')['n'], 0)
        self.assertEqual(winner_metrics(rows, 'Hybride')['n'], 0)
        self.assertEqual(common(rows, ['Direct', 'Cotes']), rows)
        self.assertFalse(evaluate([result, result], *args, now=now))
        result['État de l’arrivée PMU'] = 'ARRIVEE_PROVISOIRE'
        self.assertFalse(evaluate([result], *args, now=now))
