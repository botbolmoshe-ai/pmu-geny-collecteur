"""Sorties officielles ajoutées aux carrières déjà collectées."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from dashboard.trot_analytics.dates import PARIS

from .historiques_incrementaux import ecrire, instant, lire
from .liaison_chevaux_v22 import nom_geny_concordant, nom_normalise
from .selection_metier_v20_4 import normaliser_hippodrome
from .structure_geny import FIELDS, structurer

SORTIES = 'sorties_pmu'
PREUVES = 'sorties_pmu_geny'
REPRISE_ARCHIVES = 'sorties_pmu_archivees_a_publier.json'
ATTENTE = 'PMU confirmé'
ATTENTE_LEGACY = 'PMU confirmé · En attente de Geny'
STATUTS_PMU_CONFIRMES = frozenset({ATTENTE, ATTENTE_LEGACY})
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


def champs_performance_pmu(course, profil, *, participant=None):
    """Champs sportifs explicites du programme et du participant PMU.

    Les noms de colonnes historiques *_geny sont conservés pour compatibilité ;
    source_sortie_pmu reste la provenance lorsque Geny n'a pas confirmé.
    """
    from .departs_trot import mode_pmu
    from .partants_actuels_v21 import ferrure_normalisee, profil_pmu_exclusif
    from .selection_metier_v20_4 import normaliser
    profil = profil_pmu_exclusif(profil)
    params = course.get('parametres_pmu') or {}
    fields = {}
    if profil.get('driver_jockey'):
        fields['driver_geny'] = profil['driver_jockey']
    if ferrure := ferrure_normalisee(profil.get('ferrure')):
        fields['ferrure'] = ferrure
    mode, _ = mode_pmu(course)
    if mode:
        fields['depart_geny'] = 'Auto' if mode == 'Autostart' else 'Volté'
    piste = normaliser(params.get('parcours'))
    if piste in ('grande piste', 'petite piste', 'grande et petite piste'):
        fields['piste_geny'] = {'grande piste': 'GP', 'petite piste': 'PP',
                                'grande et petite piste': 'GPP'}[piste]
    corde = normaliser(params.get('corde'))
    if corde in ('gauche', 'droite', 'corde a gauche', 'corde a droite', 'corde gauche', 'corde droite'):
        fields['corde_geny'] = 'G' if corde.endswith('gauche') else 'D'
    allocation = course.get('allocation_eur')
    if type(allocation) in (int, float) and allocation > 0:
        fields['allocation_geny_eur'] = allocation
    conditions_pmu = params.get('conditions')
    if isinstance(conditions_pmu, str):
        if groupe := re.search(r'\bGroupe (III|II|I)\b', conditions_pmu, re.I):
            fields['groupe_geny'] = groupe.group(1).upper()
        if categorie := re.search(r'\bCourse ([A-HR])\b', conditions_pmu, re.I):
            fields['categorie_geny'] = categorie.group(1).upper()
    # La réduction kilométrique PMU, lorsqu'elle est fournie en ms.
    # Ne jamais confondre temps total de la course, record ou chrono du gagnant.
    participant = participant or {}
    raw = participant.get('reductionKilometrique')
    # Si seule la durée totale est publiée, l'utiliser exclusivement avec la
    # distance individuelle attestée (handicap inclus), jamais distance de base.
    if raw is None:
        temps = participant.get('tempsObtenu')
        metres = participant.get('handicapDistance')
        if type(temps) in (int, float) and type(metres) is int and 1000 <= metres <= 5000:
            raw = temps * 1000 / metres
    if type(raw) in (int, float) and 60000 <= raw <= 110000:
        dixiemes = round(raw / 100)
        fields['chrono_geny_sec_km'] = dixiemes / 10
        fields['chrono'] = f"{dixiemes // 600}'{(dixiemes // 10) % 60:02d}''{dixiemes % 10}"
    return fields


def champs_archives_pmu(document, course, row, profil):
    """Enrichissement sans réseau, strictement lié à la même course et au cheval."""
    stamp = instant(row.get('verifie_utc') or document.get('verifie_utc'))
    capture = instant(profil.get('capture_utc'))
    course_ok = (course.get('date') == document.get('date')
                 and course.get('code') == str(document.get('course', '')).split('_')[-1]
                 and instant(course.get('depart')) == instant(document.get('depart'))
                 and contexte_sortie(course) == contexte_sortie(document)
                 and course.get('discipline') == document.get('discipline'))
    cheval = profil.get('chevaux', {}).get(str(row.get('numero')), {})
    if not (profil.get('course') == (course.get('code') if course_ok else str(document.get('course', '')).split('_')[-1])
            and profil.get('date') == document.get('date')
            and profil.get('source') == 'PMU_API_PARTICIPANTS'
            and capture and stamp and capture <= stamp
            and cheval.get('statut_np') == 'PARTANT'
            and cheval.get('id_pmu') == row.get('id_pmu')
            and nom_normalise(cheval.get('nom')) == nom_normalise(row.get('nom'))):
        cheval = {}
    # Les compléments tiers ne doivent pas être attribués à PMU.
    return champs_performance_pmu(course if course_ok else {}, cheval)



def enregistrer(cache, course, raw, rows, statuts, source, observe, *, liste_complete):
    from .auto_v18 import _num
    from .historiques_incrementaux import course_geny_connue
    from .identites_chevaux import IndexGeny

    race = f"{course['date']}_{course['code']}"
    path = cache / SORTIES / f'{race}.json'
    previous = lire(path)
    if not all(course.get(field) for field in ('hippodrome', 'discipline', 'distance_m')):
        return
    ranks = {row['numero']: row['rang'] for row in rows}
    ids = Counter(identifiant_pmu(item) for item in raw)
    numeros = Counter(_num(item, 'numPmu', 'num', 'numero', 'numeroPmu') for item in raw)
    index = IndexGeny(cache, lire_carrieres=False)
    contexte = course_geny_connue(cache, race, observation=observe)
    sorties = {row['cle']: row for row in previous.get('sorties', [])}
    modifies = 0
    from .partants_actuels_v21 import extraire_partants
    profils = extraire_partants({'participants': raw}, course=course)
    noms = Counter(nom_normalise(item.get('nom')) for item in raw
                   if statuts.get(str(_num(item, 'numPmu', 'num', 'numero', 'numeroPmu'))) != 'NON_PARTANT'
                   and item.get('incident') != 'NON_PARTANT')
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
        cle = f'PMU|{race}|{pmu_id}'
        if not nom_normalise(nom):
            continue
        details = champs_performance_pmu(course, profils.get(numero, {}), participant=item)
        if cle in sorties:
            ancien = sorties[cle]
            if nom_normalise(ancien.get('nom')) == nom_normalise(nom) and ancien.get('rang') == rang and ancien.get('statut') == (statut if rang is None else None):
                avant = ancien.get('details_pmu') or {}
                nouveau = {**details, **avant}
                if nouveau != avant:
                    ancien['details_pmu'] = nouveau
                    # Horodatage séparé : les champs nouveaux n'existaient pas nécessairement à la première lecture.
                    ancien['details_pmu_verifies_utc'] = observe.astimezone(timezone.utc).isoformat()
                    modifies += 1
            continue
        age = _num(item, 'age', 'ageCheval', 'ageParticipant')
        annee = int(course['date'][:4]) - age if age and 2 <= age <= 30 else None
        geny, methode = index.resoudre(nom, contexte, numero, id_pmu=pmu_id,
                                       nom_repris=noms[nom_normalise(nom)] > 1, annee=annee)
        sorties[cle] = {'cle': cle, 'id_pmu': pmu_id, 'id_geny': geny.get('id', ''),
                        'nom': nom, 'methode_identite': methode, 'numero': numero,
                        'rang': rang, 'statut': statut if rang is None else None, 'incident_pmu': incident,
                        'distance_m': _num(item, 'handicapDistance') or course['distance_m'],
                        'verifie_utc': observe.astimezone(timezone.utc).isoformat(),
                        **({'details_pmu': details, 'details_pmu_verifies_utc': observe.astimezone(timezone.utc).isoformat()} if details else {})}
        modifies += 1
    if modifies:
        nombre_partants = (sum(s == 'PARTANT' for s in statuts.values()) if liste_complete
                           else previous.get('nombre_partants_effectifs'))
        # TRACE_DIAGNOSTIC_PMU : distinguer champs absents de la réponse et conversion.
        print(f'SORTIES_PMU_ENRICHIES course={race} lignes={modifies} '
              f'chrono={sum(bool(r.get("details_pmu", {}).get("chrono")) for r in sorties.values())} '
              f'reduction_brute={sum(item.get("reductionKilometrique") is not None for item in raw)} '
              f'temps_brut={sum(item.get("tempsObtenu") is not None for item in raw)}', flush=True)
        ecrire(path, {'course': race, 'date': course['date'], 'hippodrome': course['hippodrome'],
                      'discipline': course['discipline'], 'depart': course['depart'],
                      'source': source, 'verifie_utc': previous.get('verifie_utc') or observe.astimezone(timezone.utc).isoformat(),
                      'nombre_partants_effectifs': nombre_partants,
                      'sorties': sorted(sorties.values(), key=lambda row: row['numero'])})


def reprendre_archives(cache, now, *, jours=45):
    """Compléter les sorties depuis les arrivées et profils PMU déjà vérifiés."""
    from .auto_v18 import BASE
    from .departs_trot import entier, mode_pmu
    from .historiques_incrementaux import course_geny_connue
    from .identites_chevaux import IndexGeny
    from .resultats_v18 import classement_podium
    from .sync_google_sheets import course_info

    cache = Path(cache)
    debut = (now.astimezone(PARIS).date() - timedelta(days=jours)).isoformat()
    chemin_file = cache / REPRISE_ARCHIVES
    restants = lire(chemin_file)
    ajouts = 0
    index = None
    for path in sorted((cache / 'arrivees').glob('????-??-??_R*C*.json'), reverse=True):
        if path.stem[:10] < debut:
            break
        date, code = path.stem.split('_')
        arrivee = lire(path)
        rangs = arrivee.get('arrivee', [])
        podium = classement_podium(rangs)
        if (arrivee.get('source') != 'PMU_API_PARTICIPANTS' or arrivee.get('date') != date
                or arrivee.get('course') != code or not podium or podium != arrivee.get('podium_definitif_pmu')):
            continue
        rangs = {str(row['numero']): row['rang'] for row in rangs if row.get('rang')}
        incidents = {n: statut for n, incident in arrivee.get('incidents_pmu', {}).items()
                     if (statut := INCIDENTS.get(incident))}
        cible = cache / SORTIES / path.name
        precedent = lire(cible)
        sorties = {row['cle']: row for row in precedent.get('sorties', [])}
        numeros_connus = {str(row['numero']) for row in sorties.values()}
        numeros_manquants = (rangs.keys() | incidents.keys()) - numeros_connus
        if not numeros_manquants:
            continue
        course = course_info(cache, code, date)
        depart = instant(course.get('depart'))
        observe = instant(arrivee.get('verifie_utc'))
        profil = lire(cache / 'partants_actuels' / path.name)
        capture = instant(profil.get('capture_utc'))
        if (not depart or not observe or not capture or not depart < observe <= now or capture > now
                or profil.get('source') != 'PMU_API_PARTICIPANTS'
                or profil.get('date') != date or profil.get('course') != code
                or not course.get('hippodrome') or course.get('discipline') not in ('TROT_ATTELE', 'TROT_MONTE')):
            continue
        source = f"{BASE}{datetime.fromisoformat(date):%d%m%Y}/{code.replace('C', '/C', 1)}/participants"
        if precedent and precedent.get('source') != source:
            continue
        partants = profil.get('chevaux', {})
        identifiants = Counter(h.get('id_pmu') for h in partants.values())
        noms_partants = Counter(nom_normalise(h.get('nom')) for h in partants.values())
        contexte = course_geny_connue(cache, path.stem, observation=now)
        statuts = arrivee.get('statuts_participation', {})
        noms = arrivee.get('noms_pmu', {})
        ajoutes = []
        for numero in sorted(numeros_manquants, key=int):
            cheval = partants.get(numero, {})
            ident = cheval.get('id_pmu')
            nom = cheval.get('nom')
            if (not ident or identifiants[ident] != 1 or not nom_normalise(nom)
                    or nom_normalise(nom) != nom_normalise(noms.get(numero))
                    or statuts.get(numero) == 'NON_PARTANT' or cheval.get('statut_np') != 'PARTANT'):
                continue
            cle = f'PMU|{path.stem}|{ident}'
            if cle in sorties:
                continue
            distance = entier(course.get('distance_m'))
            depart_pmu = cheval.get('depart_trot', {})
            recul = entier(depart_pmu.get('recul_m'), minimum=0)
            if distance and recul is not None and depart_pmu.get('champ_recul') == 'handicapDistance' and depart_pmu.get('url') == source:
                distance = entier(distance + recul)
            elif mode_pmu(course)[0] != 'Autostart':
                distance = None
            if index is None:
                index = IndexGeny(cache, lire_carrieres=False)
            geny, methode = index.resoudre(nom, contexte, numero, id_pmu=ident,
                                           nom_repris=noms_partants[nom_normalise(nom)] > 1)
            if methode not in ('ID_PMU_VERIFIE', 'NOM_EXACT_ET_ID_GENY_CONFIRME'):
                geny, methode = {}, 'ARCHIVE_PMU_NOM_ET_NUMERO'
            sorties[cle] = {
                'cle': cle, 'id_pmu': ident, 'id_geny': geny.get('id', ''), 'nom': nom,
                'methode_identite': methode, 'numero': int(numero),
                'rang': rangs.get(numero), 'statut': incidents.get(numero),
                'incident_pmu': arrivee.get('incidents_pmu', {}).get(numero),
                'distance_m': distance, 'verifie_utc': max(observe, capture).isoformat(),
            }
            ajoutes.append(cle)
        if ajoutes:
            # La file est écrite avant les sorties. Un rejeu répare une interruption.
            restants[path.stem] = sorted(set(restants.get(path.stem, ())) | set(ajoutes))
            ecrire(chemin_file, restants)
            ecrire(cible, {**precedent, 'course': path.stem, 'date': date,
                           'hippodrome': course['hippodrome'], 'discipline': course['discipline'],
                           'source': source, 'depart': course['depart'],
                           'verifie_utc': precedent.get('verifie_utc') or observe.isoformat(),
                           'nombre_partants_effectifs': (sum(s == 'PARTANT' for s in statuts.values())
                                                        if statuts else precedent.get('nombre_partants_effectifs')),
                           'sorties': sorted(sorties.values(), key=lambda row: row['numero'])})
            ajouts += len(ajoutes)
    return ajouts


def reprise_archivee_a_publier(cache, *, limite=250):
    en_attente = lire(cache / REPRISE_ARCHIVES)
    cles = [cle for course in sorted(en_attente, reverse=True) for cle in en_attente[course]]
    return set(cles[:limite])


def confirmer_reprise_archivee(cache, cles):
    path = cache / REPRISE_ARCHIVES
    ancien = lire(path)
    restant = {course: sorted(non_publiees) for course, keys in ancien.items()
               if (non_publiees := set(keys) - cles)}
    if restant != ancien:
        ecrire(path, restant)


def charger(cache, courses=None):
    paths = (sorted((cache / SORTIES).glob('*.json')) if courses is None
             else (cache / SORTIES / f'{race}.json' for race in sorted(courses)))
    from .echeances_production import inventaire_pmu
    index = None
    programmes = {}
    for path in paths:
        doc = lire(path)
        sorties = doc.pop('sorties', [])
        if not sorties:
            continue
        date, code = path.stem.split('_')
        if date not in programmes:
            programme = lire(cache / 'sources_pmu' / f'programme_{date}.json')
            programmes[date] = {c['code']: c for c in
                                [*programme.get('programme', []), *inventaire_pmu(programme)]
                                if c.get('code')}
        course = programmes[date].get(code, {})
        profil = lire(cache / 'partants_actuels' / path.name)
        for sortie in sorties:
            if not sortie['id_geny']:
                if index is None:
                    from .identites_chevaux import IndexGeny

                    index = IndexGeny(cache, lire_carrieres=False)
                # Seule une correspondance ajoutée avec l'identifiant PMU
                # autorise la promotion d'une sortie auparavant non liée.
                geny, methode = index.resoudre(sortie['nom'], id_pmu=sortie['id_pmu'], nom_repris=True)
                if methode == 'ID_PMU_VERIFIE':
                    sortie = {**sortie, 'id_geny': geny['id'], 'methode_identite': methode}
            details = champs_archives_pmu(doc, course, sortie, profil)
            details.update(sortie.get('details_pmu') or {})
            yield {**doc, **sortie, 'details_pmu': details}


# Certificat produit uniquement après relecture de l'onglet Historique chevaux.
LECTURES_SHEETS = 'sorties_pmu_sheets'


def confirmer_lectures_sheets(cache, attendues, observees):
    cibles = {r['cle_sortie_pmu']: r for r in attendues
              if re.fullmatch(r'PMU\|\d{4}-\d{2}-\d{2}_R\d+C\d+\|[^|]+',
                              r.get('cle_sortie_pmu') or '')}
    if not cibles:
        return
    lectures = defaultdict(dict)
    multiplicites = Counter(r.get('cle_sortie_pmu') for r in observees if r.get('cle_sortie_pmu') in cibles)
    for row in observees:
        cle = row.get('cle_sortie_pmu')
        attendu = cibles.get(cle)
        if not attendu or not resultat_geny(attendu):
            continue
        champs = ('id_cheval_pmu', 'source_sortie_pmu', 'motif_verification_sortie')
        statut, attendu_statut = row.get('statut_verification'), attendu.get('statut_verification')
        statut_ok = (statut == attendu_statut or
                     (statut in STATUTS_PMU_CONFIRMES and attendu_statut in STATUTS_PMU_CONFIRMES))
        if (multiplicites[cle] != 1 or not row.get('cle_performance')
                or str(row.get('id_cheval_pmu')) != cle.rsplit('|', 1)[-1]
                or not statut_ok
                or any(str(row.get(k) or '') != str(attendu.get(k) or '') for k in champs)
                or resultat_geny(row) != resultat_geny(attendu)
                or nom_normalise(row.get('cheval')) != nom_normalise(attendu.get('cheval'))):
            continue
        lectures[cle.split('|')[1]][cle] = {
            'id_pmu': str(row['id_cheval_pmu']), 'nom': nom_normalise(row.get('cheval')),
            'classement': resultat_geny(row), 'source': row.get('source_sortie_pmu') or '',
            'ecart': bool(row.get('motif_verification_sortie') or row.get('statut_verification') == ECART),
        }
    for course, preuves in lectures.items():
        path = Path(cache) / LECTURES_SHEETS / f'{course}.json'
        anciennes = lire(path)
        courant = {**anciennes, **preuves}
        if courant != anciennes:
            ecrire(path, courant)


def lire_sorties_pour_collecte(cache, course, now, depart, *, document=None):
    doc = document if document is not None else lire(Path(cache) / SORTIES / f'{course}.json')
    if (doc.get('course') != course or doc.get('date') != course[:10]
            or instant(doc.get('depart')) != depart
            or not str(doc.get('source') or '').startswith('https://online.turfinfo.api.pmu.fr/')):
        return {}
    comptes = Counter(str(r.get('numero')) for r in doc.get('sorties', ()))
    preuves = lire(Path(cache) / LECTURES_SHEETS / f'{course}.json')
    resultats = {}
    for row in doc.get('sorties', ()):
        numero = str(row.get('numero'))
        ident = str(row.get('id_pmu') or '')
        cle = f'PMU|{course}|{ident}'
        stamp = instant(row.get('verifie_utc') or doc.get('verifie_utc'))
        classement = str(row.get('rang') or row.get('statut') or '').strip().casefold()
        if (comptes[numero] != 1 or not ident or row.get('cle') != cle or not classement
                or not stamp or not depart < stamp <= now):
            continue
        resultats[numero] = {**row, 'id_pmu': ident, 'source': doc['source'],
                            'classement': classement, 'preuve_sheets': preuves.get(cle) or {}}
    return resultats


def couverture_collecte(cache, course, sortie, participant, ident_geny, now):
    if (not sortie or not ident_geny or str(participant.get('id_pmu') or '') != sortie['id_pmu']
            or nom_normalise(sortie['nom']) != nom_normalise(participant.get('nom'))
            or (sortie.get('id_geny') and str(sortie['id_geny']) != str(ident_geny))):
        return ''
    observations = lire(Path(cache) / PREUVES / str(ident_geny) / f'{course}.json').get('observations', ())
    recente = next((p for p in reversed(observations)
                    if p.get('cle_sortie_pmu') == sortie['cle']
                    and (stamp := instant(p.get('verifie_utc'))) and stamp <= now), {})
    if recente.get('motif'):
        return 'ECART'
    preuve = sortie['preuve_sheets']
    if (preuve.get('id_pmu') == sortie['id_pmu'] and preuve.get('source') == sortie['source']
            and preuve.get('nom') == nom_normalise(sortie['nom'])
            and preuve.get('classement') == sortie['classement']):
        if preuve.get('ecart'):
            return 'ECART'
        return 'RELUE_SHEETS'
    # W01 publie l'archive officielle : une écriture en attente n'appelle pas Geny.
    return 'A_PUBLIER_PMU'


def preuve_archive_pour_partant(cache, horse, now, index_dates):
    """Résoudre une dernière sortie PMU ancienne par heure et identités exactes."""
    if (not horse.get('id') or not horse.get('id_pmu') or not horse.get('nom')
            or horse.get('motif_actualisation') != 'PUBLICATION_GENY_EN_ATTENTE'):
        return None
    historique = instant(horse.get('historique_complet_au_utc'))
    depart = instant(horse.get('derniere_course_officielle_utc'))
    a_venir = instant(horse.get('depart_a_venir_utc'))
    if (not historique or historique > now or not depart or not a_venir
            or not now - timedelta(days=45) <= depart < now < a_venir):
        return None
    date = depart.astimezone(PARIS).date().isoformat()
    if date not in index_dates:
        index = index_dates[date] = defaultdict(list)
        for path in sorted((Path(cache) / SORTIES).glob(f'{date}_R*C*.json')):
            doc = lire(path)
            stamp = instant(doc.get('depart'))
            if not stamp or stamp >= now:
                continue
            if doc.get('discipline') not in {'TROT_ATTELE', 'TROT_MONTE'} or not doc.get('hippodrome'):
                continue
            for row in lire_sorties_pour_collecte(cache, path.stem, now, stamp, document=doc).values():
                if str(row.get('distance_m') or '').isdigit() and int(row['distance_m']) > 0:
                    index[(stamp, row['id_pmu'])].append((path.stem, row))
    matches = index_dates[date].get((depart, str(horse['id_pmu'])), ())
    if len(matches) != 1:
        return None
    course, row = matches[0]
    if (not row.get('id_geny') or str(row['id_geny']) != str(horse['id'])
            or nom_normalise(row['nom']) != nom_normalise(horse['nom'])
            or horse.get('derniere_course_officielle') not in (None, '', course)):
        return None
    participant = {'nom': horse['nom'], 'id_pmu': str(horse['id_pmu'])}
    statut = couverture_collecte(cache, course, row, participant, horse['id'], now)
    return course, row['cle'], statut


def proposer_reprise_partants(cache, now, *, limite=100):
    """Remettre seulement les sorties PMU attestées des prochains partants en publication."""
    from .historiques_incrementaux import QUEUE

    path = Path(cache) / REPRISE_ARCHIVES
    restants = lire(path)
    ajouts = 0
    index_dates = {}
    candidats = sorted(
        ((depart, str(cle), row) for cle, row in lire(Path(cache) / QUEUE).get('chevaux', {}).items()
         if (depart := instant(row.get('depart_a_venir_utc'))) and now < depart
         and (depart.astimezone(PARIS).date() - now.astimezone(PARIS).date()).days <= 1),
        key=lambda x: (x[0], x[1]),
    )
    for _, _, horse in candidats:
        preuve = preuve_archive_pour_partant(cache, horse, now, index_dates)
        if not preuve or preuve[2] != 'A_PUBLIER_PMU':
            continue
        course, cle, _ = preuve
        files = restants.setdefault(course, [])
        if cle in files:
            continue
        files.append(cle)
        ajouts += 1
        if ajouts >= limite:
            break
    if ajouts:
        ecrire(path, restants)
    return ajouts


def performances_officielles(cache, identites, observation):
    """Index PMU pour la forme sportive, en se limitant aux preuves disponibles à l'instant demandé."""
    performances = defaultdict(list)
    debut = (observation.astimezone(PARIS).date() - timedelta(days=365)).isoformat()
    for path in sorted((cache / SORTIES).glob('????-??-??_R*C*.json'), reverse=True):
        if path.stem[:10] < debut:
            break
        doc = lire(path)
        depart = instant(doc.get('depart'))
        if (not depart or depart >= observation or doc.get('date') != path.stem[:10]
                or not doc.get('source', '').startswith('https://online.turfinfo.api.pmu.fr/')):
            continue
        for row in doc.get('sorties', []):
            cle = (row.get('id_pmu'), nom_normalise(row.get('nom')))
            stamp = instant(row.get('verifie_utc') or doc.get('verifie_utc'))
            classement = resultat(row)
            if cle in identites and classement and stamp and depart < stamp <= observation:
                performances[cle].append({
                    'date': doc['date'], 'hippodrome': doc['hippodrome'],
                    'discipline': doc['discipline'], 'distance_m': row.get('distance_m'),
                    'classement': classement, 'source_url': doc['source'],
                    'course_pmu': path.stem, 'verifie_utc': stamp.isoformat(),
                })
    return performances


