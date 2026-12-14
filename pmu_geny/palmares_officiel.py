"""Podiums de Groupe I/II prouvés par les archives officielles PMU."""
from collections import Counter, defaultdict
from datetime import timedelta
import re

from .echeances_production import PARIS, instant
from .liaison_chevaux_v22 import nom_normalise
from .selection_metier_v20_4 import normaliser_hippodrome
from .sorties_pmu import SORTIES

IDENTITES_ATTESTEES = {'ID_PMU_VERIFIE', 'NOM_EXACT_ET_ID_GENY_CONFIRME'}


def charger_palmares(cache, observation):
    from .sync_google_sheets import champs_course_pmu, course_info, load_json

    limite = (observation.astimezone(PARIS).date() - timedelta(days=1095)).isoformat()
    resultats = defaultdict(list)
    for path in sorted((cache / SORTIES).glob('????-??-??_R*C*.json'), reverse=True):
        jour, _, code = path.stem.partition('_')
        if jour < limite:
            break
        doc = load_json(path)
        if not isinstance(doc, dict):
            continue
        source = doc.get('source') or ''
        depart = instant(doc.get('depart'))
        reunion, _, course = code.partition('C')
        date_pmu = jour[8:10] + jour[5:7] + jour[:4]
        url_pmu = (r'https://online[.]turfinfo[.]api[.]pmu[.]fr/rest/client/\d+/programme/'
                   f'{date_pmu}/{reunion}/C{course}/participants')
        if (doc.get('course') != path.stem or doc.get('date') != jour or doc.get('discipline') != 'TROT_ATTELE'
                or not depart or depart >= observation
                or not isinstance(source, str) or not re.fullmatch(url_pmu, source)):
            continue
        sorties = [s for s in (doc.get('sorties') or ()) if isinstance(s, dict)]
        numeros = Counter(s.get('numero') for s in sorties if type(s.get('numero')) is int)
        candidats = [s for s in sorties if type(s.get('rang')) is int and s['rang'] in (1, 2, 3)
                     and type(s.get('numero')) is int and numeros[s['numero']] == 1
                     and s.get('id_geny') and s.get('id_pmu') and s.get('methode_identite') in IDENTITES_ATTESTEES]
        if not candidats:
            continue
        arrivee = load_json(cache / 'arrivees' / path.name)
        if not isinstance(arrivee, dict):
            continue
        podium = arrivee.get('podium_definitif_pmu')
        stamp = instant(arrivee.get('verifie_utc'))
        rangs = {r['numero']: r['rang'] for r in (arrivee.get('arrivee') or ())
                 if isinstance(r, dict) and type(r.get('numero')) is int and type(r.get('rang')) is int}
        if (arrivee.get('source') != 'PMU_API_PARTICIPANTS' or arrivee.get('date') != jour
                or arrivee.get('course') != code or not stamp or not depart < stamp <= observation
                or not isinstance(podium, list) or len(podium) != 3
                or any(type(n) is not int for n in podium) or len(set(podium)) != 3
                or any(rangs.get(numero) != rang for rang, numero in enumerate(podium, 1))):
            continue
        info = course_info(cache, code, jour)
        categorie = champs_course_pmu(info)['course_categorie_pmu'].upper()
        if (categorie not in {'GROUPE I', 'GROUPE II'} or not info.get('nom') or info.get('discipline') != doc['discipline']
                or instant(info.get('depart')) != depart
                or normaliser_hippodrome(info.get('hippodrome')) != normaliser_hippodrome(doc.get('hippodrome'))):
            continue
        for sortie in candidats:
            verification = instant(sortie.get('verifie_utc'))
            rang = sortie['rang']
            if verification and depart < verification <= observation and sortie.get('numero') == podium[rang - 1]:
                key = (str(sortie['id_geny']), nom_normalise(sortie.get('nom')))
                resultats[key].append((max(stamp, verification), jour, info['nom'], categorie, rang, source))
    return resultats
