"""Avis de l’engagement affiché sur une fiche de carrière Geny déjà chargée."""
from datetime import date, datetime, timezone
from pathlib import Path
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .echeances_production import instant, lire, sauver
from .ferrures_geny import documents
from .liaison_chevaux_v22 import nom_normalise
from .liens_geny_course import lien_valide
from .repertoires_geny import hippodrome_geny

COLONNES = ('statut_geny_avis', 'avis_geny_synthetise')
STATUTS = frozenset({'Favori', 'Opposant', 'Outsider', 'Délaissé'})
GROUPES = dict(zip(
    ('SEL_GROUPE_1', 'SEL_GROUPE_2', 'SEL_GROUPE_3', 'SEL_GROUPE_4'),
    ('Favori', 'Opposant', 'Outsider', 'Délaissé'),
))
DOSSIER = 'avis_geny'
DOSSIER_RETROSPECTIF = 'rattrapage_avis_geny/observations'


def extraire(html, *, jour, code, hippodrome, numero, nom, diagnostic=None):
    """Lire le cartouche de course et ignorer les avis hors contexte."""
    page = BeautifulSoup(html, 'html.parser')
    for titre in page.select('h1'):
        entete = re.fullmatch(r'(\d+)\.\s*(.+)', titre.get_text(' ', strip=True))
        if (entete and entete[1] == numero and nom_normalise(entete[2]) == nom_normalise(nom)):
            break
    else:
        if diagnostic is not None:
            diagnostic["entete_concordante"] = False
        return {}

    if diagnostic is not None:
        diagnostic["entete_concordante"] = True
    dates = {date.fromisoformat(jour).strftime(format_date) for format_date in ('%d/%m/%y', '%d/%m/%Y')}
    hip = hippodrome_geny(hippodrome)
    if not hip:
        return {}
    avis = set()
    blocs = page.select('div[style*="-webkit-line-clamp"]')
    if diagnostic is not None:
        diagnostic.update(blocs_visibles=len(blocs), longueurs_concordantes=[])
    for texte in blocs:
        texte_avis = texte.get_text(' ', strip=True)
        trop_long = len(texte_avis) > 400
        if trop_long and diagnostic is None:
            continue
        parents = texte.find_parents('div', limit=3)
        if len(parents) != 3:
            continue
        _, bloc, cartouche = parents
        etiquette = {element.get_text(' ', strip=True) for element in bloc.select('div[dir="auto"]')} & STATUTS
        if len(etiquette) != 1:
            continue
        for element in cartouche.select('div[dir="auto"]'):
            if element.get_text(' ', strip=True) not in dates:
                continue
            parties = [enfant.get_text(' ', strip=True)
                       for enfant in element.parent.find_all('div', recursive=False)]
            if (any(re.sub(r'\s+', '', partie).upper() == code for partie in parties)
                    and any(hip == hippodrome_geny(partie) for partie in parties)):
                if diagnostic is not None:
                    diagnostic['longueurs_concordantes'].append(len(texte_avis))
                if not trop_long:
                    avis.add((next(iter(etiquette)), texte_avis))
                break
    statuts = {statut for statut, _ in avis}
    textes = {texte for _, texte in avis if texte}
    if len(statuts) != 1 or len(textes) > 1:
        return {}
    resultat = {COLONNES[0]: statuts.pop()}
    if textes:
        resultat[COLONNES[1]] = textes.pop()
    return resultat


def completer_cartouche(html, avis, **contexte):
    """Compléter un avis reconnu depuis le même document, sans autre appel."""
    if len(avis) >= len(COLONNES):
        return avis
    # Trace temporaire AVIS_GENY_DIAGNOSTIC : uniquement les lectures partielles,
    # sur le DOM déjà chargé. Aucun texte, archive ou appel réseau supplémentaire.
    diagnostic = {} if COLONNES[1] not in avis else None
    cartouche = extraire(html, diagnostic=diagnostic, **contexte)
    conflit = any(champ in avis and avis[champ] != texte for champ, texte in cartouche.items())
    resultat = avis if conflit else {**cartouche, **avis}
    if diagnostic is not None and COLONNES[1] not in resultat:
        print('AVIS_GENY_DIAGNOSTIC', contexte['jour'], contexte['code'], contexte['numero'],
              'structure_sans_texte', diagnostic, 'conflit_cartouche', conflit, flush=True)
    return resultat


def requetes(html, type_requete, identifiant, *, type_donnees=dict):
    """Lire les réponses Hydration de Geny déjà présentes dans le document."""
    pile = list(documents(html))
    while pile:
        valeur = pile.pop()
        if isinstance(valeur, dict):
            cle = valeur.get('queryKey')
            etat = valeur.get('state')
            if (isinstance(cle, list) and len(cle) >= 2 and cle[0] == type_requete
                    and str(cle[1]) == identifiant and isinstance(etat, dict)
                    and etat.get('status') == 'success' and isinstance(etat.get('data'), type_donnees)):
                yield cle, etat['data']
            pile.extend(valeur.values())
        elif isinstance(valeur, list):
            pile.extend(valeur)


