"""Observations ZEturf provenant d'un flux ou d'un export autorisé."""
import json
import re
from urllib.parse import urlsplit

from .echeances_production import instant
from .rapprochement_v20_6 import norm

DOSSIER = 'avis_zeturf_predepart'
COMMENTAIRE = 'commentaire_zeturf_predepart'
BRUIT = 'bruit_ecurie_zeturf_predepart'
SOURCE = 'preuve_avis_zeturf_predepart'
LIBELLES = {
    COMMENTAIRE: 'ZEturf · Commentaire avant course',
    BRUIT: 'ZEturf · Bruit d’écurie',
    SOURCE: 'ZEturf · Source et capture UTC',
}
GENERIQUE = re.compile(r'^(?:(?:tous|plusieurs|certains|peu de|aucun des) (?:les )?parametres?\b.*|'
                       r'(?:favori|outsider|chance|mefiance|delaisse))$')
MENTIONS = {
    'parcours': re.compile(r'\b(?:son parcours favori|a deja (?:gagne|brille) sur ce parcours)\b'),
    'faute': re.compile(r'\b(?:question de sagesse|s il reste sage|doit rester sage|risque de faute)\b'),
    'engagement': re.compile(r'\b(?:idealement engagee?|engagement (?:ideal|favorable)|au plafond des gains)\b'),
}
GROUPES_ML = {
    'ZEturf · Commentaires': tuple(f'zeturf_commentaire_{nom}' for nom in MENTIONS),
    'ZEturf · Bruits d’écurie': tuple(f'zeturf_ecurie_{nom}' for nom in MENTIONS),
}


def observations(cache, engagement, depart, observation):
    """Sélectionner le dernier relevé admissible de chaque champ et identité."""
    from .liaison_chevaux_v22 import nom_normalise
    if not (depart and observation and re.fullmatch(r'\d{4}-\d{2}-\d{2}_R\d+C\d+', engagement)):
        return {}
    date, course = engagement.split('_')
    captures = (cache / DOSSIER / engagement).glob('*.json')
    resultat = {}
    for chemin in sorted(captures):
        try:
            doc = json.loads(chemin.read_text(encoding='utf-8'))
            capture = instant(doc['capture_utc'])
            url = urlsplit(doc['url'])
            chevaux = doc['chevaux']
            valide = (doc['engagement'] == engagement and doc['version'] == 1
                      and capture and capture < depart and capture <= observation
                      and url.scheme == 'https' and url.netloc in {'www.zeturf.fr', 'zeturf.fr'}
                      and not url.query and not url.fragment
                      and url.path.startswith(f'/fr/course-du-jour/{date}/{course}-')
                      and isinstance(chevaux, dict))
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if not valide:
            continue
        for numero, cheval in chevaux.items():
            if not isinstance(cheval, dict) or not isinstance(cheval.get('nom'), str):
                continue
            nom = nom_normalise(cheval['nom'])
            cle = (numero, nom)
            if not nom:
                continue
            for etiquette, colonne in (('commentaire', COMMENTAIRE), ('bruit_ecurie', BRUIT)):
                texte = cheval.get(etiquette)
                if isinstance(texte, str) and norm(texte) and not GENERIQUE.fullmatch(norm(texte)):
                    champs = resultat.setdefault(cle, {})
                    if colonne not in champs or capture > champs[colonne][0]:
                        champs[colonne] = (capture, doc['url'], ' '.join(texte.split()))

    def projeter(champs):
        valeurs = {colonne: texte for colonne, (_, _, texte) in champs.items()}
        sources = {colonne: f'{url} · {capture.isoformat()}'
                   for colonne, (capture, url, _) in champs.items()}
        uniques = set(sources.values())
        valeurs[SOURCE] = (next(iter(uniques)) if len(uniques) == 1 else
                           f'Commentaire : {sources[COMMENTAIRE]} | Écurie : {sources[BRUIT]}')
        return valeurs

    return {cle: projeter(champs) for cle, champs in resultat.items()}


def champs_partant(releves, numero, nom):
    from .liaison_chevaux_v22 import nom_normalise, separer_pays_pmu
    numero = str(numero)
    exact = releves.get((numero, nom_normalise(nom)))
    if exact is not None:
        return exact
    # La course et le numéro sont déjà attestés par observations().
    # PMU ajoute parfois un suffixe national absent du libellé ZEturf.
    base, pays = separer_pays_pmu(nom)
    if not pays or not nom_normalise(base):
        return {}
    candidats = [(cle, champs) for cle, champs in releves.items() if cle[0] == numero]
    if len(candidats) == 1 and candidats[0][0][1] == nom_normalise(base):
        return candidats[0][1]
    return {}


def variables(champs):
    valeurs = {}
    for colonne, groupe in zip((COMMENTAIRE, BRUIT), GROUPES_ML.values()):
        if texte := champs.get(colonne):
            valeurs.update({champ: int(bool(motif.search(norm(texte))))
                            for champ, motif in zip(groupe, MENTIONS.values())})
    return valeurs
