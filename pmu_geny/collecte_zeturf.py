"""Relever les avis d'avant-course sur les fiches publiques ZEturf."""
from datetime import datetime, timedelta, timezone
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .avis_zeturf import DOSSIER, GENERIQUE
from .echeances_production import PARIS, instant, lire, sauver
from .garde_avis import avant_depart
from .liaison_chevaux_v22 import nom_normalise
from .rapprochement_v20_6 import norm
from .selection_metier_v20_4 import normaliser_hippodrome, resoudre_hippodrome_p2

ORIGINE = 'https://www.zeturf.fr'
ETAT = 'orchestration/collecte_zeturf.json'
PAUSE = timedelta(minutes=20)
PAUSE_REFUS = timedelta(hours=2)
TAILLE_MAX = 1_500_000
EDITORIAL = re.compile(r'^Selon notre (?:journaliste|correspondant[e]?)\b.*?\bn\s*[°º]\s*(\d+)\s*[-–]\s*',
                       re.IGNORECASE)
DEPART_OU_RESULTAT = ('les chevaux sont partis', 'arrivee provisoire', 'arrivee officielle')


class SansRedirection(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def telecharger(url):
    requete = Request(url, headers={'User-Agent': 'PMU-Geny-Collecteur/1.0'})
    with build_opener(SansRedirection).open(requete, timeout=2) as reponse:
        return reponse.read(TAILLE_MAX + 1)


def hippodrome_zeturf(nom):
    normalise = normaliser_hippodrome(nom)
    canonique, _ = resoudre_hippodrome_p2(normalise)
    return canonique or normalise


def titre_zeturf(nom):
    # Le PMU abrège le groupe des courses dédoublées. Conserver sa lettre.
    return re.sub(r'\bgr ([a-z])$', r'groupe \1', norm(nom))


def url_course(course):
    date, code = course.get('date', ''), course.get('code', '')
    nom = titre_zeturf(course.get('nom'))
    hippodrome = hippodrome_zeturf(course.get('hippodrome'))
    if nom and hippodrome and re.fullmatch(r'\d{4}-\d{2}-\d{2}', date) and re.fullmatch(r'R\d+C\d+', code):
        site = hippodrome.replace(' ', '-')
        slug = nom.replace(' ', '-')
        return f'{ORIGINE}/fr/course-du-jour/{date}/{code}-{site}-{slug}'
    return ''


def extraire(html, course, url, observation, *, diagnostic=None):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, 'html.parser')
    entete = soup.select_one('h1.nom-course')
    titre = soup.select_one('h2.nom-course')
    depart = instant(course['depart'])
    date = depart.astimezone(PARIS).strftime('%d/%m/%Y')
    hippodrome, _, date_source = (entete.get_text(' ', strip=True) if entete else '').rpartition(' ')
    site = hippodrome_zeturf(course.get('hippodrome'))
    nom_source = titre.get_text(' ', strip=True) if titre else ''
    concordances = {
        'date': date_source == date,
        'hippodrome': bool(site and hippodrome_zeturf(hippodrome) == site),
        'titre': bool(nom_source and titre_zeturf(nom_source) == titre_zeturf(course['nom'])),
    }
    if not all(concordances.values()):
        if diagnostic is not None:
            diagnostic.update(
                champs_en_ecart=[champ for champ, concorde in concordances.items() if not concorde],
                date_source=date_source[:30], hippodrome_source=hippodrome[:120], titre_source=nom_source[:160],
            )
        return 'COURSE_NON_CONCORDE', {}
    if any(norm(h.get_text(' ', strip=True)).startswith(DEPART_OU_RESULTAT) for h in soup.select('h3')):
        return 'COURSE_PARTIE', {}

    chemin = urlsplit(url).path
    noms = {}
    ambigus = set()
    for lien in soup.select('a.horse-name[data-popup-name][href]'):
        numero = re.fullmatch(re.escape(chemin) + r'/(\d+)/infos', lien['href'])
        nom = lien['data-popup-name'].removeprefix('Fiche Partant : ').strip()
        if not numero or not nom or not lien['data-popup-name'].startswith('Fiche Partant : '):
            continue
        cle = numero[1]
        if cle in noms and nom_normalise(noms[cle]) != nom_normalise(nom):
            ambigus.add(cle)
        noms[cle] = nom
    for cle in ambigus:
        del noms[cle]

    # Les avis individuels du programme figurent dans les lignes du tableau,
    # distincts des actualités horodatées et du commentaire générique de chance.
    tableau = {}
    contradictoires = set()
    lignes = soup.select('table.table-runners tbody tr')
    # TRACE_DIAGNOSTIC_ZETURF : compteurs de la lecture existante, aucun HTML stocké.
    compteurs = dict(liens_partants=len(noms), lignes_tableau=len(lignes),
                     cellules_avis=0, identite_non_concordante=0, avis_vides=0,
                     avis_generiques=0, avis_contradictoires=0)
    for ligne in lignes:
        numero_tag = ligne.select_one('td.numero')
        lien = ligne.select_one('td.cheval a.horse-name[data-popup-name][href]')
        avis = ligne.select_one('td.info > span.score-ia-hidden')
        if avis:
            compteurs['cellules_avis'] += 1
        if not (numero_tag and lien and avis):
            continue
        numero = numero_tag.get_text(strip=True)
        nom = noms.get(numero)
        if (not nom or lien['href'] != f'{chemin}/{numero}/infos'
                or nom_normalise(lien['data-popup-name'].removeprefix('Fiche Partant : ')) != nom_normalise(nom)):
            compteurs['identite_non_concordante'] += 1
            continue
        texte = avis.get_text(' ', strip=True)
        if not norm(texte):
            compteurs['avis_vides'] += 1
            continue
        if GENERIQUE.fullmatch(norm(texte)):
            compteurs['avis_generiques'] += 1
            continue
        if numero in tableau and norm(tableau[numero]) != norm(texte):
            contradictoires.add(numero)
        tableau[numero] = texte

    chevaux = {numero: {'nom': noms[numero], 'commentaire': texte}
               for numero, texte in tableau.items() if numero not in contradictoires}
    commentaires = {}
    for ligne in soup.select('ul.dernieres-minutes-liste > li'):
        info = ligne.select_one('.informations-dermin')
        if not info:
            continue
        texte = info.get_text(' ', strip=True)
        if norm(texte).startswith(DEPART_OU_RESULTAT):
            return 'COURSE_PARTIE', {}
        horaire = ligne.select_one('.informations-course span')
        avis = EDITORIAL.match(texte)
        if not (horaire and avis and (nom := noms.get(avis[1]))):
            continue
        if not norm(texte[avis.end():]).startswith(norm(nom) + ' '):
            continue
        try:
            heure = datetime.strptime(horaire.get_text(strip=True), '%H:%M:%S').time()
        except ValueError:
            continue
        publication = datetime.combine(depart.astimezone(PARIS).date(), heure, PARIS)
        numero = avis[1]
        if publication <= observation and publication < depart:
            commentaires.setdefault(numero, set()).add((publication, texte))

    for numero, avis in commentaires.items():
        row = chevaux.setdefault(numero, {'nom': noms[numero]})
        textes = [row['commentaire']] if row.get('commentaire') else []
        deja_vus = {norm(texte) for texte in textes}
        for _, texte in sorted(avis):
            if norm(texte) not in deja_vus:
                textes.append(texte)
                deja_vus.add(norm(texte))
        row['commentaire'] = ' '.join(textes)
    for carte in soup.select('#tab-informations .bruits > div'):
        numero_tag = carte.select_one('.numero-cheval-card')
        avis = carte.select_one('p.wysiwyg')
        lien = carte.select_one('a.horse-name[data-popup-name][href]')
        if not (numero_tag and avis and lien):
            continue
        numero = numero_tag.get_text(strip=True)
        nom = noms.get(numero)
        texte = avis.get_text(' ', strip=True)
        if (nom and lien['href'] == f'{chemin}/{numero}/infos' and norm(texte)
                and not GENERIQUE.fullmatch(norm(texte))):
            chevaux.setdefault(numero, {'nom': nom})['bruit_ecurie'] = texte
    if diagnostic is not None:
        compteurs.update(avis_contradictoires=len(contradictoires),
                         commentaires_tableau=len(tableau.keys() - contradictoires),
                         commentaires=sum('commentaire' in c for c in chevaux.values()),
                         bruits_ecurie=sum('bruit_ecurie' in c for c in chevaux.values()))
        diagnostic.update(compteurs)
    return ('AVIS_RECUS' if chevaux else 'AUCUN_AVIS'), chevaux


