"""Sorties officielles ajoutées aux carrières déjà collectées."""
from collections import Counter, defaultdict
from datetime import timezone
import re

from .historiques_incrementaux import ecrire, instant, lire
from .liaison_chevaux_v22 import nom_geny_concordant
from .selection_metier_v20_4 import normaliser_hippodrome
from .structure_geny import FIELDS, structurer

SORTIES = 'sorties_pmu'
PREUVES = 'sorties_pmu_geny'
ATTENTE = 'PMU confirmé · En attente de Geny'
CONFIRME = 'Confirmé par Geny'
ECART = 'PMU confirmé · À vérifier'
COLONNES = ('statut_verification', 'cle_sortie_pmu', 'id_cheval_pmu', 'nombre_partants_effectifs',
            'source_sortie_pmu', 'sortie_pmu_verifiee_utc', 'source_confirmation_geny',
            'sortie_geny_verifiee_utc', 'motif_verification_sortie')
INCIDENTS = {'DISQUALIFIE_POUR_ALLURE_IRREGULIERE': 'Dai',
             'DISQUALIFIE': 'Disq', 'ARRETE': 'Arr', 'TOMBE': 'Tb',
             'DISTANCE': 'Dist', 'NON_CLASSE': 'Nc', 'RETROGRADE': 'R'}


def identifiant_pmu(item):
    ident = item.get('idCheval')
    return str(ident).strip() if type(ident) in (str, int) else ''


def enregistrer(cache, course, raw, rows, statuts, source, observe, *, liste_complete):
    from .auto_v18 import _num
    from .historiques_incrementaux import course_geny_connue
    from .identites_chevaux import IndexGeny

    race = f"{course['date']}_{course['code']}"
    path = cache / SORTIES / f'{race}.json'
    if path.exists():
        return
    if not all(course.get(field) for field in ('hippodrome', 'discipline', 'distance_m')):
        return
    ranks = {row['numero']: row['rang'] for row in rows}
    ids = Counter(identifiant_pmu(item) for item in raw)
    numeros = Counter(_num(item, 'numPmu', 'num', 'numero', 'numeroPmu') for item in raw)
    index = IndexGeny(cache, lire_carrieres=False)
    contexte = course_geny_connue(cache, race, observation=observe)
    sorties = []
    for item in raw:
        numero = _num(item, 'numPmu', 'num', 'numero', 'numeroPmu')
        pmu_id = identifiant_pmu(item)
        if not numero or numeros[numero] != 1 or not pmu_id or ids[pmu_id] != 1:
            continue
        incident = item.get('incident')
        participation = statuts[str(numero)]
        if participation == 'NON_PARTANT' or incident == 'NON_PARTANT':
            continue
        rang = ranks.get(numero)
        statut = INCIDENTS.get(incident) if isinstance(incident, str) else None
        if participation != 'PARTANT' and rang is None and statut is None:
            continue
        nom = item.get('nom') or ''
        geny, methode = index.resoudre(nom, contexte, numero, id_pmu=pmu_id)
        ident = geny.get('id')
        if not ident or not (cache / 'historiques' / ident / 'historique_geny.json').is_file():
            continue
        sorties.append({'cle': f'PMU|{race}|{pmu_id}', 'id_pmu': pmu_id, 'id_geny': ident,
                        'nom': nom, 'methode_identite': methode, 'numero': numero,
                        'rang': rang, 'statut': statut if rang is None else None, 'incident_pmu': incident,
                        'distance_m': _num(item, 'handicapDistance') or course['distance_m']})
    if sorties:
        ecrire(path, {'course': race, 'date': course['date'], 'hippodrome': course['hippodrome'],
                      'discipline': course['discipline'], 'depart': course['depart'],
                      'source': source, 'verifie_utc': observe.astimezone(timezone.utc).isoformat(),
                      'nombre_partants_effectifs': sum(s == 'PARTANT' for s in statuts.values()) if liste_complete else None,
                      'sorties': sorties})


def charger(cache, courses=None):
    paths = (sorted((cache / SORTIES).glob('*.json')) if courses is None
             else (cache / SORTIES / f'{race}.json' for race in sorted(courses)))
    for path in paths:
        doc = lire(path)
        sorties = doc.pop('sorties', [])
        for sortie in sorties:
            yield {**doc, **sortie}


def par_cheval(cache):
    index = defaultdict(list)
    for sortie in charger(cache):
        index[sortie['id_geny']].append(sortie)
    return index


def contexte_sortie(row):
    return (row.get('date_course_historique') or row.get('date'),
            normaliser_hippodrome(row.get('hippodrome') or ''))


def conditions(row):
    discipline = str(row.get('discipline') or '').upper()
    discipline = {'ATTELÉ': 'TROT_ATTELE', 'ATTELE': 'TROT_ATTELE',
                  'MONTÉ': 'TROT_MONTE', 'MONTE': 'TROT_MONTE'}.get(discipline, discipline)
    return discipline, ''.join(str(row.get('distance_m') or '').split())


def resultat(sortie):
    return str(sortie['rang'] or sortie['statut'] or '')


def resultat_geny(row):
    value = str(row.get('classement') or '').strip()
    match = re.fullmatch(r'(\d+)(?:er|e|ème)?', value, re.I)
    return match[1] if match else value.casefold()


