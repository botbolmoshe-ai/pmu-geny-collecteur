"""Lecture défensive des arrivées PMU après la course; aucune inférence de rang."""
from datetime import datetime,timezone
from pathlib import Path
import json

def classement_podium(rows):
    """Valider les rangs de compétition PMU, y compris les ex æquo."""
    try:
        podium = sorted((row['rang'], int(row['numero'])) for row in rows
                        if row.get('rang') in (1, 2, 3))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return []
    numbers = [number for _, number in podium]
    # Un ex æquo à la frontière de la 3e place peut donner plus de trois classés.
    if len(numbers) < 3 or len(set(numbers)) != len(numbers) or not all(1 <= n <= 30 for n in numbers):
        return []
    ranks = [rank for rank, _ in podium]
    if any(rank != ranks.index(rank) + 1 for rank in ranks):
        return []
    return numbers


def podium_programme(course):
    ordre = course.get('ordreArrivee')
    flags = [course.get(flag) for flag in ('arriveeDefinitive', 'isArriveeDefinitive')]
    if not any(flag is True for flag in flags) or any(flag is False for flag in flags):
        return []
    if not isinstance(ordre, list):
        return []
    rows = []
    for group in ordre:
        rank = len(rows) + 1
        if rank > 3:
            break
        if (not isinstance(group, list) or not group
                or any(type(number) is not int for number in group)):
            return []
        rows.extend({'rang': rank, 'numero': number} for number in group)
    return classement_podium(rows)


def enregistrer_resultats(cache:Path,course:dict,participants:dict,*,observe=None):
    from .selection_metier_v20_4 import hippodrome_exclu, hors_perimetre_restreint
    if hippodrome_exclu(course.get('hippodrome')) or hors_perimetre_restreint(course):
        return 'HORS_PERIMETRE'
    from .auto_v18 import BASE,_list,_num,save
    from .echeances_production import instant
    from .partants_actuels_v21 import statut_participation
    depart = instant(course.get('depart'))
    observe = datetime.now(timezone.utc) if observe is None else instant(observe)
    if not depart or not observe or observe <= depart:
        return 'ARRIVEE_NON_VERIFIEE'
    raw=_list(participants,'participants','partants')
    if not raw:return 'ARRIVEE_NON_VERIFIEE'
    from .sorties_pmu import INCIDENTS

    rows=[]
    statuts = {}
    incidents = {}
    noms = {}
    for item in raw:
        if not isinstance(item, dict):
            return 'ARRIVEE_NON_VERIFIEE'
        n=_num(item,'numPmu','num','numero','numeroPmu')
        rank=_num(item,'ordreArrivee','rangArrivee','rang')
        if n is None:continue
        numero = str(n)
        if numero in statuts:
            statuts[numero] = 'NP_NON_VERIFIE'
            incidents.pop(numero, None)
            noms.pop(numero, None)
        else:
            statuts[numero] = statut_participation(item)
            incident = item.get('incident')
            if isinstance(incident, str) and incident in INCIDENTS:
                incidents[numero] = incident
            if isinstance(item.get('nom'), str):
                noms[numero] = item['nom']
        if rank is not None and rank>0:rows.append({'numero':n,'rang':rank})
    if len({row['numero'] for row in rows}) != len(rows):
        return 'ARRIVEE_NON_VERIFIEE'
    rows.sort(key=lambda row: (row['rang'], row['numero']))
    podium = classement_podium(rows)
    if not podium or podium != course.get('podium_definitif_pmu'):
        return 'ARRIVEE_NON_VERIFIEE'
    liste_complete = (len(statuts) == len(raw) == course.get('nombre_declares')
                      and all(statut in ('PARTANT', 'NON_PARTANT') for statut in statuts.values())
                      and all(statuts[str(row['numero'])] == 'PARTANT' for row in rows))
    from .sorties_pmu import enregistrer
    jour = datetime.fromisoformat(course['date']).strftime('%d%m%Y')
    url = BASE + jour + '/' + course['code'].replace('C', '/C', 1) + '/participants'
    enregistrer(Path(cache), course, raw, rows, statuts, url, observe, liste_complete=liste_complete)
    file=Path(cache)/'arrivees'/f"{course['date']}_{course['code']}.json"
    if file.exists():return 'ARRIVEE_DEJA_ENREGISTREE'
    # Heure de lecture des rangs dans le flux PMU. L'heure de proclamation
    # officielle n'est pas fournie par cette réponse.
    save(file,{'date':course['date'],'course':course['code'],'source':'PMU_API_PARTICIPANTS',
               'verifie_utc':observe.astimezone(timezone.utc).isoformat(),
               'hippodrome':course.get('hippodrome'),
               'podium_definitif_pmu':podium,'arrivee':rows,
               'incidents_pmu':incidents, 'noms_pmu':noms,
               **({'statuts_participation': statuts}
                  if liste_complete else {})})
    topfile=Path(cache)/'pronostics'/f"{course['date']}_{course['code']}_top3.json"
    if topfile.exists():
        top=json.loads(topfile.read_text(encoding='utf-8'))
        trio={x['numero'] for x in top['top3']};arrivee={x['numero'] for x in rows if x['rang']<=3}
        save(Path(cache)/'evaluations'/f"{course['date']}_{course['code']}.json",
             {'course':course['code'],'date':course['date'],'mode':top['mode'],
              'hits_top3':len(trio & arrivee),'nombre_previsions':3,'frozen_at':top['frozen_at'],
              'source_arrivee':'PMU_API_PARTICIPANTS'})
    return 'ARRIVEE_ENREGISTREE'