def par_cheval(cache):
    index = defaultdict(list)
    for sortie in charger(cache):
        if sortie['id_geny']:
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


def distance_base_attestee(cache, sortie):
    from .departs_trot import entier
    from .sync_google_sheets import course_info

    race = sortie['course']
    date, code = race.split('_')
    source = sortie.get('source', '')
    profil = lire(cache / 'partants_actuels' / f'{race}.json')
    cheval = profil.get('chevaux', {}).get(str(sortie.get('numero')), {})
    preuve = cheval.get('depart_trot', {})
    capture = instant(preuve.get('capture_utc'))
    observe = instant(sortie.get('verifie_utc'))
    if (profil.get('date') != date or profil.get('course') != code
            or profil.get('source') != 'PMU_API_PARTICIPANTS'
            or preuve.get('source') != 'PMU_API_PARTICIPANTS'
            or preuve.get('champ_recul') != 'handicapDistance'
            or not source.startswith('https://online.turfinfo.api.pmu.fr/')
            or preuve.get('url') != source
            or cheval.get('id_pmu') != sortie.get('id_pmu')
            or nom_normalise(sortie['nom']) != nom_normalise(cheval.get('nom'))
            or not capture or not observe or capture > observe):
        return None
    recul = entier(preuve.get('recul_m'))
    course = course_info(cache, code, date)
    base = entier(course.get('distance_m'))
    if (base and recul and base + recul == entier(sortie.get('distance_m'))
            and course.get('discipline') == sortie['discipline']
            and contexte_sortie(course) == contexte_sortie(sortie)):
        return str(base)
    return None


