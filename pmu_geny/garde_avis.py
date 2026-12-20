"""Règle d'avant-course commune, sans requête réseau ni écriture."""
from pathlib import Path

from .echeances_production import STATUTS_PUBLIES, course_ouverte, identite_course, instant, lire
from .selection_metier_v20_4 import hippodrome_exclu


def avant_depart(cache, course, now):
    depart = instant(course.get('depart'))
    if hippodrome_exclu(course.get('hippodrome')) or depart is None or now >= depart:
        return False
    # PMU peut confirmer le départ avant l'heure indicative du programme.
    statut = course.get('statut_pmu') or ''
    if statut in {'DEPART_CONFIRME', 'DEPART_EFFECTIF', 'PARTIE', 'COURSE_PARTIE', 'TERMINEE', 'COURSE_TERMINEE'}:
        return False
    day = course.get('date') or depart.date().isoformat()
    return course_ouverte(Path(cache), day, course, now)


def h2_certifie(cache, course, now):
    """Le dernier calcul publié clôt les avis pour cette identité de course."""
    identite = identite_course(course)
    if not identite:
        return False
    h2 = lire(Path(cache) / 'jalons' / f"{course['date']}_{course['code']}.json").get('H2', {})
    publication = instant(h2.get('publication_utc'))
    if h2.get('statut') not in STATUTS_PUBLIES or not publication or publication > now:
        return False
    versions = h2.get('versions', {})
    return all(
        versions.get(kind, {}).get('programme_pmu', {}).get('identite') == identite
        for kind in ('direct', 'ml')
    )