def candidats(sortie, rows):
    return [row for row in rows if contexte_sortie(row) == contexte_sortie(sortie)]


def chemin_preuve(cache, sortie):
    return cache / PREUVES / sortie['id_geny'] / f"{sortie['course']}.json"


def rapprocher_geny(cache, sorties, cheval, doc, *, id_pmu=None):
    stamp = instant(doc.get('extrait_utc'))
    contextes = Counter((contexte_sortie(sortie), conditions(sortie)) for sortie in sorties)
    for sortie in sorties:
        depart = instant(sortie['depart'])
        if not stamp or not depart or stamp <= depart or not nom_geny_concordant(sortie['nom'], cheval):
            continue
        matches = candidats(sortie, doc['performances'])
        if not matches:
            continue
        exacts = [row for row in matches if conditions(row) == conditions(sortie)]
        if id_pmu and str(id_pmu) != sortie['id_pmu']:
            motif = 'Identifiant PMU différent pour la fiche Geny'
        elif contextes[contexte_sortie(sortie), conditions(sortie)] > 1:
            motif = 'Plusieurs sorties PMU possibles'
        elif len(exacts) > 1 or (not exacts and len(matches) > 1):
            motif = 'Plusieurs performances Geny possibles'
        elif not exacts:
            motif = 'Discipline ou distance différente'
        elif not resultat(sortie):
            continue
        elif resultat_geny(exacts[0]) != resultat(sortie).casefold():
            motif = 'Rang ou statut différent'
        else:
            motif = ''
        path = chemin_preuve(cache, sortie)
        previous = lire(path).get('observations', [])
        preuve = {'cle_sortie_pmu': sortie['cle'], 'source': doc['source_url'],
                  'verifie_utc': doc['extrait_utc'], 'motif': motif,
                  'performances': exacts or matches}
        if previous and all(previous[-1].get(k) == v for k, v in preuve.items() if k != 'verifie_utc'):
            continue
        ecrire(path, {'observations': sorted([*previous, preuve], key=lambda row: instant(row['verifie_utc']))})
        if motif:
            print(f"::warning::Sortie PMU/Geny à vérifier {sortie['cle']} ({motif})", flush=True)


def projeter(cache, sorties, geny=None):
    """Superposer les nouvelles sorties aux lignes Geny publiables, sans toucher aux captures."""
    sorties = list(sorties)
    if not sorties:
        return {}
    historique = {} if geny is None else geny
    identifiants = {sortie['id_geny'] for sortie in sorties}
    bases = defaultdict(dict)
    for key, row in historique.items():
        ident = str(row['identifiant_cheval'])
        if ident in identifiants:
            bases[(ident, contexte_sortie(row))][key] = row
    deltas = {}
    for sortie in sorties:
        key = sortie['cle']
        ident = sortie['id_geny']
        observations = lire(chemin_preuve(cache, sortie)).get('observations', [])
        preuve = next((p for p in reversed(observations) if p['cle_sortie_pmu'] == key), {})
        motif = preuve.get('motif', '')
        proches = bases[(ident, contexte_sortie(sortie))]
        exacts = [k for k, row in proches.items() if conditions(row) == conditions(sortie)]
        if len(exacts) == 1:
            historique.pop(exacts[0], None)
        elif len(proches) == 1 and motif:
            historique.pop(next(iter(proches)), None)
        confirme = preuve and not motif
        row = {}
        if confirme:
            perf = preuve['performances'][0]
            row = {field: perf[field] for field in
                   ('chrono', 'ferrure', 'texte_source', 'hippodrome', 'discipline', 'distance_m', 'classement', *FIELDS)
                   if field in perf}
            row.update(structurer(row.get('texte_source')))
            if len(exacts) == 1 and resultat_geny(proches[exacts[0]]) == resultat_geny(perf):
                row.update({field: value for field, value in proches[exacts[0]].items()
                            if field in ('chrono', 'ferrure', 'texte_source', *FIELDS) and value not in ('', None)})
        discipline = {'TROT_MONTE': 'Monté', 'TROT_ATTELE': 'Attelé'}.get(sortie['discipline'], sortie['discipline'])
        deltas[key] = {'cle_performance': key, 'cle_sortie_pmu': key, 'id_cheval_pmu': sortie['id_pmu'],
                       'identifiant_cheval': ident, 'cheval': sortie['nom'], 'date_course_historique': sortie['date'],
                       'hippodrome': sortie['hippodrome'], 'discipline': discipline,
                       'distance_m': sortie['distance_m'], 'classement': resultat(sortie),
                       **row,
                       'nombre_partants_effectifs': sortie['nombre_partants_effectifs'],
                       'source_sortie_pmu': sortie['source'], 'sortie_pmu_verifiee_utc': sortie['verifie_utc'],
                       'source_confirmation_geny': preuve.get('source', ''), 'url_source_geny': preuve.get('source', ''),
                       'sortie_geny_verifiee_utc': preuve.get('verifie_utc', ''), 'motif_verification_sortie': motif,
                       'statut_verification': ECART if motif else CONFIRME if confirme else ATTENTE}
    return deltas
