"""Lecture conservatrice des plafonds de gains dans les conditions PMU."""
import re

from .logic import number

CHIFFRES = r"\d{1,3}(?:[.\s]\d{3})+|\d{4,}"
CLAUSE = re.compile(
    rf"\b(?:n['’]ayant\s+pas\s+gagné|ayant\s+gagné\s+au\s+moins\s+"
    rf"(?P<minimum>{CHIFFRES})(?:\s*(?:euros?|€))?\s*,?\s+mais\s+pas)\b",
    re.IGNORECASE,
)
MONTANT = re.compile(
    r"\s+(\d{1,3}(?:[.\s]\d{3})+|\d{4,})(?:\s*(?:euros?|€))?(?=\s*(?:[.;](?!\d)|$))",
    re.IGNORECASE,
)


def _bornes_gains(conditions):
    if not isinstance(conditions, str):
        return None
    clauses = list(CLAUSE.finditer(conditions))
    if len(clauses) != 1:
        return None
    montant = MONTANT.match(conditions, clauses[0].end())
    if not montant:
        return None
    plafond = int(re.sub(r'[^0-9]', '', montant[1]))
    minimum = int(re.sub(r'[^0-9]', '', clauses[0]['minimum'] or '0'))
    return (minimum, plafond) if minimum < plafond else None


def plafond_gains(conditions):
    bornes = _bornes_gains(conditions)
    return bornes[1] if bornes else None


def ecart_plafond(conditions, gains):
    bornes = _bornes_gains(conditions)
    montant = number(gains)
    if bornes and montant is not None and bornes[0] <= montant < bornes[1]:
        return bornes[1], montant, bornes[1] - montant
    return None
