"""Lecture conservatrice des plafonds de gains dans les conditions PMU."""
import re

from .logic import number

CLAUSE = re.compile(r"\bn['’]ayant\s+pas\s+gagné\b", re.IGNORECASE)
MONTANT = re.compile(
    r"\s+(\d{1,3}(?:[.\s]\d{3})+|\d{4,})(?:\s*(?:euros?|€))?(?=\s*(?:[.;](?!\d)|$))",
    re.IGNORECASE,
)


def plafond_gains(conditions):
    if not isinstance(conditions, str):
        return None
    clauses = list(CLAUSE.finditer(conditions))
    if len(clauses) != 1:
        return None
    montant = MONTANT.match(conditions, clauses[0].end())
    return int(re.sub(r'[^0-9]', '', montant[1])) if montant else None


def ecart_plafond(conditions, gains):
    plafond = plafond_gains(conditions)
    montant = number(gains)
    if plafond and montant is not None and 0 <= montant < plafond:
        return plafond, montant, plafond - montant
    return None
