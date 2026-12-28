"""Preuves de réussite en Groupe I observées, sans attribuer une carrière au coach actuel."""
import re

from .echeances_production import instant
from .liaison_chevaux_v22 import nom_normalise
from .selection_metier_v20_4 import normaliser_hippodrome


def preuve_groupe_i(programme, capture, arrivee, observation):
    """Associer le coach déclaré avant départ au résultat officiel du même cheval.

    La catégorie est lue dans l'en-tête (pas dans les conditions d'admission).
    Pas d'inférence en l'absence de programme, de nom ou d'identité exploitable.
    """
    if (capture.get('source') != 'PMU_API_PARTICIPANTS'
            or arrivee.get('source') != 'PMU_API_PARTICIPANTS'):
        return {}
    stamp = instant(programme.get('date_controle_utc'))
    depart = instant(capture.get('depart'))
    checked = instant(arrivee.get('verifie_utc'))
    if not stamp or not depart or not checked or not depart < checked <= observation or stamp > observation:
        return {}
    matches = [c for c in (programme.get('programme') or ())
               if isinstance(c, dict) and c.get('date') == capture.get('date') and c.get('code') == capture.get('code')]
    if len(matches) != 1:
        return {}
    course = matches[0]
    lieu = normaliser_hippodrome(capture.get('hippodrome'))
    discipline = {'TROT_ATTELE': 'a', 'TROT_MONTE': 'm'}.get(course.get('discipline'))
    if (not lieu or not discipline or instant(course.get('depart')) != depart
            or normaliser_hippodrome(course.get('hippodrome')) != lieu
            or normaliser_hippodrome(arrivee.get('hippodrome')) != lieu):
        return {}
    params = course.get('parametres_pmu')
    conditions = params.get('conditions') if isinstance(params, dict) else None
    if not isinstance(conditions, str):
        return {}
    header = conditions.split(' - ', 1)[0].split('Pour ', 1)[0]
    category = re.search(r'\b(?:Groupe [IVX]+|Course [A-Z])\b', header, re.I)
    if not category or category.group().upper() != 'GROUPE I':
        return {}
    rangs = {r['numero']: r['rang'] for r in arrivee.get('arrivee', [])
             if isinstance(r, dict) and type(r.get('numero')) is int and type(r.get('rang')) is int}
    podium = arrivee.get('podium_definitif_pmu')
    if not isinstance(podium, list) or len(podium) != 3 or any(type(n) is not int for n in podium) or len(set(podium)) != 3 or any(
            rangs.get(n) != i for i, n in enumerate(podium, 1)):
        return {}
    noms = arrivee.get('noms_pmu') or {}
    statuts = arrivee.get('statuts_participation') or {}
    incidents = arrivee.get('incidents_pmu') or {}
    if not all(isinstance(d, dict) for d in (noms, statuts, incidents)):
        return {}
    result = {}
    for row in capture.get('chevaux', []):
        numero = int(row['numero'])
        ident = str(row.get('cheval_id') or '')
        nom = nom_normalise(row.get('nom'))
        if (ident and nom and nom == nom_normalise(noms.get(str(numero)))
                and statuts.get(str(numero)) == 'PARTANT'
                and (numero in rangs or str(numero) in incidents)):
            result[numero] = {'id': ident, 'nom': nom, 'course': capture['date'] + '_' + capture['code'],
                              'discipline': discipline, 'rang': rangs.get(numero)}
    return result


def indicateurs(preuves, ident, nom):
    """Le succès du cheval évalué ne compte pas comme expertise indépendante."""
    nom = nom_normalise(nom)
    rows = [r for r in preuves if r['id'] != str(ident or '') and r['nom'] != nom]
    if not rows:
        return {}
    podiums = [r for r in rows if r['rang'] in (1, 2, 3)]
    wins = [r for r in podiums if r['rang'] == 1]
    return {
        'entraineur_g1_sorties_observees': len(rows),
        'entraineur_g1_courses_observees': len({r['course'] for r in rows}),
        'entraineur_g1_podiums_observes': len(podiums),
        'entraineur_g1_victoires_observees': len(wins),
        'entraineur_g1_chevaux_distincts_podium': len({r['nom'] for r in podiums}),
        'entraineur_g1_chevaux_distincts_victoire': len({r['nom'] for r in wins}),
    }