def decoder_pronostic(pronostic, participation_id):
    if not isinstance(pronostic, dict) or not {'typeSelection', 'texte'} <= pronostic.keys():
        return None
    cible = pronostic.get('idParticipationCourse')
    if cible is not None and str(cible) != str(participation_id):
        return None
    groupe = pronostic['typeSelection']
    if groupe is not None and (not isinstance(groupe, str) or groupe not in GROUPES):
        return None
    texte = pronostic['texte']
    commentaires = set()
    if texte is not None:
        if not isinstance(texte, dict) or not isinstance(texte.get('bloc'), list):
            return None
        cible = texte.get('idParticipation')
        if cible is not None and str(cible) != str(participation_id):
            return None
        # Geny publie les Quintés sous crible_long, avec un crible_court
        # parfois présent mais vide. Préférer le commentaire complet, sans
        # mélanger des blocs de même type contradictoires.
        for type_bloc in ('crible_long', 'crible_court'):
            commentaires = {
                bloc['commentaire'].strip() for bloc in texte['bloc']
                if isinstance(bloc, dict) and bloc.get('id') == type_bloc
                and isinstance(bloc.get('commentaire'), str) and bloc['commentaire'].strip()
            }
            if commentaires:
                break
        if len(commentaires) != 1:
            return None
    avis = {COLONNES[0]: GROUPES[groupe]} if groupe else {}
    if commentaires:
        avis[COLONNES[1]] = commentaires.pop()
    return avis


def extraire_fiche_structuree(html, *, identifiant, course_id, jour, hippodrome, numero, nom, pays_attendu=None):
    if not course_id:
        return None
    candidats = []
    for _, donnees in requetes(html, 'ficheCheval', str(identifiant)):
        part = donnees.get('participation') or {}
        course = part.get('course') or {}
        reunion = part.get('reunion') or {}
        cheval = part.get('cheval') or {}
        if (str(course.get('id')) != course_id or reunion.get('dateReunion') != jour
                or hippodrome_geny((reunion.get('hippodrome') or {}).get('nom')) != hippodrome_geny(hippodrome)
                or str(part.get('numero')) != numero or str(cheval.get('id')) != str(identifiant)
                or nom_normalise(cheval.get('nom')) != nom_normalise(nom)
                or (pays_attendu and cheval.get('nationaliteIso')
                    and cheval['nationaliteIso'] != pays_attendu)
                or part.get('etatParticipation') != 'PARTANT' or not part.get('id')):
            continue
        candidats.append(decoder_pronostic(donnees.get('pronostic'), part['id']))
    if candidats and all(avis == candidats[0] for avis in candidats):
        return candidats[0]
    return None


def extraire_engagement(html, *, identifiant, course_id, jour, code, hippodrome, numero, nom):
    """Même lecture pour les fiches d'avis et les carrières déjà ouvertes.

    L'appelant a préalablement attesté le lien cheval-course. Le cartouche
    doit toujours confirmer le nom, le numéro, la date, la course et la piste.
    None signifie non interprétable, {} signifie absence structurée d'avis.
    """
    contexte = dict(jour=jour, code=code, hippodrome=hippodrome, numero=numero, nom=nom)
    avis = extraire_fiche_structuree(html, identifiant=identifiant, course_id=course_id,
                                     jour=jour, hippodrome=hippodrome, numero=numero, nom=nom)
    if avis is not None:
        return completer_cartouche(html, avis, **contexte), True
    return extraire(html, **contexte) or None, False


def extraire_course_structuree(html, *, course_id, jour, hippodrome):
    """N'exploiter que les avis explicitement rattachés aux partants de la course."""
    candidats = []
    for cle, reunion in requetes(html, 'course', course_id):
        course = reunion.get('course') or {}
        hip = reunion.get('hippodrome') or {}
        if ('withPartants' not in cle or reunion.get('dateReunion') != jour
                or str(course.get('id')) != course_id
                or (hip.get('nom') and hippodrome_geny(hip['nom']) != hippodrome_geny(hippodrome))):
            continue
        candidats.append(course.get('participants') or [])
    if not candidats or any(partants != candidats[0] for partants in candidats):
        return None
    resultat, vus = {}, set()
    for part in candidats[0]:
        numero = str(part.get('numero'))
        if numero in vus:
            resultat.pop(numero, None)
            continue
        vus.add(numero)
        cheval = part.get('cheval') or {}
        if part.get('etatParticipation') != 'PARTANT' or not part.get('id'):
            continue
        avis = decoder_pronostic(part.get('pronostic'), part['id'])
        if avis is not None:
            resultat[numero] = (cheval, avis)
    return resultat


