"""Avis de l’engagement affiché sur une fiche de carrière Geny déjà chargée."""
from datetime import date, datetime, timezone
from pathlib import Path
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .echeances_production import instant, lire, sauver
from .liaison_chevaux_v22 import nom_normalise
from .liens_geny_course import lien_valide
from .selection_metier_v20_4 import normaliser_hippodrome

COLONNES = ('statut_geny_avis', 'avis_geny_synthetise')
STATUTS = frozenset({'Favori', 'Opposant', 'Outsider', 'Délaissé'})
DOSSIER = 'avis_geny'
# Libellés éditoriaux attestés pour le même hippodrome.
ALIAS_HIPPODROMES = {'rouen mauquenchy': 'mauquenchy'}


def hippodrome_geny(nom):
    normalise = normaliser_hippodrome(nom)
    return ALIAS_HIPPODROMES.get(normalise, normalise)


def extraire(html, *, jour, code, hippodrome, numero, nom):
    """Lire le cartouche de course et ignorer les avis hors contexte."""
    page = BeautifulSoup(html, 'html.parser')
    for titre in page.select('h1'):
        entete = re.fullmatch(r'(\d+)\.\s*(.+)', titre.get_text(' ', strip=True))
        if (entete and entete[1] == numero and nom_normalise(entete[2]) == nom_normalise(nom)):
            break
    else:
        return {}

    dates = {date.fromisoformat(jour).strftime(format_date) for format_date in ('%d/%m/%y', '%d/%m/%Y')}
    hip = hippodrome_geny(hippodrome)
    if not hip:
        return {}
    avis = set()
    for texte in page.select('div[style*="-webkit-line-clamp"]'):
        texte_avis = texte.get_text(' ', strip=True)
        if len(texte_avis) > 400:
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


def capturer(cache, horse, rapport, *, html=None):
    """Réutiliser le HTML local et enregistrer uniquement un avis pré-départ vérifié."""
    engagement = str(horse.get('engagement', ''))
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(R\d+C\d+)', engagement)
    numero = str(horse.get('numero') or '')
    source = rapport.get('url_fiche') or ''
    geny = rapport.get('geny') or {}
    capture = instant(rapport.get('fin_utc'))
    if not (match and re.fullmatch(r'[1-9]\d?', numero) and horse.get('nom') and geny.get('nom')
            and rapport.get('identite_verifiee') and capture and rapport.get('dossier')
            and geny.get('id') and lien_valide(source, geny['id'])
            and re.fullmatch(r'/cheval/\d+(?:-[^/]+)?/?', urlparse(source).path)):
        return False

    from .sync_google_sheets import course_info

    jour, code = match.groups()
    course = course_info(cache, code, jour)
    depart = instant(course.get('depart'))
    if not depart or not capture < depart or capture > datetime.now(timezone.utc):
        return False

    if html is None:
        diagnostic = Path(rapport['dossier']) / 'diagnostic_geny.html'
        html = diagnostic.read_text(encoding='utf-8')
    avis = extraire(html, jour=jour, code=code, hippodrome=course.get('hippodrome'),
                    numero=numero, nom=geny['nom'])
    if not avis:
        return False
    path = cache / DOSSIER / f'{engagement}_{numero}.json'
    enregistre = lire(path)
    precedente = instant(enregistre.get('capture_utc'))
    if (precedente and precedente >= capture) or (enregistre.get(COLONNES[1]) and COLONNES[1] not in avis):
        return False
    sauver(path, {**avis, 'cheval': horse['nom'], 'id_pmu': horse.get('id_pmu'),
                  'source_url': source, 'capture_utc': capture.isoformat()})
    return True


def champs_sheet(cache, engagement, numero, partant, depart, maintenant):
    doc = lire(cache / DOSSIER / f'{engagement}_{numero}.json')
    capture = instant(doc.get('capture_utc'))
    nom = nom_normalise(partant.get('nom'))
    if not (capture and depart and capture < depart and capture <= maintenant
            and nom and nom == nom_normalise(doc.get('cheval'))):
        return {}
    if doc.get('id_pmu') and partant.get('id_pmu') and doc['id_pmu'] != partant['id_pmu']:
        return {}
    statut, avis = (doc.get(colonne) for colonne in COLONNES)
    if statut not in STATUTS:
        return {}
    resultat = {COLONNES[0]: statut}
    if isinstance(avis, str) and avis.strip():
        resultat[COLONNES[1]] = avis
    return resultat
