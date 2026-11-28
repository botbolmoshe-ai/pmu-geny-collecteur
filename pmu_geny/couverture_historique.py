"""Couverture quotidienne du registre à partir des seules données durables."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from dashboard.trot_analytics.dates import PARIS
from .controle_historique import classifier
from .echeances_production import course_annulee
from .historiques_incrementaux import ecrire, instant, lire
from .identites_chevaux import IndexGeny
from .liaison_chevaux_v22 import etablir, nom_normalise
from .persistance_production import ROOT, git, publier

FICHIER = Path('qualite/couverture_historique.json')
SOURCES = {
    'arrivees', 'diagnostics', 'etat_persistant.json', 'historiques', 'historiques_partiels', 'historiques_versions',
    'manifestes', 'orchestration', 'partants_actuels', 'rattrapage_historiques',
    'sources_geny', 'sources_pmu',
}


def cutoff(day):
    return datetime.combine(day, time(21), PARIS)


def mesurer(cache, observation, *, figer=False):
    day = observation.astimezone(PARIS).date()
    date = day.isoformat()
    programme = lire(cache / 'sources_pmu' / f'programme_{date}.json')
    stamp = instant(programme.get('date_controle_utc'))
    if not stamp or stamp > observation:
        return None
    inventory = {c['code']: c for c in programme.get('inventaire_reunions', [])}
    courses = {c['code']: c for champ in ('programme', 'courses_jalons')
               for c in programme.get(champ, [])}
    courses = {code: c for code, c in courses.items()
               if not course_annulee(inventory.get(code, c))}
    groupes = []
    for code, course in courses.items():
        depart = instant(course.get('depart'))
        if not depart or depart.astimezone(PARIS).date() != day:
            return None
        path = f'{date}_{code}.json'
        profile = lire(cache / 'partants_actuels' / path)
        horses = profile.get('chevaux', {})
        observed = instant(profile.get('capture_utc'))
        if (not observed or observed > observation or not horses
                or (profile.get('date'), profile.get('course')) != (date, code)
                or len(horses) != course.get('nombre_declares')):
            return None
        # L'arrivée peut fournir le dernier contrôle de tous les inscrits.
        arrival = lire(cache / 'arrivees' / path)
        verified = instant(arrival.get('verifie_utc'))
        statuts = {n: h.get('statut_np') for n, h in horses.items()}
        if verified and depart <= verified <= observation and verified >= observed:
            final = arrival.get('statuts_participation', {})
            if set(final) == set(horses):
                statuts = final
                observed = max(observed, verified)
            else:
                # Les rangs anciens prouvent seulement la participation des chevaux classés.
                classes = {str(h['numero']) for h in arrival.get('arrivee', [])}
                if classes | {n for n, statut in statuts.items() if statut == 'NON_PARTANT'} == set(horses):
                    statuts.update(dict.fromkeys(classes, 'PARTANT'))
                    observed = max(observed, verified)
        if (figer and (observed.astimezone(PARIS).date() != day or observed < depart <= observation)
                or any(statut not in ('PARTANT', 'NON_PARTANT') for statut in statuts.values())):
            return None
        partants = [{**h, 'numero': n} for n, h in horses.items() if statuts[n] == 'PARTANT']
        if any(not nom_normalise(h.get('nom')) for h in partants):
            return None
        groupes.append((code, partants))

    if not any(partants for _, partants in groupes):
        return None
    index = IndexGeny(cache, observation=observation)
    preuves = defaultdict(set)
    observations = []
    for code, partants in groupes:
        liens = etablir(cache, {'date': date, 'code': code}, partants, index=index, observation=observation)
        for h in partants:
            link = liens[h['numero']]
            ident = link['cheval_id']
            pmu = h.get('id_pmu')
            age = str(h.get('age_ans', ''))
            nom_age = (nom_normalise(h['nom']), age)
            # Le PMU fournit une identité stable, y compris sans fiche Geny.
            cle = ('pmu', str(pmu)) if pmu else ('geny', ident) if ident else None
            if cle:
                preuves[nom_age].add(cle)
            doc = link['historique']
            complet = doc.get('statut') == 'COMPLET' and classifier(doc)[0] == 'COMPLET'
            observations.append((nom_age, cle, ident, complet, (code, h['numero']), link['methode']))

    geny_pmu = defaultdict(set)
    for _, cle, ident, _, _, _ in observations:
        if ident and cle[0] == 'pmu':
            geny_pmu[ident].add(cle)
    compteurs = {}
    for nom_age, cle, ident, complet, contexte, methode in observations:
        if cle is None:
            candidats = preuves[nom_age]
            if len(candidats) == 1 and methode != 'NOM_AMBIGU':
                cle = next(iter(candidats))
            else:
                cle = ('contexte', *contexte) if candidats or methode == 'NOM_AMBIGU' else ('nom', *nom_age)
        if cle[0] == 'geny' and len(geny_pmu[ident]) == 1:
            cle = next(iter(geny_pmu[ident]))
        compteurs[cle] = compteurs.get(cle, False) or complet

    total, complets = len(compteurs), sum(compteurs.values())
    return {'date': date, 'partants': total, 'historiques_complets': complets,
            'taux': 100 * complets / total, 'fige_paris': observation.isoformat() if figer else None}


def mesure_archive(root, revision, observation):
    ref = git(root, 'rev-list', '--first-parent', '-1',
              f'--before={observation.isoformat()}', revision).decode().strip()
    if not ref:
        return None
    day = observation.date().isoformat()
    paths = git(root, 'ls-tree', '--name-only', ref).decode().splitlines()
    if 'sources_pmu' not in paths or not git(
            root, 'ls-tree', '--name-only', ref, f'sources_pmu/programme_{day}.json').strip():
        return None
    with TemporaryDirectory(prefix='pmu-couverture-') as directory:
        with subprocess.Popen(['git', '-C', str(root), 'archive', ref,
                               *sorted(SOURCES.intersection(paths))], stdout=subprocess.PIPE) as archive:
            subprocess.run(['tar', '-x', '-C', directory], stdin=archive.stdout, check=True)
            if archive.wait():
                raise RuntimeError('Extraction des sources de couverture interrompue')
        return mesurer(Path(directory), observation, figer=True)


def actualiser(cache, revision, now, *, root=ROOT):
    """Rattrape la veille si le cron a été retardé. Chaque relevé figé est immuable."""
    cache = Path(cache)
    path = cache / FICHIER
    old = lire(path)
    local = now.astimezone(PARIS)
    day = local.date()
    if old and (local.hour < 7 or local.hour >= 22):
        return old
    dates = {day}
    if local.hour == 7 or not old:
        dates.add(day - timedelta(days=1))
    if not old:
        for source in (cache / 'sources_pmu').glob('programme_*.json'):
            if re.fullmatch(r'programme_\d{4}-\d{2}-\d{2}', source.stem):
                dates.add(datetime.fromisoformat(source.stem.removeprefix('programme_')).date())
    figes = {row['date']: row for row in old.get('figes', [])}
    for date in sorted(dates):
        observation = cutoff(date)
        if observation <= now and date.isoformat() not in figes:
            row = mesure_archive(root, revision, observation)
            if row:
                figes[row['date']] = row
    current = mesurer(cache, now) if now < cutoff(day) else None
    data = {'figes': [figes[d] for d in sorted(figes)], 'provisoire': current}
    if data != old:
        ecrire(path, data)
    return data


if __name__ == '__main__':
    cache = ROOT / 'cache_pmu'
    revision = git(ROOT, 'rev-parse', 'FETCH_HEAD').decode().strip()
    data = actualiser(cache, revision, datetime.now(timezone.utc))
    print('COUVERTURE_HISTORIQUE', len(data['figes']),
          publier(cache, chemins=(FICHIER,), message='PMU : couverture quotidienne Geny'), flush=True)