def partants_engagement(cache, engagement):
    fichier = f'{engagement}.json'
    actifs = lire(cache / 'partants_actuels' / fichier).get('chevaux')
    if actifs:
        return actifs
    archive = lire(cache / 'rattrapage_historiques' / 'partants_retrouves' / fichier)
    return archive.get('chevaux', {}) if archive.get('source') == 'PMU_API_PARTICIPANTS' else {}


def capturer_course(cache, travail, rapport, *, retrospectif=False):
    engagement = travail['engagement']
    source = travail['course_url']
    capture = instant(rapport.get('fin_utc'))
    depart = instant(travail.get('depart_a_venir_utc'))
    id_course = re.fullmatch(r'https://www\.geny\.com/course/(\d+)/partants-pronostics', source)
    if not (id_course and rapport.get('course_verifiee') and capture and depart
            and (capture < depart or retrospectif) and capture <= datetime.now(timezone.utc)):
        return 0
    from .liaison_chevaux_v22 import nom_geny_concordant

    html = (Path(rapport['dossier']) / 'diagnostic_course_avis.html').read_text(encoding='utf-8')
    partants = (partants_engagement(cache, engagement) if retrospectif else
                lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {}))
    if not retrospectif:
        from .liens_geny_course import extraire, memoriser_preuve

        preuve = extraire([], html, engagement, source, capture.isoformat())
        preuves_partants = {
            numero: {**lien, 'nom_pmu': partants[numero]['nom']}
            for numero, lien in preuve.get('chevaux', {}).items()
            if partants.get(numero, {}).get('statut_np') == 'PARTANT'
            and nom_geny_concordant(partants[numero].get('nom'), lien)
        }
        if preuves_partants:
            numero = next(iter(preuves_partants))
            memoriser_preuve(cache, {**partants[numero], 'engagement': engagement,
                                     'numero': numero, 'course_url': source},
                             {**preuve, 'chevaux': preuves_partants})
    avis = extraire_course_structuree(html, course_id=id_course[1], jour=engagement[:10],
                                     hippodrome=travail['hippodrome_avis'])
    if avis is None:
        rapport['avis_geny_lu'] = 'COURSE_NON_INTERPRETABLE'
        return 0
    enregistres = lus = 0
    numeros = travail.get("numeros_eligibles")
    for numero, (cheval, champs) in avis.items():
        if numeros is not None and numero not in numeros:
            continue
        attendu = partants.get(numero, {})
        if attendu.get('statut_np') != 'PARTANT' or not nom_geny_concordant(attendu.get('nom'), cheval):
            continue
        lus += 1
        # L'absence sur la page collective seule reste à confirmer sur une fiche.
        if champs:
            enregistres += enregistrer(cache, engagement, numero, attendu, champs, source, capture,
                                     dossier=DOSSIER_RETROSPECTIF if capture >= depart else DOSSIER)
    if lus and numeros is not None:
        from .liens_geny_course import extraire as extraire_liens

        liens = extraire_liens([], html, engagement, source, capture.isoformat())['chevaux']
        rapport['liens_avis'] = {num: lien for num, lien in liens.items()
                                 if num in numeros and nom_geny_concordant(
                                     partants.get(num, {}).get('nom'), lien)}
    rapport['avis_geny_lu'] = 'SOURCE_COLLECTIVE' if lus else 'COURSE_SANS_AVIS_INTERPRETABLE'
    rapport['avis_geny_partants_lus'] = lus
    return enregistres


def enregistrer(cache, engagement, numero, horse, avis, source, capture, *, structure=False, dossier=DOSSIER):
    path = cache / dossier / f'{engagement}_{numero}.json'
    precedent = lire(path)
    if (nom_normalise(precedent.get('cheval')) != nom_normalise(horse.get('nom'))
            or (precedent.get('id_pmu') and horse.get('id_pmu')
                and precedent['id_pmu'] != horse['id_pmu'])):
        precedent = {}
    controle = precedent.get('controle') or {}
    dernier = instant(controle.get('capture_utc'))
    if structure and (not dernier or capture > dernier):
        controle = {'capture_utc': capture.isoformat(), 'source_url': source,
                    'statut': 'PRESENT' if COLONNES[0] in avis else 'ABSENT_SOURCE',
                    'commentaire': 'PRESENT' if COLONNES[1] in avis else 'ABSENT_SOURCE'}
    document = {**precedent, 'cheval': horse['nom'],
                'id_pmu': horse.get('id_pmu') or precedent.get('id_pmu')}
    if controle:
        document['controle'] = controle
    precedent_date = instant(precedent.get('capture_utc'))
    ajout = False
    if not precedent_date or capture >= precedent_date:
        preuves = dict(precedent.get('preuves') or {})
        for colonne in COLONNES:
            if precedent.get(colonne) and colonne not in preuves:
                preuves[colonne] = {champ: precedent[champ] for champ in ('source_url', 'capture_utc')}
        for colonne, valeur in avis.items():
            if document.get(colonne) != valeur:
                document[colonne] = valeur
                preuves[colonne] = {'source_url': source, 'capture_utc': capture.isoformat()}
                ajout = True
        if ajout:
            document.update(source_url=source, capture_utc=capture.isoformat(), preuves=preuves)
    elif avis:
        for colonne, valeur in avis.items():
            if not document.get(colonne):
                document[colonne] = valeur
                document.setdefault('preuves', {})[colonne] = {
                    'source_url': source, 'capture_utc': capture.isoformat()}
                ajout = True
    if (ajout or controle) and document != precedent:
        sauver(path, document)
    return ajout