def collecter(cache, course, clock, *, publier, lire_page=telecharger):
    depart = instant(course.get('depart'))
    now = clock()
    url = url_course(course)
    if not (url and depart and avant_depart(cache, course, now)
            and course.get('discipline') in {'TROT_ATTELE', 'TROT_MONTE'}):
        return 'HORS_PERIMETRE'

    chemin_etat = cache / ETAT
    etat = lire(chemin_etat)
    if (pause := instant(etat.get('pause_jusque'))) and now < pause:
        return 'SOURCE_EN_PAUSE'
    engagement = f"{course['date']}_{course['code']}"
    courses = etat.setdefault('courses', {})
    # Les relevés demeurent immuables, seule la cadence est mise à jour ici.
    for ancienne in tuple(courses):
        if ancienne[:10] < (now.astimezone(PARIS).date() - timedelta(days=1)).isoformat():
            del courses[ancienne]
    precedent = courses.get(engagement, {})
    if (derniere := instant(precedent.get('tentative_utc'))) and now < derniere + PAUSE:
        return 'DEJA_RELEVE'

    chevaux = {}
    diagnostic = {}
    try:
        if not avant_depart(cache, course, clock()):
            return 'COURSE_PARTIE'
        html = lire_page(url)
        capture = clock()
        if not avant_depart(cache, course, capture):
            statut = 'COURSE_PARTIE'
        elif len(html) > TAILLE_MAX:
            statut = 'PAGE_TROP_VOLUMINEUSE'
        else:
            statut, chevaux = extraire(html, course, url, capture, diagnostic=diagnostic)
    except HTTPError as exc:
        statut = f'HTTP_{exc.code}'
        if exc.code in (403, 429):
            from .cadence_geny import reprise_serveur
            fin = clock()
            serveur = reprise_serveur((exc.headers or {}).get('Retry-After'), fin)
            etat['pause_jusque'] = max(fin + PAUSE_REFUS, serveur or fin).isoformat()
    except (TimeoutError, URLError):
        statut = 'SOURCE_INDISPONIBLE'

    courses[engagement] = {'tentative_utc': now.isoformat(), 'statut': statut}
    if diagnostic:
        if 'champs_en_ecart' in diagnostic:
            courses[engagement]['diagnostic_concordance'] = diagnostic
        else:
            courses[engagement]['diagnostic_lecture'] = diagnostic
        print('ZETURF_LECTURE', engagement, statut, diagnostic, flush=True)
    if not publier:
        comptes = {champ: sum(champ in cheval for cheval in chevaux.values())
                   for champ in ('commentaire', 'bruit_ecurie')}
        courses[engagement]['couverture_pilote'] = comptes
        sauver(chemin_etat, etat)
        return (f"{statut} pilote commentaires={comptes['commentaire']} "
                f"bruits_ecurie={comptes['bruit_ecurie']}")
    if chevaux:
        dossier = cache / DOSSIER / engagement
        derniere_capture = precedent.get('dernier_releve', '')
        if re.fullmatch(r'[\dTZ.]+\.json', derniere_capture):
            identique = lire(dossier / derniere_capture).get('chevaux') == chevaux
        else:
            identique = False
        if not identique:
            derniere_capture = capture.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ.json')
            sauver(dossier / derniere_capture, {'version': 1, 'engagement': engagement, 'url': url,
                                               'capture_utc': capture.isoformat(), 'chevaux': chevaux})
        courses[engagement]['dernier_releve'] = derniere_capture
    elif precedent.get('dernier_releve'):
        courses[engagement]['dernier_releve'] = precedent['dernier_releve']
    sauver(chemin_etat, etat)
    return statut
