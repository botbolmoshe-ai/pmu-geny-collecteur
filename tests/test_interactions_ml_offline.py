from datetime import datetime, timedelta, timezone
from unittest import TestCase

from pmu_geny.engagement_ml import rangs_gains
from pmu_geny.experience_interactions_ml import forme_ecurie, intention


class InteractionsMLTests(TestCase):
    def test_objectif_transition_rentree_et_attribution(self):
        objectif = "Selon l'entraîneur, cette course est son objectif."
        transition = "Son entraîneur indique que cette course lui servira de préparation."
        self.assertEqual(intention([objectif]), ('OBJECTIF_COURSE', 'ENTOURAGE_ATTRIBUE'))
        self.assertEqual(intention([transition]), ('TRANSITION', 'ENTOURAGE_ATTRIBUE'))
        self.assertEqual(intention(["Elle va effectuer sa rentrée."]), ('INCONNUE', None))
        self.assertEqual(intention(["Son entraîneur indique que ce n'est pas son objectif."]), ('INCONNUE', None))
        self.assertEqual(intention(["Cette course est son objectif."]), ('OBJECTIF_COURSE', 'MENTION_EDITORIALE'))
        self.assertEqual(intention([objectif, transition]), ('CONTRADICTOIRE', None))

    def test_forme_ecurie_exclut_labels_tardifs_et_course_courante(self):
        now = datetime(2026, 12, 4, 10, tzinfo=timezone.utc)
        avant = now - timedelta(days=1)
        depart = avant - timedelta(hours=1)
        traces = [(avant, depart, 'A', 1)] * 3 + [(avant, depart, 'B', 0)] * 2
        traces += [(now, depart, 'C', 1), (avant, depart, 'COURANTE', 1),
                   (avant, now - timedelta(days=31), 'ANCIENNE', 1)]
        self.assertEqual(forme_ecurie(traces, 'COURANTE', now), 4 / 9)
        self.assertIsNone(forme_ecurie(traces[:4], 'COURANTE', now))

    def test_gains_dans_le_lot_fige(self):
        self.assertEqual(rangs_gains({1: 100, 2: 300, 3: 300}), {1: 3, 2: 1, 3: 1})
        self.assertEqual(rangs_gains({1: 100, 2: None}), {})
