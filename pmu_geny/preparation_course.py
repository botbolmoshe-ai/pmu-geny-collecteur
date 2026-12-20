"""Interprétation des intentions avant-course, commune au Direct et au ML."""
from collections import defaultdict
import re

from .rapprochement_v20_6 import norm

OBJECTIF = re.compile(
    r"\b(?:a fait de cette course (?:un|son) objectif|"
    r"(?:cette course|cet engagement|cette epreuve) (?:est|constitue) (?:(?:un|son) (?:bel )?)?objectif|"
    r"(?:a ete|est) prepare (?:specialement )?pour (?:cette course|cet engagement|cette epreuve))\b"
)
TRANSITION = re.compile(
    r"\b(?:course (?:de preparation|de transition|pour le remettre en route)|"
    r"prepare (?:un autre|ses prochains|son prochain) objectifs?|"
    r"(?:cette course|cette epreuve) (?:lui )?servira de preparation|court pour preparer)\b"
)
ATTRIBUTION = re.compile(
    r"\b(?:selon|d apres) (?:son|sa|l) (?:entraineur|driver)|"
    r"\b(?:son|sa|l) (?:entraineur|driver) (?:indique|annonce|precise|explique)\b"
)
NEGATION = re.compile(r"\b(?:pas|sans|jamais|aucun|aucune|ni|ne|non)\b")


def intention(textes):
    """Qualifier le sens du texte et conserver l'attribution comme axe distinct."""
    attestations = defaultdict(set)
    for texte in textes:
        for phrase in re.split(r'[.;!?]', texte or ''):
            phrase = norm(phrase)
            # Une phrase ambiguë ou négative ne produit aucune inférence.
            if NEGATION.search(phrase):
                continue
            for etiquette, motif in (('OBJECTIF_COURSE', OBJECTIF), ('TRANSITION', TRANSITION)):
                if motif.search(phrase):
                    attestations[etiquette].add('ENTOURAGE_ATTRIBUE' if ATTRIBUTION.search(phrase)
                                                else 'MENTION_EDITORIALE')
    if len(attestations) != 1:
        return 'CONTRADICTOIRE' if attestations else 'INCONNUE', None
    etiquette, preuves = next(iter(attestations.items()))
    return etiquette, 'ENTOURAGE_ATTRIBUE' if 'ENTOURAGE_ATTRIBUE' in preuves else 'MENTION_EDITORIALE'
