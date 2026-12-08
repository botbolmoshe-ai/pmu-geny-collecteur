"""Critères d’engagement calculés sur une lecture PMU avant départ."""
from collections import Counter

from dashboard.trot_analytics.engagement import ecart_plafond, plafond_gains

from .departs_trot import entier


LIBELLES = {
    'marge_plafond_gains_eur': 'Engagement ML · Marge au plafond de gains (€)',
    'rang_gains_lot': 'Engagement ML · Rang des gains dans le lot',
    'effectif_partants_releve': 'Engagement ML · Partants confirmés au relevé',
}


def calculer(course, profils, observation):
    from .echeances_production import instant

    depart = instant(course.get('depart'))
    if not (depart and observation and observation.tzinfo and observation < depart):
        return {}
    partants = {n: p for n, p in profils.items() if p.get('statut_np') == 'PARTANT'}
    valeurs = {n: {} for n in partants}
    conditions = (course.get('parametres_pmu') or {}).get('conditions')
    plafond = plafond_gains(conditions)
    if plafond is not None:
        for n, p in partants.items():
            ecart = ecart_plafond(conditions, p.get('gains_euros'))
            if ecart:
                valeurs[n]['marge_plafond_gains_eur'] = ecart[2]

    nombre = len(partants)
    attendu = entier(course.get('nombre_declares'), maximum=40)
    if not (nombre and attendu == len(profils) and all(
            p.get('statut_np') in ('PARTANT', 'NON_PARTANT') for p in profils.values())):
        return valeurs
    gains = {n: p.get('gains_euros') for n, p in partants.items()}
    for champs in valeurs.values():
        champs['effectif_partants_releve'] = nombre
    for n, rang in rangs_gains(gains).items():
        valeurs[n]['rang_gains_lot'] = rang
    return valeurs


def rangs_gains(gains):
    if not all(type(gain) in (int, float) and 0 <= gain < float('inf') for gain in gains.values()):
        return {}
    effectifs = Counter(gains.values())
    rangs = {}
    rang = 1
    for gain in sorted(effectifs, reverse=True):
        rangs[gain] = rang
        rang += effectifs[gain]
    return {n: rangs[gain] for n, gain in gains.items()}