def candidats(sortie, rows):
    return [row for row in rows if contexte_sortie(row) == contexte_sortie(sortie)]


def chemin_preuve(cache, sortie):
    return cache / PREUVES / sortie['id_geny'] / f"{sortie['course']}.json"


def rapprocher_geny(cache, sorties, cheval, doc, *, id_pmu=None, confirmations_seules=False, ecriture=True):
    confirmations = []
    stamp = instant(doc.get('extrait_utc'))
    sorties = list(sorties)
    jours_lieux = Counter(contexte_sortie(sortie) for sortie in sorties)
    contextes = Counter((contexte_sortie(sortie), conditions(sortie)) for sortie in sorties)
    for sortie in sorties:
        depart = instant(sortie['depart'])
        if not stamp or not depart or stamp <= depart or not nom_geny_concordant(sortie['nom'], cheval):
            continue
        matches = candidats(sortie, doc['performances'])
        if not matches:
            continue
        exacts = [row for row in matches if conditions(row) == conditions(sortie)]
        distance_base = None
        if not exacts and len(matches) == 1 and jours_lieux[contexte_sortie(sortie)] == 1:
            discipline, distance = conditions(matches[0])
            if discipline == conditions(sortie)[0] and distance:
                base = distance_base_attestee(cache, sortie)
                if base == distance:
                    exacts, distance_base = matches, base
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
        if distance_base and not motif:
            preuve['distance_base_pmu'] = distance_base
        if confirmations_seules and (motif or any(
                not p.get('motif') and p.get('cle_sortie_pmu') == sortie['cle'] for p in previous)
                or (previous and stamp < instant(previous[-1]['verifie_utc']))):
            continue
        if previous and all(previous[-1].get(k) == v for k, v in preuve.items() if k != 'verifie_utc'):
            continue
        if not motif:
            confirmations.append(sortie['cle'])
        if ecriture:
            ecrire(path, {'observations': sorted([*previous, preuve], key=lambda row: instant(row['verifie_utc']))})
        if motif and ecriture:
            print(f"::warning::Sortie PMU/Geny à vérifier {sortie['cle']} ({motif})", flush=True)

    return confirmations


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
        observations = lire(chemin_preuve(cache, sortie)).get('observations', []) if ident else []
        preuve = next((p for p in reversed(observations) if p['cle_sortie_pmu'] == key), {})
        motif = preuve.get('motif', '')
        proches = bases[(ident, contexte_sortie(sortie))]
        exacts = [k for k, row in proches.items() if conditions(row) == conditions(sortie)]
        if not exacts and not motif and preuve.get('distance_base_pmu') and len(proches) == 1:
            discipline, _ = conditions(sortie)
            exacts = [k for k, row in proches.items()
                      if conditions(row) == (discipline, preuve['distance_base_pmu'])
                      and resultat_geny(row) == resultat(sortie).casefold()]
        if len(exacts) == 1:
            historique.pop(exacts[0], None)
        elif len(proches) == 1 and motif:
            historique.pop(next(iter(proches)), None)
        confirme = preuve and not motif
        row = dict(sortie.get('details_pmu') or {})
        if confirme:
            perf = preuve['performances'][0]
            row.update({field: perf[field] for field in
                   ('chrono', 'ferrure', 'texte_source', 'hippodrome', 'discipline', 'distance_m', 'classement', *FIELDS)
                   if perf.get(field) not in ('', None)})
            if preuve.get('distance_base_pmu'):
                row.pop('distance_m', None)
            row.update(structurer(row.get('texte_source')))
            if len(exacts) == 1 and resultat_geny(proches[exacts[0]]) == resultat_geny(perf):
                row.update({field: value for field, value in proches[exacts[0]].items()
                            if field in ('chrono', 'ferrure', 'texte_source', *FIELDS) and value not in ('', None)})
        discipline = {'TROT_MONTE': 'Monté', 'TROT_ATTELE': 'Attelé'}.get(sortie['discipline'], sortie['discipline'])
        deltas[key] = {'cle_performance': key, 'cle_sortie_pmu': key, 'id_cheval_pmu': sortie['id_pmu'],
                       'identifiant_cheval': ident or f"PMU:{sortie['id_pmu']}",
                       'cheval': sortie['nom'], 'date_course_historique': sortie['date'],
                       'hippodrome': sortie['hippodrome'], 'discipline': discipline,
                       'distance_m': sortie['distance_m'], 'classement': resultat(sortie),
                       **row,
                       'nombre_partants_effectifs': sortie['nombre_partants_effectifs'],
                       'source_sortie_pmu': sortie['source'], 'sortie_pmu_verifiee_utc': sortie['verifie_utc'],
                       'source_confirmation_geny': preuve.get('source', ''), 'url_source_geny': preuve.get('source', ''),
                       'sortie_geny_verifiee_utc': preuve.get('verifie_utc', ''), 'motif_verification_sortie': motif,
                       'statut_verification': ECART if motif else CONFIRME if confirme else ATTENTE}
    return deltas
