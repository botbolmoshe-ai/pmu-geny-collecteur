from datetime import date,datetime,timezone
import unittest
from trot_analytics.quality_dates import cohort_metrics, daily_series, history_series, latest_history,VALUE,TOTAL


class QualityDatesTests(unittest.TestCase):
    def row(self,day,n=1,hist=0,np='PARTANT'):
        return {'Date':day,'Clé course (technique)':day+'|R1C1','N°':n,'Cheval':f'H{n}',
            'Non-partant (NP)':np,'Historique · Nb performances récupérées':hist,
            'Ferrure · Course du jour':'D4','Âge (ans)':5,'Sexe':'Hongre','Gains carrière (€)':0}

    def test_ferrure_legacy_et_son_statut_source_sont_lus(self):
        rows = [{'Date':'2026-11-18', 'Non-partant (NP)':'PARTANT', 'Ferrure':'F',
                 'PMU · État ferrure':'CONVENTION_PMU'}]
        d = date(2026,11,18)
        metrics = {r['Indicateur']: r[VALUE] for r in cohort_metrics(rows, d, d)}
        self.assertEqual(metrics['Partants ferrés (F)'], 1)
        self.assertEqual(metrics['Partants avec ferrure inconnue'], 0)

    def test_focus_date_et_intervalle_avec_denoms_et_np(self):
        rows=[self.row('2026-11-16',hist=3),self.row('2026-11-17',hist=0),self.row('2026-11-17',2,4,'NON_PARTANT')]
        one={m['Indicateur']:m for m in cohort_metrics(rows,date(2026,11,17),date(2026,11,17))}
        self.assertEqual(one['Partants avec historique disponible'][VALUE],0)
        self.assertEqual(one['Partants avec historique disponible'][TOTAL],1)
        self.assertEqual(one['Participations recensées'][VALUE],2)
        all_days=daily_series(rows,date(2026,11,16),date(2026,11,17))
        rates=[m[VALUE] for m in all_days if m['Indicateur']=='Taux de partants avec historique disponible']
        self.assertEqual(rates,[1,0])

    def test_cotes_sans_releve_et_non_partants_exclus(self):
        day = '2026-11-19'
        confirmed = {**self.row(day), 'Cotes · Valeur': 7.5, 'Cotes · Relevé UTC': day + 'T11:00:00+00:00',
                     'Départ (Paris)': day + 'T13:00:00+00:00'}
        rows = [confirmed, {**confirmed, 'N°': 2, 'Non-partant (NP)': 'NON_PARTANT'},
                {**confirmed, 'N°': 3, 'Cotes · Relevé UTC': ''}]
        focus = date.fromisoformat(day)
        metric = next(row for row in cohort_metrics(rows, focus, focus, datetime.fromisoformat(day + 'T12:00:00+00:00'))
                      if row['Indicateur'] == 'Cotes collectées')
        self.assertEqual((metric[VALUE], metric[TOTAL]), (1, 2))

    def test_compteurs_avis_separes_hors_non_partants(self):
        jour = date(2026, 12, 6)
        lignes = [
            self.row(jour.isoformat()) | {'Statut Geny': 'Favori', 'Avis expert PMU': 'Texte PMU'},
            self.row(jour.isoformat(), 2) | {'Statut Geny': 'ABSENT_SOURCE', 'Avis synthétisé': 'Synthèse'},
            self.row(jour.isoformat(), 3, np='NON_PARTANT') | {'Statut Geny': 'Outsider'},
        ]
        mesures = {m['Indicateur']: (m[VALUE], m[TOTAL]) for m in cohort_metrics(lignes, jour, jour)
                   if m['Dimension'] == 'Avis'}
        self.assertEqual(mesures, {'Statuts Geny': (1, 2), 'Avis synthétisés': (1, 2), 'Avis experts PMU': (1, 2)})

    def test_aucune_donnee_ne_devient_un_taux_zero(self):
        m={m['Indicateur']:m for m in cohort_metrics([],date(2026,11,17),date(2026,11,17))}
        self.assertEqual(m['Taux de ferrure reconnue'][VALUE],'')
        with self.assertRaises(ValueError):cohort_metrics([],date(2026,11,18),date(2026,11,17))

    def test_releves_historiques_ne_reutilisent_pas_la_valeur_actuelle(self):
        records=[{'Date du relevé':'2026-11-16','Relevé UTC':'2026-11-16T12:00:00+00:00','Indicateur':'Taux',VALUE:0.2,TOTAL:10},
                 {'Date du relevé':'2026-11-17','Relevé UTC':'2026-11-17T12:00:00+00:00','Indicateur':'Taux',VALUE:0.8,TOTAL:20}]
        now=datetime(2026,11,18,tzinfo=timezone.utc)
        series=history_series(records,date(2026,11,16),date(2026,11,17),now)
        selected,day=latest_history(series)
        self.assertEqual(day,'2026-11-17');self.assertEqual(selected[0][VALUE],0.8)
        old=history_series(records,date(2026,11,16),date(2026,11,16),now)
        self.assertEqual(old[0][VALUE],0.2)
        self.assertEqual(history_series(records,date(2026,11,15),date(2026,11,15)),[])
        with self.assertRaises(ValueError):history_series(records+records,date(2026,11,16),date(2026,11,17),now)
        with self.assertRaises(ValueError):history_series(records,date(2026,11,16),date(2026,11,17),datetime(2026,11,15,tzinfo=timezone.utc))

    def test_date_future_de_course_admise_mais_date_invalide_ignoree(self):
        rows=[self.row('2026-11-18'),self.row('invalide')]
        self.assertEqual({r['Date'] for r in daily_series(rows,date(2026,11,18),date(2026,11,18))}, {'2026-11-18'})
