"""Statistiques descriptives sourcées avant course, par discipline."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
import re

from .echeances_production import PARIS, instant
from .formes_contextuelles_v32 import _classement, _discipline
from .identite_driver import identite_driver
from .profils_partants import LIENS_VERIFIES
from .resultats_v18 import classement_podium
from .structure_geny import structurer

LIBELLES = {
    'driver_courses_90j': 'Driver · Courses PMU P1/P2 (90 j)',
    'driver_podium_pct_90j': 'Driver · Podiums PMU P1/P2 (%, 90 j)',
    'tandem_courses_365j': 'Cheval–driver · Courses attestées (365 j)',
    'tandem_podium_pct_365j': 'Cheval–driver · Podiums (%, 365 j)',
    'tandem_source': 'Cheval–driver · Source ou état',
}
NUMERIQUES = frozenset(LIBELLES) - {'tandem_source'}
_CIVILITE = re.compile(r"^(?:m(?:me|lle)|mr)\.?\s+", re.IGNORECASE)
_ABREV = re.compile(r"((?:[^\W\d_]{1,3}\.[\s-]*)+)\s*([^\W\d_]+.*)", re.IGNORECASE)


def _identite_statistique(label):
    """Accepte les préfixes abrégés explicites, par exemple Ph. ou P.-Ph."""
    identity = identite_driver(label)
    if identity or not isinstance(label, str):
        return identity
    match = _ABREV.fullmatch(_CIVILITE.sub('', label.strip()))
    if match:
        surname = identite_driver(f'X. {match[2]}')
        if surname:
            prefixes = tuple(re.findall(r"[^\W\d_]+", match[1].casefold()))
            return 'abreviation', prefixes, surname[2]
    return None



class ArchivesDriver:
    def __init__(self, cache, now, lire, course_info):
        self.drivers = defaultdict(list)
        self.tandems = defaultdict(list)
        for path in sorted((Path(cache) / 'arrivees').glob('????-??-??_R*C*.json')):
            jour, code = path.stem.split('_', 1)
            if jour < (now.astimezone(PARIS).date() - timedelta(days=365)).isoformat():
                continue
            arrival = lire(path)
            checked = instant(arrival.get('verifie_utc'))
            if (arrival.get('source') != 'PMU_API_PARTICIPANTS' or not checked or checked > now
                    or (arrival.get('date'), arrival.get('course')) != (jour, code)):
                continue
            info = course_info(cache, code, jour)
            depart = instant(info.get('depart'))
            discipline = _discipline(info.get('discipline'))
            if info.get('priorite_metier') not in ('P1', 'P2') or not discipline or not depart or depart >= checked:
                continue
            podium = classement_podium(arrival.get('arrivee', []))
            statuses = arrival.get('statuts_participation') or {}
            if (not podium or podium != arrival.get('podium_definitif_pmu')
                    or any(statuses.get(str(n)) != 'PARTANT' for n in podium)):
                continue
            participants = lire(cache / 'partants_actuels' / path.name)
            capture = instant(participants.get('capture_utc'))
            if (participants.get('source') != 'PMU_API_PARTICIPANTS' or not capture or capture >= depart
                    or (participants.get('date'), participants.get('course')) != (jour, code)):
                continue
            rows = defaultdict(list)
            for number, horse in (participants.get('chevaux') or {}).items():
                driver = _identite_statistique(horse.get('driver_jockey'))
                if driver and horse.get('statut_np') == statuses.get(number) == 'PARTANT':
                    rows[driver].append((horse.get('id_pmu'), number in {str(n) for n in podium}))
            for driver, engagements in rows.items():
                if len(engagements) != 1:
                    continue
                pmu_id, place = engagements[0]
                record = (depart, checked, place)
                self.drivers[discipline, driver].append(record)
                if pmu_id:
                    self.tandems[discipline, driver, pmu_id].append(record)

    def champs(self, course, profil, lien, now):
        discipline = _discipline(course.get('discipline'))
        depart = instant(course.get('depart'))
        if not discipline or not depart or course.get('priorite_metier') not in ('P1', 'P2'):
            return {}
        driver = _identite_statistique(profil.get('driver_jockey'))
        if not driver:
            return {'tandem_source': 'DRIVER_NON_IDENTIFIE'}
        cutoff = min(now, depart)
        samples = _avant(self.drivers.get((discipline, driver), ()), cutoff, depart, 90)
        pmu = _avant(self.tandems.get((discipline, driver, profil.get('id_pmu')), ()), cutoff, depart, 365)
        geny = _geny(lien, driver, discipline, cutoff, depart)
        champs = _stats('driver_courses_90j', 'driver_podium_pct_90j', samples)
        if not (pmu or geny):
            return {**champs, 'tandem_source': 'AUCUNE_COURSE_COMMUNE_ATTESTEE'}
        # Une seule source par agrégat évite de compter deux fois une même course.
        results, source = (geny, 'GENY · HISTORIQUE LIÉ') if len(geny) >= len(pmu) else (pmu, 'PMU · P1/P2')
        return {**champs, **_stats('tandem_courses_365j', 'tandem_podium_pct_365j', results),
                'tandem_source': source}


def _avant(records, cutoff, depart, days):
    start = depart - timedelta(days=days)
    return [placed for raced, checked, placed in records if start <= raced < cutoff and checked <= cutoff]


def _stats(count, rate, results):
    return {count: len(results), rate: round(100 * sum(results) / len(results), 1)} if results else {}


def _geny(lien, driver, discipline, cutoff, depart):
    hist = lien.get('historique') or {}
    captured = instant(hist.get('extrait_utc'))
    if (lien.get('methode') not in LIENS_VERIFIES or not lien.get('cheval_id')
            or not captured or not captured <= cutoff or captured >= depart
            or not str(hist.get('source_url', '')).startswith(('https://www.geny.com/', 'https://geny.com/'))):
        return []
    cutoff_day = min(cutoff, captured).astimezone(PARIS).date()
    day_of_race = depart.astimezone(PARIS).date()
    rows = []
    for row in hist.get('performances', []):
        try:
            day = date.fromisoformat(row['date'])
        except (KeyError, TypeError, ValueError):
            continue
        if day < cutoff_day and 0 < (day_of_race - day).days <= 365:
            rows.append((day, row))
    dates = Counter(day for day, _ in rows)
    results = []
    for day, row in rows:
        rank = row.get('classement')
        if dates[day] != 1 or _discipline(row.get('discipline')) != discipline or _classement(rank) is None:
            continue
        label = row.get('driver_geny') or structurer(row.get('texte_source')).get('driver_geny')
        if _identite_statistique(label) == driver:
            results.append(bool(re.fullmatch(r'[123](?:er|e|eme|ème)?', str(rank).strip().casefold())))
    return results
