"""Règle d'avant-course commune, sans requête réseau ni écriture."""
from pathlib import Path

from .echeances_production import course_ouverte, instant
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
