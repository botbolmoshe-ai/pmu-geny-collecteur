"""Prévol isolé des trois workflows sur une copie de pmu-data, sans écriture ni réseau."""
import argparse
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import unittest

from pmu_geny import avis_futurs, echeances_production as prod
from pmu_geny import historiques_incrementaux as w02
from pmu_geny import rattrapage_historiques as w03


def diagnostic(cache, day, workflow):
    programme = prod.lire(cache / 'sources_pmu' / f'programme_{day}.json')
    courses = prod.selection_predictive(programme)
    if not courses:
        raise ValueError(f'Pas de programme retenu le {day} dans cette copie')
    first = min(d for c in courses.values() if (d := prod.instant(c.get('depart'))))
    h2 = first - prod.PHASES['H2']
    names = {
        str(p.get('nom') or '').strip().casefold()
        for code in courses
        for p in prod.lire(cache / 'partants_actuels' / f'{day}_{code}.json').get('chevaux', {}).values()
        if p.get('statut_np') == 'PARTANT' and p.get('nom')
    }
    data = {'workflow': workflow, 'date': str(day), 'courses': len(courses),
            'chevaux_partants_distincts': len(names), 'mode': 'PREVOL_HORS_RESEAU'}
    if workflow == 'W01':
        ref, attendues, _ = prod.jalons_du_jour(cache, str(day))
        if ref:
            h2 = ref - prod.PHASES['H2']
        now = h2 - timedelta(minutes=15)
        eligibles = [c['code'] for c in avis_futurs.programme(cache, now)
                     if c['code'] in attendues]
        return dict(data, h2=h2.astimezone(prod.PARIS).isoformat(),
                    heure_test=now.astimezone(prod.PARIS).isoformat(),
                    courses_attendues=sorted(attendues), avis_eligibles=eligibles)
    if workflow == 'W02':
        now = datetime.combine(day, datetime.min.time(), prod.PARIS).replace(hour=8)
        plan = prod.plan_collecte(cache, now, independante=True)
        etat = prod.lire(cache / 'collecte_incrementale/etat.json')
        if not etat.get('chevaux'):
            raise ValueError('File W02 absente de la copie')
        cle, raison = w02.prochaine_tache(etat, now, {}, phase='acquisition',
                                          manquants_seulement=True)
        cheval = etat['chevaux'].get(cle, {})
        return dict(data, heure_test=now.isoformat(), execution=plan['executer'],
                    consultation_geny=plan['geny'], motif=plan.get('motif'),
                    prochaine_tache=raison, cheval=cheval.get('nom'),
                    engagement=cheval.get('engagement_prioritaire') or cheval.get('engagement'))
    if workflow == 'W03':
        now = datetime.combine(day, datetime.min.time(), prod.PARIS) + timedelta(minutes=1)
        etat = prod.lire(cache / 'rattrapage_historiques/etat.json')
        if not etat.get('chevaux'):
            raise ValueError('File W03 absente de la copie')
        cle, raison = w03.prochaine_tache(etat, now, {}, nocturne=True)
        cheval = etat['chevaux'].get(cle, {})
        return dict(data, heure_test=now.isoformat(), budget_minutes=prod.budget_w03(now),
                    budget_jour_minutes=prod.budget_w03(h2), prochaine_tache=raison,
                    cheval=cheval.get('nom'), stock_restant=prod.lire(
                        cache / 'rattrapage_historiques/bilan.json').get('bilan', {}).get(
                        'travaux_distincts_restants'))
    raise ValueError(workflow)


class RecetteSurProgrammeReel(unittest.TestCase):
    def verifier(self, workflow):
        cache = Path('reference_pmu')
        day = date(2026, 12, 20)
        if not (cache / 'sources_pmu' / f'programme_{day}.json').exists():
            self.skipTest('Copie du programme témoin non installée')
        resultat = diagnostic(cache, day, workflow)
        print('RECETTE_PROGRAMME', json.dumps(resultat, ensure_ascii=False), flush=True)
        self.assertGreater(resultat['courses'], 0)
        self.assertGreater(resultat['chevaux_partants_distincts'], 0)
        return resultat

    def test_w01(self):
        r = self.verifier('W01')
        self.assertEqual(len(r['courses_attendues']), r['courses'])
        self.assertEqual(set(r['avis_eligibles']), set(r['courses_attendues']))

    def test_w02(self):
        r = self.verifier('W02')
        self.assertTrue(r['prochaine_tache'])

    def test_w03(self):
        r = self.verifier('W03')
        self.assertGreater(r['budget_minutes'], 0)
        self.assertEqual(r['budget_jour_minutes'], 0)
        self.assertTrue(r['prochaine_tache'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--date', type=date.fromisoformat, required=True)
    parser.add_argument('--workflow', choices=('W01', 'W02', 'W03'), required=True)
    args = parser.parse_args()
    print(json.dumps(diagnostic(args.cache, args.date, args.workflow), ensure_ascii=False, indent=2))
