import unittest
from datetime import datetime, timezone
from model_comparison import comparison_index, predictions, enrich_performance, samples, MODELS
from performance import evaluate


class ModelComparisonTests(unittest.TestCase):
    def setUp(self):
        self.key = '2026-12-29|PARIS-VINCENNES|R1C8'
        self.courses = [{'Date':'2026-12-29','Course R/C':'R1C8','Course · Nom PMU':'Prix de Saint-Jean-de-Monts',
                         'Hippodrome':'Vincennes','Clé course (technique)':self.key,
                         'Départ (Paris)':'2026-12-29T18:00:00+01:00','Discipline':'TROT_ATTELE',
                         'N°':i,'Cheval':f'Cheval {i}'} for i in range(1,13)]
        self.comp = {'Date':'2026-12-29','Course':'R1C8','Prix':'PRIX DE SAINT-JEAN-DE-MONTS','Départ (Paris)':'18:00:00',
                     'ML Gradient Boosting':'5 – 11 – 9','ML LightGBM':'5 – 6 – 10','ML Plackett-Luce':'9 – 6 – 5',
                     'Arrivée officielle':'5 – 10 – 4','Podiums GB /3':'1','Podiums LightGBM /3':'2',
                     'Podiums Plackett-Luce /3':'1','Photo H−2':'11:56:26','Calcul LightGBM (Paris)':'12:42:30',
                     'Calcul Plackett-Luce (Paris)':'12:42:31','Statut':'Arrivée officielle · mesure prospective',
                     'Statut Plackett-Luce':'Arrivée officielle · mesure prospective'}
        self.result = {**self.courses[0], 'Jalon comparé':'H-2','Évaluation · État':'EVALUE',
                       'État de l’arrivée PMU':'ARRIVEE_OFFICIELLE', 'Arrivée · Vérifiée UTC':'2026-12-29T17:34:00+00:00',
                       'Arrivée · N° officiels':'5,10,4','TOP3 direct · Chevaux':'11,3,6', 'TOP3 ML · Chevaux':'9,6,5',
                       'TOP3 direct · Heure calcul UTC':'2026-12-29T10:56:00+00:00', 'TOP3 ML · Heure calcul UTC':'2026-12-29T10:56:00+00:00',
                       'TOP3 direct · Chevaux à l’arrivée (0–3)':0, 'TOP3 ML · Chevaux à l’arrivée (0–3)':1,
                       'ML · Statut':'ML_EXPERIMENTAL_ENTRAINE_NON_CALIBRE'}
    def test_published_selection_order_and_names(self):
        picks = predictions(self.courses, comparison_index([self.comp]))
        self.assertEqual(list(picks), list(MODELS))
        self.assertEqual(picks['LightGBM']['numbers'], (5,6,10))
        self.assertEqual(picks['LightGBM']['names'],('Cheval 5','Cheval 6','Cheval 10'))
    def test_duplicate_wrong_course_future_calculations(self):
        for rows in ([self.comp,self.comp],[{**self.comp,'Prix':'Autre prix'}],[{**self.comp,'Date':'2026-12-28'}],
                     [{**self.comp,'Calcul LightGBM (Paris)':'18:01:00','Calcul Plackett-Luce (Paris)':'18:00:00'}]):
            self.assertEqual(predictions(self.courses,comparison_index(rows)),{})
    def test_performance_on_common_cohort_and_zero(self):
        eligible=evaluate([self.result],self.courses,'2026-12-29','2026-12-29',now=datetime(2026,12,29,18,tzinfo=timezone.utc))
        enriched=enrich_performance(eligible,self.courses,[self.result],comparison_index([self.comp]))
        self.assertEqual([enriched[0][m] for m in ('Direct','ML',*MODELS)],[0,1,1,2,1])
        available, sample=samples(enriched,('Direct','ML',*MODELS))
        self.assertEqual(len(available),5)
        self.assertEqual(len(sample),1)
    def test_late_publication_and_wrong_score_excluded(self):
        comp={**self.comp,'Statut':'hors mesure prospective','Podiums Plackett-Luce /3':'2'}
        eligible=evaluate([self.result],self.courses,'2026-12-29','2026-12-29',now=datetime(2026,12,29,18,tzinfo=timezone.utc))
        enriched=enrich_performance(eligible,self.courses,[self.result],comparison_index([comp]))
        self.assertFalse(any(m in enriched[0] for m in MODELS))
    def test_unsettled_comparatif_scores_use_only_existing_official_podium(self):
        comp={**self.comp,'Arrivée officielle':'','Podiums GB /3':'','Podiums LightGBM /3':'','Podiums Plackett-Luce /3':''}
        eligible=evaluate([self.result],self.courses,'2026-12-29','2026-12-29',now=datetime(2026,12,29,18,tzinfo=timezone.utc))
        self.assertEqual(enrich_performance(eligible,self.courses,[self.result],comparison_index([comp]))[0]['LightGBM'],2)