def capturer(cache, horse, rapport, *, html=None, retrospectif=False):
    """Vérifier l’engagement et isoler toute observation postérieure au départ."""
    engagement = str(horse.get('engagement', ''))
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(R\d+C\d+)', engagement)
    numero = str(horse.get('numero') or '')
    source = rapport.get('url_fiche') or ''
    geny = rapport.get('geny') or {}
    capture = instant(rapport.get('fin_utc'))
    if not (match and re.fullmatch(r'[1-9]\d?', numero) and horse.get('nom') and geny.get('nom')
            and rapport.get('identite_verifiee') and capture and rapport.get('dossier')
            and geny.get('id') and lien_valide(source, geny['id'])):
        return False

    from .sync_google_sheets import course_info

    jour, code = match.groups()
    course = course_info(cache, code, jour)
    depart = instant(course.get('depart'))
    if not depart or (capture >= depart and not retrospectif) or capture > datetime.now(timezone.utc):
        return False

    dossier = DOSSIER_RETROSPECTIF if capture >= depart else DOSSIER
    if html is None:
        diagnostic = Path(rapport['dossier']) / 'diagnostic_geny.html'
        html = diagnostic.read_text(encoding='utf-8')
    from .historiques_incrementaux import course_geny_connue

    identifiant_course = course_geny_connue(cache, engagement).removeprefix('GENY-')
    chemin = urlparse(source).path
    fiche = r'/cheval/\d+(?:-[^/]+)?'
    lien_engagement = bool(identifiant_course and
                           re.fullmatch(fiche + f'/course/{identifiant_course}/?', chemin))
    if not (lien_engagement or re.fullmatch(fiche + '/?', chemin)):
        return False
    avis = extraire_fiche_structuree(html, identifiant=geny['id'], course_id=identifiant_course, jour=jour,
                                     hippodrome=course.get('hippodrome'), numero=numero, nom=geny['nom'])
    structure = avis is not None
    contexte = dict(jour=jour, code=code, hippodrome=course.get('hippodrome'),
                    numero=numero, nom=geny['nom'])
    if structure:
        enrichi = completer_cartouche(html, avis, **contexte)
        if enrichi != avis:
            rapport['avis_geny_lu'] = 'SOURCE_STRUCTUREE_ET_CARTOUCHE'
        avis = enrichi
    else:
        avis = extraire(html, **contexte)
        if avis:
            rapport['avis_geny_lu'] = 'SOURCE_CARTOUCHE'
    if structure:
        rapport.setdefault('avis_geny_lu', 'SOURCE_STRUCTUREE')
    if avis or structure:
        rapport['avis_geny_champs'] = list(avis)
    return enregistrer(cache, engagement, numero, horse, avis, source, capture,
                       structure=structure, dossier=dossier)


def champs_sheet(cache, engagement, numero, partant, depart, maintenant):
    # Réemploi : conserver strictement l'ancien chemin s'il n'existe aucun réemploi.
    from .avis_reemploi import DOSSIER_REEMPLOI, champs_combines
    if (cache / DOSSIER_REEMPLOI / f'{engagement}_{numero}.json').is_file():
        return champs_combines(cache, engagement, numero, partant, depart, maintenant)
    doc = lire(cache / DOSSIER / f'{engagement}_{numero}.json')
    capture = instant(doc.get('capture_utc'))
    nom = nom_normalise(partant.get('nom'))
    if not (capture and depart and capture < depart and capture <= maintenant
            and nom and nom == nom_normalise(doc.get('cheval'))):
        return {}
    if doc.get('id_pmu') and partant.get('id_pmu') and doc['id_pmu'] != partant['id_pmu']:
        return {}
    statut, avis = (doc.get(colonne) for colonne in COLONNES)
    resultat = {COLONNES[0]: statut} if statut in STATUTS else {}
    if isinstance(avis, str) and avis.strip():
        resultat[COLONNES[1]] = avis
    return resultat
