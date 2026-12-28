"""Diagnostic candidat, sans modification des identités ni des scores actifs.

Les correspondances portent sur des libellés, pas sur des identifiants civils.
Une écurie ou société d'entraînement reste une entité distincte.
"""
import re
import unicodedata
from collections import defaultdict

ENTITY = re.compile(r"^(?:ecurie|st[eé]\.?|societe|sarl|sas|scuderia|stall|stable|team|haras|gestut|gmbh|bv|as|ab)\b", re.I)
CIVILITY = re.compile(r"^(?:mme|mlle|mr|madame|monsieur|mademoiselle)\.?\s+", re.I)
COUNTRY = re.compile(r"\s+\([A-Z]{2,3}\)$", re.I)
ABBR = re.compile(r"^((?:[a-z]{1,3}\.[\s-]*)+)([a-z][a-z '\-]+)$")
TOKEN = re.compile(r"[a-z]+")


def normaliser(libelle):
    if not isinstance(libelle, str):
        return None
    s = COUNTRY.sub('', libelle.strip())
    s = CIVILITY.sub('', s)
    s = ''.join(c for c in unicodedata.normalize('NFKD', s.casefold())
                if not unicodedata.combining(c))
    return ' '.join(s.split()) or None


def analyser(libelle):
    s = normaliser(libelle)
    if not s:
        return None
    if ENTITY.match(s):
        return ('entite', tuple(TOKEN.findall(s)))
    if re.search(r"[^a-z .'-]", s):
        return None
    m = ABBR.fullmatch(s)
    if m:
        return ('abrege', tuple(TOKEN.findall(m[1])), tuple(TOKEN.findall(m[2])))
    t = tuple(TOKEN.findall(s))
    if len(t) < 2:
        return None  # nom seul : aucun rapprochement
    if '.' in s:
        return None  # abréviation non reconnue
    if len(t[0]) == 1:
        return ('abrege', t[:1], t[1:])
    return ('complet', t)


def compatible(abrege, complet):
    if abrege[0] != 'abrege' or complet[0] != 'complet':
        return False
    initiales, nom = abrege[1:]
    tokens = complet[1]
    return (len(tokens) == len(initiales) + len(nom)
            and tokens[len(initiales):] == nom
            and all(prenom.startswith(init) for init, prenom in zip(initiales, tokens)))


class Rapprochement:
    """Référentiel temporaire issu des noms observés; les ambiguïtés restent inconnues."""
    def __init__(self, labels=()):
        self.complets = defaultdict(set)
        for label in labels:
            self.ajouter(label)

    def ajouter(self, label):
        p = analyser(label)
        if p and p[0] == 'complet':
            for n in range(1, len(p[1])):
                self.complets[p[1][n:]].add(p)

    def candidats(self, p):
        return {q for q in self.complets.get(p[2], ()) if compatible(p, q)}

    def cle(self, label):
        p = analyser(label)
        if not p or p[0] == 'entite':
            return None
        if p[0] == 'complet':
            return p
        possibles = self.candidats(p)
        if len(possibles) == 1:
            return next(iter(possibles))
        return p if not possibles else None

    def relation(self, a, b):
        p, q = analyser(a), analyser(b)
        if not p or not q:
            return 'INCONNU'
        if 'entite' in (p[0], q[0]):
            return 'ENTITE_NON_RAPPROCHEE'  # pas une preuve d'absence de lien
        x, y = self.cle(a), self.cle(b)
        if not x or not y:
            return 'AMBIGU'
        if x == y:
            return 'LIBELLE_IDENTIQUE' if p == q else 'ALIAS_UNIQUE'
        if p[0] != q[0]:
            # L'absence d'une correspondance certaine n'est pas une différence certaine.
            ab, full = (p, q) if p[0] == 'abrege' else (q, p)
            initials, nom = ab[1:]
            tokens = full[1]
            if (len(tokens) > len(nom) and tokens[-len(nom):] == nom
                    and all(prenom.startswith(init) for init, prenom in zip(initials, tokens[:-len(nom)]))):
                return 'AMBIGU'
            # Prénom ou nom différent; ne pas relier par le seul nom de famille.
            return 'DISTINCT'
        if p[0] == q[0] == 'abrege':
            # CH. et C. peuvent correspondre au même prénom : prudence.
            if p[2] == q[2] and all(
                    a.startswith(b) or b.startswith(a) for a, b in zip(p[1], q[1])):
                return 'AMBIGU'
        return 'DISTINCT'


def relations(profil, rapprochement):
    d, e, p = (profil.get(c) for c in ('driver_jockey', 'entraineur', 'proprietaire'))
    return {'driver_entraineur': rapprochement.relation(d, e),
            'driver_proprietaire': rapprochement.relation(d, p),
            'entraineur_proprietaire': rapprochement.relation(e, p)}
