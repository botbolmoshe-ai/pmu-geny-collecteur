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

    def test_preparation_explicite_et_transition_sans_invention(self):
        self.assertEqual(intention(["Préparé pour cette course, on compte sur lui"]),
                         ('OBJECTIF_COURSE', 'MENTION_EDITORIALE'))
        self.assertEqual(intention(["Son entraîneur confirme qu'il a visé ce rendez-vous."]),
                         ('OBJECTIF_COURSE', 'ENTOURAGE_ATTRIBUE'))
        self.assertEqual(intention(["Cette sortie lui permettra de monter en condition avant ses objectifs du mois de janvier."]),
                         ('TRANSITION', 'MENTION_EDITORIALE'))
        self.assertEqual(intention(["Elle a dû être préparée avec soin pour cette course."]),
                         ('INCONNUE', None))
        self.assertEqual(intention(["Préparé pour cette course. Cette sortie lui servira de préparation."]),
                         ('CONTRADICTOIRE', None))
        self.assertEqual(intention(["Préparé avec soin."]), ('INCONNUE', None))

    def test_intention_editoriale_distincte_de_la_declaration(self):
        from unittest.mock import patch
        from pathlib import Path
        from pmu_geny.valorisation_ml import intention_course
        args = (Path('.'), 'course', {'depart': '2026-12-28T15:00:00+00:00'}, 1, 'CHEVAL', {},
                datetime(2026, 12, 28, 12, tzinfo=timezone.utc))
        with patch('pmu_geny.experience_interactions_ml.textes_avant_course',
                   return_value=["Préparé pour cette course, on compte sur lui"]):
            self.assertEqual(intention_course(*args), {'objectif_course_mention_editoriale': 1,
                                                       'transition_course_mention_editoriale': 0})
        with patch('pmu_geny.experience_interactions_ml.textes_avant_course',
                   return_value=["Selon son entraîneur, cette course est son objectif."]):
            self.assertEqual(intention_course(*args), {'objectif_course_annonce': 1,
                                                       'course_transition_annoncee': 0})

    def test_age_relatif_lot_documente(self):
        from pmu_geny.ml_v19 import age_relatif_lot
        rows = [{'features': {'age_ans': a}} for a in (4, 6, 8, 10)]
        age_relatif_lot(rows)
        self.assertEqual([r['features']['age_relatif_lot'] for r in rows], [-3, -1, 1, 3])
        rows = [{'features': {'age_ans': a}} for a in (4, None, 8)]
        age_relatif_lot(rows)
        self.assertTrue(all('age_relatif_lot' not in r['features'] for r in rows))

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
