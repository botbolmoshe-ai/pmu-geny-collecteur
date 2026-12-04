"""Segmentation prudente des libellés de driver PMU et Geny."""
import re
import unicodedata


_LETTRE = r"[^\W\d_]"
_MOT = rf"{_LETTRE}+(?:['’-]{_LETTRE}+)*"
_NOM = rf"{_MOT}(?:\s+{_MOT})*"
_INITIALISE = re.compile(
    rf"(?P<prenom>{_LETTRE}(?:(?:\s*[-.]+\s*|\s+){_LETTRE})*)"
    rf"(?:\.\s*|\s+)(?P<nom>{_NOM})"
)
_DEVELOPPE = re.compile(rf"(?P<prenom>{_MOT})\s+(?P<nom>{_NOM})")
_CIVILITE = re.compile(r"^(?:m(?:me|lle)|mr)\.?\s+", re.IGNORECASE)
_STATUT = re.compile(r"\s+\(T\)$", re.IGNORECASE)


def identite_driver(libelle):
    """Sépare prénom ou initiales et nom complet, sans extrapoler un alias."""
    if not isinstance(libelle, str):
        return None
    texte = _STATUT.sub('', _CIVILITE.sub('', libelle.strip()))
    texte = ''.join(c for c in unicodedata.normalize('NFKD', texte.casefold())
                    if not unicodedata.combining(c))
    for nature, modele in (('initiales', _INITIALISE), ('prenom', _DEVELOPPE)):
        match = modele.fullmatch(texte)
        if match:
            return (nature, tuple(re.findall(_LETTRE + '+', match['prenom'])),
                    tuple(re.findall(_LETTRE + '+', match['nom'])))
    return None
